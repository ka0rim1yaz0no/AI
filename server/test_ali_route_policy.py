import unittest
from concurrent.futures import Future
from unittest.mock import patch

import ali_route_policy as policy
from sources import SourceHTTPError
from test_ali_live_offers import parse, selected_detail, CHECKED


PAGE = """<h1>速卖通供应链综合服务协议</h1>3.19.目的国税费代缴服务
          <h2>附件六 ：《DDP服务说明》</h2>
          <table><tr><td>适用目的国</td><td>适用的项目线路</td><td>适用目的国税费类型</td></tr>
          <tr><td>加拿大</td><td>专线：OTHER_LINE</td><td>关税：目的国进口税金</td></tr>
          <tr><td>&#xfeff;美国</td><td>标准：<b>TEST_STANDARD</b>无忧物流-优先：TEST_PREMIUM</td>
          <td>关税：目的国进口税金</td></tr></table>
          <table><tr><td>美国适用税率</td><td>EXAMPLE_LINE</td></tr></table>"""


class RoutePolicyTests(unittest.TestCase):
    def test_extract_only_us_lines_and_skip_unknown_formats(self):
        self.assertEqual(policy.us_routes(PAGE), {"TEST_STANDARD", "TEST_PREMIUM"})
        for text in (PAGE*2, "<script>"+PAGE+"</script>", PAGE.replace("进口税金","税费"),
                     PAGE.replace("美国","其他"), PAGE.replace("TEST_PREMIUM","TEST_STANDARD"),
                     PAGE.replace("DDP服务说明","something else"), PAGE.replace("TEST_PREMIUM","TEST_")):
            self.assertFalse(policy.us_routes(text))

    @patch.object(policy,"read_public")
    def test_fixed_policy_only_and_no_redirects(self, read):
        read.side_effect = [SourceHTTPError(404), (policy.CONTRACT, PAGE)]
        self.assertEqual(policy._fetch()[0], {"TEST_STANDARD","TEST_PREMIUM"})
        self.assertEqual([c.args[0] for c in read.call_args_list], [policy.ORIGIN+"/robots.txt", policy.CONTRACT])
        self.assertTrue(all(c.kwargs["redirects"]==0 for c in read.call_args_list))
        read.side_effect = [("", "User-agent: *\nDisallow: /terms/")]
        self.assertIsNone(policy._fetch())
        self.assertEqual(read.call_count, 3)

    @patch.object(policy,"_CACHE",None)
    @patch.object(policy,"_fetch",return_value=(frozenset({"TEST_STANDARD"}), CHECKED))
    def test_concurrent_searches_share_one_fetch(self, fetch):
        first = policy.start()
        self.assertIs(first,policy.start())
        first.result(timeout=2)
        self.assertIs(first,policy.start())
        fetch.assert_called_once_with()

    def test_service_is_informational_and_specific_to_the_selected_option(self):
        task = Future()
        task.set_result((policy.us_routes(PAGE), CHECKED))
        for code in ("TEST_STANDARD","TEST_STANDARD_SG","OTHER_LINE"):
            d = selected_detail()
            d["shipping"]["options"][0]["code"] = code
            row, = parse(d)
            self.assertEqual(row["shippingCode"],code)
            self.assertNotIn("shippingCode",parse(d,"Example XY-22A-C")[0])
            review = dict(status="unknown",sku=row["sku"],price=row["price"],service=row["shippingMethod"])
            for change in ({"sku":"other"},{"price":1},{"service":"Express"},{"status":"included"},{}):
                row["dutyReview"] = {**review,**change}
                policy.attach({"liveOptions":[row]},task)
                if change:
                    self.assertNotIn("routePolicy",row["dutyReview"])
                else:
                    self.assertEqual(row["dutyReview"]["routePolicy"]["listed"], code=="TEST_STANDARD")
                    self.assertEqual(row["dutyReview"]["status"],"unknown")
                self.assertFalse({"total","dutyIncluded","dutyExcluded","duty"} & row.keys())
        failed=Future()
        failed.set_exception(TimeoutError())
        policy.attach({},failed)

    def test_price_badge_does_not_supply_tax_or_zip_and_cannot_cross_skus(self):
        d = selected_detail()
        for label in ("Incl. import charges", "Incl. import charges; est. other taxes: $0.44",
                      "Includes import charges"):
            d["pricing"]["tax_label"] = label
            row, = parse(d)
            self.assertTrue(row["dutyIncluded"])
            self.assertFalse({"salesTax","duty","total","shippingPostalCode"} & row.keys())
            self.assertNotIn("dutyIncluded",parse(d,"Example XY-22A-C")[0])
        for label in ("Incl. sales tax","Included","Incl. import charges for new users",
                      "Incl. import charges in CA","Estimated duty included","VAT included"):
            d["pricing"]["tax_label"] = label
            self.assertNotIn("dutyIncluded",parse(d)[0])
        d["pricing"]["tax_text"]="Incl. import charges"
        d["shipping"]["options"][0]["incoterm"]="DAP"
        self.assertTrue(parse(d)[0]["dutyConflict"])

    def test_explicit_us_all_option_specification_and_contradictions(self):
        d = selected_detail()
        spec={"name":"US import charges (all variants)","value":"Included"}
        d["specifications"].append(spec)
        self.assertTrue(parse(d)[0]["dutyIncluded"])
        for label in ("Import charges","US tax (all variants)","CA import charges (all variants)"):
            spec["name"]=label
            self.assertNotIn("dutyIncluded",parse(d)[0])
        spec["name"]="US import duties - all options"
        spec["value"]="Included above $50"
        self.assertNotIn("dutyIncluded",parse(d)[0])
        spec["value"]="Excluded"
        d["pricing"]["tax_text"]="Incl. import charges"
        self.assertTrue(parse(d)[0]["dutyConflict"])

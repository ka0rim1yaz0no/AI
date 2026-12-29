import json
import time
import unittest
from unittest.mock import patch

import ali_description_terms as reader
from sources import SourceHTTPError
from test_ali_live_offers import detail, GLOBAL, parse, CHECKED


LINK = (reader._PATH + "?productId=" + GLOBAL + "&key=" + "a"*37 + "-_&token=" + "b"*32
        + "&sellerId=123456789")
SKU = "12000011122233344"
PAID = "SKU: " + SKU + " | US | Regular price USD 24.75 | Import charges included."
PC = LINK.replace(reader._PATH, reader._DESKTOP).replace("a"*37,"a"*36)
HTML = """<table><tr><th>SKU</th><th>US ZIP</th><th>Qty</th><th>Regular price (USD)</th>
<th>Shipping method</th><th>Shipping</th><th>Sales tax</th><th>Incoterms</th>
<th>Delivered total</th><th>Valid until</th></tr>
<tr><td>12000011122233344</td><td>97201</td><td>1</td><td>24.75</td><td>Standard</td>
<td>USD 4.25</td><td>USD 0.00</td><td>DDP</td><td>USD 29.00</td><td>2026-01-05</td></tr></table>"""


def doc(text):
    return json.dumps({"version": "2.0.0", "moduleList": [{"type": "text", "data": {"text": text}}]})


class DescriptionTests(unittest.TestCase):
    def setUp(self):
        self.data = dict(detail(), description_json_link=LINK)
        self.pace = self.enterContext(patch.object(reader, "pace"))
        self.enterContext(patch.object(reader, "_POLICY", None))
        self.enterContext(patch.object(reader, "_RESUME", 0))
        self.fetch = self.enterContext(patch.object(reader, "read_public"))

    def run_check(self, body, url=LINK):
        self.fetch.side_effect = lambda u, **kw: self.respond(u, body, url)
        result = reader.inspect_description(self.data, time.monotonic()+10)
        self.assertNotIn("a"*37, str(result))
        self.assertNotIn("b"*32, str(result))
        return result

    def respond(self, url, body, final):
        if url == reader._ROBOTS:
            raise SourceHTTPError(404)
        return final, body

    def both(self, html, text="Info", link=PC):
        self.data["description_link"]=link
        def fetch(url, **kw):
            if url==reader._ROBOTS:
                raise SourceHTTPError(404)
            self.assertEqual(kw["redirects"],0)
            self.assertEqual(kw["json_data"],url==LINK)
            self.assertIn(url,(LINK,PC))
            return url, doc(text) if url==LINK else html
        self.fetch.side_effect=fetch
        terms=reader.inspect_description(self.data,time.monotonic()+4)
        self.assertNotIn("token",str(terms))
        self.assertNotIn("a"*36,str(terms))
        return terms

    def test_desktop_disclosure_must_be_bound_to_mobile_listing(self):
        for bad in (PC+"#section",PC.replace("sellerId=1","sellerId=2"),
                    PC.replace(GLOBAL,GLOBAL[:-1]+"7"),PC.replace(".com/",".com.fake/"),
                    PC.replace("key=","key=%26"),PC+"&token=123"):
            self.assertNotIn("desktopCheck",self.both(HTML,link=bad))
        self.assertNotIn("terms",self.both("<script>"+PAID+"</script><div>Free shipping</div>"))
        self.assertNotIn("terms",self.both("<p>All taxes included</p>"))
        read=self.both("<p>"+PAID+"</p>")
        self.assertEqual(read["terms"][0]["sku"],SKU)
        self.data["_sellerTerms"]=self.both("<p>"+PAID+"</p>",PAID.replace("included","excluded"))
        self.assertTrue(parse(self.data)[0]["dutyConflict"])

    def test_zip_delivery_uses_published_charge_rows_without_checkout_badge(self):
        self.data["_sellerTerms"]=self.both(HTML)
        item,=parse(self.data)
        def select(postal="97201",quantity=1,**changes):
            source={"liveOptions":[dict(item,**changes)]}
            reader.bind_delivery(source,postal,quantity,CHECKED)
            row=source["liveOptions"][0]
            self.assertNotIn("_postedRates",row)
            return row
        q=select()["sellerDeclaration"]
        self.assertTrue(q["dutyIncluded"])
        self.assertEqual((q["total"],q["shippingPostalCode"],q["salesTax"]),(29.0,"97201",0))
        self.assertNotIn("checkoutVerified",q)
        self.assertTrue(q["dutyEvidence"]["recordUrl"].endswith("?sku_id="+SKU))
        for diff in ({"postal":"97202"},{"quantity":2},{"sku":SKU+"1"},{"countryShipping":0},
                     {"price":22},{"shippingMethod":"Air"},{"originCountry":"CA"},{"newShopper":True},
                     {"salesTax":1},{"dutyConflict":True},{"expiresAt":CHECKED}):
            self.assertNotIn("sellerDeclaration",select(**diff),str(diff))
        self.assertTrue(select(dutyExcluded=True)["dutyConflict"])
        self.assertNotIn("dutyIncluded",item)

    def test_another_orderable_route_can_win_only_with_its_own_cheaper_postal_ddp_quote(self):
        row=HTML[HTML.rfind("<tr>"):HTML.index("</table>")]
        second=row.replace("Standard","Express").replace("4.25","3.25").replace("29.00","28.00")
        self.data["_sellerTerms"]=self.both(HTML.replace("</table>",second+"</table>"))
        routes=self.data["shipping"]["options"]
        routes.append(dict(routes[0],name="Express",price=3.25,is_selected=False,code="EXPRESS_US"))
        def quote(postal="97201",**diff):
            data={**self.data,"shipping":{**self.data["shipping"],"options":[routes[0],dict(routes[1],**diff)]}}
            source={"liveOptions":parse(data)}
            self.assertEqual(source["liveOptions"][0]["shippingMethod"],"Standard")
            reader.bind_delivery(source,postal,1,CHECKED)
            return source["liveOptions"][0]
        winner=quote()
        self.assertEqual(winner["sellerDeclaration"]["total"],28)
        self.assertEqual(winner["sellerDeclaration"]["shippingService"],"Express")
        self.assertTrue(winner["alternativeService"])
        self.assertNotIn("checkoutVerified",winner["sellerDeclaration"])
        for diff in (dict(price=4),dict(sku_id=SKU+"1"),dict(ship_to="UK"),dict(ship_from="US"),
                     dict(can_ship=False),dict(incoterm="DAP"),dict(requires_coupon=True),dict(currency="EUR")):
            self.assertEqual(quote(**diff)["sellerDeclaration"]["total"],29,diff)
        self.assertNotIn("sellerDeclaration",quote("97202"))
        self.data.pop("_sellerTerms")
        self.assertNotIn("sellerDeclaration",quote(incoterm="DDP"))

    def test_reject_ambiguous_public_ddp_terms(self):
        for html in (HTML.replace("DDP","DDU"), HTML.replace("29.00","30.00"),HTML.replace("2026-01-05","2025-12-13"),
                     HTML.replace("USD 4.25","4.25"),HTML.replace("US ZIP","ZIP"),
                     HTML.replace("SKU","Other"),HTML.replace("<table>",'<table hidden>'),
                     HTML+" Restrictions apply", HTML+" Buyer pays all import duties.",
                     HTML+HTML, HTML.replace("<td>1</td>","<td>5</td>")):
            self.data["_sellerTerms"]=self.both(html)
            source={"liveOptions":parse(self.data)}
            reader.bind_delivery(source,"97201",1,CHECKED)
            self.assertNotIn("sellerDeclaration",source["liveOptions"][0])

    def test_invalid_destination_and_unrelated_product_do_not_connect(self):
        for link in (None, LINK+"#section", LINK.replace("https:", "http:"),
                     LINK.replace(".com/", ".com.example.com/"), LINK.replace("/v2/", "/../"),
                     LINK.replace(GLOBAL, "1005001112223333"), LINK+"&key=garbage", LINK+"&other=value",
                     LINK.replace("token=", "token=%0D"), LINK.replace("token=", "secret="),
                     LINK.replace("key=a", "key=%0a"), LINK.replace("key=a", "key=%26")):
            self.data["description_json_link"] = link
            self.assertNotIn("terms", self.run_check(doc(PAID)))
        self.data.update(id="1005001112223333", description_json_link=LINK)
        self.assertNotIn("terms", self.run_check(doc(PAID)))
        self.fetch.assert_not_called()

    def test_status_only_for_images_and_unsupported_content(self):
        body = '{"version":"2.0.0","moduleList":[{"type":"image","data":{"url":"ignore"}}]}'
        self.assertEqual(self.run_check(body), {"publicCheck": "Image-only seller description"})
        self.assertEqual(self.run_check(doc("Product details")), {"publicCheck": "No duty statement in seller text"})
        self.assertNotIn("terms", self.run_check(doc(PAID).replace('{"version"', '{"version":"1","version"')))
        self.assertNotIn("terms", self.run_check("invalid response"))
        self.assertEqual(self.fetch.call_count, 5)  # Only robots policy is cached.
        for call in self.fetch.call_args_list:
            self.assertEqual(call.kwargs["redirects"], 0)
            self.assertLessEqual(call.kwargs["until"], time.monotonic()+2)

    def test_seller_identity_is_a_bounded_numeric_id_not_a_fixed_width(self):
        long_shop=LINK.replace("sellerId=123456789","sellerId=1234567890")
        self.assertTrue(reader._valid(self.data,long_shop))
        self.assertFalse(reader._valid(dict(self.data,seller_id=123456789),long_shop))
        self.assertFalse(reader._valid(self.data,long_shop+"ABC"))
        self.assertFalse(reader._valid(self.data,long_shop+"0"*11))

    def test_exact_regular_us_sku_and_price_required(self):
        self.assertTrue(self.run_check(doc(PAID).replace('"data": {"text":','"data": {"content":'))["terms"][0]["dutyIncluded"])
        for paid in (True, False):
            line = PAID if paid else PAID.replace("included", "not included")
            term, = self.run_check(doc(line))["terms"]
            field = "dutyIncluded" if paid else "dutyExcluded"
            self.assertEqual(set(term), {"sku", "price", "dutyBasis", field})
            self.assertEqual((term["sku"], term["price"], term[field]), (SKU, 24.75, True))
        for line in ("Import charges included", PAID+" Restrictions apply", PAID+"\nDuties excluded.",
                     PAID.replace("US ", "CA "), PAID.replace("24.75", "24.76"),
                     PAID.replace(SKU, "12000011122233345"), PAID.replace("Regular", "Welcome"),
                     "<b>"+PAID+"</b>", "Free shipping", "DDP", "estimated taxes USD 0.00"):
            with self.subTest(line=line):
                self.assertNotIn("terms", self.run_check(doc(line)))
        self.data["skus"][0]["pricing"]["is_new_shopper_price"] = True
        self.assertNotIn("terms", self.run_check(doc(PAID)))

    def test_robots_throttle_denial_and_timeout(self):
        self.fetch.return_value = (reader._ROBOTS, "User-agent: *\nDisallow: /product/")
        self.assertIn("blocked", reader.inspect_description(self.data, time.monotonic()+4)["publicCheck"])
        self.fetch.assert_called_once()
        reader._POLICY = None
        self.fetch.side_effect = [(reader._ROBOTS, "User-agent: *\nCrawl-delay: 1"), TimeoutError()]
        self.assertIn("timed out", reader.inspect_description(self.data, time.monotonic()+4)["publicCheck"])
        self.assertEqual(self.pace.call_args.args[1], 1)
        self.assertIn("timed out", reader.inspect_description(self.data, time.monotonic()-1)["publicCheck"])
        self.assertEqual(self.fetch.call_count, 3)

    def test_busy_and_redirected_endpoints_pause_further_reads(self):
        for response in (SourceHTTPError(403), SourceHTTPError(429, "600"), ("https://other.example", doc(PAID))):
            self.fetch.reset_mock()
            reader._RESUME = 0
            reader._POLICY = None
            self.fetch.side_effect = [SourceHTTPError(404), response]
            for _ in range(2):
                self.assertIn("blocked", reader.inspect_description(self.data, time.monotonic()+3)["publicCheck"])
            self.assertEqual(self.fetch.call_count, 2)
            self.assertGreater(reader._RESUME, time.monotonic()+590)

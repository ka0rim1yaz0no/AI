import json
import unittest
from copy import deepcopy
from decimal import Decimal
from unittest.mock import patch

import tradelane_shipping as lane
from delivered_offers import BEFORE_DUTIES, bind_delivery
from resale_economics import available_delivered_orders
from site_products import boundary
from sources import SourceError, SourceHTTPError


class TradeLanePublicShipping(unittest.TestCase):
    name = "Example VX-14 sensor"
    handle = "vx-14-sensor"
    sku = "X-VX-14"
    item_url = lane.STORE+"/products/"+handle
    policy = ("Last updated: August 28, 2026. 2.3 Global Warehouse — Contiguous United States "
              "YunExpress $0.00–$5.00 $8.99 8–15 business days YunExpress $5.00–$55.00 $7.99 8–15 business days "
              "YunExpress Over $55.00 Free 8–15 business days 2.4 Global Warehouse — Non-Contiguous United States "
              "Global warehouse Shenzhen, Guangdong, China. Import duties and customs clearance fees are included in "
              "the price. Shipping and applicable sales tax are calculated at checkout.")

    def setUp(self):
        lane._shared.clear()
        lane._cooldown.clear()
        self.variant = {"id":123,"price":5912,"sku":self.sku,"name":self.name}
        self.offer = {"@type":"Offer","availability":"https://schema.org/InStock","priceCurrency":"USD",
                      "url":self.item_url+"?variant=123","price":"59.12","itemCondition":"https://schema.org/NewCondition"}
        self.search = {"resources":{"results":{"products":[{"handle":self.handle,"title":self.name,
                       "vendor":"Example","available":True,"type":"Sensor"}]}}}

    def tearDown(self):
        lane._shared.clear()
        lane._cooldown.clear()

    def html(self,location="China"):
        analytics = {"product":{"vendor":"Example","variants":[self.variant]}}
        schema = {"@type":"Product","name":self.name,"sku":self.sku,"mpn":"VX-14",
                  "brand":{"name":"Example"},"offers":self.offer}
        return ('<script>var meta = '+json.dumps(analytics)+'</script><script type="application/ld+json">'+
                json.dumps(schema)+'</script><strong>Duties &amp; Customs Fees Included</strong>'+
                '<p><strong>Location of the warehouse:</strong> '+location+'</p>')

    def lookup(self,tax="Oregon doesn't have a general sales or use/transaction tax.",item=None,policy=None,lead=""):
        def get(url,deadline,robots=None):
            if url.endswith("/robots.txt"):
                return "User-agent: *\nAllow: /"
            if url == lane.POLICY:
                return self.policy if policy is None else policy
            if url == lane.TAX:
                return tax
            if isinstance(item,Exception):
                raise item
            expected_url=self.item_url+"?country=US&currency=USD"
            if "variant=" in lead:
                expected_url+="&variant="+lead.rsplit("variant=",1)[1]
            self.assertEqual(url,expected_url)
            return self.html() if item is None else item
        with patch.object(lane,"_search",return_value=self.search) as search, patch.object(lane,"fetch_record",side_effect=get):
            result=lane.openelab_lookup(self.name,"CN_US",product_url=lead)
            if lead:
                search.assert_not_called()
            return result

    def test_published_tiers_reprice_from_content_and_reject_ambiguous_boundaries(self):
        for amount,want in [("4.99","8.99"),("5.01","7.99"),("55.00","7.99"),("55.01","0")]:
            rate,day=lane._published_freight(self.policy,Decimal(amount))
            self.assertEqual((rate,day),(Decimal(want),"2026-08-28"))
        self.assertEqual(lane._published_freight(self.policy.replace("$7.99","$9.12"),Decimal("6"))[0],Decimal("9.12"))
        with self.assertRaises(SourceError):
            lane._published_freight(self.policy,Decimal("5.00"))

    def test_reopens_one_exact_warehouse_offer_and_binds_duty_and_tax_to_the_full_landed_scenario(self):
        result=self.lookup()
        self.assertEqual(result["reason"],"")
        rows=result["rows"]
        self.assertEqual([r["priceRole"] for r in rows],["merchant-retail-ask",lane.FREIGHT,lane.PREPAID,
                         "merchant-purchase-local-tax",lane.DELIVERED])
        self.assertEqual(rows[-1]["value"],"USD 59.12")
        self.assertTrue(rows[-1]["conditional"])
        self.assertEqual([r["recordUrl"] for r in rows[-1]["calculationInputs"]],[rows[0]["recordUrl"],lane.POLICY,lane.POLICY,lane.TAX])
        self.assertEqual(available_delivered_orders(rows,"CN_US",boundary(rows[0]["checkedAt"])),[rows[-1]])

    def test_wrapped_dispatch_and_duty_labels_bind_to_the_single_live_sku(self):
        head = self.html().partition("<strong>")[0]
        for warehouse in (
            "<p>📦 <span>Location of the warehouse</span>:&nbsp;<b>China</b></p>",
            "<div>📦 <strong>Location of the warehouse:</strong><span>China</span></div>",
            "<dl><dt>Location of the warehouse:</dt><dd>China</dd></dl>",
        ):
            item = (head + "<p>SKU: <span>"+self.sku+"</span></p>"
                    "<div><i>Duties</i> &amp; Customs Fees <b>Included</b></div>" + warehouse +
                    "<aside><p>Location of the warehouse: United States</p></aside>")
            with self.subTest(warehouse=warehouse):
                result = self.lookup(item=item)
                self.assertFalse(result["reason"])
                self.assertEqual(result["rows"][-1]["priceRole"],lane.DELIVERED)
                self.assertEqual(result["rows"][-1]["amount"],self.offer["price"])

    def test_ignore_unrelated_or_ambiguous_dispatch_and_duty_text(self):
        head, _, tail = self.html().partition("<strong>")
        terms = "<strong>"+tail
        for body in (
            "<footer>"+terms+"</footer>", "<template>"+terms+"</template>",
            '<div class="cart-modal">'+terms+'</div>', '<section hidden>'+terms+'</section>',
            "<p>SKU: OTHER</p>"+terms, "<p>SKU: "+self.sku+"</p>"+terms+"<p>SKU: OTHER</p>",
            terms+"<p>Location of the warehouse: USA</p>",
            terms.replace("China","China or USA"), terms.replace("Included","Included over $100"),
            terms.replace("Included","Not Included"), terms+"<p>Duties &amp; Customs Fees excluded</p>",
            "<p>Duties &amp; Customs Fees Included</p><section>More products</section>" +
            "<p>Other</p>"*5 + "<p>Location of the warehouse: China</p>",
        ):
            with self.subTest(body=body):
                self.assertFalse(self.lookup(item=head+body)["rows"])

    def test_package_benchmark_can_outlive_a_reviewed_price_for_the_identical_seller_sku(self):
        from reviewed_offer_records import openelab_standard_kit, reviewed_postage_basis

        offer = openelab_standard_kit()["rows"][0]
        checked = boundary("2026-12-11T01:00:00+00:00")
        self.assertLess(boundary(offer["expiresAt"]), checked)
        basis = reviewed_postage_basis(offer, checked)
        self.assertEqual(basis["postageScenarioWeightLb"], "1")
        self.assertTrue(all("Comparable" in row["label"] for row in basis["postageScenarioEvidence"]))
        self.assertEqual(reviewed_postage_basis({**offer,"sku":"other-kit"}, checked), {})
        self.assertEqual(reviewed_postage_basis(offer, boundary("2027-03-20T01:00:00+00:00")), {})

    def test_lost_tax_or_seller_terms_preserve_independent_opened_records(self):
        self.assertEqual(len(self.lookup(tax="No relevant tax record")["rows"]),3)
        lane._shared.clear()
        self.assertEqual(len(self.lookup(policy="Contact us for shipping rates")["rows"]),1)

    def test_reseller_fallback_maps_exact_evidence_and_preserves_zero_charges(self):
        result = self.lookup()
        with patch.object(lane, 'openelab_lookup', return_value=result) as lookup:
            offer, = lane.lookup_openelab(self.name, '97201', 1, 350.0)
        lookup.assert_called_once_with(self.name, 'CN_US', quantity=1, postal_code='97201', deadline=350.0)
        self.assertEqual(offer['manufacturerStatus'], 'reseller-declared')
        self.assertEqual(offer['title'], self.name)
        self.assertEqual(offer['goodsAmount'], 59.12)
        self.assertEqual(offer['shippingAmount'], 0)
        self.assertEqual(offer['purchaseTaxAmount'], 0)
        self.assertEqual(offer['totalAmount'], 59.12)
        self.assertEqual(offer['freightEvidence']['url'], lane.POLICY)
        self.assertEqual(offer['importEvidence']['url'], lane.POLICY)
        self.assertEqual(offer['taxEvidence']['url'], lane.TAX)
        self.assertTrue(offer['conditional'])

    def test_reseller_fallback_does_not_complete_an_unbound_total(self):
        result = self.lookup()
        for missing in (lane.FREIGHT, lane.PREPAID, 'merchant-purchase-local-tax', lane.DELIVERED):
            unbound = {'rows': [{**record, 'variantId': '999'} if record['priceRole'] == missing else record
                                for record in result['rows']]}
            with self.subTest(missing=missing), patch.object(lane, 'openelab_lookup', return_value=unbound):
                offer, = lane.lookup_openelab(self.name, '97201', 1, 350.0)
                self.assertNotIn('totalAmount', offer)
                self.assertEqual(offer['goodsAmount'], 59.12)

    def test_reseller_fallback_honors_the_caller_deadline(self):
        with patch.object(lane, '_robot', side_effect=AssertionError('Expired deadline must avoid I/O')):
            self.assertEqual(lane.lookup_openelab(self.name, '97201', 1, 0), [])

    def test_reseller_fallback_respects_offline_mode(self):
        with patch.dict(lane.os.environ, {'AISSISTLY_OFFLINE': '1'}), patch.object(lane, 'openelab_lookup') as lookup:
            self.assertEqual(lane.lookup_openelab(self.name, '97201', 1, 350.0), [])
            lookup.assert_not_called()

    def test_reopened_standing_policy_transfers_current_offer_with_its_publication_and_review_dates(self):
        from evidence import annotate_report
        from tradelane_research import seed_inputs
        clock="2026-12-09T03:00:00+00:00"
        with patch.object(lane,"now",return_value=clock):
            figures=self.lookup()["rows"]
        report={"kind":"trade","title":"Example VX-14 sensor","query":self.name,"checkedAt":clock,"direction":"CN_US","economicInputs":{"quantity":1},
                "investmentContext":{"selected":0,"candidates":[{"name":"Example VX14 sensor","sku":self.sku}]},
                "sections":[{"title":"China supplier delivery to Portland, Oregon","items":figures}],
                "sources":[{"url":r["recordUrl"],"title":r["sourceName"],"checkedAt":r["checkedAt"],
                            "recordLocator":r["recordLocator"],"evidenceRole":"record"} for r in figures]}
        annotate_report(report,as_of=boundary(clock))
        seed=seed_inputs(report)
        self.assertEqual(seed["landedTotal"],59.12)
        self.assertEqual(seed["name"],self.name)
        proof=[r for r in seed["sources"] if r["url"]==lane.POLICY]
        self.assertEqual([(r["dateKind"],r["date"],r["checked"]) for r in proof],[("published","2026-08-28","2026-12-09")])
        self.assertIn(lane.TAX,{r["url"] for r in seed["sources"]})
        for target, edits in (("report",{"checkedAt":"2026-12-09T15:00:01+00:00"}),("quantity",{"quantity":2}),
                              ("candidate",{"sku":"DIFFERENT"}),("candidate",{"name":"Example VX15 sensor"}),
                              ("amount",{"observationDate":"2026-08-01"}),("policy",{"checkedAt":"2026-12-08T23:59:00Z"}),
                              ("policy",{"variantId":"124"}),("policy",{"quantity":2}),
                              ("policy",{"priceRole":"marketplace-completed-sale"})):
            copy=deepcopy(report)
            row=copy["sections"][0]["items"][-1]
            obj={"report":copy,"quantity":copy["economicInputs"],"candidate":copy["investmentContext"]["candidates"][0],
                 "amount":row["calculationInputs"][0],"policy":row["calculationInputs"][1]}[target]
            obj.update(edits)
            with self.subTest(target=target, edits=edits):
                self.assertNotIn("landedTotal",seed_inputs(copy))

    def test_origin_and_price_disagreements_reject_the_item(self):
        self.assertEqual(self.lookup(item=self.html("United States"))["rows"],[])
        self.offer["price"]="58.90"
        self.assertEqual(self.lookup()["rows"],[])
        self.offer["price"]="59.12"
        self.offer["availability"]="https://schema.org/OutOfStock"
        self.assertEqual(self.lookup()["rows"],[])

    def test_search_does_not_substitute_accessories_or_falsely_assume_a_single_model(self):
        self.assertFalse(lane._matches("Example VX-14 kit","Example VX-14 Storage Case with Stand","Example"))
        self.assertFalse(lane._matches("Example VX-14 kit","Example VX-15 analog sensor kit","Example"))
        self.assertTrue(lane._matches("Example VX-14 kit","Example VX-14 Sensor with Cable and Mount","Example"))
        candidate = deepcopy(self.search["resources"]["results"]["products"][0])
        candidate["handle"] += "-alt"
        self.search["resources"]["results"]["products"].append(candidate)
        self.assertEqual(self.lookup()["rows"],[])

    def test_wrong_scope_and_blocked_merchant_do_not_emit_an_amount(self):
        with patch.object(lane,"_robot",side_effect=AssertionError("Unexpected network read")):
            for direction,quantity,zip_code in [("US_CN",1,"97201"),("CN_US",1,"10001"),("CN_US",2,"97201")]:
                self.assertEqual(lane.openelab_lookup(self.name,direction,quantity=quantity,postal_code=zip_code)["rows"],[])
        result=self.lookup(item=SourceHTTPError(403))
        self.assertEqual(result["rows"],[])
        self.assertEqual(result["attempts"][-1]["status"],"blocked")

    def test_merchant_rate_limit_obeys_retry_after_across_sessions(self):
        result=self.lookup(item=SourceHTTPError(429,"120"))
        self.assertEqual(result["attempts"][-1]["status"],"blocked")
        with patch.object(lane,"_search",side_effect=AssertionError("Retry-After should suppress this call")):
            paused=lane.openelab_lookup(self.name,"CN_US")
            self.assertEqual(paused["rows"],[])
            self.assertIn("rate limiting",paused["reason"])

    def test_discovered_link_reopens_variant_and_skips_search(self):
        self.variant["price"]=1367
        self.offer["price"]="13.67"
        result=self.lookup(lead=self.item_url+"?variant=123")
        self.assertEqual(result["reason"],"")
        self.assertEqual(result["rows"][0]["amount"],"13.67")
        self.assertEqual(result["rows"][-1]["amount"],"21.66")
        self.assertEqual(self.lookup(lead=self.item_url+"?variant=124")["rows"],[])

    def test_direct_link_rejects_unrelated_item_and_honors_blocks_before_fetching(self):
        self.assertEqual(self.lookup(item=self.html().replace(self.name,"Example VX-15 sensor"),lead=self.item_url)["rows"],[])
        self.lookup(item=SourceHTTPError(429,"120"),lead=self.item_url)
        with patch.object(lane,"fetch_record",side_effect=AssertionError("Cooldown should suppress direct reads")):
            paused=self.lookup(lead=self.item_url)
            self.assertEqual(paused["attempts"][-1]["status"],"blocked")
        for url in ("https://openelab.com.otherhost.com/products/a","https://openelab.com/checkout",
                    self.item_url+"?country=CN",self.item_url+"?variant=12&variant=13",self.item_url+"?redirect=other"):
            self.assertIsNone(lane._product_lead(url))


class TradeLanePortlandPublishedDelivery(unittest.TestCase):
    stamp = "2026-12-10T23:40:00+00:00"
    subject = {"name":"Example wooden whale automaton"}
    item = "https://shop.example/products/whale?variant=123"
    policy = "https://shop.example/policies/shipping"

    def setUp(self):
        lane._shared.clear()
        lane._cooldown.clear()
        common = {"variant":self.subject["name"], "variantId":"123", "quantity":1, "packQuantity":1, "currency":"USD",
                  "sourceName":"Example Shop", "seller":"Example Shop", "status":"sourced", "country":"US",
                  "shipsFromCountry":"CN", "checkedAt":self.stamp, "observationDate":self.stamp[:10],
                  "destinationRegion":"Contiguous United States street address"}
        goods = {**common, "priceRole":"merchant-retail-ask", "label":"Exact package price", "recordUrl":self.item,
                 "recordLocator":"Variant 123", "value":"USD 32.00", "amount":"32.00", "availabilityStatus":"reported-available"}
        freight = {**common, "priceRole":"merchant-buyer-shipping", "label":"Delivery", "recordUrl":self.policy,
                   "recordLocator":"Contiguous US shipping", "value":"USD 5.00", "amount":"5.00", "offerAvailability":"reported-available",
                   "shippingOption":"Standard US", "shippingTerms":"DDP", "offerRecordUrl":self.item, "offerRecordLocator":"Variant 123",
                   "importCoverage":{"recordUrl":self.policy, "recordLocator":"US duties", "checkedAt":self.stamp,
                                     "conditions":"Duties: to US addresses, import duties and customs fees are prepaid (DDP), so nothing is charged at your door."}}
        with patch("delivered_offers.now", return_value=self.stamp):
            self.receipt = next(row for row in bind_delivery([goods, freight], "CN_US") if row["priceRole"] == lane.DELIVERED)

    def tearDown(self):
        lane._shared.clear()
        lane._cooldown.clear()

    def read(self, url, deadline, robots=None):
        return "User-agent: *\nAllow: /" if url.endswith("/robots.txt") else "Oregon doesn't have a general sales or use/transaction tax."

    def test_adds_the_official_local_tax_to_a_separately_scoped_delivered_price(self):
        with patch.object(lane, "now", return_value="2026-12-10T23:41:00+00:00"), patch.object(lane, "fetch_record", side_effect=self.read) as fetch:
            result = lane.complete_portland_ddp(self.receipt, self.subject, "CN_US", as_of=self.stamp)
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [lane.OREGON + "/robots.txt", lane.TAX])
        tax, scoped = result["rows"]
        self.assertEqual((scoped["postalCode"], scoped["recordUrl"], scoped["value"]), ("97201", self.item, "USD 37.00"))
        self.assertEqual(tax["amount"], "0")
        self.assertEqual(tax["orderCostId"], scoped["orderCostId"])
        self.assertNotEqual(tax["checkedAt"], scoped["checkedAt"])
        self.assertEqual(scoped["calculationInputs"][-1]["recordUrl"], lane.TAX)
        self.assertNotIn("postalCode", self.receipt)
        self.assertTrue(scoped["conditional"])

    def test_ignores_other_routes_quantities_regions_stale_or_unverified_quotes(self):
        for changes in (
            {"priceRole":BEFORE_DUTIES}, {"status":"estimated"}, {"shipsFromCountry":"US"},
            {"quantity":2}, {"packQuantity":3}, {"destinationRegion":"United States"}, {"postalCode":"10001"},
            {"importConflict":{"conditions":"duties may apply"}}, {"offerAvailability":"out-of-stock"}, {"expiresAt":"2026-12-08"},
            {"amount":"36.99"}, {"offerRecordUrl":"https://shop.example/products/other"}, {"variant":"Different SKU"},
        ):
            with self.subTest(changes=changes), patch.object(lane, "fetch_record", side_effect=AssertionError("No public request expected")):
                outcome = lane.complete_portland_ddp({**self.receipt, **changes}, self.subject, "CN_US", as_of=self.stamp)
                self.assertFalse(outcome["rows"])
        with patch.object(lane, "fetch_record", side_effect=AssertionError("No public request expected")):
            self.assertFalse(lane.complete_portland_ddp(self.receipt,self.subject,"CN_US",quantity=2,as_of=self.stamp)["rows"])
            self.assertFalse(lane.complete_portland_ddp(self.receipt,self.subject,"CN_US",postal_code="10001",as_of=self.stamp)["rows"])
            self.assertFalse(lane.complete_portland_ddp(self.receipt,self.subject,"CN_US",as_of="2026-12-11T12:00:00+00:00")["rows"])

    def test_excludes_special_tax_products_and_missing_tax_or_conflicting_operands(self):
        conflicted = deepcopy(self.receipt)
        conflicted["calculationInputs"][2]["conditions"] = "Buyer pays any import duty when delivered."
        special = {**self.receipt, "variant":"Example vodka 750 mL"}
        with patch.object(lane, "fetch_record", side_effect=AssertionError("No public request expected")):
            self.assertFalse(lane.complete_portland_ddp(conflicted,self.subject,"CN_US",as_of=self.stamp)["rows"])
            self.assertFalse(lane.complete_portland_ddp(special,{"name":special["variant"]},"CN_US",as_of=self.stamp)["rows"])
        with patch.object(lane, "fetch_record", side_effect=SourceHTTPError(429,"120")) as fetch:
            failed = lane.complete_portland_ddp(self.receipt,self.subject,"CN_US",as_of=self.stamp)
            paused = lane.complete_portland_ddp(self.receipt,self.subject,"CN_US",as_of=self.stamp)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(failed["attempts"][0]["status"], "blocked")
        self.assertEqual(paused["rows"], [])
        self.assertIn("pause", paused["reason"])

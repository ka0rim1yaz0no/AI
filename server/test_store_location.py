import os
import time
import unittest
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
import store_location as loc


class StoreLocation(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(loc, "_CACHE", OrderedDict()))
        self.enterContext(patch.object(loc, "_RECENT", OrderedDict()))
        self.scan = self.enterContext(patch.object(loc, "scan_site"))
        self.row = {"url": "https://example.org/products/fan?variant=128", "seller": "Fan Shop"}
        self.page = {"url": "https://example.org/policies/contact-information",
                     "checkedAt": "2026-12-14T12:00:00Z", "passages": [
                         "Trade name: Fan Shop®", "Physical address: 15 Longgang Street, Shenzhen, Guangdong, China"]}
        self.scan.return_value = {"pages":[self.page]}

    def test_address_is_bound_to_seller_and_domain(self):
        result = loc.lookup(self.row, time.monotonic()+3)
        self.assertEqual(result["country"], "CN")
        self.assertEqual(result["recordUrl"],self.page["url"])
        self.assertEqual(result["recordLocator"],self.page["passages"][1])
        self.assertEqual(result["checkedAt"],self.page["checkedAt"])
        self.assertEqual(result,loc.lookup(dict(self.row,url="https://example.org/products/heater"),time.monotonic()+1))
        self.scan.assert_called_once()
        self.assertIsNone(loc.lookup(dict(self.row,seller="Another shop"),time.monotonic()+3))
        self.page["url"]="https://elsewhere.org/pages/contact"
        self.assertIsNone(loc._evidence("https://example.org","Fan Shop",[self.page]))

    def test_reject_country_and_place_confusion(self):
        for text in ["Country of origin: China","Physical address: Hong Kong SAR, China",
                     "Ships from: Shenzhen, China","Address: Warehouse, Shenzhen, China",
                     "Return address: Shenzhen, China","Office address: Taipei, Taiwan, China",
                     "Manufacturer address: Shenzhen, China","Made in China", "China (USD $)"]:
            with self.subTest(text=text):
                page = dict(self.page, passages=[text])
                self.assertIsNone(loc._evidence("https://example.org","Fan Shop",[page]))
        other = dict(self.page, passages=["Business address: US office, Texas, USA"])
        self.assertIsNone(loc._evidence("https://example.org","Fan Shop",[self.page,other]))

    def test_short_country_label_requires_named_business(self):
        page=dict(self.page,passages=["Trade name: Fan Shop Store","Physical address: 中国"])
        self.assertTrue(loc._evidence("https://example.org","Fan Shop",[page]))
        self.assertFalse(loc._evidence("https://example.org","Other Shop",[page]))
        self.assertFalse(loc._evidence("https://example.org","Fan Shop",[dict(page,passages=["Physical address: 中国"])]))

    def test_merchant_category_requires_full_live_fingerprint(self):
        alias={"recordUrl":"https://example.org/pages/guide","checkedAt":datetime.now(timezone.utc).isoformat(),
               "title":"Compressor","attributes":["22L","4500Pa"],"category":"Large pump","recordLocator":"Guide"}
        record={("https://example.org","fan shop"):{"categoryEvidence":alias}}
        self.enterContext(patch.object(loc,"_reviewed",return_value=record))
        self.assertTrue(loc.category_evidence(self.row,"Compressor","22L, 4500Pa"))
        self.assertFalse(loc.category_evidence(self.row,"Compressor","122L, 4500Pa"))
        self.assertFalse(loc.category_evidence(self.row,"Other","22L, 4500Pa"))
        self.assertFalse(loc.category_evidence(dict(self.row,seller="Other"),"Compressor","22L, 4500Pa"))

    def test_headquarters_preferred_to_second_store_when_countries_agree(self):
        page = dict(self.page, url="https://example.org/pages/contact-us", passages=[
            "Address: Block A10, Expo Bay South Coast, Shenzhen, China",
            "Shenzhen Headquarters:Room 2001, Floor 20, Tower 3, Shenzhen, Guangdong, China"])
        record = loc._evidence("https://example.org", "Fan Shop", [page])
        self.assertIn("Headquarters",record["recordLocator"])
        page["passages"] = ["Store: Fan Shop", "Physical store: 118, Longhua District, Shenzhen City, Guangdong Province, China"]
        self.assertTrue(loc._evidence("https://example.org", "Fan Shop", [page]))
        self.assertIsNone(loc._evidence("https://example.org", "Another Store", [page]))

    def test_privacy_contact_alone_is_not_registration(self):
        page = dict(self.page, url="https://example.org/policies/privacy-policy",
                    passages=["Address: Longhua District, Shenzhen, China"])
        self.assertIsNone(loc._evidence("https://example.org", "Fan Shop", [page]))
        page["passages"] = ["Registered address: Longhua District, Shenzhen, China"]
        self.assertTrue(loc._evidence("https://example.org", "Fan Shop", [page]))

    def test_long_header_before_business_address_and_hidden_script(self):
        def scan(url, *args, on_page, **kwargs):
            html = "".join(f"<li>Menu entry number {i}</li>" for i in range(90))
            html += "<script>Address: Another country</script><h2>Trade name: Fan Shop</h2>"
            html += "<p>Shenzhen Headquarters: Room 2001, Shenzhen, China</p>"
            on_page(url, html)
            return {"pages":[dict(self.page,passages=[])]}
        self.scan.side_effect=scan
        self.assertIn("Room 2001",loc.lookup(self.row,time.monotonic()+1)["recordLocator"])

    def test_refresh_requires_unchanged_public_address_and_policy(self):
        record={"seller":"Fan Shop","country":"CN","checkedAt":"2023-01-01T00:00:00Z",
                "recordUrl":"https://example.org/pages/contact", "recordLocator":"Office",
                "addressText":"Shenzhen Office: King Tower, Shenzhen, China",
                "shippingPolicy":"https://example.org/pages/shipping-order",
                "policyText":"Import duties and customs clearance fees are included in the price.",
                "coverage":"included","policyNote":"All import fees included."}
        self.enterContext(patch.object(loc,"_reviewed",return_value={("https://example.org","fan shop"):record}))
        policy=record["policyText"]
        def scan(url, *args, on_page, **kwargs):
            on_page(url, "<p>"+record["addressText"]+"</p>")
            on_page(record["shippingPolicy"],"<p>"+policy+"</p>")
            return {"pages":[dict(self.page,url=u,passages=[]) for u in (url,record["shippingPolicy"])]}
        self.scan.side_effect=scan
        first=loc._read("https://example.org","Fan Shop",time.monotonic()+2)
        self.assertEqual(first["coverage"],"included")
        policy="Customers are responsible for import duties."
        self.assertEqual(loc._read("https://example.org","Fan Shop",time.monotonic()+2)["coverage"],"buyer")

    def test_unavailable_or_denied_does_not_request(self):
        for url in ["http://example.org/products/fan", "https://example.org/cart",
                    "https://shop.app/products/123", "https://127.0.0.1/products/fan"]:
            self.assertIsNone(loc.lookup(dict(self.row,url=url),time.monotonic()+1))
        self.assertIsNone(loc.lookup(dict(self.row,retailLinkStatus="blocked"),time.monotonic()+1))
        self.assertIsNone(loc.lookup(self.row,time.monotonic()-1))
        self.scan.assert_not_called()

    def test_restricted_shop_keeps_only_recent_contact_when_policy_expires(self):
        record={"seller":"Fan Shop","country":"CN","checkedAt":(datetime.now(timezone.utc)-timedelta(days=2)).isoformat(),
                "recordUrl":self.page["url"],"recordLocator":"Business address","coverage":"included",
                "shippingPolicy":"https://example.org/pages/shipping-guide","policyNote":"All US orders ship DDP."}
        with patch.object(loc,"_reviewed",return_value={("https://example.org","fan shop"):record}), \
             patch.object(loc,"_store_url",return_value=""):
            result=loc.lookup(self.row,time.monotonic()+2)
            self.assertEqual(result["checkedAt"],record["checkedAt"])
            self.assertNotIn("coverage",result)
            self.assertIsNone(loc.lookup(dict(self.row,seller="Someone else"),time.monotonic()+2))
            record["checkedAt"]=(datetime.now(timezone.utc)-timedelta(days=8)).isoformat()
            self.assertIsNone(loc.lookup(self.row,time.monotonic()+2))
        self.scan.assert_not_called()

    def test_us_duty_statements_exclude_conditional_and_mixed_market_terms(self):
        origin="https://example.org"
        def terms(*passages):
            return loc._terms(origin,[dict(self.page,url=origin+"/pages/shipping-guide",passages=passages)])
        for line in ("All US orders ship DDP.", "United States: We cover all import duties and taxes.",
                     "US orders: Import duties and customs clearance fees are included in the price.",
                     "For all orders shipped to the United States, import duties are covered by us.",
                     "For all US orders, our product prices include all customs duties."):
            self.assertEqual(terms(line)["coverage"],"included",line)
            self.assertEqual(terms(line,"Other countries: Buyers must pay import duties.")["coverage"],"included")
            self.assertEqual(terms(line,"Buyers must pay import duties.")["coverage"],"buyer")
            self.assertNotEqual(terms(line,"Import duty may be required at delivery.").get("coverage"),"included")
        for line in ("All UK orders ship DDP.", "All US orders ship DDP for orders over $100.",
                     "Only US orders over $50 ship DDP.", "For all orders we do not pay import duties.",
                     "All US orders ship DAP.", "US import duties are covered by customers."):
            self.assertNotEqual(terms(line).get("coverage"),"included")

    def test_address_and_import_policy_refresh_have_independent_expiry(self):
        key=("https://example.org","fan shop")
        address_time = (datetime.now(timezone.utc)-timedelta(days=2)).isoformat()
        proof = {"seller":"Fan Shop", "country":"CN", "recordUrl":self.page["url"], "recordLocator":"Headquarters",
                 "checkedAt":address_time, "coverage":"included", "shippingPolicy":"https://example.org/pages/shipping"}
        self.enterContext(patch.object(loc,"_reviewed",return_value={key:proof}))
        self.assertNotIn("coverage",loc.recent(key[0],"Fan Shop"))
        policy_time = datetime.now(timezone.utc).isoformat()
        self.scan.return_value={"pages":[{"url":proof["shippingPolicy"],"checkedAt":policy_time,
                                         "passages":["All US orders ship DDP."]}]}
        loc._read(key[0],"Fan Shop",time.monotonic()+2)
        result = loc.recent(key[0],"Fan Shop")
        self.assertEqual(result["checkedAt"],address_time)
        self.assertEqual(result["policyCheckedAt"],policy_time)
        self.assertEqual(result["coverage"],"included")
        self.scan.return_value["pages"][0]["passages"]=["Shipping charges calculated at checkout."]
        self.assertNotIn("coverage",loc._read(key[0],"Fan Shop",time.monotonic()+2))

    def test_rate_limited_policy_keeps_own_expiry_and_conflicts_invalidate_it(self):
        origin="https://example.org"
        key=(origin,"fan shop")
        checked=datetime.now(timezone.utc)
        policy=origin+"/pages/shipping"
        proof={"seller":"Fan Shop","country":"CN","recordUrl":self.page["url"],"recordLocator":"Office",
               "checkedAt":(checked-timedelta(days=2)).isoformat(),"shippingPolicy":policy,
               "policyCheckedAt":(checked-timedelta(hours=15)).isoformat(),
               "policyNote":"All US orders ship DDP.","coverage":"included"}
        self.enterContext(patch.object(loc,"_reviewed",return_value={key:proof}))
        contact=dict(self.page,checkedAt=checked.isoformat())
        self.scan.return_value={"pages":[contact],"skipped":[{"url":policy,"httpStatus":429}]}
        result=loc._read(origin,"Fan Shop",time.monotonic()+2)
        self.assertEqual(result["policyCheckedAt"],proof["policyCheckedAt"])
        self.assertEqual(result["checkedAt"],contact["checkedAt"])
        self.assertEqual(self.scan.call_args.args[0],policy)
        for scan in ({"pages":[contact],"skipped":[{"url":policy,"httpStatus":404}]},
                     {"pages":[contact,dict(contact,url=policy,passages=["Rates shown at checkout."])]},
                     {"pages":[contact,dict(contact,url=policy,passages=["Buyers must pay duties."])]}):
            loc._RECENT.clear()
            self.scan.return_value=scan
            self.assertNotEqual(loc._read(origin,"Fan Shop",time.monotonic()+2).get("coverage"),"included")

    def test_reviewed_duty_statement_must_remain_in_the_same_destination_scope(self):
        origin = "https://example.org"
        phrase = "Import duties and taxes are covered by Fan Shop."
        proof = {"seller":"Fan Shop", "country":"CN", "recordUrl":self.page["url"], "recordLocator":"Contact",
                 "checkedAt":datetime.now(timezone.utc).isoformat(), "coverage":"included", "policyText":phrase,
                 "shippingPolicy":origin+"/pages/shipping", "policyNote":"US shipments covered by the store."}
        self.enterContext(patch.object(loc,"_reviewed",return_value={(origin,"fan shop"):proof}))
        market = "United States &amp; Canada"
        def scan(url, *args, on_page, **kwargs):
            on_page(proof["shippingPolicy"], f"<p>{market}: {phrase}</p><p>Other countries: Buyers must pay duties.</p>")
            return {"pages":[dict(self.page,url=proof["shippingPolicy"],passages=[])]}
        self.scan.side_effect=scan
        self.assertEqual(loc._read(origin,"Fan Shop",time.monotonic()+2)["coverage"],"included")
        market = "Canada"
        self.assertNotEqual(loc._read(origin,"Fan Shop",time.monotonic()+2).get("coverage"),"included")

    def test_only_same_store_recent_address_survives_temporary_outage(self):
        key=("https://example.org","fan shop")
        proof={"seller":"Fan Shop","country":"CN","recordUrl":self.page["url"],"recordLocator":"Headquarters",
               "checkedAt":datetime.now(timezone.utc).isoformat()}
        self.enterContext(patch.object(loc,"_reviewed",return_value={key:proof}))
        self.scan.return_value={"pages":[],"skipped":[{"httpStatus":429}]}
        self.assertIsNone(loc.recent(key[0],"Someone else"))
        self.assertIsNone(loc.recent("https://other.example.org","Fan Shop"))
        self.assertEqual(loc._read(key[0],"Fan Shop",time.monotonic()+1)["basis"],"dated-location")
        proof["checkedAt"]=(datetime.now(timezone.utc)-timedelta(days=8)).isoformat()
        self.assertIsNone(loc.recent(key[0],"Fan Shop"))
        proof["checkedAt"]=datetime.now(timezone.utc).isoformat()
        self.scan.return_value={"pages":[dict(self.page,passages=["Registered office: Hong Kong SAR, China"])]}
        self.assertIsNone(loc._read(key[0],"Fan Shop",time.monotonic()+1))
        self.assertIsNone(loc.recent(key[0],"Fan Shop"))

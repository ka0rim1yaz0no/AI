import csv
import io
import os
import unittest
from unittest.mock import patch

import conversation
import research
from offer_comparison import from_message


class PublicOfferScopes(unittest.TestCase):
    day = "2026-12-08T12:00:00+00:00"

    def payload(self, *offers):
        defaults = dict(platform="Fixture market", variant="Fixture pan K4", marketplace_country="US",
                        seller_or_manufacturer="Fixture seller", source_locator="item K4, offer A",
                        permission_scope="authorized capture", price_basis="asking price",
                        pack_quantity="1", pricing_currency="USD", asking_price="10", capture_time="2026-12-07",
                        buyer_shipping="excluded", tax_inclusion="excluded", coupon_and_membership="none",
                        condition="new", product_id="PanK4", exact_listing_url="https://shop.example/product/PanK4")
        rows = [defaults | offer for offer in offers]
        buf = io.StringIO()
        writer = csv.DictWriter(buf, sorted(set().union(*(r.keys() for r in rows))))
        writer.writeheader()
        writer.writerows(rows)
        return {"direction":"CN_US", "query":"Compare the captured records\n"+buf.getvalue()}

    def test_chat_report_and_recheck_parse_locally_including_uppercase_column_names(self):
        payload=self.payload({})
        lines=payload["query"].splitlines()
        lines[1]=lines[1].upper()
        payload["query"]="\n".join(lines)
        with patch("offer_comparison.now",return_value=self.day), patch("research.discover",side_effect=AssertionError("private data reached discovery")):
            report=research.generate(payload)
            chat=conversation.respond(payload)
            refresh=conversation.respond({"direction":"CN_US","query":"Recheck sources"},chat)
            for item in (report,chat,refresh):
                self.assertEqual(item["offerComparison"]["groups"][0]["median"],"10.00")
                self.assertEqual(item["offerComparison"]["records"][0]["status"],"user-provided")
            malformed=payload | {"query":payload["query"].replace("SOURCE_LOCATOR","unexpected")}
            self.assertEqual(research.generate(malformed)["offerComparison"]["records"],[])

    def test_same_listing_captures_cannot_overweight_an_average(self):
        payload=self.payload({}, {"capture_time":"2026-12-08", "asking_price":"12"},
                             {"capture_time":"2026-12-08", "asking_price":"12.00", "source_locator":"new locator"},
                             {"exact_listing_url":"https://shop.example/product/pank4","asking_price":"22"})
        with patch("offer_comparison.now",return_value=self.day):
            compare=from_message(payload)["offerComparison"]
        self.assertEqual(len(compare["records"]),4)
        group=compare["groups"][0]
        self.assertEqual((group["count"], group["low"], group["median"], group["high"]), (2,"12.00","17.00","22.00"))
        self.assertEqual(group["terms"]["buyer_shipping"],"excluded")

    def test_identifier_lookup_revalidates_old_prices_after_reopen(self):
        with patch("offer_comparison.now",return_value=self.day):
            report=from_message(self.payload({}))
        with patch("offer_comparison.now",return_value="2026-12-21T12:00:00+00:00"):
            lookup=conversation.respond({"direction":"CN_US","query":"SKU:PanK4"},report)
        self.assertFalse(lookup["offerComparison"]["records"][0]["current"])
        self.assertEqual(lookup["offerComparison"]["groups"],[])
        self.assertTrue(report["offerComparison"]["records"][0]["current"])

    def test_local_sku_and_a_generic_title_do_not_match_other_sellers(self):
        first={"variant":"Travel mug", "product_id":"red"}
        second={**first,"seller_or_manufacturer":"Another seller","asking_price":"45"}
        with patch("offer_comparison.now",return_value=self.day):
            result=from_message(self.payload(first,second))["offerComparison"]
            barcode=from_message(self.payload({**first,"gtin_or_mpn":"036000291452"},
                                              {**second,"gtin_or_mpn":"036000291452"}))["offerComparison"]
        self.assertEqual(len(result["records"]),2)
        self.assertEqual(result["groups"],[])
        self.assertEqual(barcode["groups"][0]["count"],2)

    def test_different_conditions_and_unresolved_shipping_do_not_share_a_price_range(self):
        with patch("offer_comparison.now",return_value=self.day):
            compare=from_message(self.payload({},
                {"buyer_shipping":"varies by ZIP","asking_price":"99"},
                {"shipping_to_zip_or_city":"Chicago","buyer_shipping":"USD 4","asking_price":"20"},
                {"pricing_currency":"CNY","asking_price":"80"},
                {"capture_time":"2026-12-08","availability":"sold out"}))["offerComparison"]
        self.assertEqual(sorted((g["currency"],g["median"]) for g in compare["groups"]),[("CNY","80.00"),("USD","20.00")])

    def test_selected_supplier_report_refresh_revalidates_original_quantity_and_expiry(self):
        payload = self.payload({"marketplace_country":"CN","price_basis":"supplier quote","wholesale_price":"8.00",
                                "pack_quantity":"4","moq":"8","bulk_tier":"8-20","effective_end":"2026-12-09",
                                "permission_scope":"own quote"})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}), patch("offer_comparison.now",return_value=self.day):
            initial=conversation.respond(payload)
            selected=conversation.respond({"query":"Use supplier offer 1 for 12 units","direction":"CN_US"},initial)
            replay=selected["offerRefreshQuery"]
            for item in (research.generate({"query":replay,"direction":"CN_US"}),
                         conversation.respond({"query":"Recheck sources","direction":"CN_US"},selected)):
                self.assertIn("USD 24.00 in quoted goods",item["answer"])
                self.assertEqual(item["inputSources"]["unitPrice"]["status"],"user-provided")
        with patch("offer_comparison.now",return_value="2026-12-12T09:00:00+00:00"):
            expired=research.generate({"query":replay,"direction":"CN_US"})
        self.assertNotIn("unitPrice",expired["economicInputs"])
        self.assertFalse(expired["offerComparison"]["records"][0]["current"])

import json
import os
import unittest
from unittest.mock import patch

import cameraworth_sales as archive
from site_products import boundary


STAMP = "2026-12-08T16:20:00+00:00"
MODEL = "Fujifilm X-Pro2"
PRODUCT = archive.ORIGIN + "/f/fujifilm/x-pro2/"
SALE = "https://www.ebay.co.uk/itm/820295867909"


def item(**changes):
    return {"id":98289, "date":"2026-11-05", "currency":"GBP", "price":699, "gbp":699,
            "venue":"eBay", "basis":"marketplace", "title":"Fujifilm X-Pro2 camera, excellent used condition",
            "source_url":SALE, "in_typical_price":True, "version":None, "version_status":None,
            "flags":[], "set_apart":None, **changes}


def document(*items, **changes):
    return json.dumps({"type":"product", "name":MODEL, "url":PRODUCT, "attribution":"Data from cameraworth.com",
                       "method":{"url":archive.METHOD}, "versions":[], "sales_shown":list(items), **changes})


class CameraWorthTests(unittest.TestCase):
    def test_exact_original_currency_and_record_are_display_only(self):
        rows = archive.parse_sales(document(item()), PRODUCT, MODEL, boundary(STAMP), STAMP)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["value"], row["observationDate"], row["market"]), ("GBP 699.00", "2026-11-05", "eBay UK storefront"))
        self.assertEqual(row["listingUrl"], SALE)
        self.assertEqual(row["recordUrl"], PRODUCT + "data.json")
        self.assertTrue(row["displayOnly"])
        self.assertFalse(row["useForCost"])

    def test_custom_lots_stale_dates_future_dates_and_inactive_listings_are_excluded(self):
        candidates = [item(date="2026-08-12"), item(date="2026-12-30"), item(date="2026-11-31"), item(flags=["broken"]),
                      item(title="Fujifilm X-Pro2 body W/Lens"), item(title="Fujifilm X-Pro2 with 23mm lens"),
                      item(in_typical_price=False), item(basis="ask"), item(source_url="https://private@www.ebay.co.uk/itm/1234")]
        self.assertEqual(archive.parse_sales(document(*candidates), PRODUCT, MODEL, boundary(STAMP), STAMP), [])
        self.assertEqual(archive.parse_sales(document(item()), PRODUCT, "Fujifilm X-Pro1", boundary(STAMP), STAMP), [])

    def test_versions_with_no_match_and_buyer_premium_are_kept_separate(self):
        matched = item(id=1, version="Variant A", version_status="matched", basis="hammer", price=400, currency="USD",
                       venue="Tamarkin Rare Camera Auctions", source_url="https://www.tamarkinauctions.com/lot/1")
        unknown = item(id=2, version="Variant B", version_status="unknown")
        includes_premium = item(id=3, version="Variant C", version_status="matched", basis="premium_inclusive",
                                price=290, gbp=240, currency="GBP", venue="Flints Auctions", source_url=None)
        rows = archive.parse_sales(document(matched, unknown, includes_premium, versions=[{"name":"Variant A"}]),
                                   PRODUCT, MODEL, boundary(STAMP), STAMP)
        self.assertEqual([row["variant"] for row in rows], [MODEL + " · Variant A", MODEL + " · Variant C"])
        self.assertEqual(rows[0]["priceRole"], "auction-archive-hammer")
        self.assertEqual(rows[1]["value"], "GBP 290.00")
        self.assertIn("includes the buyer’s premium", rows[1]["conditions"])

    def test_camera_names_resolve_search_results_before_opening_exact_data(self):
        name = "Sony A6000"
        product = archive.ORIGIN + "/s/sony/alpha-a6000/"
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), \
             patch.object(archive, "discover", return_value=["https://other.example/sony/alpha-a6000/", product]) as search, \
             patch.object(archive, "read_public", return_value=(product + "data.json", document(item(), url=product, name="Sony Alpha a6000"))) as fetch, \
             patch.object(archive, "pace"):
            result = archive.lookup_cameraworth_sales(name, "CN_US", as_of=STAMP)
        self.assertEqual(result["rows"][0]["variant"], "Sony Alpha a6000")
        search.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], product + "data.json")

    def test_document_redirect_is_discarded(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(archive, "read_public",
                   return_value=("https://elsewhere.example/data.json", document(item()))) as fetch:
            result = archive.lookup_cameraworth_sales(MODEL, "CN_US", as_of=STAMP)
        self.assertFalse(result["rows"])
        self.assertEqual(result["attempts"][0]["status"], "unavailable")
        fetch.assert_called_once()

    def test_source_only_receives_relevant_product_names_and_trusted_catalog_paths(self):
        for subject in ("Canon my address", "Milwaukee M18 drill", "Sony example@example.com", "Canon enter password",
                        "https://bad.example/f/fujifilm/x-pro2/", {"name":MODEL, "kind":"photo-model"}):
            self.assertFalse(archive.eligible(subject, "CN_US"))
        self.assertFalse(archive.eligible(MODEL, "US_CN"))
        self.assertTrue(archive.eligible(PRODUCT, "CN_US"))


if __name__ == "__main__":
    unittest.main()

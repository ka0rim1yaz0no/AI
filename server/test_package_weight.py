import json
import os
import unittest
from unittest.mock import patch

from delivered_offers import DELIVERED, bind_delivery
from evidence_prices import merchant_record
from site_products import extract_products
import test_delivered_offers as fixtures
from test_delivered_offers import NAME, TERMS, URL
from test_site_crawl import Publisher, SHOP, html


class PackageWeightTests(unittest.TestCase):
    def product(self, **fields):
        shipping = {"@type": "OfferShippingDetails", "shippingLabel": "Standard DDP",
                    "shippingRate": {"@type": "MonetaryAmount", "value": "4.50", "currency": "USD"},
                    "shippingOrigin": {"@type": "DefinedRegion", "addressCountry": "CN"},
                    "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "US", "postalCode": "97201"},
                    "eligibleQuantity": {"@type": "QuantitativeValue", "value": 1, "unitCode": "C62"}, "description": TERMS}
        return {"@type": "Product", "name": NAME, "sku": "LM-01", "url": URL,
                "offers": {"@type": "Offer", "price": "14.25", "priceCurrency": "USD",
                           "availability": "https://schema.org/InStock", "shippingDetails": shipping}, **fields}

    def merchant(self, *, visible="", product=None):
        script = '<script type="application/ld+json">' + json.dumps(product or self.product()) + '</script>'
        pages = {SHOP + "/robots.txt": "User-agent: *\nAllow: /", URL: html(NAME, script + visible)}
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch("site_crawl.pace"), \
             patch("site_crawl.read_public", side_effect=Publisher(pages)):
            return merchant_record(URL, NAME, "CN_US")

    def test_exact_structured_package_weight_reaches_price_and_delivered_evidence(self):
        product = self.product(additionalProperty={"@type": "PropertyValue", "name": "Package Weight", "value": "16", "unitCode": "ONZ"})
        rows = self.merchant(product=product)
        observed, = [row for row in rows if row["priceRole"] == "merchant-packaged-weight"]
        price, = [row for row in rows if row["priceRole"] == "merchant-retail-ask"]
        delivered, = [row for row in rows if row["priceRole"] == DELIVERED]
        self.assertEqual((observed["value"], observed["unit"], observed["quantity"], observed["recordUrl"]), ("16 ONZ", "oz", 1, URL))
        self.assertTrue(observed["recordLocator"].endswith("additionalProperty.value"))
        self.assertEqual(price["packagedWeightLb"], "1")
        self.assertEqual(price["packagedWeightRecord"], observed)
        self.assertEqual(delivered["packagedWeightLb"], "1")
        self.assertEqual(delivered["packagedWeightRecord"], observed)
        self.assertIn(observed["recordLocator"], [row["recordLocator"] for row in delivered["calculationInputs"]])

    def test_explicit_visible_packed_weight_matches_single_product(self):
        rows = self.merchant(visible="<dl><dt>Packed weight</dt><dd>1.25 pounds</dd></dl>")
        delivered, = [row for row in rows if row["priceRole"] == DELIVERED]
        self.assertEqual(delivered["packagedWeightLb"], "1.25")
        self.assertIn("packed weight", delivered["packagedWeightRecord"]["recordLocator"])

    def test_plain_weight_and_price_band_limit_are_not_package_evidence(self):
        product = self.product(weight={"@type": "QuantitativeValue", "value": "5", "unitText": "oz"})
        product["offers"]["shippingDetails"]["weight"] = {"@type": "QuantitativeValue", "maxValue": "3", "unitCode": "KGM"}
        rows = self.merchant(product=product, visible="<dl><dt>Weight</dt><dd>170 g</dd></dl>")
        self.assertFalse(any(row.get("packagedWeightLb") or row["priceRole"] == "merchant-packaged-weight" for row in rows))

    def test_conflicting_weights_remain_visible_and_cannot_drive_postage(self):
        rows = self.merchant(product=self.product(packageWeight="0.5 lb"),
                             visible="<table><tr><th>Shipping weight</th><td>2 lb</td></tr></table>")
        weights = [row for row in rows if row["priceRole"] == "merchant-packaged-weight"]
        self.assertEqual({row["value"] for row in weights}, {"0.5 lb", "2 lb"})
        self.assertTrue(all(row["status"] == "unverified" for row in weights))
        delivered, = [row for row in rows if row["priceRole"] == DELIVERED]
        self.assertNotIn("packagedWeightLb", delivered)

    def test_product_group_cannot_inherit_visible_group_package_weight(self):
        group = {"@type": "ProductGroup", "name": NAME, "url": URL, "packageWeight": "3 lb",
                 "hasVariant": self.product(name=NAME + " Black", packageWeight="1 lb")}
        script = '<script type="application/ld+json">' + json.dumps(group) + '</script>'
        product, = extract_products(html(NAME, "<dl><dt>Package weight</dt><dd>2 lb</dd></dl>" + script), URL)
        self.assertFalse(any(row["field"] == "packagedWeight" for row in product["fields"]))
        variant, = product["variants"]
        weight, = [row for row in variant["fields"] if row["field"] == "packagedWeight"]
        self.assertEqual(weight["packagedWeightLb"], "1")

    def test_delivered_total_rejects_unlinked_or_stale_weight_records(self):
        price, shipping = fixtures.PublishedDeliveredOffers().split_offer()
        package = {"recordUrl": URL, "recordLocator": "Shipping weight", "checkedAt": price["checkedAt"],
                   "variant": NAME, "quantity": 1, "status": "sourced", "packagedWeightLb": "2"}
        for wrong_scope in ({"recordUrl": SHOP + "/products/other"}, {"checkedAt": "2000-01-01"},
                            {"variant": "Other mug"}, {"quantity": 2}, {"packagedWeightLb": "3"}):
            with self.subTest(wrong_scope=wrong_scope):
                _, _, delivered = bind_delivery([{"packagedWeightLb": "2", "packagedWeightRecord": {**package, **wrong_scope},
                                                  **price, "bundleKey": "one-tip-cable-bag"}, shipping], "CN_US")
                self.assertNotIn("packagedWeightLb", delivered)
                self.assertEqual(delivered["bundleKey"], "one-tip-cable-bag")

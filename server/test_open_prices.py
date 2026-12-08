import copy
import os
import time
import unittest
from unittest.mock import patch

import open_prices
from sources import SourceError


STAMP = "2026-12-08T04:00:00+00:00"
NAME = "Progresso Creamy Tomato Soup with Basil"
CODE = "0041196419429"


def product(**extra):
    return {
        "brands": "Progresso", "product_name": "Creamy tomato soup with basil",
        "code": CODE, "source": "off", "quantity": "19 oz", "price_count": 2, **extra,
    }


def receipt(item=None, **extra):
    day = "2026-12-06"
    return {
        "id": 372590, "date": day, "type": "PRODUCT", "product": item or product(),
        "product_code": CODE, "price": "3.29", "currency": "USD", "receipt_quantity": 2,
        "proof": {"id": 149267, "type": "RECEIPT", "draft": False, "date": day, "currency": "USD",
                  "receipt_online_delivery_costs": 9.99},
        "location": {"type": "OSM", "osm_address_country_code": "US", "osm_name": "Albertsons"},
        **extra,
    }


def responses(products, prices, exact=None):
    def answer(path, deadline, **params):
        if path == "/products":
            return {"items": products, "total": len(products)}
        if path == "/prices":
            return {"items": prices}
        if exact is not None:
            return exact
        return next(row for row in prices if path == f"/prices/{row['id']}")
    return answer


class OpenPrices(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(open_prices, "now", return_value=STAMP))

    def test_transient_timeout_reopens_the_same_public_record(self):
        url = open_prices.API + "/prices/372590"
        with patch.object(open_prices, "read_public", side_effect=[TimeoutError("timed out"), (url, '{"id":372590}')]) as fetch:
            self.assertEqual(open_prices.open_json("/prices/372590", time.monotonic() + 10), {"id":372590})
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [url, url])

    def test_exact_barcode_receipt_and_package_from_name(self):
        with patch.object(open_prices, "open_json", side_effect=responses([product()], [receipt()])) as opened:
            rows = open_prices.observations(NAME + " (19 oz)", "CN_US")
        self.assertEqual([call.args[0] for call in opened.call_args_list], ["/products", "/prices", "/prices/372590"])
        self.assertEqual(opened.call_args_list[1].kwargs["product_code"], CODE)
        self.assertEqual(len(rows), 1)
        row, = rows
        self.assertEqual((row["variant"], row["sku"], row["packSize"]), ("Progresso Creamy tomato soup with basil", CODE, "19 oz"))
        self.assertEqual((row["value"], row["observationDate"], row["receiptQuantity"]), ("USD 3.29", "2026-12-06", 2))
        self.assertEqual(row["recordUrl"], f"{open_prices.API}/prices/372590")
        self.assertEqual(row["sourceLicense"], "ODbL")
        self.assertIn("one transaction", row["conditions"])
        self.assertEqual(row["saleMarketType"], "consumer-retail")
        self.assertTrue(row["displayOnly"])
        self.assertFalse(row["useForCost"])
        self.assertNotIn("shipping", row)
        self.assertNotIn("soldCount", row)

    def test_shelf_tag_has_no_receipt_count_and_requires_direct_record(self):
        tag = receipt()
        tag["proof"]["type"] = "PRICE_TAG"
        with patch.object(open_prices, "open_json", side_effect=responses([product()], [tag])):
            row, = open_prices.observations(NAME, "CN_US")
        self.assertEqual(row["priceRole"], "open-prices-shelf-tag")
        self.assertNotIn("receiptQuantity", row)
        with patch.object(open_prices, "open_json", side_effect=responses([product()], [tag], {**tag, "price": "3.31"})):
            self.assertEqual(open_prices.observations(NAME, "CN_US"), [])

    def test_searches_directly_for_recent_receipts_hidden_by_shelf_tags(self):
        tags = [receipt(id=point, date="2026-12-07", proof={**receipt()["proof"], "id": point,
                        "type": "PRICE_TAG", "date": "2026-12-07"}) for point in (900, 899)]
        masked_receipt = receipt()
        provider_response = responses([product()], [*tags, masked_receipt])

        def answer(path, deadline, **params):
            if path == "/prices":
                return {"items": [masked_receipt] if params.get("proof__type") == "RECEIPT" else tags}
            return provider_response(path, deadline, **params)

        with patch.object(open_prices, "open_json", side_effect=answer) as opened:
            matched = open_prices.observations(NAME, "CN_US")
        self.assertEqual([row["priceRole"] for row in matched], ["open-prices-receipt", "open-prices-shelf-tag"])
        self.assertEqual(matched[0]["recordUrl"], f"{open_prices.API}/prices/372590")
        self.assertTrue(any(call.kwargs.get("proof__type") == "RECEIPT" for call in opened.call_args_list))

    def test_filtered_receipt_lookup_survives_error_on_unfiltered_search(self):
        provider_response = responses([product()], [receipt()])

        def answer(path, deadline, **params):
            if path == "/prices" and "proof__type" not in params:
                raise SourceError("Publisher returned HTTP 403")
            return provider_response(path, deadline, **params)

        with patch.object(open_prices, "open_json", side_effect=answer):
            row, = open_prices.observations(NAME, "CN_US")
        self.assertEqual(row["observationDate"], "2026-12-06")
        self.assertEqual(row["priceRole"], "open-prices-receipt")

    def test_recognizes_spelled_out_package_units(self):
        self.assertEqual(open_prices.packages("908 grams"), frozenset({"908g"}))
        self.assertEqual(open_prices.packages("19.0 ounces"), frozenset({"19oz"}))
        self.assertTrue(open_prices.eligible("Driscoll's Sweetest Batch Blueberries"))
        with patch.object(open_prices, "open_json", side_effect=responses([product()], [receipt()])):
            self.assertTrue(open_prices.observations(NAME + " 19 ounces", "CN_US"))

    def test_rejects_other_variants_and_ambiguous_packages(self):
        variant = product(code="0072830081412", quantity="30 oz")
        possibilities = [product(), variant]
        with patch.object(open_prices, "open_json", side_effect=responses(possibilities, [receipt()])):
            self.assertFalse(open_prices.observations(NAME, "CN_US"))
            self.assertFalse(open_prices.observations(NAME + " 14 oz", "CN_US"))
            self.assertFalse(open_prices.observations("Progresso Tomato Soup", "CN_US"))
            self.assertTrue(open_prices.observations(NAME + " 19oz", "CN_US"))
        with patch.object(open_prices, "open_json", return_value={"items": [product()], "total": 42}):
            self.assertFalse(open_prices.observations(NAME, "CN_US"))

    def test_rejects_stale_future_duplicates_other_markets_and_unpublished_proof(self):
        for change in (
            {"date": "2026-10-08"}, {"date": "2026-12-09"}, {"duplicate_of": 91}, {"price_per": "KG"},
            {"location": {"osm_address_country_code": "CN"}}, {"currency": "CAD"},
            {"product": product(quantity="19 oz × 2")}, {"price": 0},
            {"proof": {"id": 20, "type": "RECEIPT", "draft": True}},
        ):
            with self.subTest(change=change), patch.object(open_prices, "open_json", side_effect=responses([product()], [receipt(**change)])):
                self.assertEqual(open_prices.observations(NAME, "CN_US"), [])

    def test_skip_private_names_wrong_market_and_disabled_sources(self):
        self.assertTrue(open_prices.eligible("UPC 041196419429"))
        self.assertFalse(open_prices.eligible("UPC 041196419420"))
        self.assertTrue(open_prices.eligible(NAME))
        self.assertTrue(open_prices.eligible("Tillamook Ice Cream Dark Chocolate Cookies & Cream"))
        with patch.object(open_prices, "open_json") as opened:
            for name in ("123 Main St", "my soup order", "coffee grinder", "Huawei Mate 60 Pro", "https://shop.test/soup"):
                self.assertFalse(open_prices.eligible(name))
                self.assertFalse(open_prices.observations(name, "CN_US"))
            self.assertFalse(open_prices.observations(NAME, "US_CN"))
            with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
                self.assertFalse(open_prices.observations(NAME, "CN_US"))
        opened.assert_not_called()

    def test_one_unavailable_exact_record_does_not_hide_other_verified_record(self):
        first = receipt()
        second = copy.deepcopy(first)
        second["id"] = 372591
        second["proof"]["id"] = 149268
        successful = responses([product()], [first, second])

        def answer(path, deadline, **params):
            if path == "/prices/372591":
                raise SourceError("Publisher returned HTTP 429")
            return successful(path, deadline, **params)

        with patch.object(open_prices, "open_json", side_effect=answer):
            row, = open_prices.observations(NAME, "CN_US")
        self.assertTrue(row["recordUrl"].endswith("/372590"))


if __name__ == "__main__":
    unittest.main()

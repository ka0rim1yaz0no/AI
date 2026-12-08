import json
import os
import unittest
from collections import deque
from unittest.mock import patch

import pango_sales as pango
from sources import SourceHTTPError


STAMP = "2026-12-08T16:00:00+00:00"
SLUG = pango.ORIGIN + "/titles/fourth-wing"
ISBN = "9781649374042"
OTHER_ISBN = "9781649377371"
SALE_ID = "6d742c68-3953-4925-8f8c-d614f9cc683b-testrecordabc123"
NAME = "Fourth Wing"


def title(slug=SLUG, author="Rebecca Yarros"):
    return {"title": NAME, "urls":{"title":slug}, "authors":[author]}


def sale(**extra):
    return {"listing_id":SALE_ID, "sold_at":"2026-12-08T15:44:41.428Z", "price_usd":7.50,
            "condition":"Like New", "quantity":1, "condition_tags":[], **extra}


def edition(code=ISBN, *records):
    return {"isbn":code, "format":"Hardcover", "sold_listings":list(records) or [sale()]}


def payload(*editions, **extra):
    return {**title(), "currency":"USD", "isbns":list(editions) or [edition()], **extra}


def individual(**extra):
    return {"id":SALE_ID, "availability":"sold", "item_type":"book", "title":NAME, "isbn":ISBN,
            "condition":"Like New", "format":"Hardcover", "condition_tags":[], **extra}


class PangoSaleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(pango, "_requests", deque()))
        self.enterContext(patch.object(pango, "_retry_at", 0))

    def lookup(self, records=None, *, name=NAME, hits=None):
        with patch.object(pango, "get_data", side_effect=[{"hits":hits or [title()]}, records or payload(), individual()]) as api:
            result = pango.lookup_pango_sales(name, "CN_US", as_of=STAMP)
        return result, [call.args[0] for call in api.call_args_list]

    def test_title_search_then_exact_transaction(self):
        result, urls = self.lookup()
        self.assertEqual(urls, [pango.API + "/search?q=Fourth+Wing&type=titles&limit=8", pango.API + "/titles/fourth-wing",
                                pango.API + f"/books/{SALE_ID}"])
        row, = result["rows"]
        self.assertEqual(row["gtin"], ISBN)
        self.assertEqual(row["transactionId"], SALE_ID)
        self.assertEqual(row["observationDate"], "2026-12-08T15:44:41.428000+00:00")
        self.assertEqual(row["marketplace"], "pangobooks-us")
        self.assertEqual(row["value"], "USD 7.50")
        self.assertEqual(row["condition"], "like new")
        self.assertEqual(row["listingUrl"], pango.ORIGIN + "/books/" + SALE_ID)
        self.assertIn(SALE_ID, row["recordLocator"])
        self.assertTrue(row["standardCopyConfirmed"])
        self.assertEqual(row["calculationInputs"][0]["recordUrl"], urls[-1])

    def test_bare_verified_title_routes_directly_to_product_and_reuses_the_sale(self):
        from conversation import respond

        evidence, _ = self.lookup()
        with patch.object(pango, "lookup_pango_sales", return_value=evidence) as lookup, \
             patch("conversation.interpret_name") as general, \
             patch("product_investment.estimate", return_value={"kind":"trade", "answer":"Checked the book."}) as estimate:
            report = respond({"query":NAME, "direction":"CN_US"})
        self.assertEqual(report["title"], NAME)
        self.assertEqual(report["kind"], "trade")
        self.assertIs(estimate.call_args.kwargs["pango_result"], evidence)
        lookup.assert_called_once_with(NAME, "CN_US")
        general.assert_not_called()

    def test_duplicates_need_agreeing_authors_and_publisher_slug(self):
        same, _ = self.lookup(hits=[title(SLUG + "-2"), title()])
        self.assertTrue(same["rows"])
        different, urls = self.lookup(hits=[title(), title(SLUG + "-2", author="Other Author")])
        self.assertEqual(len(urls), 1)
        self.assertFalse(different["rows"])

    def test_exact_isbn_excludes_other_editions_and_wrong_condition(self):
        subject = {"name":f"ISBN {ISBN}", "condition":"New"}
        rows = payload(edition(), edition(OTHER_ISBN, sale(condition="New")), edition(ISBN, sale(condition="New")))
        with patch.object(pango, "get_data", side_effect=[{"isbn":ISBN, "urls":{"title":SLUG}}, rows, individual(condition="New")]) as api:
            result = pango.lookup_pango_sales(subject, "CN_US", as_of=STAMP)
        self.assertIn(f"/isbn/{ISBN}/details", api.call_args_list[0].args[0])
        row, = result["rows"]
        self.assertEqual((row["gtin"], row["condition"]), (ISBN, "new"))

    def test_wrong_lot_signed_copy_invalid_timestamp_or_price_cannot_enter_net(self):
        data = payload(edition(ISBN, sale(quantity=2), sale(price_usd=1.115), sale(sold_at="2026-12-08"),
                               sale(sold_at="2026-12-08T16:01:00Z"), sale(sold_at="2026-11-02T16:01:00Z"),
                               sale(condition_tags=["Special edition"]), sale(description="First edition with sprayed edges"),
                               sale(condition="used")))
        result, _ = self.lookup(data)
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["attempts"][-1]["status"], "opened-no-match")

    def test_rejects_wrong_currency_and_missing_conditions(self):
        result, _ = self.lookup(payload(currency="EUR"))
        self.assertEqual(result["attempts"][-1]["status"], "unavailable")
        result, _ = self.lookup(payload(edition(ISBN, sale(condition=None))))
        self.assertEqual(result["rows"], [])

    def test_individual_listing_invalidates_a_reused_isbn(self):
        with patch.object(pango, "get_data", side_effect=[{"hits":[title()]}, payload(),
                          individual(title="Fourth Wing - Bookish Box Edition")]):
            result = pango.lookup_pango_sales(NAME, "CN_US", as_of=STAMP)
        self.assertFalse(result["rows"])
        self.assertEqual(result["attempts"][-1]["status"], "opened-no-match")

    def test_concurrency_safe_free_limit_and_server_backoff(self):
        url = pango.API + "/titles/fourth-wing"
        response = (url, json.dumps({"success":True, "data":payload()}))
        with patch.object(pango, "read_public", return_value=response) as api:
            for _ in range(10):
                pango.get_data(url, float("inf"))
            with self.assertRaisesRegex(pango.SourceError, "allowance"):
                pango.get_data(url, float("inf"))
            self.assertEqual(api.call_count, 10)
        pango._requests.clear()
        with patch.object(pango, "read_public", side_effect=SourceHTTPError(429, "12")) as api:
            with self.assertRaises(SourceHTTPError):
                pango.get_data(url, float("inf"))
            with self.assertRaisesRegex(pango.SourceError, "allowance"):
                pango.get_data(url, float("inf"))
            self.assertEqual(api.call_count, 1)

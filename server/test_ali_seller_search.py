import json
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import ali_seller_search as seller
from sources import SourceHTTPError


NAME = "Example VT-012-A US plug"
URL = "https://onefindme.com/api/search?query=Example%20VT-012-A%20US%20plug&country=US&language=en&max_results=20"
ITEM = {"title": "Example VT-012-A Kit", "product_id": "3256800000000000",
        "price": 9.41, "store": "Example Shop", "currency": "USD",
        "url": "https://s.click.aliexpress.com/e/_example",
        "free_shipping": True, "original_price": 15, "orders": 150}


class SellerSearchTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        for key, value in (("_WINDOW", seller.deque()), ("_PAUSE", 0.), ("_PENDING", {})):
            self.enterContext(patch.object(seller, key, value))
        self.data = {"query": NAME, "country": "US", "currency": "USD", "results": [ITEM],
                     "ebay": [{**ITEM, "product_id": "3256800000000002"}]}
        self.read = self.enterContext(patch.object(seller, "read_public", side_effect=self.respond))

    def respond(self, url, **options):
        self.assertEqual(url, URL)
        self.assertEqual(options["redirects"], 0)
        self.assertTrue(options["json_data"])
        self.assertLessEqual(options["until"], time.monotonic() + 9)
        self.assertLessEqual(options["socket_timeout"], 9)
        self.assertLessEqual(options["limit"], 200_000)
        return url, json.dumps(self.data)

    def search(self, name=NAME, refresh=False):
        return seller.search_alternatives(name, time.monotonic() + 12, refresh)

    def test_us_listing_only_no_checkout_inference_or_persistence(self):
        with patch.object(seller, "now", return_value="time"):
            self.assertEqual(self.search("  Example  VT-012-A US plug  "), [{
                "listingId": ITEM["product_id"], "price": 9.41, "title": ITEM["title"],
                "store": ITEM["store"], "currency": "USD", "checkedAt": "time",
                "url": "https://www.aliexpress.us/item/3256800000000000.html",
                "sourceMethod": "OneFindMe", "comparisonOnly": True, "referralUrl": ITEM["url"]}])
        self.data["results"] = [dict(ITEM, price=10, url="https://s.click.aliexpress.com.evil/e/_abc")]
        changed, = self.search()
        self.assertNotIn("referralUrl", changed)
        self.assertEqual(changed["price"], 10)
        self.assertEqual(self.read.call_count, 2)
        self.assertFalse(seller._PENDING)

    def test_ambiguous_or_invalid_data_is_omitted(self):
        self.data["results"] = [None, "text", {}, *[dict(ITEM, **changes) for changes in (
            {"product_id": "3256800000000000/a"}, {"product_id": 3256800000000000},
            {"store": False}, {"store": "<script>"}, {"title": "App exclusive kit"},
            {"title": "Bad\nname"}, {"currency": "CAD"}, {"price": "3"}, {"price": True},
            {"price": 0}, {"price": 1.234}, {"price": float("nan")}, {"price": float("inf")})]]
        self.assertEqual(self.search(), [])
        self.data["results"] = [ITEM, ITEM]
        self.assertEqual(len(self.search()), 1)
        self.data["results"] = [ITEM, dict(ITEM, price=4), ITEM]
        self.assertFalse(self.search())
        for change in ({"query": "something else"}, {"currency": "CAD"}, {"country": "CA"},
                       {"results": [ITEM] * 21}):
            with patch.dict(self.data, {"results": [ITEM], **change}):
                self.assertFalse(self.search())
        self.read.side_effect = [(URL + "/redirect", json.dumps(self.data)), (URL, "bad json")]
        self.assertFalse(self.search())
        self.assertFalse(self.search())

    def test_no_prompts_addresses_links_or_private_identifiers(self):
        for name in (None, {}, "check this", "compare Example kit", "Example kit to Portland",
                     NAME + " 97201", NAME + " 123 Main St", NAME + " client", "example.net",
                     "a@example.org", "https://example.org", "example.shop", "secret 2231",
                     "I need help", "Can you sell this", "phone number 123-456-7890", "my earbuds"):
            self.assertFalse(self.search(name))
        for deadline in (None, 0, float("nan"), float("inf")):
            self.assertFalse(seller.search_alternatives(NAME, deadline))
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "yes"}):
            self.assertFalse(self.search())
        with patch.object(seller, "record_restriction", return_value="blocked"):
            self.assertFalse(self.search())
        self.read.assert_not_called()

    def test_backoff_on_denial_and_rate_cap_even_with_refresh(self):
        self.read.side_effect = [SourceHTTPError(429, "120"), SourceHTTPError(403)]
        for delay in (120, 60):
            seller._PAUSE = 0.
            self.assertFalse(self.search())
            self.assertGreater(seller._PAUSE, time.monotonic() + delay - 2)
            self.assertFalse(self.search(refresh=True))
        seller._PAUSE = 0.
        seller._WINDOW.extend([time.monotonic()] * 12)
        self.assertFalse(self.search(refresh=True))
        self.assertEqual(self.read.call_count, 2)

    def test_simultaneous_shoppers_share_read_only_until_their_deadline(self):
        ready, release = threading.Event(), threading.Event()
        def wait_for_reader(url, **options):
            ready.set()
            self.assertTrue(release.wait(3))
            return self.respond(url, **options)
        self.read.side_effect = wait_for_reader
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.search)
            self.assertTrue(ready.wait(2))
            self.assertNotIn(NAME, str(seller._PENDING))
            self.assertFalse(seller.search_alternatives(NAME, time.monotonic() + .01))
            job, = seller._PENDING.values()
            original = job.result
            def join(**options):
                release.set()
                return original(**options)
            with patch.object(job, "result", side_effect=join):
                second = self.search(refresh=True)
            self.assertEqual(first.result(), second)
            second[0]["price"] = 1
            self.assertEqual(first.result()[0]["price"], 9.41)
        self.assertEqual(self.read.call_count, 1)
        self.assertFalse(seller._PENDING)

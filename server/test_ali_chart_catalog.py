import json
import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import ali_chart_catalog as catalog
from sources import SourceHTTPError


CHECKED = "2026-04-20T12:00:00+00:00"
HUB = "/categories/mini-pc-gaming/keyboards-mice"
ITEM = "/products/quiet-mechanical-keyboard-1005001234567890-12000000000000001"
REF = catalog.BASE + ITEM
TITLE = "Quiet Mechanical Keyboard"


def listing(name=TITLE, sku="12000000000000001", **fields):
    offer = {"@type": "Offer", "seller": {"name": "AliExpress"}, "url": REF,
             "availability": "https://schema.org/InStock", "price": 24.95, "priceCurrency": "USD",
             "validFrom": "2026-04-16T03:22:01.340Z", "priceValidUntil": "2026-05-16", **fields}
    record = {"@type": "Product", "name": name, "url": REF, "sku": sku, "offers": offer}
    return ('<div>ChartBuy 80 /100 · BUY NOW AliExpress Keyboard Store · Verified Marketplace Seller</div>'
            '<div>Mobile App Exclusive Price $1.00</div><script type="application/ld+json">'
            + json.dumps([record]) + "</script>")


class ChartCatalog(unittest.TestCase):
    def setUp(self):
        self.pages = {
            catalog.ROBOTS: "User-agent: *\nDisallow: /search\nDisallow: /api/",
            catalog.DIRECTORY: f"<urlset><url><loc>{catalog.BASE}{HUB}</loc></url></urlset>",
            HUB: f'<a href="{ITEM}">{TITLE}</a>',
            ITEM: listing(),
        }
        def read(url, **options):
            self.assertEqual(options["redirects"], 0)
            self.assertLessEqual(options["limit"], 3_200_000 if catalog.PAGE.fullmatch(
                url.removeprefix(catalog.BASE)) else 1_200_000)
            self.assertTrue(url.startswith(catalog.BASE + "/"))
            return url, self.pages[url.removeprefix(catalog.BASE)]
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE="0"))
        self.enterContext(patch.object(catalog, "_CACHE", catalog.OrderedDict()))
        self.enterContext(patch.object(catalog, "_PAUSED_UNTIL", 0))
        self.enterContext(patch.object(catalog, "pace"))
        self.enterContext(patch.object(catalog, "now", return_value=CHECKED))
        self.read = self.enterContext(patch.object(catalog, "read_public", side_effect=read))

    def search(self, query="mechanical keyboards", refresh=False):
        return catalog.search_catalog(query, time.monotonic() + 4, refresh)

    def test_dated_regular_price_and_exact_item_only(self):
        row, = self.search()
        self.assertEqual(row, {
            "title": TITLE, "listingId": "1005001234567890", "sku": "12000000000000001",
            "currency": "USD", "price": 24.95, "store": "Keyboard Store", "priceDate": "2026-04-16",
            "url": "https://www.aliexpress.com/item/1005001234567890.html",
            "referenceUrl": REF, "sourceMethod": "ChartBuy", "checkedAt": CHECKED,
        })
        row["price"] = 0
        self.assertEqual(self.search()[0]["price"], 24.95)
        self.assertEqual(self.read.call_count, 4)
        self.pages[ITEM] = listing(price=27)
        self.assertEqual(self.search(refresh=True)[0]["price"], 27)

    def test_rejects_stale_future_missing_expired_and_mismatched_records(self):
        for case in ({"validFrom": "2026-04-05"}, {"validFrom": None},
                     {"validFrom": "2026-04-20T16:00:00Z"}, {"priceValidUntil": "2026-04-19"},
                     {"price": -1}, {"price": "NaN"}, {"priceCurrency": "EUR"},
                     {"sku": "12000000000000002"}, {"seller": {"name": "eBay"}},
                     {"availability": "https://schema.org/OutOfStock"},
                     {"url": REF + "?ref=other"}, {"name": "Carrying Case for Mechanical Keyboard"}):
            with self.subTest(case=case):
                self.pages[ITEM] = listing(**case)
                self.assertEqual(self.search(refresh=True), [])
        self.pages[ITEM] = listing(validFrom="2026-04-06")
        self.assertEqual(self.search(refresh=True)[0]["priceDate"], "2026-04-06")
        catalog.now.return_value = "2026-04-21T00:02:00Z"
        self.assertEqual(self.search(), [])

    def test_category_and_brand_discovery_never_forwards_user_text(self):
        paths = [HUB, "/brands/maker", "/categories/luggage-bags/luggage-travel-organizers",
                 "/categories/home-living/cookware-tumblers", "/categories/watches/mechanical-watches"]
        for query, i in (("mechanical keyboards", 0), ("Maker X-300", 1), ("packing cubes", 2),
                         ("ceramic mugs", 3)):
            self.assertEqual(catalog._hubs(query, paths), [paths[i]])
        self.pages[HUB] = ('<a href="/search?q=x">Mechanical keyboards</a>'
                           f'<a href="{REF}">Mechanical keyboards</a>'
                           f'<a href="{ITEM}?_rsc=test">Mechanical keyboards</a>'
                           f'<a href="{ITEM}" rel="nofollow">Mechanical keyboards</a>')
        self.assertEqual(self.search(), [])
        self.assertEqual(self.read.call_count, 3)

    def test_policy_denial_and_backoff(self):
        self.pages[catalog.ROBOTS] += "\nDisallow: /products/"
        self.assertEqual(self.search(), [])
        self.assertEqual(self.read.call_count, 3)
        self.read.side_effect = SourceHTTPError(429, "600")
        self.assertEqual(self.search(refresh=True), [])
        self.assertEqual(self.search(refresh=True), [])
        self.assertEqual(self.read.call_count, 4)

    def test_rank_by_card_before_fetch_but_use_full_regular_price(self):
        cards = []
        for i in range(9):
            path = ITEM.replace("7890-", f"789{i}-")
            cards.append(f'<article><a href="{path}">{TITLE}</a><span>${9-i}.00</span>'
                         '<div>90d avg</div><span>$0.50</span></article>')
            page = listing(price=20-i).replace(ITEM, path)
            self.pages[path] = page
        self.pages[HUB] = "".join(cards)
        results = self.search()
        self.assertEqual([r["price"] for r in results], [12, 13, 14, 15, 16])
        self.assertEqual(self.read.call_count, 9)  # policy, index, category and six product pages
        self.assertNotIn(REF, [call.args[0] for call in self.read.call_args_list])

    def test_pack_word_forms_do_not_weaken_final_match(self):
        self.pages[HUB] = f'<a href="{ITEM}">Quiet Mechanical Keyboard 2 pcs</a>'
        self.pages[ITEM] = listing(name="Quiet Mechanical Keyboard 2 pcs")
        self.assertEqual(len(self.search("2 pieces Quiet Mechanical Keyboards")), 1)
        self.assertFalse(self.search("3 pieces Quiet Mechanical Keyboards"))
        self.assertFalse(self.search("Quiet Mechanical Keyboards 80 mm"))

    def test_no_network_offline_or_out_of_time(self):
        with patch.dict(os.environ, AISSISTLY_OFFLINE="true"):
            self.assertEqual(self.search(), [])
        self.assertEqual(catalog.search_catalog("mechanical keyboards", time.monotonic() - 1), [])
        self.read.assert_not_called()

    def test_sparse_directory_uses_shared_public_paths_and_revalidates_record(self):
        path = "/sitemaps/en-products-1.xml"
        self.pages[catalog.ROBOTS] += "\nSitemap: " + catalog.BASE + catalog.INDEX
        self.pages[HUB] = "<p>No featured items</p>"
        self.pages[catalog.INDEX] = (f"<loc>{catalog.BASE}{path}</loc><loc>https://other.test{path}</loc>"
                                     f"<loc>{catalog.BASE}/sitemaps/de-products-1.xml</loc>")
        self.pages[path] = f"<loc>{REF}</loc><loc>{REF}?promo=1</loc><loc>{catalog.BASE}/search</loc>"
        self.assertEqual([r["price"] for r in self.search()], [24.95])
        self.pages[ITEM] = listing(name="Carrying Case for Mechanical Keyboard")
        self.assertEqual(self.search(refresh=True), [])
        urls = [call.args[0] for call in self.read.call_args_list]
        self.assertEqual(urls.count(catalog.BASE+path), 1)
        self.assertEqual(urls.count(REF), 2)
        self.assertEqual(set(urls), {catalog.BASE+p for p in self.pages})

    def test_no_directory_discovery_when_robots_disallows_index(self):
        self.pages[catalog.ROBOTS] += "\nDisallow: /sitemap.xml\nSitemap: " + catalog.BASE + catalog.INDEX
        self.pages[HUB] = ""
        self.assertFalse(self.search())
        self.assertEqual(self.read.call_count, 3)

    def test_concurrent_requests_share_public_records(self):
        started = threading.Barrier(3)
        def job(_):
            started.wait(2)
            return self.search()
        with ThreadPoolExecutor(max_workers=3) as workers:
            results = list(workers.map(job, range(3)))
        self.assertEqual([rows[0]["price"] for rows in results], [24.95] * 3)
        self.assertEqual(self.read.call_count, 4)

import json
import os
import unittest
from collections import OrderedDict
from unittest.mock import patch

import free_sold as sales
from resale_economics import documented_sale_counts
from site_products import boundary


STAMP = "2026-12-15T00:15:00+00:00"
ROW = {"product_search": "packing cubes set", "label": "Packing cubes",
       "median_sold_price_usd": 16.91, "sold_listings": 538, "read_date": "2026-11-12"}


def archive(*rows):
    return json.dumps({"publisher": sales.PUBLISHER, "url": sales.METHODOLOGY,
                       "license": "CC BY 4.0", "name": "eBay sold-price medians by product type",
                       "rows": list(rows or [ROW])})


def lot(url, title="Packing cubes · 8-pack"):
    auction, _, number = url.split("/")[-3:]
    code = f"lot_k-bid_{auction}_12345"
    return f"""
      <link rel="canonical" href="{url}">
      <span class="lot-title">$70 {title}</span>
      <span class="lot-title">Lot #{number}</span>
      <span class="lot-guid">Item: a123-12345</span>
      <div id="address-state">MN</div><div id="address-city">Savage</div>
      <h1 id="lot_timer_{code}">Closed</h1>
      <span id="lot_scheduled_close">Thu, Dec 3, 2026 6:53pm CST</span>
      <span id="lot_current_high_bidder_detail_{code}">High Bidder: #7890</span>
      <span id="lot_current_bid_{code}">$11.45</span>
      <div id="lot_reserve_met_{code}"></div>
    """


class PublicSoldTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE=""))
        self.enterContext(patch.multiple(sales, _cache=None, _retry_after=0, _lots=OrderedDict(), _pause=0,
                                         _readers=OrderedDict()))
        self.enterContext(patch.object(sales, "now", return_value=STAMP))
        self.enterContext(patch.object(sales, "pace"))
        self.search = self.enterContext(patch.object(sales, "discover", return_value=[]))
        self.visit = self.enterContext(patch.object(sales, "read_public", side_effect=self.read))
        self.data = archive()
        self.policy = "User-agent: *\nAllow: /"
        self.body = lot

    def read(self, url, **kwargs):
        if url == sales.DATASET:
            return url, self.data
        if url.endswith("/robots.txt"):
            return url, self.policy
        return url, self.body(url)

    def query(self, term="packing cubes", **options):
        return sales.lookup_free_sales(term, "CN_US", **options)

    def test_two_separate_samples_neither_confirms_a_retail_transaction(self):
        result = self.query()
        sample, high = result["rows"]
        self.assertEqual((sample["priceRole"], sample["soldListings"], sample["amount"]),
                         ("category-sold-benchmark", 538, "16.91"))
        self.assertIn("CC BY 4.0", sample["conditions"])
        self.assertEqual(sample["observationDate"], "2026-11-12")
        self.assertEqual((high["priceRole"], high["amount"], high["observationDate"]),
                         ("auction-closed-high-bid", "11.45", "2026-12-03"))
        self.assertNotIn("$70", high["variant"])
        self.assertFalse(any(r["useForCost"] for r in result["rows"]))
        self.assertEqual(documented_sale_counts(result["rows"], boundary(STAMP)), [])
        self.assertNotIn("7890", str(result))

    def test_unknown_products_use_discovery_and_reopen_only_safe_canonical_lots(self):
        url = sales.K_BID + "/auction/7432/item/61"
        self.body = lambda link: lot(link, "Mountain bike helmet")
        self.search.return_value = [url.replace(".com", ".com.invalid"), url + "/pay", url + "?offset=33"]
        result = self.query("mountain bike helmet")
        self.assertEqual([r["recordUrl"] for r in result["rows"]], [url])
        self.assertEqual(set(call.args[0] for call in self.visit.call_args_list),
                         {sales.DATASET, sales.K_BID + "/robots.txt", url})

    def test_hosted_auction_search_stops_on_matching_canonical_paths(self):
        url = sales.K_BID + "/auction/7432/item/61"
        self.body = lambda link: lot(link, "Mountain bike helmet")
        self.search.return_value = [url, url, url + "/pay"]
        with patch.dict(os.environ, AISSISTLY_SEARXNG_URL="http://127.0.0.1:8888"):
            rows = self.query("mountain bike helmet")["rows"]
        self.assertEqual([r["recordUrl"] for r in rows], [url])
        self.assertEqual(self.search.call_count, 1)
        self.assertEqual(self.search.call_args.kwargs["marketplace_index"], "yandex")
        self.assertIn('"mountain bike helmet"', self.search.call_args.args[0])
        self.assertEqual([call.args[0] for call in self.visit.call_args_list if "/auction/" in call.args[0]], [url])

    def test_hosted_auction_fallback_shares_deadline_and_keeps_pack_checks(self):
        url = sales.K_BID + "/auction/7432/item/61"
        for first in ([], [url.replace(".com", ".com.invalid")], sales.SourceError("no results")):
            with self.subTest(first=first), patch.dict(os.environ, AISSISTLY_SEARXNG_URL="http://127.0.0.1:8888"):
                self.search.reset_mock()
                self.search.side_effect = [first, [url]]
                rows = self.query("packing cubes 6-pack", refresh=True)["rows"]
                self.assertEqual(self.search.call_count, 2)
                self.assertTrue(all('"packing cubes 6-pack"' in c.args[0] for c in self.search.call_args_list))
                initial, fallback = [c.kwargs["until"] for c in self.search.call_args_list]
                self.assertLessEqual(initial, fallback)
                self.assertLessEqual(fallback-initial, 1.11)
                self.assertNotIn("marketplace_index", self.search.call_args.kwargs)
                self.assertEqual([r["priceRole"] for r in rows], [sales.BENCHMARK])

    def test_one_terminal_pack_qualifier_yields_only_a_broader_sample(self):
        for query in ("packing cubes 6-pack", "packing cubes set of 6", "nylon packing cubes (6 pcs)"):
            with self.subTest(query=query):
                row, = self.query(query)["rows"]
                self.assertEqual(row["priceRole"], sales.BENCHMARK)
                self.assertTrue(row["broaderCategory"] and row["comparisonOnly"] and row["displayOnly"])
                self.assertFalse(row["useForCost"])
                self.assertIn("other pack sizes", row["conditions"])
                self.assertEqual(row["searchTerm"], "packing cubes set")
                self.assertEqual(documented_sale_counts([row], boundary(STAMP)), [])

    def test_pack_fallback_cannot_override_a_specific_row_or_hide_ambiguity(self):
        direct = {**ROW, "label":"Packing cubes 6-pack", "product_search":"6 pack packing cubes", "sold_listings":55}
        with patch.object(sales, "_cache", None):
            self.data = archive(ROW, direct)
            row, = self.query("packing cubes 6-pack")["rows"]
            self.assertEqual(row["soldListings"], 55)
            self.assertNotIn("broaderCategory", row)
        for rows in ((ROW, ROW), (ROW,{**direct,"read_date":"2026-09-16"}), ({**ROW,"read_date":"2026-09-16"},)):
            with self.subTest(rows=rows), patch.object(sales, "_cache", None):
                self.data = archive(*rows)
                self.assertEqual(self.query("packing cubes 6-pack")["rows"], [])

    def test_pack_fallback_excludes_unrelated_goods_and_ambiguous_counts(self):
        self.data = archive(ROW, {**ROW,"label":"6 pack","product_search":"bottles"})
        for query in ("packing cubes replacement bag 6-pack", "packing cubes 6-pack covers",
                      "packing cubes 5 or 6-pack", "packing cubes 3-pack 6-pack",
                      "packing cubes 2.6-pack", "bottles 6-pack", "glass cups 6-pack"):
            with self.subTest(query=query):
                self.assertEqual(self.query(query)["rows"], [])

    def test_reject_unconfirmed_close_unrelated_and_expired_records(self):
        for old, new in (("Closed", "Open"), ("High Bidder", "First Bidder"), ("$11.45", "$0.00"),
                         ("Packing cubes", "Storage boxes"), ("2026", "2024"), ("2026", "2027"),
                         ("MN", "ON"), ("</div>", "Reserve Not Met</div>"),
                         ('href="https:', 'href="http:')):
            with self.subTest(new=new):
                self.body = lambda link: lot(link).replace(old, new)
                self.assertEqual([r["priceRole"] for r in self.query(refresh=True)["rows"]], [sales.BENCHMARK])

    def test_rejects_duplicates_future_stale_and_bad_benchmarks(self):
        for rows in ((ROW, {**ROW, "sold_listings": 999}),
                     ({**ROW, "read_date": "2026-12-16"},), ({**ROW, "read_date": "2025-11-01"},),
                     ({**ROW, "sold_listings": True},), ({**ROW, "median_sold_price_usd": -1},)):
            with self.subTest(rows=rows), patch.object(sales, "_cache", None):
                self.data = archive(*rows)
                self.assertEqual([r["priceRole"] for r in self.query()["rows"]], [sales.HIGH_BID])

    def test_prioritize_specific_search_and_allow_plurals_without_accessories(self):
        self.data = archive({**ROW, "product_search": "mechanical keyboard", "label": "Mechanical keyboard"},
                            {**ROW, "product_search": "gaming keyboard", "label": "Mechanical keyboard",
                             "sold_listings": 1234})
        self.assertEqual(self.query("mechanical keyboards")["rows"][0]["soldListings"], 538)
        self.assertEqual(self.query("mechanical keyboard covers")["rows"], [])

    def test_cache_does_not_share_mutable_records_or_leak_subjects(self):
        a = self.query()
        a["rows"][0]["amount"] = "1.00"
        a["rows"][1]["amount"] = "2.00"
        before = self.visit.call_count
        b = self.query()
        self.assertEqual([r["amount"] for r in b["rows"]], ["16.91", "11.45"])
        self.assertEqual(before, self.visit.call_count)
        self.assertEqual(self.query("laptop bag")["rows"], [])
        self.assertEqual(before, self.visit.call_count)

    def test_offline_private_or_wrong_route_no_network(self):
        with patch.dict(os.environ, AISSISTLY_OFFLINE="true"):
            self.assertEqual(self.query()["rows"], [])
        self.assertEqual(self.query("packing cubes to ZIP 97201")["rows"], [])
        self.assertEqual(sales.lookup_free_sales("packing cubes", "US_CN")["rows"], [])
        self.visit.assert_not_called()
        self.search.assert_not_called()

    def test_declined_lot_access_keeps_the_licensed_benchmark(self):
        self.policy = "User-agent: *\nDisallow: /auction/"
        self.assertEqual([r["priceRole"] for r in self.query()["rows"]], [sales.BENCHMARK])
        self.assertFalse(any("/auction/" in c.args[0] for c in self.visit.call_args_list))

    def test_publisher_change_does_not_break_auction(self):
        self.data = self.data.replace("CC BY 4.0", "private")
        self.assertEqual([r["priceRole"] for r in self.query()["rows"]], [sales.HIGH_BID])

    def test_sends_checksum_valid_isbn_only_to_the_book_publisher(self):
        sample = {"rows":[{"transactionId":"book-sale"}], "attempts":[]}
        with patch("pango_sales.lookup_pango_sales", return_value=sample) as reader:
            result = self.query("9781649374042")
            result["rows"][0]["transactionId"] = "other"
            self.assertEqual(self.query("9781649374042"), sample)
            self.assertEqual(self.query("9781649374043")["rows"], [])
            self.assertEqual(self.query("my email ISBN 9781649374042")["rows"], [])
            reader.assert_called_once_with("9781649374042", "CN_US", as_of=STAMP)
        self.search.assert_not_called()
        self.visit.assert_not_called()

    def test_specialists_routed_by_identity_and_never_general_terms(self):
        for query, target in [
            ("Fourth Wing by Rebecca Yarros", "pango_sales.lookup_pango_sales"),
            ("MTG Vivi Ornitier FIN #248", "mana_pool_sales.lookup_mana_pool_sales"),
            ("Fujifilm X-Pro2", "cameraworth_sales.lookup_cameraworth_sales"),
            ("Rigol DS1054Z oscilloscope", "auction_sale_sources.discover_auction_sales"),
        ]:
            with self.subTest(name=query), patch(target, return_value={"rows":[{"reader":target}]}) as read:
                self.assertEqual(self.query(query)["rows"], [{"reader":target}])
                read.assert_called_once_with(query, "CN_US", as_of=STAMP)
        for query in ("mechanical keyboards", "packing cubes", "ceramic mugs", "English",
                      "camera lens", "screen protector by Pango Books"):
            self.assertIsNone(sales._specialist(query, "CN_US"), query)

    def test_private_scope_and_photo_metadata_cannot_leak_to_specialists(self):
        with patch.object(sales, "_specialist_task") as lookup:
            for name in ("Canon EOS R5 invoice #123", "my MTG card", "Canon camera to ZIP 97201",
                         {"kind":"photo candidate", "name":"Canon EOS R5"}):
                self.assertEqual(self.query(name)["rows"], [])
            lookup.assert_not_called()

    def test_specialist_error_does_not_suppress_other_sources(self):
        self.data = archive({**ROW, "product_search":"Fujifilm X-Pro2", "label":"Fujifilm X-Pro2"})
        with patch("cameraworth_sales.lookup_cameraworth_sales", side_effect=TimeoutError):
            response = self.query("Fujifilm X-Pro2")
            self.assertEqual([r["priceRole"] for r in response["rows"]], [sales.BENCHMARK])
            self.assertEqual(response["attempts"][-1]["sourceName"], "CameraWorth")
            self.assertEqual(response["attempts"][-1]["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()

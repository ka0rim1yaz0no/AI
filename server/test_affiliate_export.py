from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import affiliate_export as export


script = Path(__file__).resolve().parents[1] / "tools" / "import_affiliate_export.py"
spec = importlib.util.spec_from_file_location("import_affiliate_export", script)
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

BASE = {"ProductId": "1005012345678901", "Product Desc": "30 pcs Daily makeup remover wipes",
        "Currency": "USD", "Discount Price": "USD 2.35", "Sales180Day": "27", "Positive Feedback": "90.0%",
        "Image Url": "https://ae-pic-a1.aliexpress-media.com/kf/example.jpg?spm=secret",
        "Promotion Url": "https://s.click.aliexpress.com/e/secret", "Estimated direct linking commission": "USD 0.11",
        "Origin Price": "USD 45.00", "Code Name": ""}


class ExportTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.path = Path(work.name) / "affiliate-export.json"
        replacement = patch.object(export, "EXPORT_FILE", self.path)
        replacement.start()
        self.addCleanup(replacement.stop)
        self.now = datetime.now(timezone.utc)
        self.stamp = (self.now - timedelta(minutes=15)).isoformat()

    def write(self, rows, **fields):
        data = {"source": "Ad Center export", "market": "US", "currency": "USD",
                "checkedAt": self.stamp, "records": rows, **fields}
        self.path.write_text(json.dumps(data), encoding="utf-8")

    def test_operator_sheet_minimizes_and_retains_public_terms(self):
        sheet = Mock(nrows=3, ncols=len(BASE))
        sheet.row_values.side_effect = [list(BASE), list(BASE.values()),
                                         list({**BASE, "Discount Price":"CNY 0.01"}.values())]
        records = cli.records_from_sheet(sheet)
        self.assertEqual(len(records), 1)
        self.assertNotRegex(json.dumps(records), r"45\.00|secret|s\.click|commission|spm=|Promotion")
        self.write(records)
        for term in ("makeup wipes", "make up wipes", "make-up wipes"):
            outcome = export.search_export(term)
            self.assertEqual(outcome["checkedAt"], self.stamp)
            self.assertEqual(outcome["sourceMethod"], "Ad Center export")
            row, = outcome["rows"]
            self.assertEqual((row["recentSales"], row["recentSalesPeriod"]), (27, "Last 180 days"))
            self.assertEqual(row["rating"], "90.0% positive feedback")
            self.assertEqual(row["url"], "https://www.aliexpress.com/item/1005012345678901.html")
            self.assertEqual(row["price"], 2.35)
            self.assertEqual(row["priceBasis"], "Discount Price (promotional)")
            self.assertNotIn("shipping",row)
            self.assertNotIn("tax",row)
            self.assertEqual(datetime.fromisoformat(row["expiresAt"]),
                             datetime.fromisoformat(self.stamp) + timedelta(hours=1))
        self.assertIsNone(export.search_export("phone case"))
        self.assertIsNone(export.search_export("makeup wipes 20pcs"))

    def test_city_page_prices_are_variant_limited_and_time_limited(self):
        page = dict(usId="3256811111111111",globalId="1005111111111111",price="2.00",
                    shipping="0.00",variant="Sky blue",store="Example store",city="Portland, OR",
                    currency="USD",quantity=1,pieces=1,eligibility="new shoppers",onePerShopper=True,
                    title="Travel Luggage Organizer Compression Packing Cubes for Carry on Luggage Storage Bags",
                    checkedAt=self.stamp)
        stale = dict(page,usId="3256822222222222",price="1.00",checkedAt=(self.now-timedelta(hours=2)).isoformat())
        bad = dict(page,usId="3256833333333333",price="0.02",shipping=None)
        self.path.write_text(json.dumps([page,stale,bad]))
        with patch.object(export, "STORE_PAGE_FILE", self.path):
            row, = export.store_pages("packing cubes","97201",1)
            self.assertTrue(row["newShopper"])
            self.assertEqual((row["price"],row["shipping"],row["pieces"]),(2,0,1))
            self.assertNotIn("tax",row)
            self.assertNotIn("landed",row)
            self.assertEqual(row["url"],"https://www.aliexpress.us/item/3256811111111111.html")
            for product,destination,quantity in (("packing cubes","10001",1),("packing cubes","97201",2),
                                                  ("packing cubes 6 pcs","97201",1),("packing cubes",None,1)):
                self.assertFalse(export.store_pages(product,destination,quantity))
            discounted=dict(page,eligibility="public discount",onePerShopper=False,
                            originCountry="CN",sellerCountry="CN",storeNumber="1101234567")
            self.path.write_text(json.dumps([discounted]))
            sale,=export.store_pages("packing cubes","97201",1)
            self.assertEqual(sale["priceBasis"],"public-sale")
            self.assertNotIn("shipsFrom",sale)
            for change in ({"shipsFrom":"US"},{"onePerShopper":True},{"storeNumber":"bad"}):
                self.path.write_text(json.dumps([dict(discounted,**change)]))
                self.assertFalse(export.store_pages("packing cubes","97201",1))

    def test_expired_promotion_keeps_only_dated_item_identity_for_one_day(self):
        old = (self.now-timedelta(hours=2)).isoformat()
        self.write([cli.minimize(BASE)], checkedAt=old)
        self.assertIsNone(export.search_export("makeup wipes"))
        lead, = export.recent_links("makeup wipes")
        self.assertEqual(set(lead),{"url","title","basis","checkedAt"})
        self.assertEqual(lead["checkedAt"],old)
        self.write([cli.minimize(BASE)], checkedAt=(self.now-timedelta(days=1)).isoformat())
        self.assertEqual(export.recent_links("makeup wipes"),[])

    def test_missing_wrong_market_future_naive_stale_and_corrupt_are_ignored(self):
        rows = [cli.minimize(BASE)]
        self.assertIsNone(export.search_export("makeup wipes"))
        for extra in ({"market": "GB"}, {"currency":"CAD"}, {"source":"other"},
                      {"checkedAt":"bad"}, {"checkedAt":self.now.replace(tzinfo=None).isoformat()},
                      {"checkedAt":(self.now + timedelta(minutes=1)).isoformat()},
                      {"checkedAt":(self.now - timedelta(hours=1)).isoformat()},
                      {"expiresAt":(self.now + timedelta(hours=1)).isoformat()}):
            with self.subTest(extra=extra):
                self.write(rows, **extra)
                self.assertIsNone(export.search_export("makeup wipes"))
        self.path.write_bytes(b"not json")
        self.assertIsNone(export.search_export("makeup wipes"))

    def test_multiple_recent_batches_keep_different_products_and_latest_same_id(self):
        row = cli.minimize(BASE)
        self.write([row])
        folder = self.path.parent / "affiliate-exports"
        folder.mkdir()
        batch = json.loads(self.path.read_text(encoding="utf-8"))
        batch["checkedAt"] = (self.now - timedelta(minutes=5)).isoformat()
        batch["records"] = [{**row,"discountPrice":"3.90"},
                            {**row,"productId":"1005012345678908","title":"Travel Coffee Grinder"}]
        (folder/"sample.json").write_text(json.dumps(batch),encoding="utf-8")
        self.assertEqual(export.search_export("coffee grinder")["rows"][0]["price"],2.35)
        self.assertEqual([item["price"] for item in export.search_export("makeup wipes")["rows"]],[3.90])
        self.assertIsNone(export.search_export("phone case"))

    def test_only_matching_rows_and_nonconflicting_product_ids(self):
        row = cli.minimize(BASE)
        self.write([row, row, {**row,"discountPrice":"0.01"}])
        self.assertIsNone(export.search_export("makeup wipes"))
        self.write([row, row, {**row,"productId":"1005012345678902","discountPrice":"0.01",
                               "title":"Nail polish remover wipes for manicure and makeup"}])
        self.assertEqual([r["price"] for r in export.search_export("makeup wipes")["rows"]], [2.35])
        self.write([{**row, "title":"Cotton Yoga Mat", "sales180Day":0}])
        self.assertEqual(export.search_export("yoga mat")["rows"][0]["recentSales"], 0)

    def test_untrusted_links_metadata_and_invalid_source_values_are_skipped(self):
        for fields in ({"url":"https://s.click.aliexpress.com/other"}, {"imageUrl":"https://bogus.example/1.jpg"},
                       {"imageUrl":"https://ae01.alicdn.com/p.jpg?token=x"}, {"productId":"12345678?evil"},
                       {"sales180Day":True}, {"feedback":"105%"}, {"discountPrice":"0.00"}, {"price":7}):
            self.write([{**cli.minimize(BASE), **fields}])
            self.assertIsNone(export.search_export("makeup wipes"))
        for fields in ({"ProductId":1005012345678901.0}, {"Code Name":"CP"}, {"Discount Price":"EUR 1.00"},
                       {"Currency":"EUR"}, {"Discount Price":"USD 0.111"}):
            self.assertIsNone(cli.minimize({**BASE, **fields}))


if __name__ == "__main__":
    unittest.main()

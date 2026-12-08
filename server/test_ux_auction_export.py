import csv
from datetime import datetime
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ux_auction_export as ux
from sources import SourceError


CHECKED = "2026-12-08T17:30:00+00:00"
QUERY = "DeWalt DCD771"


def lot(asset=1234, **changes):
    return {"sold_date":"2026-12-06", "item":"DeWalt DCD771 20V drill", "model_year":"", "final_price_usd":"23.59",
            "seller":"County public works", "city":"Albany", "state":"NY", "auction_site":"GovDeals",
            "page":f"https://uxsearch.app/sold/dewalt-drill-{asset:012x}",
            "official_listing":f"https://www.govdeals.com/en/asset/{asset}/999", **changes}


def lines(*records):
    output = StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=ux.FIELDS)
    writer.writeheader()
    writer.writerows(records)
    return StringIO(output.getvalue(), newline="")


class LicensedAuctionExportTests(unittest.TestCase):
    def setUp(self):
        cache = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(cache) / "auctions.sqlite3"
        self.enterContext(patch.object(ux, "cache_path", return_value=self.path))
        self.refresh = self.enterContext(patch.object(ux, "refresh_later"))
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))

    def seed(self, *records, stamp="2026-12-08T17:00:00+00:00"):
        ux.index_export(lines(*records), self.path, datetime.fromisoformat(stamp))

    def check(self, name=QUERY):
        return ux.lookup_ux_auction_sales(name, "CN_US", as_of=CHECKED)

    def test_single_exact_model_uses_index_and_excludes_related_lots(self):
        self.seed(lot(), lot(2, item="DeWalt DCD771C2 kit"), lot(3, item="DeWalt DCD771 Plus drill"),
                  lot(4, item="DeWalt DCD771 10 units"), lot(5, item="DeWalt DCD771 battery"),
                  lot(6, item="DeWalt DCD771 parts only"), lot(7, sold_date="2026-11-30", official_listing="https://example.com/asset/7/999"),
                  lot(8, state="ON"), lot(9, sold_date="2026-11-21", item="DeWalt DCD771 open box drill", final_price_usd="21"),
                  lot(10, item="12 - DeWalt DCD771 20V drill"))
        outcome = self.check()
        price, another = outcome["rows"]
        self.assertEqual([price["value"], another["value"]], ["USD 23.59", "USD 21.00"])
        self.assertEqual((price["unit"], price["priceRole"], price["observationDate"]),
                         ("USD per auction lot", "auction-archive-price-reference", "2026-12-06"))
        self.assertFalse(price["useForCost"])
        self.assertNotIn("quantity", price)
        self.assertEqual(price["listingUrl"], lot()["official_listing"])
        self.assertEqual(price["recordUrl"], ux.EXPORT)
        self.assertIn("CC BY 4.0", price["conditions"])
        self.assertEqual(price["saleState"], "closed-price-unconfirmed")
        self.assertEqual(outcome["attempts"][0]["status"], "confirmed")
        self.refresh.assert_not_called()

    def test_malformed_refresh_keeps_last_verified_snapshot(self):
        self.seed(lot())
        self.assertEqual(len(self.check()["rows"]), 1)
        with self.assertRaises(SourceError):
            ux.index_export(StringIO("invalid,columns\n"), self.path, datetime.fromisoformat(CHECKED))
        self.assertEqual(len(self.check()["rows"]), 1)
        self.assertEqual(len(list(self.path.parent.glob("*.tmp"))), 0)

    def test_sold_price_requires_individually_reviewed_url_date_and_amount(self):
        with patch.dict(ux.REVIEWED_HAMMERS, {lot()["page"]:("2026-12-06", "23.59")}):
            self.seed(lot())
            price, = self.check()["rows"]
            self.assertEqual((price["priceRole"], price["recordUrl"]), (ux.HAMMER, lot()["page"]))
            self.seed(lot(final_price_usd="25"))
            price, = self.check()["rows"]
            self.assertEqual(price["priceRole"], ux.REFERENCE)

    def test_complete_hyphenated_numeric_model_matches_through_extra_title_words(self):
        self.seed(lot(1, item="Milwaukee dual battery backpack blower model 3009-20", final_price_usd="131"),
                  lot(2, item="Milwaukee dual battery backpack blower model 3009-21"),
                  lot(3, item="Replacement charger for Milwaukee model 3009-20"),
                  lot(4, item="Milwaukee dual battery backpack blower model 3009-20 Pro"))
        record, = self.check("Milwaukee 3009-20")["rows"]
        self.assertEqual(record["value"], "USD 131.00")

    def test_conflicting_duplicate_is_withheld_without_hiding_distinct_sale(self):
        self.seed(lot(), lot(final_price_usd="25.00"), lot(2, sold_date="2026-12-05"))
        record, = self.check()["rows"]
        self.assertEqual(record["observationDate"], "2026-12-05")

    def test_old_snapshot_retains_original_check_or_refreshes_in_background(self):
        self.seed(lot(), stamp="2026-12-08T08:00:00+00:00")
        figure, = self.check()["rows"]
        self.assertEqual(figure["checkedAt"], "2026-12-08T08:00:00+00:00")
        self.refresh.assert_called_once_with(self.path)
        self.seed(lot(), stamp="2026-12-06T17:00:00+00:00")
        self.assertFalse(self.check()["rows"])

    def test_no_private_prompt_or_category_is_sent_to_publisher(self):
        for subject in ("DeWalt drills", "my DeWalt DCD771 invoice", "dinner fork", {"name":QUERY, "kind":"photo category"}):
            self.assertFalse(self.check(subject)["attempts"])
        self.assertFalse(ux.eligible(QUERY, "US_CN"))
        self.refresh.assert_not_called()

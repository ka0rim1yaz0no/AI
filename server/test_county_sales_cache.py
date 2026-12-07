from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import county_sales as county
import county_sales_cache as cache


CHECKED = "2026-12-07T22:00:00+00:00"
PRODUCT = county.product_request("Allagash White 6-Pack")
ITEM = {"code": "10112", "description": "ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)", "size": "6pk"}
ROW_ID = "row-8cx2~rexm_hb59"
CONDITIONS = "?%24where=item_code+%3D+%2710112%27"
CSV_VIEW = county.SALES.removesuffix(".json") + ".csv"


def records(stamp=CHECKED, month=11, quantity="44.75", endpoint=county.SALES):
    first, last = date(2026, month, 1), date(2026, month, 30 if month == 11 else 31)
    selected = ((first, last), ROW_ID, {"rtl_sales": quantity, "whs_sales": "97"})
    return county.sales_rows(ITEM, endpoint + CONDITIONS, selected, stamp)


class CountySalesCache(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "public-sales.db"
        self.enterContext(patch.object(cache, "_cache_path", None))
        self.enterContext(patch.object(county, "SALES_VIEWS", (county.SALES, CSV_VIEW), create=True))
        cache.enable_public_cache(self.path)

    def test_original_public_record_survives_restart_and_expiration(self):
        initial = records(endpoint=CSV_VIEW)
        initial[0]["extra"] = "private input"
        cache.save_records(PRODUCT, initial)
        cache.enable_public_cache(None)
        self.assertEqual(cache.cached_records(PRODUCT, CHECKED), [])
        cache.enable_public_cache(self.path)
        retail, warehouse = cache.cached_records(PRODUCT, "2026-12-09T08:00:00+00:00")
        self.assertEqual((retail["quantity"], warehouse["quantity"]), ("44.75", "97"))
        self.assertEqual(retail["recordUrl"], initial[0]["recordUrl"])
        self.assertEqual(retail["checkedAt"], CHECKED)
        self.assertEqual(retail["observationDate"], "2026-11-30")
        self.assertEqual(retail["salesEvidenceMode"], "saved-publisher-record")
        self.assertNotIn("extra", retail)
        self.assertEqual(cache.cached_records(PRODUCT, "2027-02-04T22:00:00+00:00"), [])

    def test_invalid_source_variant_and_unpublished_period_are_not_saved(self):
        invalid = (
            {"recordUrl": "https://other.example/record", "source": "https://other.example/record"},
            {"variant": "ALLAGASH WHITE 6/4 NR - 12.0Z (4-Pack)"},
            {"periodStart": "2026-12-01", "periodEnd": "2026-12-31", "observationDate": "2026-12-31"},
            {"salesEvidenceMode": "saved-publisher-record"},
        )
        for overrides in invalid:
            row = {**records()[0], **overrides}
            cache.save_records(PRODUCT, [row])
        self.assertFalse(self.path.exists())

    def test_competing_writers_keep_latest_period_then_latest_check(self):
        older_check = "2026-12-07T21:00:00+00:00"
        newer_check_for_previous_month = "2026-12-08T09:00:00+00:00"
        snapshots = (records(stamp=older_check, quantity="37"), records(),
                     records(stamp=newer_check_for_previous_month, month=10, quantity="122"))
        with ThreadPoolExecutor(max_workers=3) as workers:
            list(workers.map(lambda rows: cache.save_records(PRODUCT, rows), snapshots))
        retail, _ = cache.cached_records(PRODUCT, "2026-12-09T08:00:00+00:00")
        self.assertEqual((retail["checkedAt"], retail["quantity"]), (CHECKED, "44.75"))
        other_pack = county.product_request("Allagash White 4-Pack")
        self.assertEqual(cache.cached_records(other_pack, CHECKED), [])


if __name__ == "__main__":
    unittest.main()

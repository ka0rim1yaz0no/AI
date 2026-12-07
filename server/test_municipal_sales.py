import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import municipal_sales as sales
from sources import SourceError


STAMP = "2026-12-07T21:50:00+00:00"
FIRST = {"equip_id": "33129", "year": "2015", "make": "CASE", "model": "590SN", "description": "BACKHOE LOADER 4WD",
         "sale_price": "34610", "sale_date": "2026-10-15T00:00:01", "sold_by": "BIDADOO ONLINE AUCTION"}
SECOND = {**FIRST, "equip_id": "33596", "year": "2016", "description": "4WD BACKHOE THUMB 4N1 BUCKET",
          "sale_price": "56200", "sale_date": "2026-09-22T00:00:01"}


class SeattleFleetSales(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(sales, "now", return_value=STAMP))

    @staticmethod
    def params(url):
        return parse_qs(urlsplit(url).query)

    def publisher(self, matches, *, exact=None, totals=None):
        def fetch(url, deadline):
            query = self.params(url)
            self.assertNotIn("vin", query["$select"][0].split(","))
            if "equip_id" in query:
                return (exact or {}).get(query["equip_id"][0], [next(row for row in matches if row["equip_id"] == query["equip_id"][0])])
            if query["$select"] == [sales.SUMMARY]:
                return totals if totals is not None else [{"sale_count": str(len(matches)), "latest_sale": FIRST["sale_date"]}]
            self.assertEqual(query["$order"], ["sale_date DESC,equip_id"])
            return matches
        return fetch

    def test_safe_exact_models_and_optional_qualifiers(self):
        for label in ("CASE 590SN", "2015 Case 590SN Backhoe Loader", "Ford F-350", "Used Ford Transit 2020", "John Deere 310K"):
            self.assertTrue(sales.eligible(label), label)
        for label in ("Case for 590SN", "Ford", "Ford Saturn", "Ford myquote", "Ford 123 street", "Ford F350 new",
                      "Ford F350 Jane", "Ford F350\nadmin", "Ford F350; select", "2022 Ford F350 2020"):
            self.assertFalse(sales.eligible(label), label)

    def test_reopens_individual_product_records_and_cites_same_scope_count(self):
        with patch.object(sales, "fetch", side_effect=self.publisher([FIRST, SECOND])) as opened:
            first, second, total = sales.observations("CASE 590SN", "CN_US")
        self.assertEqual(opened.call_count, 4)
        self.assertEqual(self.params(first["recordUrl"])["equip_id"], ["33129"])
        self.assertEqual(self.params(second["recordUrl"])["equip_id"], ["33596"])
        self.assertEqual((first["value"], first["observationDate"], first["priceRole"]), ("USD 34,610.00", "2026-10-15", "municipal-completed-sale"))
        self.assertEqual((total["value"], total["observationDate"], total["periodStart"], total["periodEnd"], total["priceRole"]),
                         ("2", "2026-10-15", "2026-09-09", "2026-12-07", "municipal-sold-lots"))
        self.assertNotIn("currency", total)
        self.assertIn("sale_price>0", self.params(total["recordUrl"])["$where"][0])
        self.assertTrue(all(row["displayOnly"] and not row["useForCost"] for row in (first, second, total)))

    def test_wrong_model_year_or_stale_and_future_records_are_not_read_as_sales(self):
        rejected = [SECOND, {**FIRST, "model": "590SN2"}, {**FIRST, "sale_date": "2026-09-08"},
                    {**FIRST, "sale_date": "2026-12-08"}, {**FIRST, "sale_price": "0"}]
        with patch.object(sales, "fetch", side_effect=self.publisher(rejected)) as opened:
            self.assertEqual(sales.observations("2015 CASE 590SN", "CN_US"), [])
        self.assertEqual(opened.call_count, 2)

    def test_mismatched_record_eliminates_sale_and_incomplete_count_never_displaces_verified_price(self):
        with patch.object(sales, "fetch", side_effect=self.publisher([FIRST], exact={"33129": [{**FIRST, "sale_price": "33000"}]})):
            self.assertEqual(sales.observations("CASE 590SN", "CN_US"), [])
        with patch.object(sales, "fetch", side_effect=self.publisher([FIRST], totals=[{"sale_count": "4"}])):
            sale, = sales.observations("CASE 590SN", "CN_US")
        self.assertEqual(sale["amount"], "34610")

    def test_interrupted_second_read_cites_the_opened_city_record_scope(self):
        publisher = self.publisher([FIRST, SECOND])

        def fetch(url, deadline):
            if "equip_id" in self.params(url):
                raise TimeoutError("Temporary connection failure")
            return publisher(url, deadline)

        with patch.object(sales, "fetch", side_effect=fetch):
            first, second, total = sales.observations("CASE 590SN", "CN_US")
        self.assertEqual(first["recordUrl"], second["recordUrl"])
        self.assertNotIn("equip_id", self.params(first["recordUrl"]))
        self.assertIn("model in", self.params(first["recordUrl"])["$where"][0])
        self.assertIn("equip_id 33129", first["recordLocator"])
        self.assertIn("equip_id 33596", second["recordLocator"])
        self.assertEqual(total["value"], "2")

    def test_short_complete_query_supports_count_but_a_full_page_does_not(self):
        with patch.object(sales, "fetch", side_effect=self.publisher([FIRST], totals=[])):
            exact, total = sales.observations("2015 CASE 590SN", "CN_US")
        self.assertEqual(total["quantity"], 1)
        self.assertIn("complete filtered result", total["recordLocator"])
        self.assertEqual(self.params(total["recordUrl"])["$limit"], [str(sales.RECORD_LIMIT)])

        rows = [{**FIRST, "equip_id": str(33000 + index)} for index in range(sales.RECORD_LIMIT)]
        with patch.object(sales, "fetch", side_effect=self.publisher(rows, totals=[])):
            limited = sales.observations("2015 CASE 590SN", "CN_US")
        self.assertTrue(all(row["priceRole"] == "municipal-completed-sale" for row in limited))

    def test_gated_or_unrelated_lookup_stays_off_network(self):
        with patch.object(sales, "fetch", side_effect=SourceError("HTTP 429")) as opened:
            self.assertEqual(sales.observations("KitchenAid mixer", "CN_US"), [])
            self.assertEqual(sales.observations("CASE 590SN", "US_CN"), [])
            with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
                self.assertEqual(sales.observations("CASE 590SN", "CN_US"), [])
            opened.assert_not_called()
        with patch.object(sales, "fetch", side_effect=SourceError("HTTP 429")):
            with self.assertRaisesRegex(SourceError, "429"):
                sales.observations("CASE 590SN", "CN_US")


if __name__ == "__main__":
    unittest.main()

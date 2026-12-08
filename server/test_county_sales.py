import json
import csv
from io import StringIO
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import county_sales as county
from sources import SourceError, SourceHTTPError


STAMP = "2026-12-07T21:30:00+00:00"
VODKA = "Tito’s Handmade Vodka 750 mL"
BEER = "Allagash White 6-Pack"
PRICE = {
    ":id": "row-smkh.iqh7.mp3v", ":updated_at": "2026-12-07T13:00:36.283Z", "code": "72777",
    "description": "TITO'S HANDMADE VODKA - 750ML", "category": "DOMESTIC VODKA",
    "size": "750ML", "totalinventory": "7632", "price": "18.99",
}
SALE = {
    ":id": "row-8nvd-w5vq.pf5r", "calendar_year": "2026", "cal_month_num": "11", "item_code": "72777",
    "item_description": "TITO'S HANDMADE VODKA - 750ML", "item_type": "LIQUOR",
    "rtl_sales": "367.67", "whs_sales": "59", "rtl_transfers": "400",
}


def exported(fields, row):
    body = StringIO()
    writer = csv.DictWriter(body, fields.split(","), extrasaction="ignore")
    writer.writeheader()
    writer.writerow(row)
    return body.getvalue()


class CountySales(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(county, "now", return_value=STAMP))
        self.enterContext(patch.object(county, "pace"))
        self.urls = []

    def publisher(self, url, **kwargs):
        self.urls.append(url)
        parsed = urlsplit(url)
        where = parse_qs(parsed.query).get("$where", [""])[0]
        if parsed.path == "/robots.txt":
            return url, "User-agent: *\nCrawl-delay: 1\nAllow: /resource"
        if parsed.path.endswith("/ib5t-5ncy.json"):
            rows = [PRICE] if ":id =" in where else [
                PRICE, {**PRICE, "code": "336731", "size": "375ML", "description": "TITO'S HANDMADE VODKA - 375ML"},
            ]
        elif parsed.path.endswith("/v76h-r7br.json"):
            rows = [SALE]
        else:
            self.fail(f"Unexpected publisher call to {url}")
        return url, json.dumps(rows)

    def test_exact_sku_current_price_and_independent_monthly_cases(self):
        with patch.object(county, "read_public", side_effect=self.publisher):
            price, retail, wholesale = county.observations(VODKA, "CN_US")
        self.assertEqual(len(self.urls), 5)
        self.assertIn("/ib5t-5ncy.json", self.urls[2])
        self.assertIn(":id =", parse_qs(urlsplit(self.urls[2]).query)["$where"][0])
        self.assertEqual((price["value"], price["observationDate"], price["sku"]), ("USD 18.99", "2026-12-07", "72777"))
        self.assertEqual((retail["value"], wholesale["value"]), ("367.67 cases", "59 cases"))
        self.assertIn("rtl_sales", retail["recordLocator"])
        self.assertIn("whs_sales", wholesale["recordLocator"])
        self.assertEqual((retail["periodStart"], retail["periodEnd"]), ("2026-11-01", "2026-11-30"))
        for row in (price, retail, wholesale):
            self.assertFalse(row["useForCost"])
            self.assertTrue(row["displayOnly"])
            self.assertIn(":id = 'row-", parse_qs(urlsplit(row["recordUrl"]).query)["$where"][0])

    def test_pack_and_product_match_exactly(self):
        item = {**PRICE, "size": "6pk", "description": "ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)"}
        request = county.product_request(BEER)
        self.assertTrue(county.exact_inventory(request, item))
        self.assertFalse(county.exact_inventory(request, {**item, "description": item["description"].replace("WHITE", "WHITE IPA")}))
        self.assertFalse(county.exact_inventory(request, {**item, "size": "4pk"}))
        self.assertFalse(county.exact_inventory(county.product_request(VODKA), {**PRICE, "description": "TITO'S HANDMADE VODKA GIFT SET - 750ML"}))
        for value in ("My Vodka order 750 mL", "Tito’s Handmade Vodka", "Water bottle 750 mL", "Smith phone 750 mL"):
            self.assertFalse(county.eligible(value))

    def test_county_lookup_respects_the_callers_shorter_deadline(self):
        deadline = county.time.monotonic() + 10
        with patch.object(county, "read_observations", return_value=([], None)) as reader:
            county.observations(BEER, "CN_US", deadline=deadline)
        self.assertEqual(reader.call_args.args[-1], deadline)

    def test_recent_exact_unavailable_catalog_price_remains_as_a_dated_reference(self):
        catalog={**PRICE, ":updated_at":"2026-11-27T13:00:36.283Z", "totalinventory":"0"}
        row=county.catalog_price(catalog,county.INVENTORY,STAMP,county.date(2026,12,7))
        self.assertEqual((row["priceRole"],row["observationDate"],row["availabilityStatus"]),
                         ("county-catalog-price","2026-11-27","reported-unavailable"))
        self.assertFalse(row["useForCost"])
        self.assertIsNone(county.catalog_price(catalog,county.INVENTORY,STAMP,county.date(2026,12,28)))

    def test_unpublished_or_conflicting_quantities_remain_unresolved(self):
        day = county.date(2026, 12, 7)
        future = {**SALE, "cal_month_num": "12"}
        previous = {**SALE, "cal_month_num": "10", "rtl_sales": "77", "whs_sales": "42"}
        selected = county.latest_sales(PRICE, [future, previous, {**SALE, "rtl_sales": "-1", "whs_sales": "0"}], day)
        row, = county.sales_rows(PRICE, county.SALES, selected, STAMP)
        self.assertEqual(row["value"], "0 cases")
        self.assertIsNone(county.latest_sales(PRICE, [previous, SALE, {**SALE, ":id": "row-otherview.112", "whs_sales": "60"}], day))
        self.assertIsNone(county.latest_sales(PRICE, [SALE, {**SALE, "whs_sales": "60"}], day))

    def test_partial_price_survives_rate_limit_and_sale_readback_disagreement(self):
        def changing(url, **kwargs):
            final, data = self.publisher(url, **kwargs)
            where = parse_qs(urlsplit(url).query).get("$where", [""])[0]
            if "/resource/v76h-r7br.json" in url and ":id =" in where:
                if self.variation == "blocked":
                    raise SourceError("HTTP 429")
                data = json.dumps([{**SALE, "whs_sales": "60"}])
            return final, data

        for self.variation in ("blocked", "conflict"):
            with patch.object(county, "read_public", side_effect=changing):
                price, = county.observations(VODKA, "CN_US")
            self.assertEqual(price["priceRole"], "county-retail-ask")

    def test_initial_transport_timeout_retries_once_on_the_same_public_endpoint(self):
        with patch.object(county, "read_public", side_effect=[TimeoutError("TLS handshake"), (county.HOST + "/robots.txt", "User-agent: *")]) as read:
            county.county_policy(county.time.monotonic() + 15)
        self.assertEqual([call.args[0] for call in read.call_args_list], [county.HOST + "/robots.txt"] * 2)
        self.assertEqual([call.kwargs["socket_timeout"] for call in read.call_args_list], [3.5, 4.5])
        with patch.object(county, "read_public", side_effect=SourceHTTPError(429)) as blocked:
            with self.assertRaises(SourceHTTPError):
                county.county_policy(county.time.monotonic() + 15)
            blocked.assert_called_once()

    def test_transport_failure_references_the_original_opened_rows(self):
        def fail_exact(url, **kwargs):
            where = parse_qs(urlsplit(url).query).get("$where", [""])[0]
            if ":id =" in where:
                self.urls.append(url)
                raise TimeoutError("TLS handshake")
            return self.publisher(url, **kwargs)

        with patch.object(county, "read_public", side_effect=fail_exact):
            price, retail, wholesale = county.observations(VODKA, "CN_US")
        self.assertEqual(len(self.urls), 7)
        self.assertEqual((price["value"], retail["value"], wholesale["value"]), ("USD 18.99", "367.67 cases", "59 cases"))
        for row in (price, retail, wholesale):
            self.assertNotIn(":id =", parse_qs(urlsplit(row["recordUrl"]).query)["$where"][0])
            self.assertIn("separate single-row recheck did not complete", row["conditions"])
            self.assertIn("row-", row["recordLocator"])
            self.assertFalse(row["useForCost"])

    def test_primary_beer_endpoints_time_out_and_alternate_views_verify_the_exact_sku(self):
        beer = {**PRICE, "code": "10112", "size": "6pk", "category": "DOMESTIC BOTTLE BEER",
                "description": "ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)"}
        beer_sale = {**SALE, "item_code": "10112", "item_description": "ALLAGASH WHITE 4/6 NR",
                     "item_type": "BEER", "rtl_sales": "44.75", "whs_sales": "97"}

        def alternate(url, **kwargs):
            self.urls.append(url)
            if url.endswith("/robots.txt"):
                return url, "User-agent: *\nAllow: /resource"
            if url.startswith((county.INVENTORY + "?", county.SALES + "?")):
                raise TimeoutError()
            if url.startswith(county.INVENTORY_EXPORT + "?"):
                return url, exported(county.INVENTORY_FIELDS, beer)
            if url.startswith(county.BEER_SALES + "?"):
                return url, json.dumps([beer_sale])
            self.fail(f"Unexpected publisher call to {url}")

        with patch.object(county, "read_public", side_effect=alternate):
            price, retail, wholesale = county.observations(BEER, "CN_US")
        self.assertTrue(price["recordUrl"].startswith(county.INVENTORY_EXPORT + "?"))
        self.assertEqual([row["value"] for row in (retail, wholesale)], ["44.75 cases", "97 cases"])
        for row in (retail, wholesale):
            self.assertTrue(row["recordUrl"].startswith(county.BEER_SALES + "?"))
            self.assertEqual(row["salesEvidenceMode"], "alternate-publisher-record")
            self.assertEqual(row["sku"], "10112")

    def test_other_county_skus_can_fall_back_to_a_filtered_csv_export(self):
        def publisher(url, **kwargs):
            if url.startswith(county.SALES + "?"):
                raise SourceHTTPError(504)
            if url.startswith(county.SALES_EXPORT + "?"):
                self.assertTrue(kwargs["csv_data"])
                return url, exported(county.SALES_FIELDS, SALE)
            return self.publisher(url, **kwargs)

        with patch.object(county, "read_public", side_effect=publisher):
            _, retail, wholesale = county.observations(VODKA, "CN_US")
        self.assertEqual([row["value"] for row in (retail, wholesale)], ["367.67 cases", "59 cases"])
        for row in (retail, wholesale):
            self.assertTrue(row["recordUrl"].startswith(county.SALES_EXPORT + "?"))

    def test_site_access_policy_before_looking_up_any_item(self):
        def policy(url, **kwargs):
            return url, "User-agent: *\nDisallow: /resource" if self.block else "<html>temporarily unavailable"

        with patch.object(county, "read_public", side_effect=policy) as read:
            for self.block in (True, False):
                with self.assertRaises(SourceError):
                    county.observations(VODKA, "CN_US")
            self.assertTrue(all(call.args[0].endswith("/robots.txt") for call in read.call_args_list))


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from unittest.mock import patch

import postal_rates
from sources import SourceError


REQUEST = ("Check USPS First-Class Package International Service for 1 parcel; "
           "packed weight 1 lb; dimensions 10 x 6 x 4 in; declared value USD 80.")
STAMP = "2026-12-07T21:00:00+00:00"
COUNTRY = """<title>China | Postal Explorer</title>
<p>Priority Mail International (230) Price Group 24</p>
<p>First-Class Package International Service (<a>250</a>) Price Group 17</p>
<p>Refer to <a>Notice 123</a>, <em>Price List</em>, for the applicable retail, Commercial Base, or Commercial Plus price.</p>
<p>Weight Limit: 4 lbs.</p>"""
PHYSICAL = """<h5>251.22 Dimensions — Other Than Rolls</h5>
<p>Minimum length: 6 inches. Minimum height: 4 inches. Maximum length: 24 inches.
Maximum length, height, and depth (thickness) combined: 36 inches.</p>
<h5>251.23 Dimensions — Rolls</h5>"""
ELIGIBILITY = "<p>The maximum value cannot exceed $400.</p>"


def table(value="28.75"):
    return f"""<table><tr><th>Weight Not Over<br>(oz.)</th><th>Price Groups</th></tr>
<tr><th>14</th><th>17</th></tr>
<tr><td>1–8</td><td>$19.50</td><td>$21.20</td></tr>
<tr><td>9�16</td><td>28.00</td><td>{value}</td></tr></table>"""


def notice(markup=None, *, day="November 08, 2026"):
    return f"""<p>Notice 123 • Effective {day}</p>
<h4>First-Class Package International Service</h4>
<h5>Retail Packages<a id="published-retail-table"></a></h5>
{markup or table()}
<h4>First-Class Package International Service—Commercial Plus</h4>
<h5>Packages</h5>{table("26.10")}"""


class USDomesticPostageTests(unittest.TestCase):
    def setUp(self):
        postal_rates._domestic_notice.cache_clear()
        self.addCleanup(postal_rates._domestic_notice.cache_clear)
        postal_rates._local_options.cache_clear()
        self.addCleanup(postal_rates._local_options.cache_clear)

    def test_zone_and_weight_use_same_verified_notice_snapshot(self):
        columns = "".join(f"<th>{value}</th>" for value in range(1, 10))
        markup = f"""<p>Notice 123 • Effective October 04, 2026</p>
<h4>USPS Ground Advantage-Retail<a id="ground-retail"></a></h4>
<table><tr><th>Weight Not Over</th><th>Zone</th></tr><tr>{columns}</tr>
<tr><td>1</td><td>$10.05</td><td>10.45</td><td>10.70</td><td>11.10</td><td>11.70</td><td>12.10</td><td>12.70</td><td>13.65</td><td>13.65</td></tr>
<tr><td>2</td><td>11.30</td><td>12.00</td><td>12.70</td><td>13.50</td><td>14.85</td><td>15.85</td><td>17.20</td><td>19.80</td><td>19.80</td></tr>
</table>"""
        with (patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}),
              patch.object(postal_rates, "datetime", wraps=datetime) as clock,
              patch.object(postal_rates, "fetch_record", return_value=markup) as read):
            clock.now.return_value = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
            zone_1 = postal_rates.us_domestic_postage(Decimal("0.9"))
            zone_8 = postal_rates.us_domestic_postage(Decimal("0.9"), zone=8)
            heavier = postal_rates.us_domestic_postage(Decimal("1.1"), zone=8)
            local = postal_rates.local_postage_options()
            self.assertEqual(local["amount"],zone_1["amount"])
            self.assertEqual([(r["weightLb"],r["amount"],r["zone"]) for r in local["alternatives"]],[(2,"11.30",1)])
            local["alternatives"].clear()
            self.assertEqual(postal_rates.local_postage_options()["alternatives"][0]["checkedAt"],zone_1["checkedAt"])
            self.assertEqual(read.call_count, 1)
            clock.now.return_value = datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc)
            refreshed = postal_rates.us_domestic_postage(zone=8)
            self.assertEqual(read.call_count, 2)
        self.assertEqual((zone_1["amount"], zone_8["amount"], heavier["amount"]), ("10.05", "13.65", "19.80"))
        self.assertEqual(zone_1["checkedAt"], zone_8["checkedAt"])
        self.assertNotEqual(zone_1["checkedAt"], refreshed["checkedAt"])
        self.assertIn("Zone 8", zone_8["recordLocator"])
        self.assertEqual(zone_8["recordUrl"], postal_rates.NOTICE + "#ground-retail")

    def test_rejects_invalid_weight_zone_and_offline_before_fetch(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch.object(postal_rates, "fetch_record") as read:
            for zone in (0, 10, "8", True):
                self.assertIsNone(postal_rates.us_domestic_postage(zone=zone))
            for weight in (0, Decimal("NaN"), Decimal("70.001")):
                self.assertIsNone(postal_rates.us_domestic_postage(weight, zone=8))
            with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
                self.assertIsNone(postal_rates.us_domestic_postage(zone=8))
            read.assert_not_called()


class USPSRates(unittest.TestCase):
    def setUp(self):
        self.docs = {
            postal_rates.COUNTRY: COUNTRY, postal_rates.NOTICE: notice(),
            postal_rates.PHYSICAL: PHYSICAL, postal_rates.ELIGIBILITY: ELIGIBILITY,
        }
        self.clock = patch.object(postal_rates, "now", return_value=STAMP)
        self.reader = patch.object(postal_rates, "fetch_record", side_effect=lambda url, deadline: self.docs[url])
        self.settings = patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"})
        for patcher in (self.clock, self.reader, self.settings):
            self.addCleanup(patcher.stop)
            patcher.start()

    def lookup(self, query=REQUEST, direction="US_CN"):
        return postal_rates.lookup_usps(query, direction, "Ceramic cup")

    def test_country_group_retail_table_and_exact_evidence(self):
        record, group = self.lookup()["rows"]
        self.assertEqual(record["effectiveDate"], "2026-11-08")
        self.assertEqual(record["checkedAt"], STAMP)
        self.assertEqual(record["amount"], "28.75")
        self.assertEqual(record["recordUrl"], postal_rates.NOTICE + "#published-retail-table")
        self.assertIn("Price Group 17 > 9–16 oz", record["recordLocator"])
        self.assertEqual(group["value"], "17")
        self.assertEqual(group["recordUrl"], postal_rates.COUNTRY)
        self.assertTrue(record["displayOnly"])
        self.assertFalse(record["useForCost"])

    def test_rounds_fractional_ounces_into_correct_band(self):
        for packed, amount in (("8 oz", "21.20"), ("8.001 oz", "28.75"), ("0 lb 15 oz", "28.75"), ("450 g", "28.75")):
            with self.subTest(packed=packed):
                self.assertEqual(self.lookup(REQUEST.replace("1 lb", packed))["rows"][0]["amount"], amount)

    def test_scope_and_incomplete_or_disputed_package_leave_no_rate(self):
        cases = [
            (REQUEST, "CN_US"),
            (REQUEST + " Deliver to Hong Kong.", "US_CN"),
            (REQUEST + " Origin: China.", "US_CN"),
            (REQUEST.replace("1 parcel", "2 parcels"), "US_CN"),
            (REQUEST.replace("1 lb", "1 lb or 3 lb"), "US_CN"),
            (REQUEST.replace("10 x 6 x 4 in", "10 x 6 x 4 in or 12 x 6 x 5"), "US_CN"),
            (REQUEST.replace("USD 80", "CNY 80"), "US_CN"),
            (REQUEST.replace("USD 80", "USD 1,200"), "US_CN"),
            (REQUEST.replace("dimensions 10 x 6 x 4 in", "product dimensions 10 x 6 x 4 in"), "US_CN"),
            (REQUEST.replace("1 lb", "1 lb; packed weight 4 lb"), "US_CN"),
        ]
        for query, route in cases:
            with self.subTest(query=query, route=route):
                result = self.lookup(query, route)
                self.assertEqual(result["rows"], [])
                self.assertEqual(result["attempts"], [])
                self.assertIn("pending verification", result["reason"])
        self.assertIsNone(self.lookup("Check UPS shipping prices."))

    def test_ineligible_weight_size_and_value(self):
        for suffix, replacement in (("1 lb", "65 oz"), ("10 x 6 x 4", "10 x 3 x 2"),
                                    ("10 x 6 x 4", "20 x 10 x 10"), ("USD 80", "USD 401")):
            with self.subTest(replacement=replacement):
                self.assertEqual(self.lookup(REQUEST.replace(suffix, replacement))["rows"], [])

    def test_conflicting_or_future_table_and_unavailable_record(self):
        for raw in (notice(table() + table("30.00")), notice(day="December 20, 2026")):
            self.docs[postal_rates.NOTICE] = raw
            self.assertEqual(self.lookup()["rows"], [])
        with patch.object(postal_rates, "fetch_record", side_effect=SourceError("HTTP 403")):
            result = self.lookup()
            self.assertFalse(result["rows"])
            self.assertEqual({item["status"] for item in result["attempts"]}, {"unavailable"})

    def test_offline_does_not_open_carrier_pages(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}), patch.object(postal_rates, "fetch_record") as read:
            self.assertEqual(self.lookup()["rows"], [])
            read.assert_not_called()

    def test_name_only_product_gets_the_published_lowest_band_as_reference(self):
        result = postal_rates.lookup_usps_benchmark("US_CN", "Ceramic cup", "Import a ceramic cup into China")
        benchmark, service = result["rows"]
        self.assertTrue(result["benchmark"])
        self.assertEqual(benchmark["label"], "USPS published small-parcel postage benchmark")
        self.assertEqual(benchmark["amount"], "21.20")
        self.assertEqual(benchmark["effectiveDate"], "2026-11-08")
        self.assertIn("Price Group 17 > 1–8 oz", benchmark["recordLocator"])
        self.assertIn("ceramic cup", benchmark["conditions"].lower())
        self.assertNotEqual(benchmark["variant"], "Ceramic cup")
        self.assertTrue(benchmark["displayOnly"])
        self.assertFalse(benchmark["useForCost"])
        self.assertEqual(service["value"], "17")
        self.assertEqual({row["url"] for row in result["attempts"]}, {postal_rates.COUNTRY, postal_rates.NOTICE})

    def test_benchmark_uses_no_web_calls_for_another_service_or_destination(self):
        with patch.object(postal_rates, "fetch_record") as read:
            for query, direction in (("Steel bottle", "CN_US"), ("Deliver to Hong Kong", "US_CN"),
                                     ("Get an ocean freight quote", "US_CN"), ("Check FedEx", "US_CN"),
                                     ("Ship 2 parcels", "US_CN"), (REQUEST, "US_CN")):
                with self.subTest(query=query, direction=direction):
                    self.assertIsNone(postal_rates.lookup_usps_benchmark(direction, "Steel bottle", query))
            read.assert_not_called()

    def test_benchmark_withholds_an_unverified_or_offline_tariff(self):
        self.docs[postal_rates.NOTICE] = notice(day="December 20, 2026")
        self.assertFalse(postal_rates.lookup_usps_benchmark("US_CN")["rows"])
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}), patch.object(postal_rates, "fetch_record") as read:
            result = postal_rates.lookup_usps_benchmark("US_CN")
            self.assertEqual(result["rows"], [])
            self.assertIn("pending verification", result["reason"])
            read.assert_not_called()

    def test_profit_followup_keeps_original_postage_evidence_for_same_order(self):
        import conversation
        from evidence import annotate_report

        query = "Analyze product Ceramic cup\nQuantity: 4\nSupplier unit price: USD 5\n" + REQUEST
        followup = ("Freight: USD 28.75 for the entire order. Use the published USPS postage. "
                    "All 4 units sell. Selling price USD 20 per unit. Selling fees USD 2 per unit. "
                    "All other costs are zero. What is the profit on this order?")
        with patch("product_investment.now", return_value=STAMP), patch("investment_checks.add_cost_checks", side_effect=lambda report, _: report):
            def ask(text, previous=None):
                return annotate_report(conversation.respond({"query": text, "direction": "US_CN"}, previous))

            order = ask(query)
            estimate = ask(followup, order)
            revised = ask(followup.replace("All 4 units sell.", "Quantity: 5. All 5 units sell."), order)
        self.assertIn("projected order contribution is USD 23.25", estimate["answer"])
        self.assertIn("previously checked USPS base postage", estimate["answer"])
        postal = next(row for section in estimate["sections"] for row in section["items"] if row["label"] == "USPS published base postage")
        self.assertEqual(postal["checkedAt"], STAMP)
        self.assertFalse(postal["useForCost"])
        self.assertNotIn("previously checked USPS base postage", revised["answer"])

    def test_previous_parcel_rate_cannot_answer_new_date_or_explicit_recheck(self):
        rates = self.lookup()["rows"]
        previous = {"direction": "US_CN", "economicInputs": {"quantity": 4},
                    "sections": [{"title": "Official USPS parcel rate", "items": rates}]}

        def followup(text, date):
            return postal_rates.carry_postage(previous, text, "US_CN", "Ceramic cup", 4, "28.75", date)

        same_day = followup("Use the USPS postage for this profit scenario.", "2026-12-07T22:00:00+00:00")
        self.assertEqual(same_day["rows"][0]["checkedAt"], STAMP)
        self.assertIsNone(followup("Use the USPS postage for this profit scenario.", "2026-12-08T02:00:00+00:00"))
        self.assertIsNone(followup("Recheck whether today's USPS postage is still that amount.", STAMP))
        self.assertIsNone(followup("Use the USPS postage for this profit scenario.", "2026-12-07T22:00:00"))

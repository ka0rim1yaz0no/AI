import hashlib
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import dhl_rates as dhl
from sources import SourceError


STAMP = "2026-12-08T11:54:00+00:00"
PDF = b"%PDF-1.4\nreviewed test rate guide\n"
NOTICE = """<h3>DHL Express Announces 2027 Rate Adjustment</h3>
<p>DHL Express will update its prices, effective&nbsp;January 2027. In China, the average price
increase will be 4.9% for Time Definite International products.</p>"""
FUEL = """<div><strong>Domestic and International Time Definite services</strong></div>
<table><tr><th>Effective Date</th><th>Surcharges</th></tr>
<tr><td>December 14-20, 2026</td><td>44.00%</td></tr>
<tr><td>December 7-13, 2026</td><td>45.75%</td></tr>
<tr><td>November 30-December 6, 2026</td><td>48.00%</td></tr>
</table>
<h3>DHL Jet Fuel Index</h3>
<table><tr><th>At least</th><th>But Less Than</th><th>Surcharge</th></tr>
<tr><td>$3.97</td><td>$4.00</td><td>45.75%</td></tr></table>"""


class DHLRateReferences(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(dhl, "now", return_value=STAMP))
        self.enterContext(patch.object(dhl, "_edition_cache", None))
        self.enterContext(patch.object(dhl, "TARIFF_DIGEST", hashlib.sha256(PDF).hexdigest()))
        self.docs = {dhl.TARIFF: PDF, dhl.NOTICE: NOTICE, dhl.FUEL: FUEL}
        self.read = self.enterContext(patch.object(dhl, "fetch_record", side_effect=lambda url, _deadline: self.docs[url]))

    def lookup(self, direction="CN_US"):
        return dhl.lookup_dhl_benchmark(direction, "Ceramic cup", "How much would it cost to ship one parcel?")

    def test_both_directions_have_exact_tariff_rows_and_mainland_payer(self):
        for direction, page, base_amount, total_amount, scope in (
                ("CN_US", 25, "505.00", "736.04", "export"),
                ("US_CN", 27, "545.00", "794.34", "import")):
            with self.subTest(direction=direction):
                report = self.lookup(direction)
                base, fuel, total = report["rows"]
                self.assertEqual((base["amount"], base["recordUrl"]), (base_amount, f"{dhl.TARIFF}#page={page}"))
                self.assertIn("non-documents > 0.5 kg > Zone 6", base["recordLocator"])
                self.assertEqual(base["priceScope"], f"dhl-china-worldwide-{scope}-benchmark")
                self.assertEqual(base["guidanceUrl"], f"{dhl.TARIFF}#page=24")
                self.assertIn("mainland China billing", base["shippingTerms"])
                self.assertEqual((fuel["value"], fuel["effectiveDate"], fuel["expiresAt"]),
                                 ("45.75%", "2026-12-07T00:00:00+08:00", "2026-12-13T23:59:59+08:00"))
                self.assertEqual((total["amount"], total["shippingRole"], total["status"]),
                                 (total_amount, "carrier-shipping-benchmark", "calculated"))
                self.assertTrue(all(r["displayOnly"] and not r["useForCost"] for r in report["rows"]))
                self.assertTrue(all(a["status"] == "opened" for a in report["attempts"]))

    def test_publisher_revisions_or_new_year_do_not_reuse_old_figures(self):
        self.docs[dhl.TARIFF] = PDF + b"changed"
        self.assertEqual(self.lookup()["rows"], [])
        self.assertIsNone(dhl._edition_cache)
        self.docs[dhl.TARIFF] = PDF
        self.docs[dhl.NOTICE] = NOTICE.replace("January", "February")
        self.assertIn("pending verification", self.lookup()["reason"])
        self.docs[dhl.NOTICE] = NOTICE
        self.assertTrue(self.lookup()["rows"])
        with patch.object(dhl, "now", return_value="2026-12-31T16:01:00+00:00"):
            self.assertEqual(self.lookup()["rows"], [])
        self.assertEqual(sum(call.args[0] == dhl.TARIFF for call in self.read.call_args_list), 3)

    def test_fuel_requires_unique_current_window_and_keeps_base_when_missing(self):
        self.assertEqual(dhl.mainland_fuel(FUEL, date(2026, 12, 6)),
                         (date(2026, 11, 30), date(2026, 12, 6), Decimal("48.00")))
        for bad in (FUEL.replace("Time Definite services", "Deferred services"),
                    FUEL.replace("</table>", "<tr><td>December 7-13, 2026</td><td>31.75%</td></tr></table>", 1)):
            with self.assertRaises(SourceError):
                dhl.mainland_fuel(bad, date(2026, 12, 8))
        with patch.object(dhl, "now", return_value="2026-12-06T16:01:00+00:00"):
            self.assertEqual(self.lookup()["rows"][1]["observationDate"], "2026-12-06")
        with patch.object(dhl, "now", return_value="2026-12-20T16:01:00+00:00"):
            report = self.lookup()
        self.assertEqual([row["shippingRole"] for row in report["rows"]], ["carrier-base-tariff"])
        self.assertIn("Current fuel and the full quote are pending verification", report["reason"])

    def test_only_one_guide_check_runs_for_simultaneous_chats_and_cache_expires(self):
        with ThreadPoolExecutor(max_workers=3) as requests:
            reports = list(requests.map(self.lookup, ("CN_US", "US_CN", "CN_US")))
        self.assertTrue(all(report["rows"] for report in reports))
        self.assertEqual(sum(call.args[0] == dhl.TARIFF for call in self.read.call_args_list), 1)
        with patch.object(dhl, "now", return_value="2026-12-08T11:55:00+00:00"):
            self.assertEqual(self.lookup()["rows"][0]["checkedAt"], STAMP)
        day, _, stamp = dhl._edition_cache
        dhl._edition_cache = (day, 0, stamp)
        self.docs[dhl.TARIFF] = PDF + b"changed"
        self.assertEqual(self.lookup()["rows"], [])
        self.assertEqual(sum(call.args[0] == dhl.TARIFF for call in self.read.call_args_list), 2)

    def test_unsupported_requests_do_not_call_dhl(self):
        cases = (
            ("US_CN", "Whisky", "get the cheapest shipping"),
            ("CN_US", "Spare lithium batteries", "get freight"),
            ("CN_US", "Ceramic cup", "ship from Hong Kong"),
            ("CN_US", "Ceramic cup", "three pallets by ocean freight"),
            ("CN_US", "Ceramic cup", "ship 4 cartons"),
            ("CN_US", "Ceramic cup", "ship with FedEx"),
            ("CN_US", "Ceramic cup", "ship from USA to China"),
            ("US_CN", "Ceramic cup", "ship from China to US"),
            ("US_CN", "Ceramic cup", "ship with DHL, U.S. payer"),
        )
        for direction, variant, query in cases:
            with self.subTest(query=query, variant=variant):
                self.assertIsNone(dhl.lookup_dhl_benchmark(direction, variant, query))
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
            self.assertIsNone(self.lookup())
        self.read.assert_not_called()

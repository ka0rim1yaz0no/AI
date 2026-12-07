import hashlib
import json
import os
import unittest
from unittest.mock import patch

from directory import DIRECTORY_FILE, TOPIC_IDS, directory_entries
from evidence import annotate_report, evidence_for
from research import generate


def report_for(query):
    with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
        return annotate_report(generate({"direction": "CN_US", "query": query}))


class RecordProvenanceTests(unittest.TestCase):
    def test_directory_is_original_and_every_entry_is_routed(self):
        self.assertEqual(hashlib.sha256(DIRECTORY_FILE.read_bytes()).hexdigest(),
                         "4abdc65af029375051155120ed8b0e9d96beff5e2d716272079bb28fa7a9c82d")
        entries = directory_entries()
        self.assertEqual(len(entries), 37)
        original = json.loads(DIRECTORY_FILE.read_text(encoding="utf-8-sig"))["sources"]
        self.assertEqual([(v["id"], v["url"]) for v in original], [(v["id"], v["url"]) for v in entries])
        self.assertEqual(set(TOPIC_IDS), {v["topic"] for v in entries})

    def test_dated_written_quote_scope_is_saved_with_price(self):
        query = """Product: Cotton towel
Source: Supplier Q-310
Quote number: Q-310 / line 2
Quote date: 2026-12-01
Observation date: 2026-12-02
Country: USA
Variant: Sand 40 cm
Quantity: 200
Shipping terms: FOB Shanghai
Tax treatment: duty excluded
Conditions: 10 per carton
Unit price: USD 3.40"""
        report = report_for(query)
        ev = report["inputSources"]["unitPrice"]["evidence"]
        for key, expected in dict(kind="user-evidence", source="Supplier Q-310",
                                  recordLocator="Q-310 / line 2", effectiveDate="2026-12-01",
                                  observationDate="2026-12-02", country="USA", variant="Sand 40 cm",
                                  quantity="200", shippingTerms="FOB Shanghai", taxTreatment="duty excluded",
                                  conditions="10 per carton", currency="USD", unit="unit").items():
            self.assertEqual(ev[key], expected, key)
        self.assertTrue(ev["checkedAt"])
        self.assertIn("USD 3.40", ev["excerpt"])
        self.assertNotIn("freight", report["economicInputs"])

    def test_conflicting_tariffs_are_withheld_and_retain_both_records(self):
        base = "Product: Cotton towels\nSource: First quote\nRecord: A\nVariant: Sand\nDuty: 5%\n\n"
        for other, expected in (("Sand", "unresolved"), ("Blue", "different-basis")):
            report = report_for(base + f"Source: Second quote\nRecord: B\nVariant: {other}\nDuty: 12%")
            conflict, = report["evidenceConflicts"]
            self.assertEqual(conflict["status"], expected)
            self.assertEqual([rec["value"] for rec in conflict["records"]], ["5%", "12%"])
            self.assertEqual([rec["recordLocator"] for rec in conflict["records"]], ["A","B"])
            self.assertNotIn("dutyRate", report["economicInputs"])
            self.assertEqual(report["decision"]["verdict"], "Pending verification")
            self.assertIn("entry date", report["decision"]["next"])
            if other != "Sand":
                self.assertIn("variant", [diff["field"] for diff in conflict["differences"]])

    def test_homepage_and_unopened_record_cannot_supply_calculator_input(self):
        home = "https://www.usitc.gov/"
        specific = home + "example/line-123"
        row = dict(label="Base duty", value="5%", source=home, recordLocator="123", status="sourced")
        report = dict(direction="CN_US", title="Cotton towels", query="", decision={}, sources=[{"url":home}],
                      sections=[{"items":[row]}], inputSources={"dutyRate":dict(row)}, economicInputs={"dutyRate":5})
        annotate_report(report)
        self.assertEqual(row["evidence"]["kind"], "directory")
        self.assertIsNone(row["evidence"]["recordUrl"])
        self.assertNotIn("dutyRate", report["economicInputs"])
        self.assertIn("attributable", report["decision"]["reason"])
        row.update(source=specific, status="sourced")
        self.assertEqual(evidence_for(row,report,{},set())["kind"], "missing")
        doc = {specific: {"url":specific,"title":"Duty schedule line 123","checkedAt":"2026-12-07"}}
        ev = evidence_for(row,report,doc,set())
        self.assertEqual((ev["recordUrl"], ev["recordLocator"], ev["checkedAt"]), (specific,"123","2026-12-07"))

    def test_explicit_zero_keeps_evidence_but_unspecified_freight_stays_unknown(self):
        report = report_for("Product: Towels\nRecord: Insurance waiver Q-17\nInsurance: USD 0")
        self.assertEqual(report["economicInputs"]["insurance"], 0)
        self.assertEqual(report["inputSources"]["insurance"]["evidence"]["recordLocator"], "Insurance waiver Q-17")
        self.assertNotIn("freight", report["economicInputs"])

    def test_equal_numbers_per_box_and_per_unit_cannot_be_substituted(self):
        report = report_for("Product: Towels\nSource: Quote A\nUnit price: USD 10 per box\n\n"
                            "Source: Quote B\nUnit price: USD 10 per unit")
        conflict, = report["evidenceConflicts"]
        self.assertEqual(conflict["field"], "unitPrice")
        self.assertIn("unit", [d["field"] for d in conflict["differences"]])
        self.assertNotIn("unitPrice", report["economicInputs"])

    def test_single_price_per_carton_requires_conversion_to_order_units(self):
        report = report_for("Product: Towels\nSource: Written quote A\nUnit: carton\n"
                            "Pack size: 8 items\nQuantity: 100\nUnit price: USD 24")
        self.assertNotIn("unitPrice", report["economicInputs"])
        self.assertIn("conversion", report["decision"]["reason"])

    def test_conflicting_quote_currencies_withhold_derived_currency_and_fx(self):
        report = report_for("Product: Towels\nSource: Quote A\nUnit price: USD 10\n\n"
                            "Source: Quote B\nUnit price: CNY 10\nFX: 0.14 USD/CNY")
        self.assertTrue({"unitPrice","supplierCurrency","fx"}.isdisjoint(report["economicInputs"]))
        self.assertEqual([r["currency"] for r in report["evidenceConflicts"][0]["records"]], ["USD","CNY"])

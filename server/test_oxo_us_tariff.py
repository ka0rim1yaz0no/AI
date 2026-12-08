import hashlib
import unittest
from unittest.mock import patch

import oxo_us_tariff as tariff


STAMP = "2026-12-08T15:00:00Z"
PRODUCT = "OXO Good Grips Swivel Peeler"
PACKAGE = ("Stainless steel made in Japan, peeler made in China. Swivel Peeler - 20081 / Helen / of Troy / Made in China")
EXTENSION = ("Annex A The Trade Representative has determined to extend all exclusions under heading 9903.88.69 "
             "and U.S. notes 20(vvv)(i), 20(vvv)(ii), 20(vvv)(iii), and 20(vvv)(iv) to subchapter III of chapter 99 "
             "of the HTSUS. The extension is effective on or after 12:01 a.m. eastern time on November 10, 2026, "
             "and before 11:59 p.m. eastern time on January 9, 2027.")
ANNEX = b"reviewed annex bytes"


class OxoTariffEvidence(unittest.TestCase):
    def setUp(self):
        self.report = {"description": PRODUCT, "query": PRODUCT, "investmentContext": {"destination":"USA", "chatDirection":"CN_US"},
                       "economicInputs": {"quantity":1}}
        self.enterContext(patch.object(tariff, "now", return_value=STAMP))
        self.enterContext(patch.object(tariff, "official_text", side_effect=self.pages))
        self.enterContext(patch.object(tariff, "exact_tariff_line", side_effect=self.tariff_line))
        self.enterContext(patch.object(tariff, "ANNEX_DIGEST", hashlib.sha256(ANNEX).hexdigest()))
        self.annex = self.enterContext(patch.object(tariff, "read_public", side_effect=self.data))

    def pages(self, url):
        return [PACKAGE if url==tariff.ARTIFACT else EXTENSION]

    def data(self, url, **_):
        return url, ANNEX if url==tariff.ANNEX else "User-agent: *\nDisallow:\n"

    def tariff_line(self, code):
        lines = {tariff.BASE: ("Other (including parts)", "3.7%"),
                 tariff.STATISTICAL: ("Kitchen and table implements", ""),
                 tariff.EXCLUSION: ("Effective for covered entries through January 9, 2027, articles the product of China, "
                                    "as provided for in U.S. note 20(vvv)", "The duty provided in the applicable subheading")}
        desc, rate = lines[code]
        return {"description":desc, "generalRate":rate, "url":f"https://hts.usitc.gov/line/{code}"}

    def test_current_model_rates_remain_evidence_only(self):
        base, exclusion = tariff.references(self.report)
        self.assertEqual((base["priceRole"], base["value"], base["quantity"]), ("us-base-duty-reference", "3.7%", 1))
        self.assertTrue(base["recordUrl"].endswith(tariff.BASE))
        self.assertEqual(exclusion["priceRole"], "us-section-301-product-exclusion")
        self.assertEqual(exclusion["expiresAt"], "2027-01-09T23:59:00-05:00")
        self.assertTrue(exclusion["recordUrl"].endswith("#page=9"))
        self.assertEqual(exclusion["calculationInputs"][-1]["recordUrl"], tariff.EXTENSION)
        self.assertTrue(all(row["conditional"] and not row["useForCost"] and "amount" not in row for row in (base, exclusion)))

    def test_expired_future_or_changed_exclusion_fails_closed(self):
        future = {**self.report, "query":f"{PRODUCT} entry date 2027-01-11"}
        self.assertEqual(len(tariff.references(future)), 1)
        self.annex.assert_not_called()
        with patch.object(tariff, "now", return_value="2027-01-10T04:59:00Z"):
            self.assertEqual(len(tariff.references(self.report)), 1)
        self.annex.assert_not_called()
        with patch.object(tariff, "ANNEX_DIGEST", "changed"):
            self.assertEqual(len(tariff.references(self.report)), 1)
        with patch.object(tariff, "official_text", side_effect=lambda url: [PACKAGE if url==tariff.ARTIFACT else "Changed extension"]):
            self.assertEqual(len(tariff.references(self.report)), 1)

    def test_rejects_other_variants_destinations_and_conflicting_origins(self):
        other_variants = ("Generic swivel peeler", "OXO Good Grips Pro Swivel Peeler", "OXO 20081 electric peeler")
        for name in other_variants:
            self.assertFalse(tariff.eligible({**self.report, "description":name}))
        different_destination = {**self.report, "investmentContext": {"destination":"China", "chatDirection":"US_CN"}}
        self.assertFalse(tariff.eligible(different_destination))
        other_origin = {**self.report, "query":f"{PRODUCT} manufactured in Taiwan"}
        self.assertFalse(tariff.eligible(other_origin))
        disputed = {**self.report, "productEvidence":{"facts":[{"priceRole":"merchant-declared-origin", "status":"sourced", "value":"Japan"}]}}
        self.assertFalse(tariff.eligible(disputed))

    def test_exact_packaging_origin_required_even_for_base_reference(self):
        with patch.object(tariff, "official_text", return_value=["Generic vegetable peeler"]):
            with self.assertRaisesRegex(tariff.SourceError,"packaging record"):
                tariff.references(self.report)

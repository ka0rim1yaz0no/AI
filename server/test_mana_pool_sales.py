import json
import os
import unittest
from unittest.mock import patch

import mana_pool_sales as mana
from resale_economics import public_resale_basis
from site_products import boundary
from sources import SourceHTTPError


STAMP = "2026-12-08T16:30:00Z"
CARD_ID = "ecc1027a-8c07-44a0-bdde-fa2844cff694"
NEAR_MINT = "2a09121d-8fed-485d-a025-5657261c5b22"
PLAYED = "f071eff4-4966-49e3-939e-5902cc873870"
CARD = {"object": "card", "id": CARD_ID, "name": "Vivi Ornitier", "set": "fin", "collector_number": "248",
        "finishes": ["nonfoil", "foil"]}
IDENTITY = f"{mana.SCRYFALL}/cards/fin/248"
SALES = f"{mana.API}?scryfall_ids={CARD_ID}&languages=EN"


def trade(day="2026-12-06T00:00:00Z", cents=3720, quantity=1):
    return {"created_at": day, "price": cents, "quantity": quantity}


def variant(*records, condition="NM", finish="NF", language="EN", identity=NEAR_MINT):
    return {"product_id": identity, "product_type": "mtg_single", "condition_id": condition,
            "finish_id": finish, "language_id": language, "recent_sales": list(records)}


def catalog(*variants, stamp="2026-12-08T16:02:16Z", **overrides):
    return {"meta": {"as_of": stamp}, "data": [{"scryfall_id": CARD_ID, "name": "Vivi Ornitier", "set_code": "FIN",
                                                "number": "248", "variants": list(variants), **overrides}]}


class ManaPoolSalesTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(mana, "pace"))

    def test_bare_name_reads_card_and_recent_sale_without_mislabeling_market(self):
        records = catalog(variant(trade()), variant(trade(cents=1000), condition="LP", identity=PLAYED))

        def get(url, **kwargs):
            return url, json.dumps(records if url == SALES else CARD)

        with patch.object(mana, "read_public", side_effect=get) as fetch:
            result = mana.lookup_mana_pool_sales("Vivi Ornitier", "CN_US", as_of=STAMP)
        self.assertEqual([call.args[0] for call in fetch.call_args_list],
                         [mana.SCRYFALL + "/cards/named?exact=Vivi+Ornitier", SALES])
        self.assertTrue(all(call.kwargs["redirects"] == 0 for call in fetch.call_args_list))
        row, = result["rows"]
        self.assertEqual((row["amount"], row["currency"], row["quantity"], row["observationDate"]), ("37.20", "USD", 1, "2026-12-06"))
        self.assertEqual((row["recordUrl"], row["marketplace"], row["condition"], row["priceRole"]),
                         (SALES, "mana-pool-us", "Near Mint", "marketplace-completed-sale"))
        self.assertIn("FIN #248", row["conditions"])
        self.assertIn("Near Mint, Non-foil, English where unspecified", row["conditions"])
        self.assertNotIn("country", row)
        self.assertNotIn("transactionId", row)
        self.assertIsNone(public_resale_basis([row], {}, boundary(STAMP)))

    def test_explicit_edition_finish_and_condition_select_only_matching_variant(self):
        requested = "Vivi Ornitier FIN #248 Foil Lightly Played"
        records = catalog(variant(trade()), variant(trade(cents=4200), condition="LP", finish="FO", identity=PLAYED))
        with patch.object(mana, "read_public", side_effect=[(IDENTITY, json.dumps(CARD)), (SALES, json.dumps(records))]):
            row, = mana.lookup_mana_pool_sales(requested, "CN_US", as_of=STAMP)["rows"]
        self.assertTrue(mana.eligible(requested, "CN_US"))
        self.assertEqual((row["amount"], row["condition"], row["marketplaceVariantId"]), ("42.00", "Lightly Played", PLAYED))
        self.assertIn("English where unspecified", row["conditions"])
        self.assertNotIn("bare card name", row["conditions"])

    def test_foil_only_printing_uses_its_published_finish(self):
        card = {**CARD, "finishes": ["foil"]}
        records = catalog(variant(trade(cents=4409), finish="FO"))
        with patch.object(mana, "read_public", side_effect=[(IDENTITY, json.dumps(card)), (SALES, json.dumps(records))]):
            row, = mana.lookup_mana_pool_sales("Vivi Ornitier FIN #248", "CN_US", as_of=STAMP)["rows"]
        self.assertTrue(row["variant"].endswith("Foil"))
        self.assertEqual(row["amount"], "44.09")

    def test_ambiguous_dates_other_printings_and_multi_copy_records_do_not_supply_price(self):
        records = (trade("2026-12-09T00:00:00Z"), trade("2026-10-01T00:00:00Z"), trade(cents=-1), trade(cents=True),
                   trade(quantity=2), trade(quantity=True), trade("2026-12-01T00:00:00"), trade(cents="3720"))
        cases = (catalog(variant(*records)), catalog(variant(trade()), number="361"),
                 catalog(variant(trade()), stamp="2026-12-07T00:00:00Z"), catalog(variant(trade()), variant(trade())))
        for payload in cases:
            with self.subTest(payload=payload), patch.object(mana, "read_public", side_effect=[
                    (IDENTITY, json.dumps(CARD)), (SALES, json.dumps(payload))]):
                self.assertFalse(mana.lookup_mana_pool_sales("Vivi Ornitier FIN #248", "CN_US", as_of=STAMP)["rows"])

    def test_offline_private_prompt_photo_and_wrong_route_do_not_send_queries(self):
        invalid = (("My address and shipping details", "CN_US"), ("Vivi Ornitier", "US_CN"),
                   ({"name": "Vivi Ornitier", "kind": "photo category"}, "CN_US"),
                   ({"name": "Vivi Ornitier", "packQuantity": 4}, "CN_US"))
        with patch.object(mana, "read_public") as fetch:
            for subject, direction in invalid:
                self.assertEqual(mana.lookup_mana_pool_sales(subject, direction, as_of=STAMP), {"rows": [], "attempts": []})
            with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
                self.assertFalse(mana.lookup_mana_pool_sales("Vivi Ornitier", "CN_US", as_of=STAMP)["rows"])
        fetch.assert_not_called()

    def test_block_or_unknown_card_does_not_try_alternate_unauthorized_endpoints(self):
        for code in (404, 403, 429):
            with self.subTest(code=code), patch.object(mana, "read_public", side_effect=SourceHTTPError(code)) as fetch:
                result = mana.lookup_mana_pool_sales("Vivi Ornitier FIN #248", "CN_US", as_of=STAMP)
                self.assertFalse(result["rows"])
                self.assertIn(f"HTTP {code}", result["attempts"][0]["reason"])
                fetch.assert_called_once()

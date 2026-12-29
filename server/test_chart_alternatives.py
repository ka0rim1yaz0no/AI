import os
import time
import unittest
from unittest.mock import patch

import ali_chart_catalog as catalog
import test_chart_exact
from test_chart_exact import ANCHOR, HUB, ITEM, SITEMAP, TITLE, listing, loc


class AlternativeSellers(unittest.TestCase):
    def setUp(self):
        test_chart_exact.ExactChart.setUp(self)
        self.pages[SITEMAP] = loc(ITEM)

    def add(self, i, title, store, price=30, **offer):
        path = f"/products/{title.lower().replace(' ', '-')}-10050012345678{i:02d}-120000000000000{i:02d}"
        self.pages[SITEMAP] += loc(path)
        self.pages[path] = (listing(title, path.rsplit("-", 1)[1], price=price, **offer)
                            .replace(ITEM, path).replace("Keyboard Store", store))
        return path

    def find(self, term="mechanical keyboard", refresh=False, anchors=None):
        return catalog.alternative_sellers(term, [ANCHOR] if anchors is None else anchors,
                                           time.monotonic()+3, refresh)

    def test_alias_and_seller_exclusion_without_checkout_inference(self):
        self.add(2, TITLE, "Keyboard-STORE", 1)
        self.add(3, TITLE, "Other Store", 20)
        self.add(4, TITLE, "OTHER store", 15)
        self.add(5, TITLE, "Quiet Store", 26)
        self.add(6, TITLE, "Old Store", 5, validFrom="2024-01-01")
        self.add(7, TITLE, "Coupon Store", 2, couponCode="BUY")
        self.add(8, "Mechanical Keyboard Keycaps", "Keycap Store", 1)
        rows = self.find()
        self.assertEqual([r["price"] for r in rows], [15, 26])
        self.assertNotIn(catalog.BASE+ITEM, [c.args[0] for c in self.read.call_args_list])
        for row in rows:
            self.assertTrue(row["comparisonOnly"])
            self.assertEqual(row["priceDate"], "2026-04-16")
            self.assertFalse({"shipping", "tax", "duty", "deliveredEstimate", "variant"} & row.keys())

    def test_family_without_suffix_only_and_model_priority(self):
        self.add(2, "Acme AX-35 Soldering Iron", "Family Store", 15)
        self.add(3, "Acme AX-35B Soldering Iron", "Wrong Suffix", 14)
        self.add(4, "Acme AX-35A Soldering Iron Set", "Model Store", 27)
        self.add(5, "Acme AX-35 Replacement Tips", "Parts", 4)
        self.add(6, "Acme AX-350 Soldering Iron", "Different Model", 15)
        self.add(7, "Other AX-35 Soldering Iron", "Different Brand", 8)
        rows = self.find("Acme AX-35A kit")
        self.assertEqual([(r["store"], r["matchScope"]) for r in rows],
                         [("Model Store", "product"), ("Family Store", "family")])

    def test_hub_only_and_refresh_without_reusing_anchor_sku(self):
        self.pages[catalog.ROBOTS] = "User-agent: *\nAllow: /"
        path = self.add(2, TITLE, "Other Store", 19)
        self.pages[HUB] = f'<a href="{path}">{TITLE}</a>'
        self.assertEqual(self.find()[0]["price"], 19)
        self.add(2, TITLE, "Other Store", 24)
        self.assertEqual(self.find(refresh=True)[0]["price"], 24)
        self.assertFalse(self.find(anchors=[dict(ANCHOR, sku=path.rsplit("-", 1)[1])]))

    def test_no_sibling_bundle_or_unrelated_brand_when_query_omits_brand(self):
        self.add(2, "Acme AX-35A-B Soldering Iron", "Model Store")
        self.add(3, "Acme AX-35A-C Soldering Iron", "Sibling Bundle")
        self.add(4, "Another AX-35A-B Soldering Iron", "Unrelated Brand")
        self.add(5, "Acme AX-35 Soldering Iron", "Family Store", 24)
        rows = self.find("AX-35A-B kit", anchors=[dict(ANCHOR, title="Acme AX-35 Soldering Iron")])
        self.assertEqual([r["store"] for r in rows], ["Model Store", "Family Store"])

    def test_offline_and_empty_do_not_fetch(self):
        self.assertFalse(self.find(anchors=[]))
        self.assertFalse(self.find(anchors=[dict(ANCHOR, url="https://wrong.test", globalUrl="")]))
        self.assertFalse(self.find(""))
        with patch.dict(os.environ, AISSISTLY_OFFLINE="1"):
            self.assertFalse(self.find())
        self.read.assert_not_called()

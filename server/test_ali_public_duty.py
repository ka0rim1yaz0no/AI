"""Public SKU identity is a discovery hint. Only the new seller page supplies charges."""
from concurrent.futures import Future
import os
import time
import unittest
from unittest.mock import patch

import ali_reference_prices as prices
from ali_sourcing import classify
import manufacturer_search as search
from test_ali_dispatch import DDP, SELECTED, refs
from test_manufacturer_public import MAKER, NAME, PAGE, PRODUCT, STAMP


GLOBAL, SKU = SELECTED.split("?sku_id=")
REGIONAL = "https://www.aliexpress.us/item/3256801234567890.html"
VARIANT = "Blue / 300 mL"
ROW = dict(url=REGIONAL, globalUrl=GLOBAL, store=MAKER["name"], title=PRODUCT["name"],
           variant=VARIANT, sku=SKU, variantSource="ChartBuy", sourceMethod="ChartBuy",
           comparisonOnly=True, price=7.32, shipping=44, countryShipping=55, salesTax=11,
           duty=88, total=999, dutyIncluded=True, shippingPostalCode="97201")


class PublicDutyTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE="0",
                                     AISSISTLY_SEARXNG_URL="https://search.example"))
        self.previous = self.enterContext(patch.object(prices, "_previous_skus", return_value=[]))
        self.index = self.enterContext(patch.object(search, "indexed_factory_pages", return_value=[]))
        self.read = self.enterContext(patch.object(search, "read_factory_page", return_value=([], [], [])))
        self.tables = self.enterContext(patch("ali_options_discovery.additional_tables", return_value={}))
        self.deadline = time.monotonic() + 6

    def identities(self, *rows, name=NAME, blocked=()):
        return prices._public_delivery_ids({"skuChecks": rows}, name, set(blocked))

    def test_historical_binding_preserves_aliases_but_never_charges_or_address(self):
        self.previous.return_value = [ROW]
        ids = self.identities()
        self.assertEqual(set(ids), {"3256801234567890", "1005041234567890"})
        for number, row in ids.items():
            self.assertEqual(row, dict(listingId=number, store=MAKER["name"],
                url=REGIONAL if number.startswith("3256") else GLOBAL, sourceMethod="Public SKU",
                discoveryOnly=True, comparisonOnly=True, skus=[SKU], options={SKU: VARIANT}))
            self.assertFalse(self.identities(blocked=[number]))
        self.assertFalse(self.identities(dict(ROW, variant="replacement adapter only")))

    def test_model_plug_seller_and_malformed_bindings(self):
        name = "Acme AX-35A-B US plug"
        row = dict(ROW, title="Acme AX-35 Smart Iron", variant="AX-35A-B / US Plug")
        self.assertEqual(len(self.identities(row, name=name)), 2)
        for change in (dict(variant="AX-35A-C / US Plug"), dict(variant="AX-35A-B / EU Plug"),
                       dict(variant="AX-35A-B"), dict(store=""), dict(sku="incorrect"),
                       dict(globalUrl=GLOBAL + "?tracking=1"), dict(url="https://wrong.example")):
            with self.subTest(change=change):
                self.assertFalse(self.identities({**row, **change}, name=name))
        self.assertFalse(self.identities(row, dict(row, store="Another Store"), name=name))
        self.assertFalse(self.identities(row, dict(row, store="Another Store", sku=SKU+"1"), name=name))

    def test_scheduled_pass_and_existing_quote_only_recheck_identifiers(self):
        self.previous.return_value = [ROW]
        for market, source in ((None, {}), (Future(), {"chinaSourcing":{"offers":[{"total":12}]}})):
            batch = prices.more_sellers(source, NAME, market, self.deadline)
            self.assertEqual({r["url"] for r in batch["candidates"]}, {GLOBAL, REGIONAL})
            self.assertEqual(batch["summary"]["publicSkus"], 1)
            self.assertEqual(batch["summary"]["publicSkuStores"], 1)
            self.assertFalse(batch["options"])
        for source in ({"supplierOnly":True}, {"linkChecks":{GLOBAL:{"linkStatus":"blocked"}}}):
            self.assertFalse(prices.more_sellers(source, NAME, None, self.deadline)["candidates"])
        self.tables.assert_not_called()
        self.index.assert_not_called()

    def test_public_sku_wins_over_generic_ad_for_same_listing(self):
        market = Future()
        market.set_result({"items":[]})
        ad = dict(url=REGIONAL, store=MAKER["name"], price=0.10, comparisonOnly=True,
                  sourceMethod="OneFindMe", listingId="3256801234567890")
        batch = prices.more_sellers({"skuChecks":[ROW], "marketListings":[ad]}, NAME, market, self.deadline)
        self.assertEqual({r["url"] for r in batch["candidates"]}, {GLOBAL, REGIONAL})
        for row in batch["candidates"]:
            self.assertEqual(row["sourceMethod"], "Public SKU")
            self.assertNotIn("price", row)

    def test_incomplete_or_ambiguous_binding_never_runs_public_search(self):
        card = self.identities(ROW)["1005041234567890"]
        for changes in (dict(options={}), dict(options={SKU+"1": VARIANT}), dict(options={SKU:" "}),
                        dict(skus=[]), dict(discoveryOnly=False), dict(store=""), dict(url=REGIONAL)):
            with self.subTest(changes=changes):
                found, stats = search.linked_ali_pages(NAME, [{**card, **changes}], self.deadline)
                self.assertFalse(found)
                self.assertEqual(stats["itemIdsSearched"], 0)
        self.index.assert_not_called()
        self.read.assert_not_called()

    def test_exact_declaration_only_and_destination_specific_total(self):
        cards = list(self.identities(ROW).values())
        self.index.return_value = [{"url":PAGE}]
        for item in (GLOBAL, REGIONAL):
            selected = item + "?sku_id=" + SKU
            valid, = refs(DDP, offer_changes={"url":selected})
            bad = [dict(valid, url=item), dict(valid, url=selected+"1"),
                   dict(valid, url=selected+"&promo=1"), dict(valid, manufacturer="Wrong seller"),
                   dict(valid, url=selected.replace("7890.html", "7891.html")),
                   dict(valid, selectedVariant="Red / 500 mL")]
            self.read.return_value = ([], [], [*bad, valid])
            found, stats = search.linked_ali_pages(NAME, cards, self.deadline)
            matched, = found
            self.assertEqual(matched["url"], selected)
            self.assertEqual(matched["selectedVariant"], VARIANT)
            self.assertEqual(stats["itemIdsSearched"], 2)
            self.assertEqual(stats["sellerLeads"],[{"store":ROW["store"],"option":VARIANT,
                                                    "url":REGIONAL+"?sku_id="+SKU}])
            offer, = classify({}, found, "97201", 500, STAMP)["offers"]
            self.assertEqual(offer["total"], 937.5)
            self.assertEqual((offer["sku"], offer["variant"]), (SKU, VARIANT))
            self.assertTrue(offer["dutyIncluded"])
            self.assertFalse(classify({}, found, "97202", 500, STAMP)["offers"])
            self.assertFalse(classify({}, found, "97201", 1, STAMP)["offers"])

    def test_sku_and_terms_fallback_do_not_disclose_buyer_or_merchant(self):
        cards = list(self.identities(ROW).values())
        valid, = refs(DDP, offer_changes={"url":SELECTED})
        self.read.return_value = ([], [], [valid])
        for key in (SKU, "DDP"):
            with self.subTest(key=key):
                self.index.reset_mock()
                self.index.side_effect = lambda *a, **kw: [{"url":PAGE}] if key in kw["catalog_terms"] else []
                found, stats = search.linked_ali_pages(NAME, cards, self.deadline)
                matched, = found
                self.assertEqual(matched["selectedVariant"], VARIANT)
                self.assertEqual(stats["skuIdsSearched"], 1)
                terms = [call.kwargs["catalog_terms"] for call in self.index.call_args_list]
                self.assertTrue(any(SKU in text for text in terms))
                for private in (MAKER["name"], "97201", VARIANT):
                    self.assertNotIn(private, " ".join(terms))

    def test_public_listing_ids_have_an_independent_timeout_fallback(self):
        cards=list(self.identities(ROW).values())
        def lookup(*args,**kwargs):
            if kwargs.get("catalog_index")=="bing,yahoo":
                return []
            return None
        self.index.side_effect=lookup
        _,stats=search.linked_ali_pages(NAME,cards,self.deadline)
        self.assertEqual(stats["itemBatchesRetried"],1)
        self.assertEqual(stats["itemSearchesCompleted"],1)
        self.assertNotIn("itemIdsIncomplete",stats)
        first,retry=self.index.call_args_list[:2]
        self.assertEqual(first.kwargs["catalog_terms"],retry.kwargs["catalog_terms"])
        self.assertTrue(retry.kwargs["identity_only"])
        self.index.side_effect=None
        self.index.return_value=None
        _,stats=search.linked_ali_pages(NAME,cards,self.deadline)
        self.assertEqual(stats["itemIdsIncomplete"],2)
        self.assertEqual(stats["skuIdsIncomplete"],1)

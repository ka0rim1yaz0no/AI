"""Name-only discovery must not use a family price for an exact configuration."""
import json
import os
import time
import unittest
from unittest.mock import patch

import ali_chart_catalog as catalog
import test_chart_exact
from test_chart_exact import ANCHOR, HUB, ITEM, SITEMAP, TITLE, loc, tracked


class AutoChart(unittest.TestCase):
    def setUp(self):
        test_chart_exact.ExactChart.setUp(self)
        self.pages[SITEMAP] = ""
        self.pages[HUB] = ""

    def add(self, i, title="Acme AX-35 Soldering Iron Kit", *, variant=None, label=None):
        sku = f"120000000000000{i:02d}"
        path = f"/products/{title.lower().replace(' ', '-')}-10050012345678{i:02d}-{sku}"
        self.pages[SITEMAP] += loc(path)
        body = tracked().replace(ITEM, path).replace(ANCHOR["sku"], sku).replace(TITLE, title)
        if variant is not None:
            prop = {"@type":"PropertyValue", "name":"Selected option", "value":variant}
            body = body.replace('"offers":', '"additionalProperty":' + json.dumps([prop])+', "offers":')
        if label:
            body += f"<p>SKU {sku} · Selected variant: {label}</p>"
        self.pages[path] = body
        return path

    def lookup(self, term="Acme AX-35A-B", family=False, **kwargs):
        find = catalog.lookup_regular_candidates if family else catalog.lookup_regular
        return find(term,time.monotonic()+3,**kwargs)

    def test_name_only_exact_structured_label_and_visible_sku_option(self):
        self.add(2, variant="AX-35A-B")
        self.add(3, label="AX-35A-B")
        self.add(4, variant="AX-35A-C")
        self.add(5, variant="AX-35A-B", label="AX-35A-C")
        self.add(6, "Else AX-35 Soldering Iron", variant="AX-35A-B")
        self.add(7, "Acme AX-35 Replacement Tips", variant="AX-35A-B")
        result = self.lookup()
        self.assertEqual([r["sku"][-2:] for r in result],["02","03"])
        for row in result:
            self.assertEqual(row["variant"],"AX-35A-B")
            self.assertTrue(row["comparisonOnly"] and row["trackedRegular"])
            self.assertEqual(row["url"],row["globalUrl"])
            self.assertEqual(row["countryShipping"],0)
            self.assertFalse({"total","shipping","duty","tax","_tracked","_option"} & row.keys())
        self.assertFalse(self.lookup(family=True))

    def test_standalone_seller_badges_identify_shop_only(self):
        stores = [("FNIRSI Online Store", "Verified Marketplace Seller"),
                  ("Shenzhen xin embellish of tools co., LTD Store", "Verified Marketplace Seller"),
                  ("FNIRSI Online Store", "Check Recent Photo Reviews")]
        path = self.add(2, variant="AX-35A-B")
        offer = "<script" + self.pages[path].split("<script", 1)[1]
        for store, badge in stores:
            with self.subTest(store=store, badge=badge):
                header = f"<div>{store} · {badge}</div>"
                self.pages[path] = header + offer
                row, = self.lookup(refresh=True)
                self.assertEqual(row["store"], store)
                self.assertTrue(row["comparisonOnly"])
                self.assertFalse({"sellerCountry","dutyIncluded","manufacturer","total"} & row.keys())
        for header in (header + "<div>Other Store · Verified Marketplace Seller</div>",
                       "<div>Related Products</div>" + header,
                       "<div>Example Store · Check Recent Photo Reviews with coupon</div>"):
            self.pages[path] = header + offer
            self.assertFalse(self.lookup(refresh=True))

    def test_sibling_skus_do_not_crowd_out_independent_listing(self):
        for i in range(2, 16):
            path = self.add(i, variant="AX-35A-C")
            sibling = path.replace(f"10050012345678{i:02d}", "1005001234567801")
            self.pages[SITEMAP] = self.pages[SITEMAP].replace(path, sibling)
            self.pages[sibling] = self.pages.pop(path).replace(path, sibling)
        self.add(16, variant="AX-35A-B")
        row, = self.lookup()
        self.assertEqual(row["listingId"], "1005001234567816")
        reads = [c for c in self.read.call_args_list if "/products/" in c.args[0]]
        self.assertEqual(len(reads), 12)

    def test_cold_anchor_has_separate_budget_from_name_discovery(self):
        self.add(2, variant="AX-35A-B")
        with patch.object(catalog, "lookup_skus", return_value=[]) as reopen, \
             patch.object(catalog, "_seller_paths", wraps=catalog._seller_paths) as discover:
            row, = self.lookup(options=[ANCHOR])
        self.assertEqual(row["sku"][-2:], "02")
        self.assertLess(reopen.call_args.args[1], discover.call_args.args[3])

    def test_family_only_even_when_title_names_the_model(self):
        path=self.add(2,"Acme AX-35A-B Soldering Iron Kit")
        self.add(3,"Acme AX-35A-C Soldering Iron Kit")
        self.add(4,"Acme AX-35B Soldering Iron Kit")
        self.assertFalse(self.lookup())
        calls = self.read.call_count
        row, = self.lookup(family=True)
        self.assertEqual(calls,self.read.call_count)
        self.assertEqual(row["referenceUrl"],catalog.BASE+path)
        self.assertEqual(row["matchScope"],"family")
        self.assertNotIn("variant",row)
        self.assertNotIn("_tracked",row)

    def test_regular_leads_never_supply_kit_prices_or_costs(self):
        from ali_reference_prices import _regular_options
        self.add(2, "Acme AX-35A-B Soldering Iron Kit")
        result = _regular_options("Acme AX-35A-B",time.monotonic()+5,False,[])
        self.assertEqual(result["skuChecks"],[])
        self.assertEqual(result["regularLeads"][0]["matchScope"],"family")
        self.assertNotIn("variant",result["regularLeads"][0])
        self.assertTrue(result["regularLeads"][0]["trackedRegular"])

    def test_price_free_crosswalk_matches_only_same_sku_listing_and_store(self):
        self.pages[SITEMAP]=loc(ITEM)
        self.pages[ITEM]=tracked()
        mapping={k:ANCHOR[k] for k in ("globalUrl","url","variant","sku","store","title")}
        row, = self.lookup("mechanical keyboard",options=[mapping])
        self.assertEqual((row["variant"],row["url"],row["price"]),("Red US",ANCHOR["url"],24.95))
        self.assertFalse(self.lookup("mechanical keyboard",options=[mapping],family=True))
        for field in ("store","title","sku","globalUrl"):
            self.assertFalse(self.lookup("mechanical keyboard",options=[dict(mapping,**{field:"Other"})]))
        self.assertFalse(self.lookup("Acme AX-35A-B",options=[mapping]))

    def test_no_welcome_price_or_sale_after_refresh(self):
        path=self.add(2,variant="AX-35A-B")
        self.assertTrue(self.lookup())
        self.pages[path]=self.pages[path].replace("Regular returning-member price","Welcome Deal")
        self.assertFalse(self.lookup(refresh=True))
        self.assertFalse(self.lookup(family=True))

    def test_bounded_reads_and_local_hints_never_requested_as_urls(self):
        for i in range(2,22):
            self.add(i)
        rows = self.lookup(family=True, listing_ids=("https://invalid.example/", "1005001234567820"))
        self.assertEqual(len(rows),12)
        self.assertIn("1005001234567820",{r["listingId"] for r in rows})
        self.assertTrue(all(c.args[0].startswith(catalog.BASE+"/") for c in self.read.call_args_list))

    def test_disallowed_paused_or_offline_never_reads_items(self):
        with patch.dict(os.environ,AISSISTLY_OFFLINE="1"):
            self.assertFalse(self.lookup())
        self.assertFalse(self.lookup(""))
        self.assertFalse(catalog.lookup_regular("Acme AX-35A-B",time.monotonic()-1))
        with patch.object(catalog,"_PAUSED_UNTIL",time.monotonic()+20):
            self.assertFalse(self.lookup())
        self.read.assert_not_called()
        self.pages[catalog.ROBOTS]="User-agent: *\nDisallow: /products/"
        self.add(2, variant="AX-35A-B")
        self.assertFalse(self.lookup())
        self.assertEqual(self.read.call_count,1)

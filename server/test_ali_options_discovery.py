import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import ali_options_discovery as catalog
from sources import SourceHTTPError


MAP = catalog.BASE + "/sitemap-lab-devices-products.xml"
ITEM = catalog.BASE + "/lab-devices/sample-kt-03-instrument-station-3256801234567890/"
TABLE = "<table><tr><td>KT-03A</td></tr></table>"


class OptionIndex(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE="0"))
        self.enterContext(patch.object(catalog, "_RESUME", 0))
        self.enterContext(patch.object(catalog, "_CACHE", catalog.OrderedDict()))
        self.enterContext(patch.object(catalog, "pace"))
        self.pages = {
            catalog._ROBOTS: f"User-agent: *\nAllow: /\nSitemap: {catalog._INDEX}",
            catalog._INDEX: f"<loc>{MAP}</loc><loc>https://example.org/sitemap-other-products.xml</loc>",
            MAP: (f"<loc>{ITEM}</loc><loc>{ITEM}?redirect=x</loc><loc>{ITEM.replace('kt-03', 'kt-04')}</loc>"
                  f"<loc>{ITEM.replace('kt-03', 'kt-03b')}</loc><loc>{ITEM.replace('lab-devices', 'other')}</loc>"),
            ITEM: TABLE,
        }
        def fetch(url, **kwargs):
            self.assertEqual(kwargs["redirects"], 0)
            return url, self.pages[url]
        self.read = self.enterContext(patch.object(catalog, "read_public", side_effect=fetch))

    def test_family_is_a_lead_with_no_claim_about_price_or_variant(self):
        deadline = time.monotonic()+5
        self.assertEqual(catalog.search_catalog("Sample KT-03A kit", deadline), [ITEM])
        self.assertEqual(catalog.search_catalog("Sample KT-03A kit 100W US 6 tips", deadline), [ITEM])
        self.assertEqual(catalog.read_item(ITEM, deadline), TABLE)
        self.assertEqual(catalog.read_item(ITEM, deadline), TABLE)
        self.assertEqual(len(self.read.call_args_list), 4)
        self.assertEqual({c.args[0] for c in self.read.call_args_list}, set(self.pages))
        self.pages[ITEM] = "updated"
        self.assertEqual(catalog.read_item(ITEM, deadline, refresh=True), "updated")

    def test_other_products_and_shared_index(self):
        cups = catalog.BASE + "/lab-devices/glass-measuring-cup-1005001234567890/"
        self.pages[MAP] += f"<loc>{cups}</loc>"
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda query: catalog.search_catalog(query, time.monotonic()+4),
                                    ["Sample KT-03A kit", "measuring cups", "Sample KT-04B bundle"]))
        self.assertEqual(results, [[ITEM], [cups], [ITEM.replace('kt-03', 'kt-04')]])
        self.assertEqual(self.read.call_count, 3)

    def test_batched_tables_share_rules_and_preserve_distinct_item_order(self):
        ids = [str(3256801234500000+i) for i in range(10)]
        urls = [ITEM.replace("3256801234567890",number) for number in ids]
        self.pages.update({url:TABLE for url in urls})
        alias = urls[0].replace("station","duplicate")
        bad = [None, ITEM+"?q=bad", ITEM.replace("melovo.shop","melovo.shop.example")]
        deadline = time.monotonic()+5
        for _ in range(2):
            result = catalog.read_items([*bad,urls[0],alias,*urls],deadline)
            self.assertEqual(list(result),urls[:8])
        self.assertEqual(self.read.call_count,9)
        self.assertEqual({call.args[0] for call in self.read.call_args_list},{catalog._ROBOTS,*urls[:8]})

    def test_bundle_suffix_can_be_indexed_under_family_but_never_a_sibling_revision(self):
        next_id = ITEM.replace("3256801234567890","3256801234567891")
        revision = next_id.replace("kt-03","kt-03a")
        self.pages[MAP] += f"<loc>{revision}</loc>"
        self.assertEqual(catalog.search_catalog("Sample KT-03A-B US plug",time.monotonic()+5),[revision,ITEM])

    def test_duplicate_category_slugs_do_not_crowd_out_more_sellers(self):
        duplicate = ITEM.replace("station", "device")
        other = ITEM.replace("3256801234567890","3256801234567891")
        self.pages[MAP] = f"<loc>{duplicate}</loc><loc>{ITEM}</loc><loc>{other}</loc>"
        records = catalog.search_catalog("Sample KT-03A-B kit",time.monotonic()+5,limit=2)
        self.assertEqual(len(records),2)
        self.assertIn(other,records)
        self.assertEqual(catalog.search_catalog("Sample KT-03A-B",time.monotonic()+5,limit=0),[])

    def test_extra_tables_prioritize_unseen_sellers_and_share_bounded_reads(self):
        ids = [str(3256801234500000+i) for i in range(12)]
        urls = [ITEM.replace("3256801234567890",number) for number in ids]
        self.pages[MAP] = "".join(f"<loc>{url}</loc>" for url in urls)
        self.pages.update({url:TABLE for url in urls})
        deadline = time.monotonic()+5
        kwargs = {"preferred":ids[::-1],"excluded":set(ids[:4])|{ids[-1]}}
        for _ in range(2):
            extra = catalog.additional_tables("Sample KT-03A",deadline,**kwargs)
            self.assertEqual(set(extra),set(urls[5:11]))
            self.assertTrue(all(body==TABLE for body in extra.values()))
        self.assertEqual(self.read.call_count,9)

    def test_extra_tables_honor_denials_and_robot_rules_even_for_preferred_items(self):
        deadline = time.monotonic()+5
        self.pages[catalog._ROBOTS] += "\nDisallow: /lab-devices/"
        self.assertFalse(catalog.additional_tables("Sample KT-03",deadline,preferred=["3256801234567890"]))
        self.assertEqual(self.read.call_count,3)
        catalog._CACHE.clear()
        self.read.side_effect = SourceHTTPError(403)
        self.assertFalse(catalog.additional_tables("Sample KT-03",deadline))
        self.assertFalse(catalog.additional_tables("Sample KT-03",deadline))
        self.assertEqual(self.read.call_count,4)

    def test_offline_invalid_and_out_of_time(self):
        deadline = time.monotonic()+3
        with patch.dict(os.environ, AISSISTLY_OFFLINE="1"):
            self.assertEqual(catalog.search_catalog("Sample", deadline), [])
            self.assertEqual(catalog.read_item(ITEM, deadline), "")
        self.assertEqual(catalog.search_catalog("Sample", 0), [])
        for bad in (ITEM+"?a", ITEM.replace("melovo.shop", "melovo.shop.evil"), ITEM+"/../", None):
            self.assertEqual(catalog.read_item(bad, deadline), "")
        self.read.assert_not_called()

    def test_respects_robots_and_backoff(self):
        self.pages[catalog._ROBOTS] += "\nDisallow: /lab-devices/"
        deadline = time.monotonic()+3
        self.assertFalse(catalog.search_catalog("Sample", deadline))
        self.assertFalse(catalog.read_item(ITEM, deadline))
        self.assertEqual(self.read.call_count, 3)
        catalog._CACHE.clear()
        self.read.side_effect = SourceHTTPError(429, "120")
        self.assertFalse(catalog.search_catalog("Sample", deadline))
        self.assertFalse(catalog.search_catalog("Sample", deadline))
        self.assertEqual(self.read.call_count, 4)

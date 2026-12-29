import os
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import ali_dip_catalog as catalog
from sources import SourceHTTPError


PRODUCT = "Example VG-805 kit"
TITLE = "Example VG-805 Driver Kit"
ID = "1005000000000001"
SECOND = "1005000000000002"
Q = catalog.BASE+"/search?q=Example%20VG-805%20kit"


def card(item=ID, name=TITLE, price="26.89", classes="card ali", attrs=""):
    return (f'<a class="{classes}" href="/product/test-i{item}" {attrs}>'
            '<span class="loja ali">AliExpress</span>'
            f'<p class="title">{name}</p><span class="price">\u0024{price}</span>'
            '<div class="shop">Example Shop</div><span title="sold">250 sold</span></a>')


class DipDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))
        for key, value in (("_CACHE",catalog.OrderedDict()), ("_WINDOW",catalog.deque()), ("_PAUSE",0.)):
            self.enterContext(patch.object(catalog,key,value))
        self.enterContext(patch.object(catalog,"pace"))
        self.pages = {catalog.POLICY:"User-agent: *\nAllow: /\nDisallow: /go/",
                      Q:'<meta name="robots" content="noindex, follow">'+card()}
        def read(url, **options):
            self.assertEqual(options["redirects"],0)
            self.assertTrue(url==catalog.POLICY or url.startswith(catalog.BASE+"/search?q="))
            self.assertLessEqual(options["limit"],800_000)
            return url, self.pages.get(url,"<p>End of list</p>")
        self.read = self.enterContext(patch.object(catalog,"read_public",side_effect=read))

    def search(self, name=PRODUCT, refresh=False):
        return catalog.search_catalog(name,time.monotonic()+6,refresh)

    def test_public_form_ids_only_distinct_sorted_and_cached(self):
        self.pages[Q] += card(SECOND,price="12.88") + card(ID)
        self.assertEqual(self.search(),[SECOND,ID])
        self.pages[Q] = card()
        self.assertEqual(self.search(),[SECOND,ID])
        self.assertEqual(self.search(refresh=True),[ID])
        self.assertEqual([call.args[0] for call in self.read.call_args_list],[catalog.POLICY,Q,Q])
        self.assertNotIn(PRODUCT.lower(),str(catalog._CACHE).lower())

    def test_no_insertion_tools_multi_pack_promotions_or_different_models(self):
        self.pages[Q] = "".join(card(name=title) for title in [
            "Example VG-805 nut insert kit","Example VG-805 driver kit, app exclusive",
            "Example VG-805 driver kit 6/4/2 set","Example VG-806 driver kit"])
        self.assertEqual(self.search(),[])
        self.assertEqual(self.read.call_count,3)
        self.pages[Q.removesuffix("%20kit")] = card(SECOND) + card(name="Example VG-805")
        self.assertEqual(self.search(refresh=True),[SECOND])

    def test_excludes_other_merchants_and_unsafe_links(self):
        self.pages[Q] = (card(classes="card dhgate") + card(attrs='rel="nofollow"')
                         + card(item=ID+"?price=3") + '<script>'+card()+'</script>'
                         + card().replace('href="/product','href="https://example.test/product'))
        self.assertEqual(self.search(),[])
        self.pages[Q] = card()+'<meta name="robots" content="nofollow">'
        self.assertFalse(self.search(refresh=True))

    def test_robots_pause_and_cap(self):
        self.pages[catalog.POLICY] += "\nDisallow: /search"
        self.assertFalse(self.search())
        self.assertEqual(self.read.call_count,1)
        catalog._CACHE.clear()
        self.read.side_effect=SourceHTTPError(429,"120")
        self.assertFalse(self.search())
        self.assertGreaterEqual(catalog._PAUSE,time.monotonic()+115)
        catalog._CACHE.clear()
        self.assertFalse(self.search())
        catalog._CACHE.clear()
        catalog._PAUSE=0
        catalog._WINDOW.extend([time.monotonic()]*15)
        self.assertFalse(self.search())
        self.assertEqual(self.read.call_count,2)

    def test_offline_expired_or_private_terms_stay_local(self):
        for value in ("find this product","my address","test@example.com","https://example.org",
                      "client VG-805", "VG-805 delivery 123 Main Street", "VG-805 for $100"):
            self.assertFalse(self.search(value))
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            self.assertFalse(self.search())
        self.assertFalse(catalog.search_catalog(PRODUCT,time.monotonic()-1))
        self.read.assert_not_called()

    def test_packing_cubes_do_not_become_an_advertised_handbag(self):
        self.pages[catalog.BASE+"/search?q=packing%20cubes"] = (
            card(name="Korean Foldable Square Airplane The Tote Bag Waterproof Handbag Packing Cubes For Travel")
            + card(SECOND,"Mesh Compression Packing Cubes for Travel"))
        self.assertEqual(self.search("packing cubes"),[SECOND])

    def test_identical_requests_share_public_index(self):
        ready = threading.Barrier(3)
        def query(_):
            ready.wait(2)
            return self.search()
        with ThreadPoolExecutor(max_workers=3) as pool:
            self.assertEqual(list(pool.map(query,range(3))),[[ID]]*3)
        self.assertEqual(self.read.call_count,2)

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import manufacturer_search as search
from test_manufacturer_public import PAGE, NAME


class CatalogRecovery(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.path=Path(folder)/"evidence.sqlite"
        self.enterContext(patch("ali_reference_prices._IDENTITY_DB",self.path))
        self.enterContext(patch.object(search,"CACHE",search.OrderedDict()))
        self.enterContext(patch.dict(os.environ,AISSISTLY_SEARXNG_URL="http://localhost",AISSISTLY_OFFLINE="0"))
        self.index=self.enterContext(patch.object(search,"indexed_factory_pages",return_value=[
            {"url":PAGE,"title":"Ceramic mugs factory"}]))
        self.read=self.enterContext(patch.object(search,"read_factory_page",return_value=([],[],[])))

    def lookup(self,term=NAME,**changes):
        return search.search_alternatives(term,refresh=True,**{"postal_code":"97201",**changes})

    def test_outage_reopens_page_for_current_order_without_reusing_previous_evidence(self):
        self.read.return_value=([],[],[{"url":"https://www.aliexpress.us/item/1234567890123456.html",
                                        "price":778.99}])
        data=self.lookup()
        self.assertEqual(data["priorPagesAttempted"],0)
        self.assertTrue(data["aliexpressReferences"])
        self.index.return_value=None
        self.read.return_value=([],[],[])
        current=self.lookup(postal_code="10001",quantity=4)
        self.assertEqual((current["searchesCompleted"],current["priorPagesAttempted"]),(0,1))
        self.assertEqual(self.read.call_count,2)
        self.assertNotIn("aliexpressReferences",current)
        self.assertEqual(current["delivery"]["postalCode"],"10001")
        self.assertFalse(current["delivery"]["matches"])
        self.assertEqual(self.lookup("tea spoons")["priorPagesAttempted"],0)
        self.assertEqual(self.read.call_count,2)
        with closing(sqlite3.connect(self.path)) as db:
            values=db.execute("SELECT * FROM catalog_discovery").fetchall()
        self.assertEqual(len(values),1)
        key,url,stamp=values[0]
        self.assertEqual((len(key),url),(32,PAGE))
        self.assertIsInstance(stamp,int)

    def test_old_links_and_restricted_or_private_urls_cannot_be_reopened(self):
        with patch.object(search.time,"time",return_value=100000):
            search._catalog_history(NAME,[PAGE, PAGE+"?key=value","https://www.alibaba.com/products/mug",
                                           "http://localhost/path","https://www.amazon.com/products/a"])
        with patch.object(search.time,"time",return_value=180000):
            self.assertEqual(search._catalog_history(NAME,[]),[PAGE])
        with patch.object(search.time,"time",return_value=186401):
            self.assertEqual(search._catalog_history(NAME,[]),[])

    def test_fresh_candidates_keep_priority_and_recovery_respects_page_budget(self):
        search._catalog_history(NAME,[f"https://known{i}.example/products/mug" for i in range(8)])
        self.index.return_value=[{"url":f"https://other{i}.example/products/mug","title":"Mug"} for i in range(5)]
        data=self.lookup()
        self.assertEqual((data["pagesAttempted"],data["priorPagesAttempted"]),(8,3))
        self.assertEqual(len({call.args[1] for call in self.read.call_args_list}),8)
        with patch.dict(os.environ,AISSISTLY_OFFLINE="1"):
            self.lookup()
        self.assertEqual(self.read.call_count,8)

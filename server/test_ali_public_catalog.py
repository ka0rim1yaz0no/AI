import json
import os
import threading
import time
import unittest
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import ali_public_catalog as catalog
from sources import SourceHTTPError


KEYBOARD = catalog._HOME + "/item/3256801234567890/wired-mechanical-keyboard/"
PACKING = catalog._HOME + "/item/1005001234567890/packing-cubes/"
TODAY = datetime.now(timezone.utc).date()


def entry(url, age=0):
    return f"<url><loc>{url}</loc><lastmod>{TODAY-timedelta(days=age)}</lastmod></url>"


def product(url, title="Wired Mechanical Keyboard", price="9.95", currency="USD"):
    row = {"@type":"Product","name":title,"url":url,"offers":{"@type":"Offer",
           "availability":"https://schema.org/InStock","priceCurrency":currency,"price":price,
           "url":catalog._HOME+"/ir/e/promotion"}}
    return (f'<link rel="canonical" href="{url}"><h1>{title}</h1>'
            f'<script type="application/ld+json">{json.dumps(row)}</script>'
            '<table><tr><th>Sold on</th><td>AliExpress</td></tr>'
            '<tr><th>Price</th><td>$' + price + '</td></tr></table>')


class PublicCatalog(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}))
        for key,value in [("_INDEX",None),("_RESUME",0),("_PAGES",OrderedDict())]:
            self.enterContext(patch.object(catalog,key,value))
        self.enterContext(patch.object(catalog,"pace"))
        self.pages = {
            catalog._ROBOTS:"User-agent: *\nDisallow: /ir/\nSitemap: "+catalog._MAP,
            catalog._MAP:"<urlset>"+entry(KEYBOARD)+entry(PACKING,14)+"</urlset>",
            KEYBOARD:product(KEYBOARD),
            PACKING:product(PACKING,"Packing Cubes"),
        }
        self.seen = []

        def read(url, *, redirects, until, limit):
            self.assertEqual(redirects,0)
            self.assertGreater(until,time.monotonic())
            self.assertLessEqual(limit,8_000_000)
            self.assertIn(url,self.pages)
            self.seen.append(url)
            if isinstance(self.pages[url],Exception):
                raise self.pages[url]
            return url,self.pages[url]

        self.enterContext(patch.object(catalog,"read_public",side_effect=read))

    def search(self,query="mechanical keyboards",refresh=False):
        return catalog.search_catalog(query,time.monotonic()+3,refresh)

    def test_reference_only_and_reuse(self):
        duplicate = "<table><tr><th>Price</th><td>$9.95</td></tr></table>"
        self.pages[KEYBOARD]+=duplicate
        row, = self.search()
        self.assertEqual(row, {"title":"Wired Mechanical Keyboard","price":9.95,"currency":"USD",
                               "listingId":"3256801234567890","url":"https://www.aliexpress.com/item/3256801234567890.html",
                               "referenceUrl":KEYBOARD,"checkedAt":row["checkedAt"],"sourceMethod":"Kubabu",
                               "pageDate":TODAY.isoformat()})
        self.assertEqual(self.search(),[row])
        self.assertEqual(self.seen,[catalog._ROBOTS,catalog._MAP,KEYBOARD])
        self.assertEqual(self.search("packing cubes")[0]["pageDate"],str(TODAY-timedelta(days=14)))
        self.pages[KEYBOARD]=product(KEYBOARD,price="11.00")
        self.assertEqual(self.search(refresh=True)[0]["price"],11)

    def test_skip_old_future_accessory_and_external_pages(self):
        self.pages[catalog._MAP]="<urlset>"+"".join([
            entry(KEYBOARD,15), entry(KEYBOARD.replace("325680","325681"),-1),
            entry(KEYBOARD.replace("325680","325682").rstrip("/")+"-keycaps/"),
            entry(KEYBOARD.replace("kubabu.com","kubabu.com.example")),
            entry(KEYBOARD.replace("/item/","/ir/")),entry(KEYBOARD+"?a=b")
        ])+"</urlset>"
        self.assertFalse(self.search())
        self.assertEqual(self.seen,[catalog._ROBOTS,catalog._MAP])

    def test_activity_comes_only_from_the_named_product_table(self):
        row='<tr><th>Orders</th><td>1,320</td></tr><tr><th>Rating</th><td>★ 4.9</td></tr>'
        extra='<table><tr><th>Orders</th><td>700</td></tr></table>'
        self.pages[KEYBOARD]=product(KEYBOARD).replace("</table>",row+"</table>")+extra
        result,=self.search()
        self.assertEqual(result["reportedOrders"],1320)
        self.assertEqual(result["reportedRating"],4.9)
        for fact in [row+row,row.replace("1,320","1.3k+").replace("4.9","8"),""]:
            self.pages[KEYBOARD]=product(KEYBOARD).replace("</table>",fact+"</table>")+extra
            result,=self.search(refresh=True)
            self.assertNotIn("reportedOrders",result)
            self.assertNotIn("reportedRating",result)

    def test_same_record_required_ignore_redirects_and_price_conflicts(self):
        for html in [product(PACKING),product(KEYBOARD,currency="CAD"),product(KEYBOARD,price="0"),
                     product(KEYBOARD,title="Mechanical keyboard tester"),product(KEYBOARD,title="Packing Cubes"),
                     product(KEYBOARD).replace("$9.95","$3.00"), product(KEYBOARD).replace("AliExpress","Other"),
                     product(KEYBOARD).replace("InStock","SoldOut"),product(KEYBOARD)+product(KEYBOARD),
                     product(KEYBOARD).replace("rel=\"canonical\"","rel=\"related\"")]:
            self.pages[KEYBOARD]=html
            self.assertFalse(self.search(refresh=True),html[:100])

    def test_respect_offline_deadline_and_robots(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"yes"}):
            self.assertFalse(self.search())
        self.assertFalse(catalog.search_catalog("mechanical keyboards",time.monotonic()-1))
        self.assertFalse(self.seen)
        self.pages[catalog._ROBOTS]+="\nDisallow: /item/"
        self.assertFalse(self.search())
        self.assertNotIn(KEYBOARD,self.seen)

    def test_stop_after_rate_limit_even_on_refresh(self):
        self.pages[KEYBOARD]=SourceHTTPError(429,"600")
        self.assertFalse(self.search())
        self.assertFalse(self.search("packing cubes",True))
        self.assertNotIn(PACKING,self.seen)

    def test_rank_after_checking_more_than_the_first_five_prices(self):
        links = [KEYBOARD.replace("325680",str(325680+i)) for i in range(13)]
        for i,url in enumerate(links):
            self.pages[url] = product(url,price=str(15-i))
        self.pages[catalog._MAP]="<urlset>"+"".join(entry(u) for u in links)+"</urlset>"
        self.assertEqual([r["price"] for r in self.search()],[4,5,6,7,8])
        self.assertNotIn(links[-1],self.seen)

    def test_reject_html_challenge_instead_of_robots(self):
        self.pages[catalog._ROBOTS]="<html>"+self.pages[catalog._ROBOTS]+"</html>"
        self.assertFalse(self.search())
        self.assertEqual(self.seen,[catalog._ROBOTS])

    def test_related_card_price_changes_queue_only(self):
        links = [KEYBOARD.replace("325680", str(325680+i)) for i in range(14)]
        for url in links:
            self.pages[url] = product(url, price="15.00")
        self.pages[catalog._MAP] = "<urlset>"+"".join(entry(url) for url in links)+"</urlset>"
        target = links[-1]
        self.pages[target] = product(target, price="4.95")
        hint = '<a href="'+target.removeprefix(catalog._HOME)+'">Keyboard $0.50</a>'
        for url in links[:2]:
            self.pages[url] += hint
        self.assertEqual(self.search()[0]["price"], 4.95)
        self.assertIn(target, self.seen)
        self.assertEqual(len(self.seen), 14)
        self.assertEqual(self.search()[0]["price"], 4.95)
        self.assertEqual(len(self.seen), 14)

    def test_concurrent_distinct_searches_interleave_and_same_listing_is_reused(self):
        entered, release = threading.Event(), threading.Event()
        read = catalog.read_public.side_effect
        def delayed(url, **kwargs):
            if url == KEYBOARD:
                entered.set()
                release.wait(2)
            return read(url, **kwargs)
        catalog.read_public.side_effect = delayed
        with ThreadPoolExecutor(3) as pool:
            first = pool.submit(self.search)
            self.assertTrue(entered.wait(1))
            repeated = pool.submit(self.search)
            other = pool.submit(self.search, "packing cubes")
            try:
                self.assertEqual(other.result(timeout=1)[0]["referenceUrl"], PACKING)
            finally:
                release.set()
            self.assertEqual(first.result(), repeated.result())
        self.assertEqual(self.seen.count(KEYBOARD), 1)
        self.assertEqual(self.seen.count(catalog._MAP), 1)

    def test_hyphenated_model_and_size_must_match_observed_record(self):
        url = catalog._HOME + "/item/1005001234561234/example-ss-123a-water-bottle-500ml/"
        self.pages[catalog._MAP]="<urlset>"+entry(url)+"</urlset>"
        self.pages[url]=product(url, "Example SS-123A Water Bottle 500 ml")
        self.assertEqual(len(self.search("Example SS-123A Water Bottles 500 ml")), 1)
        self.assertFalse(self.search("Example SS-123B Water Bottles 500 ml"))
        self.pages[url]=product(url, "Example SS-123A Water Bottle 300 ml")
        self.assertFalse(self.search("Example SS-123A Water Bottles 500 ml", refresh=True))


if __name__ == "__main__":
    unittest.main()

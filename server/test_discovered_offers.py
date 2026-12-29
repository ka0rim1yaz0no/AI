"""Offline tests exercising the actual crawler and structured product parser."""
import json
import os
import time
import unittest
from collections import OrderedDict
from unittest.mock import patch

import discovered_offers as web
from product_prices import listings
from sources import now, SourceHTTPError
from test_ali_dispatch import DDP, ITEM


URL="https://shop.example/products/mug"


def offer(price="12.50",**extra):
    return {"@type":"Offer","price":price,"priceCurrency":"USD",
            "availability":"https://schema.org/InStock",**extra}


def product(title="Blue Ceramic Mug",offers=None,**extra):
    return {"@type":"Product","name":title,"offers":offers or offer(),"brand":{"@type":"Brand","name":"Example"},
            **extra}


def page(item,extra=""):
    return ('<html><head><title>Store</title>'+extra+'<script type="application/ld+json">'+
            json.dumps(item)+'</script></head><body><h1>'+item["name"]+'</h1></body></html>')


class DiscoveredOffers(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(web,"_CACHE",OrderedDict()))
        self.enterContext(patch.object(web,"_BACKOFF",OrderedDict()))
        self.enterContext(patch("site_crawl.pace"))
        self.documents={URL:page(product(sku="mug1"))}
        self.results=[URL]
        self.seen=[]
        self.policy="User-agent: *\nAllow: /"

        def search(query,language,**kw):
            return [{"url":url,"title":"Best deal $0.01 ceramic mug"} for url in self.results if kw["accept"](url)]

        def read(url,guard,**kw):
            guard(url)
            self.seen.append(url)
            if url.endswith("/robots.txt"):
                return url,self.policy
            value=self.documents[url]
            if isinstance(value,Exception):
                raise value
            return url,value

        self.index=self.enterContext(patch.object(web,"discover",side_effect=search))
        self.enterContext(patch("site_crawl.read_public",side_effect=read))

    def lookup(self,query="ceramic mug",refresh=True):
        return web.search_web(query,time.monotonic()+6,refresh)

    def test_only_page_price_with_location_and_identity(self):
        row,=self.lookup()
        self.assertEqual((row["seller"],row["brand"],row["price"],row["url"]),("shop.example","Example",12.5,URL))
        self.assertIn("JSON-LD",row["recordLocator"])
        self.assertTrue(row["recordLocator"].endswith(".price"))
        self.assertEqual(row["sku"],"mug1")
        self.assertEqual(listings("ceramic mug",[row],now())[0]["price"],12.5)
        self.assertFalse(set(row)&{"shippingEstimate","country","duty","tax","sellerCountry"})
        self.documents[URL]=page(product(offers=offer("19")))
        self.assertEqual(self.lookup(refresh=False),[row])
        self.assertEqual(self.lookup()[0]["price"],19)

    def test_multiple_stores_ordered_by_asking_price_and_robots_covered(self):
        second="https://different.example/product/ceramic-mug"
        self.results += [second,second,URL+"?utm_source=x",URL.replace("/mug","/mug2")]
        self.documents[second]=page(product(offers=offer("9",seller={"@type":"Organization","name":"B Shop"})))
        rows=self.lookup()
        self.assertEqual([(r["seller"],r["price"]) for r in rows],[("B Shop",9),("shop.example",12.5)])
        self.assertEqual(len([u for u in self.seen if u.endswith("/robots.txt")]),2)
        self.assertEqual(len(self.seen),4)
        self.policy="User-agent: *\nDisallow: /"
        self.seen.clear()
        self.assertFalse(self.lookup())
        self.assertTrue(all(u.endswith("robots.txt") for u in self.seen))

    def test_aliexpress_terms_reuse_policy_checked_html_and_separate_cache(self):
        from ali_sourcing import classify
        seller={"@type":"Organization","@id":"#store","url":"https://shop.example/",
                "address":{"addressCountry":"CN"},"name":"Mug Shop"}
        linked=offer("3.00",url=ITEM,seller=seller,shippingDetails={**DDP,"orderQuantity":1})
        self.documents[URL]=page(product(url=URL,offers=[offer("11.00",url=URL),linked]))
        def read(refresh=False):
            refs=[]
            rows=web.search_web("ceramic mug",time.monotonic()+6,refresh,ali_references=refs)
            return rows,refs
        rows,refs=read()
        self.assertEqual([r["price"] for r in rows],[11.0])
        self.assertEqual([r["url"] for r in refs],[ITEM])
        direct,=classify({},refs,"97201",1)["offers"]
        self.assertEqual((direct["role"],direct["total"],direct["price"]),("store",15.5,3.0))
        self.assertFalse(classify({},refs,"97202",1)["offers"])
        refs[0]["publishedOffers"].clear()
        self.assertTrue(read()[1][0]["publishedOffers"])
        self.assertEqual(self.seen.count(URL),1)
        self.documents[URL]=page(product(url=URL,offers=[offer("11.00",url=URL)]))
        self.assertFalse(read(True)[1])
        self.assertFalse(read()[1])

    def test_linked_offer_without_retail_price_and_prohibited_references(self):
        seller={"@type":"Organization","url":"https://shop.example/",
                "address":{"addressCountry":"CN"},"name":"Mug Shop"}
        linked=offer("3.00",url=ITEM,seller=seller,shippingDetails={**DDP,"orderQuantity":1})
        def refs(item):
            self.documents[URL]=page(item)
            result=[]
            self.assertFalse(web.search_web("ceramic mug",time.monotonic()+6,True,ali_references=result))
            return result
        self.assertEqual([r["url"] for r in refs(product(url=URL,offers=linked))],[ITEM])
        self.assertFalse(refs(product("Other Item",url=URL,offers=linked)))
        self.assertFalse(refs(product(url=URL,offers={**linked,"seller":{**seller,"url":"https://another.example/"}})))
        self.assertFalse(refs(product(url=URL,offers={**linked,"availability":"OutOfStock"})))
        self.policy="User-agent: *\nDisallow: /"
        self.assertFalse(refs(product(url=URL,offers=linked)))

    def test_refresh_evicts_a_withdrawn_price(self):
        self.assertTrue(self.lookup())
        self.documents[URL]=page(product(offers=offer(availability="SoldOut")))
        self.assertFalse(self.lookup())
        self.assertFalse(self.lookup(refresh=False))

    def test_private_input_and_disabled_queries_cause_no_connections(self):
        for name in ["my invoice","customer 1234 order","shopper@example.com","123 Main Street","Portland 97201",
                     "my login password","https://example.org","ceramic mug\nhello","api key aBc7D",
                     "my quoted price 42","payment 50","packing cubes token 122455",None]:
            self.assertFalse(self.lookup(name))
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"true"}):
            self.assertFalse(self.lookup())
        self.assertFalse(web.search_web("ceramic mug",time.monotonic()-1))
        self.index.assert_not_called()
        self.assertFalse(self.seen)

    def test_restricted_domains_unsafe_paths_no_requests(self):
        self.results=["https://"+host+"/products/mug" for host in
                      ("127.0.0.1","localhost","www.aliexpress.com","www.amazon.com","shop.oxo.com","kubabu.com",
                       "ebay.com","example.internal","www.tiktok.com","some.made-in-china.com")]
        self.results += [URL+"?email=example",URL+"?affiliate=friend",URL.replace("/products/","/checkout/products/"),
                         URL.replace("https","http")]
        self.assertFalse(self.lookup())
        self.assertFalse(self.seen)

    def test_never_infer_available_variant_or_accept_conflicts(self):
        for item in [product("Ceramic Mug Lid"),product("Shoe"),product(offers=offer("0")),
                     product(offers=offer("1.99",priceCurrency="CAD")),
                     product(offers=offer("1.99",availability="OutOfStock")),
                     product(offers=offer("1.99",availability="")),
                     product(offers=offer("1.99",validFrom="2099-01-01")),
                     product(offers=offer("1.99",priceValidUntil="2020-01-01")),
                     product(offers=offer(url="https://wrong.example/products/mug")),
                     product(offers=offer(url=URL+"?session=private")),product(offers=offer(couponCode="SAVE")),
                     product(offers=offer(itemCondition="UsedCondition")),product(offers=offer(sku="2"),sku="1"),
                     product(offers=[offer("1.20"),offer("12.50")]),
                     product(offers={"@type":"AggregateOffer","lowPrice":"1","highPrice":"25","priceCurrency":"USD"})]:
            with self.subTest(item=item):
                self.documents[URL]=page(item)
                self.assertFalse(self.lookup())

    def test_same_product_variant_selection_published_url_only(self):
        group={"@type":"ProductGroup","name":"Ceramic Mug","hasVariant":[
            product("Blue Ceramic Mug",offer("17",url=URL+"?variant=1")),
            product("Red Ceramic Mug",offer("9",url=URL+"?variant=2")),
            product("Ceramic Mug Lid",offer("2",url=URL+"?variant=3"))]}
        self.documents[URL]=page(group)
        self.assertEqual(self.lookup()[0]["url"],URL+"?variant=2")
        self.assertEqual(self.lookup("blue ceramic mug")[0]["price"],17)
        self.assertFalse(self.lookup("green ceramic mug"))

    def test_one_blocked_store_does_not_erase_others_or_retry(self):
        second="https://store2.example/products/mug"
        self.results.append(second)
        self.documents[second]=SourceHTTPError(429)
        for _ in range(2):
            self.assertEqual(self.lookup()[0]["price"],12.5)
        self.assertEqual(self.seen.count(second),1)

from concurrent.futures import Future
from datetime import datetime, timedelta, timezone
import json
import time
import unittest
from unittest.mock import Mock, patch

import ali_reference_prices as refs
import product_prices as prices


def observation(identifier="1005001234567890", price=7, **kwargs):
    today = datetime.now(timezone.utc)
    return {"listingId":identifier, "price":price,"currency":"USD",
            "title":"3 pcs/set Travel Compression Packing Cubes Luggage Organizer Bags",
            "url":f"https://www.aliexpress.com/item/{identifier}.html",
            "sourceMethod":"Kubabu","referenceUrl":f"https://kubabu.com/item/{identifier}/packing-cubes/",
            "pageDate":today.date().isoformat(),"checkedAt":today.isoformat(), **kwargs}


class AliReferences(unittest.TestCase):
    def test_primary_feed_supplement_for_incomplete_or_partial_coverage(self):
        complete=[observation(str(1005000000000000+n),shippingEstimate=0,shippingPostalCode="97201",
                              shippingLocator="Posted rate") for n in range(5)]
        self.assertFalse(refs.needs_references({"listings":complete}))
        self.assertTrue(refs.needs_references({"listings":complete,"partial":True}))
        self.assertTrue(refs.needs_references({"listings":complete,"feed":"export"}))
        self.assertTrue(refs.needs_references({"listings":complete[:3]}))
        duplicate=dict(complete[0],url=complete[0]["url"]+"?sku_id=123")
        for fifth in (duplicate,dict(complete[4],shippingEstimate=None),dict(complete[4],newShopper=True)):
            self.assertTrue(refs.needs_references({"listings":[*complete[:4],fifth]}))

    def test_truncated_index_retry_still_requires_original_pack_and_model(self):
        for term,hint,titles in (
            ("packing cubes 6 pcs","packing cubes",["6pcs Packing Cubes","8pcs Packing Cubes"]),
            ("FNIRSI HS-02A kit","FNIRSI HS-02A",["FNIRSI HS-02A Soldering Iron Kit with 5 tips",
                                                "FNIRSI HS-02A","FNIRSI HS-02B Soldering Iron Kit"]),
        ):
            candidates=[observation(title=title) for title in titles]
            provider=Mock()
            provider.search_catalog.side_effect=[[],candidates]
            deadline=time.monotonic()+5
            rows=refs._catalog_search(provider,term,deadline,False)
            self.assertEqual([row["title"] for row in rows],titles[:1])
            self.assertEqual([call.args for call in provider.search_catalog.call_args_list],[(term,deadline),(hint,deadline)])

    def test_no_extra_lookup_after_hit_expired_deadline_or_ordinary_search(self):
        for term,rows,seconds in (("packing cubes 6 pcs",[observation()],5),
                                  ("packing cubes 6 pcs",[],.1),("mechanical keyboards",[],5)):
            provider=Mock()
            provider.search_catalog.return_value=rows
            refs._catalog_search(provider,term,time.monotonic()+seconds,False)
            self.assertEqual(provider.search_catalog.call_count,1)

    def test_protect_primary_promotion_and_dead_item_aliases_and_keep_maker_records(self):
        official, promo, dead, lead = [observation(str(1005000000000000+n)) for n in range(4)]
        maker={"url":lead["url"],"makerReference":{"recordUrl":"https://manufacturer.example/item"}}
        source={"listings":[{"url":official["url"].replace(".com/",".us/")+"?sku_id=123"}],
                "storefrontOffers":[{"url":"https://www.aliexpress.us/item/111111111.html",
                                     "globalUrl":promo["url"]+"?sku_id=123","newShopper":True}],
                "links":[maker,{"url":lead["url"].replace("/item/","/i/")}],
                "linkChecks":{dead["url"]+"?sku_id=123":{"linkStatus":"dead"}}}
        failed,job=Future(),Future()
        failed.set_exception(TimeoutError())
        job.set_result([official,promo,dead,lead])
        with patch.object(prices,"check_supplier_rows",return_value={}):
            refs.finish(source,[failed,job],"packing cubes",time.monotonic()+1,False)
        self.assertEqual([r["url"] for r in source["priceReferences"]],[lead["url"]])
        self.assertEqual(source["links"],[maker])

    def test_publisher_path_must_bind_the_price_to_the_correct_item_and_sku(self):
        item=observation()
        chart=dict(item,sourceMethod="ChartBuy",priceDate=item["pageDate"],sku="12000000111111",
                   referenceUrl="https://www.chartbuy.com/products/travel-1005001234567890-12000000111111")
        self.assertIsNotNone(refs.reference("packing cubes",chart))
        for bad in (dict(chart,sku="12000000222222"),dict(chart,referenceUrl=chart["referenceUrl"].replace(
                        "travel-1005001234567890","travel-1005001234567890-1005009876543210")),
                    dict(item,referenceUrl="https://kubabu.com/item/1005009876543210/1005001234567890/"),
                    dict(item,promotion=True),dict(item,newShopper=True)):
            self.assertIsNone(refs.reference("packing cubes",bad))

    def test_product_version_is_not_a_pack_size(self):
        title = "HOCO EQ2 TWS Wireless Bluetooth 5.3 Earbuds 13mm"
        self.assertIsNone(prices.pack_size(title,query="wireless earbuds"))
        self.assertEqual(prices.pack_size(title+" 2 pcs",query="wireless earbuds"),2)
        self.assertIsNone(prices.pack_size("2.5 pcs",query="ceramic mugs"))

    def test_product_match_across_categories(self):
        for query,good,wrong in (
            ("packing cubes","8pcs Packing Cubes Travel Set Luggage Organizer Mesh Travel Containers",
             ["Backpack with 3 packing cubes","Storage bag for packing cubes","Packing cubes zipper pulls"]),
            ("mechanical keyboards","AJAZZ AK680 Mechanical Keyboard Gaming Wired Compact Laptop 68 Keys",
             ["Mechanical keyboard switches","PBT Keycaps for Mechanical Keyboard","Mechanical keyboard switch puller",
              "Mechanical Keyboard cleaning brush", "Mechanical keyboard cable","mechanical keyboard wrist rest"]),
            ("AULA F75","AULA F75 Wireless Mechanical Keyboard Wired PBT Keycaps",
             ["AULA F75 mechanical keyboard keycaps","AULA F75 wired keyboard replacement switch puller",
              "AULA F75 MAX Mechanical Keyboard","AULA F75 Pro Mechanical Keyboard","AULA F75 V2"]),
            ("AULA F75 MAX","AULA F75 MAX 75% Tri-Mode Mechanical Keyboard",
             ["AULA F75 Wireless Mechanical Keyboard","AULA F75 Pro Max Wireless Keyboard"]),
            ("FNIRSI HS-02A kit","FNIRSI HS-02A Soldering Iron Kit with 5 tips",
             ["5 Tips Kit for FNIRSI HS-02A Iron","FNIRSI HS-02B/HS-02A Soldering Iron Kit",
              "FNIRSI HS-02A or HS-02B Soldering Iron Kit"]),
        ):
            self.assertTrue(prices.matches(query, good),good)
            for name in wrong:
                self.assertFalse(prices.matches(query,name),name)
        self.assertTrue(prices.matches("mechanical keyboard switches","mechanical keyboard switches"))

    def test_identity_freshness_and_unsupported_totals(self):
        now = datetime.now(timezone.utc)
        accepted = refs.reference("packing cubes",observation(shippingEstimate=0, deliveredTotal=7))
        self.assertEqual(accepted["packQuantity"],3)
        self.assertNotIn("deliveredTotal",accepted)
        self.assertNotIn("shippingEstimate",accepted)
        for changes in ({"price":float("inf")},{"currency":"CAD"},{"price":0},
                        {"title":"Packing cubes 3pcs welcome offer"},
                        {"pageDate":(now-timedelta(days=15)).date().isoformat()},
                        {"checkedAt":(now+timedelta(seconds=40)).isoformat()},
                        {"checkedAt":(now-timedelta(hours=2)).isoformat()},
                        {"referenceUrl":"https://kubabu.com/item/1005000000000000/packing-cubes/"},
                        {"url":"https://shop.invalid/item/1005001234567890.html"}):
            self.assertIsNone(refs.reference("packing cubes",observation(**changes)),changes)

    def test_no_mixing_dead_conflicting_or_primary_prices(self):
        source={"listings":[],"manufacturerListings":[],"links":[],"linkChecks":{}}
        first=observation()
        cheaper=observation("1005009876543210",3)
        dead=observation("1005009876543211",1)
        conflict=observation("1005009876543212",2)
        alt=dict(conflict,sourceMethod="ChartBuy",price=5,priceDate=conflict["pageDate"],
                 referenceUrl="https://www.chartbuy.com/products/sample-1005009876543212-12000000111111")
        job=Future()
        job.set_result([first,dead,cheaper,conflict,alt,alt])
        with patch.object(prices,"check_supplier_rows",return_value={dead["url"]:{"linkStatus":"dead"}}):
            refs.finish(source,[job],"packing cubes",time.monotonic()+2,False)
        self.assertEqual([row["price"] for row in source["priceReferences"][:2]],[3,7])
        self.assertTrue(source["priceReferences"][2]["conflict"])
        self.assertEqual(source["listings"],[])
        self.assertEqual(source["manufacturerListings"],[])


class DipScoutFallback(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(refs.os.environ, AISSISTLY_OFFLINE="0"))
        for field, value in (("_DIP_CACHE",refs.OrderedDict()),("_DIP_WINDOW",refs.deque()),
                            ("_DIP_PENDING",{}),("_DIP_PAUSED",0)):
            self.enterContext(patch.object(refs,field,value))
        self.identifier="1005001234567890"
        self.link="https://www.aliexpress.com/item/"+self.identifier+".html"
        self.now=datetime.now(timezone.utc)
        self.data={"dataSource":"Last recorded reading from the AliExpress affiliate API, not a live checkout lookup.",
                   "data":{"title":"Travel packing cubes 3 pcs","id":self.identifier,"price":7.75,
                           "lastReadAt":self.now.isoformat(),"isActive":True,"currency":"USD","market":"global",
                           "pageUrl":"https://dipscout.com/product/travel-packing-cubes-i"+self.identifier,
                           "buyUrl":"https://dipscout.com/go/example","shop":"Test store",
                           "discount":{"percent":80},"sales":999,"shippingEstimate":0}}
        self.read=self.enterContext(patch.object(refs,"read_public",side_effect=lambda url,**kw:(url,json.dumps(self.data))))
        self.enterContext(patch.object(prices,"check_supplier_rows",return_value={}))

    def lookup(self,term="packing cubes",**options):
        job=Future()
        job.set_result([])
        source={"listings":[],"links":[{"url":self.link}],"linkChecks":{},**options}
        refs.finish(source,[job],term,time.monotonic()+1,False)
        return source.get("priceReferences",[])

    def test_sparse_price_fallback_stays_attributed_and_separate_from_checkout(self):
        row, = self.lookup()
        self.assertEqual((row["url"],row["price"],row["store"]),(self.link,7.75,"Test store"))
        self.assertEqual((row["referenceUrl"],row["sourceMethod"],row["priceDate"]),
                         (self.data["data"]["pageUrl"],"DipScout",self.now.date().isoformat()))
        self.assertFalse({"buyUrl","discount","sales","shippingEstimate"} & row.keys())
        self.assertFalse(self.lookup("packing cubes 8 pcs"))
        self.assertEqual(self.read.call_count,1)
        self.assertEqual(self.read.call_args.args,("https://dipscout.com/api/v1/products/"+self.identifier,))
        self.assertEqual(self.read.call_args.kwargs["redirects"],0)

    def test_no_ambiguous_market_price_variant_or_age(self):
        valid=self.data["data"]
        for bad in ({"id":"123456789"},{"currency":"EUR"},{"isActive":False},{"market":"uk"},{"platform":"DHGate"},
                    {"priceRange":{"min":1,"max":2}},{"promotion":True},{"price":-1},{"price":0},{"price":"1"},
                    {"title":"Welcome offer travel packing cubes"},{"title":"Travel bag for packing cubes"},
                    {"pageUrl":"https://dipscout.com/product/travel-bags-i123456789"},
                    {"pageUrl":"https://bad.example/product/test-i"+self.identifier},
                    {"lastReadAt":(self.now+timedelta(minutes=5)).isoformat()},
                    {"lastReadAt":(self.now-timedelta(days=15)).isoformat()}):
            refs._DIP_CACHE.clear()
            self.data["data"]={**valid,**bad}
            self.assertFalse(self.lookup(),bad)
        refs._DIP_CACHE.clear()
        self.data["data"]=valid
        self.data["dataSource"]="DHGate"
        self.assertFalse(self.lookup())

    def test_private_unavailable_and_non_item_paths_never_reach_api(self):
        self.assertFalse(self.lookup(supplierOnly=True))
        self.assertFalse(self.lookup(linkChecks={self.link:{"linkStatus":"dead"}}))
        self.assertFalse(self.lookup(links=[{"url":self.link,"newShopper":True},{"url":self.link+"?sku_id=123"},
                                            {"url":"https://bad.example/item/1234567890.html"}]))
        self.assertFalse(self.lookup(listings=[{"url":self.link}]))
        self.assertFalse(self.lookup(listings=[observation(str(1005000000000000+n)) for n in range(5)]))
        with patch.dict(refs.os.environ, AISSISTLY_OFFLINE="yes"):
            self.assertFalse(self.lookup())
        self.assertFalse(refs._dip_references({"links":[{"url":self.link}]},"packing cubes",set(),time.monotonic()-1,False))
        self.read.assert_not_called()

    def test_two_item_bound_and_shared_limit(self):
        self.lookup(links=[{"url":observation(str(1005000000000000+n))["url"]} for n in range(8)])
        self.assertEqual(self.read.call_count,2)
        refs._DIP_WINDOW.extend([time.monotonic()]*28)
        self.assertFalse(self.lookup())
        self.assertEqual(self.read.call_count,2)
        refs._DIP_CACHE.clear()
        refs._DIP_WINDOW.clear()
        self.read.side_effect=refs.SourceHTTPError(429,"240")
        self.assertFalse(self.lookup())
        self.assertFalse(self.lookup(links=[{"url":"https://www.aliexpress.com/item/1234567890.html"}]))
        self.assertEqual(self.read.call_count,3)

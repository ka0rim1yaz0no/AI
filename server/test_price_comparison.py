from datetime import datetime, timedelta, timezone
import json
import os
import time
import unittest
from unittest.mock import patch

import ali_seller_search as seller
from price_comparison import _matches_label, merge_market, supplier_sample


def listing(i, title, price, store=None):
    return {"product_id":str(3256801000000000+i),"title":title,"price":price,"store":store or f"Shop {i}",
            "orders":51,"rating":4.7,"currency":"USD"}


class PriceBoard(unittest.TestCase):
    def setUp(self):
        self.clock=datetime.now(timezone.utc).replace(microsecond=0)
        self.term="packing cubes"
        self.label="Foldable Compressible Packing Cubes, Waterproof Travel Storage Bag, Nylon Suitcase, Portable with Handbag"
        self.payload={"query":self.term,"country":"US","currency":"USD",
                      "results":[listing(1,"Ice cube tray and packing bag",1),listing(2,self.label,3.85),
                                 listing(3,self.label,6,"Shop 2"),listing(4,self.label,4.15)],
                      "ebay_results":[{"title":"Travel packing cubes 6 pcs","price":15,"currency":"USD",
                            "shipping_cost":2,"url":"https://www.ebay.com/itm/121212121212"}]}
        self.enterContext(patch.dict(os.environ,AISSISTLY_OFFLINE="0"))
        self.enterContext(patch.object(seller,"_PAUSE",0))
        self.enterContext(patch.object(seller,"_WINDOW",seller.deque()))
        self.read=self.enterContext(patch.object(seller,"read_public",side_effect=lambda url,**kw:(url,json.dumps(self.payload))))
        self.supplier={"listings":[],"linkChecks":{}}
        self.ebay={"name":"eBay","listings":[],"status":"key missing"}

    def search(self,anchors=()):
        market=seller.search_market(self.term,time.monotonic()+1)
        merge_market(self.term,self.supplier,[self.ebay],market,anchors,0,False)

    def test_supplier_only_ads_never_parse_or_return_a_second_market(self):
        with patch("retail_competitors.ebay_rows") as parse:
            rows=seller.search_market(self.term,time.monotonic()+1,ali_only=True)
        parse.assert_not_called()
        self.assertEqual(set(rows),{"items"})
        self.assertTrue(rows["items"])
        self.assertTrue(all(r["url"].startswith("https://www.aliexpress.us/item/") for r in rows["items"]))

    def test_one_search_two_markets_no_charge_transfer(self):
        self.search()
        self.assertEqual(self.read.call_count,1)
        self.assertEqual([r["price"] for r in self.supplier["marketListings"]],[3.85,4.15])
        best=self.supplier["marketListings"][0]
        self.assertEqual(best["reportedOrders"],51)
        self.assertNotIn("recentSales",best)
        self.assertTrue(best["comparisonOnly"])
        self.assertNotIn("shipping",best)
        self.assertEqual(self.ebay["listings"][0]["priceWithUSShipping"],17)
        self.assertNotIn("priceWithShipping",self.ebay["listings"][0])
        self.assertEqual(self.supplier["listings"],[])

    def test_first_order_price_cannot_reappear_as_an_unmarked_minimum(self):
        self.supplier["storefrontOffers"]=[{"url":"https://www.aliexpress.us/item/3256801000000002.html",
                                            "newShopper":True,"price":3.85}]
        self.search()
        self.assertEqual([r["price"] for r in self.supplier["marketListings"]],[4.15,6])

    def test_marketing_tags_cannot_hide_a_conflicting_selection(self):
        for query,title in [("iPhone 15","iPhone 15, iPhone 15 Pro"),
                            ("water bottle 500ml","water bottle 500ml, 750ml"),
                            ("coffee cup","Coffee cup, renewed"),
                            ("3D printer","3D printer, filament")]:
            self.assertFalse(_matches_label(query,title),title)
        self.assertTrue(_matches_label("packing cubes",self.label))

    def test_specific_variant_requires_known_option_when_available(self):
        self.payload["query"]=self.term="Acme KT-42A-B"
        label="Acme KT-42 Smart Portable Soldering Iron"
        self.payload["results"]=[listing(1,"Acme KT-42A-B Soldering Iron",4),
                                 listing(2,label,32),listing(3,"Acme KT-42A-C Soldering Iron",18)]
        anchor={"url":"https://www.aliexpress.us/item/3256801000000002.html","title":label,
                "store":"Shop 2","variant":"KT-42A-B / US plug","price":10,"shipping":0}
        self.search([anchor])
        row,=self.supplier["marketListings"]
        self.assertEqual(row["price"],32)
        self.assertEqual(row["matchScope"],"knownListing")
        self.assertNotIn("shipping",row)
        self.assertNotIn("sku",row)

    def test_expiry_dead_listing_and_conflicting_prices(self):
        self.supplier["linkChecks"]={"https://www.aliexpress.us/item/3256801000000002.html":{"linkStatus":"dead"}}
        self.payload["results"].append(listing(4,self.label,3.5))
        self.search()
        row,=self.supplier["marketListings"]
        self.assertEqual(row["price"],6)
        self.assertFalse(supplier_sample(self.term,[row],[],self.clock+timedelta(minutes=16)))

    def test_explicit_size_and_accessories(self):
        self.payload["query"]=self.term="packing cubes 6 pcs"
        self.payload["results"]=[listing(1,"Travel packing cubes 3 pcs",1),
            listing(2,"Travel packing cubes 6 pcs, replacement inserts",2),
            listing(3,"Travel packing cubes 6 pcs",9.36)]
        self.search()
        row,=self.supplier["marketListings"]
        self.assertEqual(row["price"],9.36)
        self.assertEqual(row["unitPrice"],1.56)

    def test_ebay_official_snapshot_wins_and_does_not_borrow_shipping(self):
        original={"title":"Packing cubes","listingId":"121212121212",
                  "url":"https://www.ebay.com/itm/121212121212","price":18}
        self.ebay.update(status="results",listings=[original])
        self.search()
        self.assertEqual(self.ebay["listings"],[original])

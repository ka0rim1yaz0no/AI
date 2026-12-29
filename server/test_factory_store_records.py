import json
import os
import time
import unittest
from unittest.mock import patch

from factory_store_records import read_store, read_store_with_refs
from test_ali_dispatch import DDP, ITEM
from manufacturer_pricing import manufacturer_prices
from manufacturer_search import single_tier
from sources import now


class StoreRecordsTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}))
        self.parent = "https://tools.example/products/tape-measure"
        self.url = self.parent + "?variant=7201"
        self.row = {"title":"Tape measure · Blue", "price":7, "url":self.url+"&_gsid=random&utm_source=shopify"}
        self.maker = {"@id":"#factory","@type":"Organization","name":"Example Tools",
                      "url":"https://tools.example/", "address":{"addressCountry":"China"}}
        self.offer = {"@type":"Offer","seller":{"@id":"#factory"},"url":self.url,"availability":"InStock",
                      "priceCurrency":"USD","price":"1.75","minOrderQuantity":100,
                      "eligibleQuantity":{"minValue":50,"maxValue":999,"unitCode":"H87"}}
        self.product = {"@type":"Product","name":"Tape measure","manufacturer":{"@id":"#factory"},
                        "countryOfOrigin":"CN","url":self.parent, "offers":[self.offer]}
        self.page = {"url":self.url, "kind":"product","checkedAt":now()}
        self.scan = self.enterContext(patch("factory_store_records.scan_site", side_effect=self.site))

    def site(self, url, query, *, max_pages, max_seconds, on_page):
        self.assertEqual(max_pages, 1)
        self.assertLessEqual(max_seconds, 4)
        self.assertNotIn("_gsid", url)
        html = ('<link rel="canonical" href="'+self.parent+'"><h1>Tape measure</h1>'
                '<script type="application/ld+json">' + json.dumps({"@graph":[self.maker,self.product]}) + '</script>')
        on_page(self.page["url"], html)
        return {"pages":[self.page]}

    def run_lookup(self):
        return read_store("tape measure", self.row, time.monotonic()+3)

    def test_preserves_shopify_variant_and_explicit_order_minimum(self):
        self.product["offers"].append({**self.offer, "url":self.parent+"?variant=777", "price":.15})
        (row,), guides = self.run_lookup()
        self.assertFalse(guides)
        self.assertEqual(row["url"], self.url)
        self.assertEqual(row["minOrderQuantity"], 100)
        self.assertEqual(row["tierMinQuantity"], 50)
        self.assertEqual(row["price"], 1.75)
        self.assertEqual(row["manufacturerAddressCountry"], "CN")
        self.assertIn(".minOrderQuantity", row["minOrderEvidence"]["locator"])
        self.assertEqual(row["supplier"], "Example Tools")
        self.assertEqual(manufacturer_prices([single_tier(row, None)],[],None)["offers"][0]["goodsLow"],"175.00")

    def test_never_infers_minimum_from_retail_pack_or_tier(self):
        del self.offer["minOrderQuantity"]
        (row,), _ = self.run_lookup()
        self.assertNotIn("minOrderQuantity",row)
        self.assertEqual(row["tierMinQuantity"],50)
        del self.offer["eligibleQuantity"]
        self.assertEqual(self.run_lookup(),([],[]))
        self.row.pop("price")
        (row,), _ = self.run_lookup()
        self.assertNotIn("minOrderQuantity",row)
        self.assertFalse(manufacturer_prices([row],[],None)["offers"])

    def test_aliexpress_delivery_comes_only_from_its_own_selected_sku(self):
        from ali_sourcing import classify
        self.product["sku"]=self.offer["sku"]="ABC"
        linked={**self.offer,"url":ITEM,"price":"1.25","shippingDetails":DDP}
        self.product["offers"].append(linked)
        for role in ("manufacturer","store"):
            if role=="store":
                self.product.pop("manufacturer")
            records, _, refs=read_store_with_refs("tape measure",self.row,time.monotonic()+3)
            if role=="manufacturer":
                self.assertEqual([r["price"] for r in records],[1.75])
            else:
                self.assertFalse(records)
            self.assertEqual([r["url"] for r in refs],[ITEM])
            chosen,=classify({},refs,"97201",500)["offers"]
            self.assertEqual((chosen["role"],chosen["price"],chosen["total"]),(role,1.25,637.50))
            self.assertFalse(classify({},refs,"97202",500)["offers"])
        self.assertEqual(self.scan.call_count,2)

    def test_ambiguous_pages_and_conflicting_skus_cannot_establish_a_linked_offer(self):
        self.product["sku"]=self.offer["sku"]="ABC"
        linked={**self.offer,"url":ITEM,"price":"1.25","shippingDetails":DDP}
        self.product["offers"].append(linked)
        for node, fields in ((self.page,{"publicOfferPriceGated":True}), (self.product,{"hasVariant":["other"]}),
                             (self.offer,{"sku":"WRONG"}), (linked,{"sku":"WRONG"}),
                             (self.row,{"seller":"Other seller"}), (self.row,{"packQuantity":10}),
                             (self.page,{"storefrontMarket":["CA"]}), (self.row,{"sku":"OTHER"}),
                             (self.product,{"sku":None}), (self.page,{"passages":["We are a reseller."]})):
            with self.subTest(fields=fields), patch.dict(node,fields):
                self.assertFalse(read_store_with_refs("tape measure",self.row,time.monotonic()+3)[2])

    def test_conflicts_and_wrong_seller_fail_closed(self):
        for change, field, value in (
            (self.maker,"address",None), (self.maker,"address",{"addressCountry":"US"}),
            (self.maker,"url","https://reseller.example/"),
            (self.product,"countryOfOrigin",None), (self.product,"countryOfOrigin","US"),
            (self.product,"name","Tape measure holder"), (self.product,"manufacturer",None),
            (self.offer,"seller",{"name":"Unrelated dealer"}), (self.offer,"seller",None),
            (self.offer,"url",self.parent+"?variant=999"), (self.offer,"url",self.parent),
            (self.offer,"availability","OutOfStock"), (self.offer,"couponCode","SAVE"),
            (self.page,"publicOfferPriceGated", True), (self.page,"url",self.parent),
            (self.row,"packQuantity",25), (self.page,"passages",["We are a reseller"]),
            (self.row,"seller","Other retailer"), (self.product,"validThrough","2002-01-01")
        ):
            with self.subTest(field=field, value=value), patch.dict(change,{field:value}):
                self.assertEqual(self.run_lookup(),([],[]))
        self.product["offers"].append({**self.offer, "price":.15})
        self.assertEqual(self.run_lookup(),([],[]))

    def test_no_unapproved_or_expired_lookup(self):
        for url in ["http://localhost/products/foo","https://www.amazon.com/products/foo",
                    "https://www.etsy.com/products/foo","https://fnirsi.com/products/foo",self.url+"&variant=2",
                    self.url+"&session=hello",self.parent+"?checkout=1","https://shop.example/checkout"]:
            with patch.dict(self.row, {"url":url}):
                self.assertEqual(self.run_lookup(),([],[]))
        with patch.dict(self.row, {"retailLinkStatus":"blocked"}):
            self.assertEqual(self.run_lookup(),([],[]))
        with patch.dict(self.row, {"title":"Tape measure holder"}):
            self.assertEqual(self.run_lookup(),([],[]))
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}):
            self.assertEqual(self.run_lookup(),([],[]))
        self.assertEqual(read_store("tape measure",self.row,time.monotonic()-1),([],[]))
        self.scan.assert_not_called()


if __name__=="__main__":
    unittest.main()

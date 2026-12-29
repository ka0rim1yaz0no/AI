import copy
import time
import os
from unittest import TestCase
from unittest.mock import patch

import factory_markets as fm
import product_prices
from manufacturer_public import _page_offers
from sources import now
from test_manufacturer_public import PAGE, PRODUCT, MAKER, markup


class FactoryMarkets(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}))
        self.stamp=now()
        self.shop={"name":"Shopify","status":"results","checkedAt":self.stamp,"listings":[
            {"title":"Blue Ceramic Mug","url":"https://maker.example/products/mug?variant=100",
             "price":.25,"packQuantity":12,"retailLinkStatus":"responded"}]}
        self.factory={"offers":[],"priceGuides":[],"status":"no matches"}
        self.find=self.enterContext(patch("factory_markets.discover_market",return_value={"status":"no match","links":[]}))
        self.read=self.enterContext(patch("factory_store_records.read_store",return_value=([],[])))

    def run_search(self,quantity=None):
        deadline=time.monotonic()+2
        index=fm.start("ceramic mugs",deadline)
        return fm.finish("ceramic mugs",self.factory,[self.shop],index,quantity,deadline)

    def test_all_markets_checked_and_retail_is_not_factory_or_moq(self):
        self.find.return_value={"status":"links","links":[{"title":"Ceramic mugs","url":"https://example.org/item"}]}
        result=self.run_search()
        self.assertCountEqual([c.args[0] for c in self.find.call_args_list],fm.PLATFORMS)
        self.assertEqual(len(result["marketChecks"]),5)
        self.assertEqual(result["directPricing"],{"offers":[],"guides":[]})
        self.assertNotIn("marketChecks",self.factory)
        self.assertEqual(self.read.call_count,1)

    def test_direct_market_record_requires_its_own_floor_and_manufacturer(self):
        company={**MAKER,"address":{"addressCountry":"CN"}}
        item=copy.deepcopy(PRODUCT)
        def read():
            records=[]
            _page_offers("ceramic mugs",PAGE,markup(item,company),self.stamp,market_offers=records)
            return records
        for key,link in (("etsy","https://www.etsy.com/listing/555555555"),
                         ("amazon","https://www.amazon.com/dp/B012345678?smid=A123"),
                         ("ebay","https://www.ebay.com/itm/123456789012?var=123456789013"),
                         ("tiktok","https://shop.tiktok.com/us/pdp/123456789012345678"),
                         ("shopify","https://seller.myshopify.com/products/mug?variant=124")):
            item["offers"].update(url=link,minOrderQuantity=500)
            self.factory["marketCatalog"]=read()
            priced,=self.run_search()["directPricing"]["offers"]
            self.assertEqual((priced["marketKey"],priced["url"],priced["marketplaceUrl"]),(key,PAGE,link))
            self.assertEqual((priced["goodsLow"],priced["minOrderQuantity"]),("925.00",500))
            self.assertFalse(self.run_search(499)["directPricing"]["offers"])
        item["offers"]["url"]="https://www.amazon.com/dp/B012345678"
        self.assertEqual(read(),[])
        item["offers"]["url"]="https://www.ebay.com/itm/123456789012"
        item["offers"].pop("minOrderQuantity")
        self.assertEqual(read(),[])
        item["offers"].update(minOrderQuantity=500,seller="unrelated store")
        self.assertEqual(read(),[])

    def test_storefront_minimum_does_not_come_from_pack_or_retail(self):
        offer={"title":"Blue Ceramic Mug","url":self.shop["listings"][0]["url"],"supplier":"Works",
               "manufacturerStatus":"manufacturer-declared","manufacturerUrl":"https://maker.example",
               "countryOfOrigin":"CN","manufacturerAddressCountry":"CN","currency":"USD","recordLocator":"Product",
               "checkedAt":self.stamp,"unit":"piece","price":1.25,"minOrderQuantity":60}
        self.read.return_value=([offer],[])
        line,=self.run_search()["directPricing"]["offers"]
        self.assertEqual((line["priceLow"],line["minOrderQuantity"],line["goodsLow"]),("1.25",60,"75.00"))
        self.assertFalse(self.run_search(50)["directPricing"]["offers"])
        self.read.return_value=([{**offer,"countryOfOrigin":"DE"}],[])
        self.assertFalse(self.run_search()["directPricing"]["offers"])
        self.shop["listings"][0]["retailLinkStatus"]="blocked"
        self.read.reset_mock()
        self.run_search()
        self.read.assert_not_called()

    def test_cannot_disrupt_other_sources_and_only_when_needed(self):
        self.read.side_effect=TimeoutError()
        self.find.side_effect=TimeoutError()
        self.assertEqual(len(self.run_search()["marketChecks"]),5)
        def source(key,*args):
            return {"name":product_prices.NAMES[key],"listings":[],"status":"no match","cached":False}
        with patch("product_prices.source_result",side_effect=source),patch("product_prices.fallback_links",return_value=[]),\
             patch("manufacturer_search.search_manufacturers",return_value=self.factory),\
             patch("tradelane_shipping.lookup_openelab",return_value=[]),patch("factory_markets.start",return_value={}) as begin:
            product_prices.search_prices("ceramic mugs",supplier_only=True)
            product_prices.search_prices("ceramic mugs",direction="US_CN")
            begin.assert_not_called()
            product_prices.search_prices("ceramic mugs")
            begin.assert_called_once()

import copy
import json
import unittest
from unittest.mock import patch

from manufacturer_public import _page_offers, read_offer


PAGE = "https://maker.example/products/stoneware-mug"
STAMP = "2026-12-12T06:00:00+00:00"
NAME = "ceramic mugs"
MAKER = {"@type":"Organization", "@id":"#factory", "name":"Lumen Ceramics", "url":"https://maker.example/"}
PRODUCT = {"@type":"Product", "name":"Lumen Ceramic Mug – 300 mL", "sku":"LM300", "url":PAGE,
           "manufacturer":{"@id":"#factory"}, "countryOfOrigin":{"@type":"Country","name":"China"},
           "offers":{"@type":"Offer", "url":PAGE, "seller":{"@id":"#factory"},
                     "price":"1.85", "priceCurrency":"USD", "availability":"https://schema.org/InStock",
                     "eligibleQuantity":{"@type":"QuantitativeValue","minValue":500,"maxValue":999,"unitCode":"H87"}}}


def markup(product, maker=MAKER, extras=()):
    graph = {"@context":"https://schema.org","@graph":[maker, product, *extras]}
    return '<script type="application/ld+json">' + json.dumps(graph) + '</script>'


class PublicManufacturerTests(unittest.TestCase):
    def test_exact_aliexpress_seller_binds_item_maker_and_both_country_checks(self):
        url = "https://www.aliexpress.com/item/1005041234567890.html?sku_id=12345"
        product = copy.deepcopy(PRODUCT)
        product["offers"]["url"] = url
        maker = {**MAKER,"address":{"@type":"PostalAddress","addressCountry":"CN"},
                 "sameAs":"https://www.aliexpress.com/store/7654321"}
        def refs(item, company):
            results = []
            self.assertFalse(_page_offers(NAME,PAGE,markup(item,company),STAMP,ali_references=results))
            return results
        ref, = refs(product,maker)
        self.assertEqual((ref["url"],ref["shopIds"],ref["sellerDeclared"]),(url,["7654321"],True))
        self.assertEqual(refs(product,MAKER),[])
        self.assertEqual(refs({**product,"countryOfOrigin":"US"},maker),[])
        self.assertEqual(refs({**product,"countryOfOrigin":None},maker),[])
        product["offers"]["seller"] = {"name":"Third-party outlet"}
        self.assertEqual(refs(product,maker),[])
        product["sameAs"] = url
        ref, = refs(product,maker)
        self.assertFalse(ref["sellerDeclared"])

    def test_first_party_product_and_tier(self):
        rows = _page_offers(NAME, PAGE, markup(PRODUCT), STAMP)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["supplier"], row["manufacturerUrl"], row["price"], row["currency"]),
                         ("Lumen Ceramics", MAKER["url"], 1.85, "USD"))
        self.assertEqual((row["minQuantity"], row["maxQuantity"], row["unit"]), (500, 999, "piece"))
        self.assertNotIn("packQuantity", row)
        self.assertIn(".manufacturer", row["recordLocator"])

    def test_factory_floor_is_preserved_separately_from_the_price_tier(self):
        product = copy.deepcopy(PRODUCT)
        product["offers"]["minOrderQuantity"] = 800
        row, = _page_offers(NAME, PAGE, markup(product), STAMP)
        self.assertEqual((row["minOrderQuantity"], row["minQuantity"]), (800, 500))
        self.assertTrue(row["minOrderEvidence"]["locator"].endswith(".minOrderQuantity"))
        product["minimumOrderQuantity"] = 600
        self.assertEqual(_page_offers(NAME, PAGE, markup(product), STAMP), [])

    def test_visibility_and_record_identity(self):
        for field, value in (("seller","Merchants Co."), ("priceValidUntil","2025-01-01"),
                             ("validFrom","2030-12-01"), ("price","1.50–2.00"), ("couponCode","NEW"),
                             ("availability","OutOfStock"), ("@type","AggregateOffer"),
                             ("url",PAGE+"-red"), ("sku","OTHER"), ("itemCondition","UsedCondition"),
                             ("eligibleQuantity",{"minValue":5,"maxValue":2,"unitCode":"H87"})):
            with self.subTest(field=field):
                p = copy.deepcopy(PRODUCT)
                p["offers"][field] = value
                self.assertEqual(_page_offers(NAME, PAGE, markup(p), STAMP), [])
        for field, value in (("countryOfOrigin","HK"), ("url",PAGE+"-other"),
                             ("name","Ceramic Mug Forming Machine"), ("manufacturer","Lumen")):
            with self.subTest(field=field):
                self.assertEqual(_page_offers(NAME,PAGE,markup({**PRODUCT, field:value}),STAMP), [])
        self.assertFalse(_page_offers(NAME,PAGE,markup(PRODUCT,{**MAKER,"url":"https://reseller.example/"}),STAMP))

    def test_conflicting_prices_and_distinct_order_tiers(self):
        first = PRODUCT["offers"]
        changed = {**first,"price":"1.20"}
        self.assertFalse(_page_offers(NAME,PAGE,markup({**PRODUCT,"offers":[first,changed]}),STAMP))
        changed["eligibleQuantity"] = {"minValue":1000,"unitCode":"H87"}
        rows = _page_offers(NAME,PAGE,markup({**PRODUCT,"offers":[first,changed]}),STAMP)
        self.assertEqual([(r["minQuantity"],r["price"]) for r in rows], [(500,1.85),(1000,1.2)])

    def test_maker_is_the_publisher_and_no_unpublished_moq(self):
        product = copy.deepcopy(PRODUCT)
        del product["offers"]["seller"], product["offers"]["eligibleQuantity"]
        product["name"] = "Makeup Remover Wipes 25-count"
        publisher = {"@type":"WebSite","url":MAKER["url"],"publisher":{"@id":"#factory"}}
        self.assertFalse(_page_offers("makeup wipes",PAGE,markup(product),STAMP))
        row, = _page_offers("makeup wipes",PAGE,markup(product,extras=[publisher]),STAMP)
        self.assertEqual(row["packQuantity"],25)
        self.assertNotIn("minQuantity", row)
        self.assertFalse(_page_offers("30 count makeup wipes",PAGE,markup(product,extras=[publisher]),STAMP))

    def test_inline_manufacturer_references_the_same_full_organization_record(self):
        product = {**PRODUCT, "manufacturer":{"@type":"Organization","@id":"#factory","name":MAKER["name"]}}
        self.assertEqual(len(_page_offers(NAME,PAGE,markup(product),STAMP)), 1)
        self.assertFalse(_page_offers(NAME,PAGE,markup(product,extras=[{**MAKER,"name":"Conflicting entity"}]),STAMP))
        named = {**PRODUCT, "manufacturer":MAKER["name"]}
        self.assertTrue(_page_offers(NAME,PAGE,markup(named),STAMP))
        self.assertFalse(_page_offers(NAME,PAGE,markup(named,{**MAKER,"url":"https://dealer.example/"}),STAMP))

    def test_reject_multi_variant_and_unrelated_page(self):
        self.assertFalse(_page_offers(NAME,PAGE,markup(PRODUCT,extras=[{**PRODUCT,"sku":"LM301"}]),STAMP))
        product = copy.deepcopy(PRODUCT)
        del product["url"], product["offers"]["url"]
        self.assertFalse(_page_offers(NAME,PAGE,markup(product),STAMP))

    def test_reader_checks_access_before_separate_marketplace_or_price(self):
        with patch("manufacturer_public.scan_site") as scan:
            for url in ("https://store.en.made-in-china.com/product/123/mug.html",
                        "https://www.alibaba.com/product-detail/mug_121.html","http://127.0.0.1/p"):
                self.assertFalse(read_offer(NAME, url, seconds=2))
            scan.assert_not_called()

        def site(url, query, *, max_pages, max_seconds, on_page):
            self.assertEqual((max_pages,max_seconds), (1, 2))
            on_page(PAGE, markup(PRODUCT))
            return {"pages":[{"kind":"product","url":PAGE,"checkedAt":STAMP,"publicOfferPriceGated":True}]}
        with patch("manufacturer_public.scan_site", side_effect=site):
            self.assertFalse(read_offer(NAME,PAGE,seconds=2))


if __name__ == "__main__":
    unittest.main()

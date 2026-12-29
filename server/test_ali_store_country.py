import json
import unittest

from ali_store_country import lookup, store_references
from site_products import Markup, Records, boundary, types


PAGE = "https://seller.example/products/cup"
ITEM = "https://www.aliexpress.com/item/1005001234567890.html"
DATE = "2026-12-10T00:00:00Z"
SHOP = {"@type":"Organization", "url":"https://seller.example/", "name":"Rainy Store",
        "address":{"@type":"PostalAddress","addressCountry":"CN"},
        "sameAs":"https://www.aliexpress.com/store/39812"}


def references(shop=SHOP, **kwargs):
    offer = {"@type":"Offer", "url":ITEM, "seller":shop, **kwargs}
    product = {"@type":"Product", "url":PAGE, "name":"Cup", "offers":offer}
    parser = Markup()
    parser.feed('<script type="application/ld+json">'+json.dumps(product)+'</script>')
    parser.close()
    graph = Records(parser,PAGE,DATE)
    node = next(record for record in graph.nodes if "Product" in types(record))
    return store_references(graph,node,boundary(DATE))


class AliLocation(unittest.TestCase):
    def test_seller_record_carries_location_without_inventing_origin_or_factory(self):
        ref, = references()
        evidence=lookup({"url":ITEM,"seller":"Rainy Store"},[ref])
        self.assertEqual((evidence["country"],evidence["recordUrl"],evidence["checkedAt"]),("CN",PAGE,DATE))
        self.assertIn("addressCountry",evidence["recordLocator"])
        self.assertNotIn("manufacturer",ref)
        self.assertNotIn("countryOfOrigin",ref)
        self.assertIsNone(lookup({"url":ITEM,"seller":"Another store"},[ref]))
        self.assertIsNone(lookup({"url":ITEM,"seller":"Rainy Store","shopId":"99312"},[ref]))
        self.assertIsNone(lookup({"url":ITEM,"seller":"Rainy Store"},[ref,{**ref,"seller":"Other shop"}]))

    def test_id_match_on_another_product_establishes_only_store_location(self):
        row={"url":ITEM.replace("90.html","91.html"), "seller":"Rainy Shop", "shopId":"39812"}
        evidence=lookup(row,references())
        self.assertEqual(evidence["basis"],"store-id")
        self.assertIn("39812",evidence["recordLocator"])
        self.assertIsNone(lookup({**row,"shopId":None},references()))
        self.assertIsNone(lookup({**row,"sellerCountry":"HK"},references()))
        self.assertIsNone(lookup(row,references()+references({**SHOP,"name":"Other shop"})))

    def test_seller_address_required_on_first_party_live_offer(self):
        for extra in ({"address":None},{"address":{"addressCountry":"US"}},
                      {"address":{"addressCountry":"China","addressRegion":"Hong Kong"}},
                      {"url":"https://someone-else.example/"}):
            self.assertEqual(references({**SHOP,**extra}),[])
        for extra in ({"availability":"https://schema.org/OutOfStock"},{"priceValidUntil":"2025-01-01"},
                      {"url":ITEM+"?sku_id=1&sku_id=2"},{"url":ITEM.replace(".com", ".com.fake.test")}):
            self.assertEqual(references(**extra),[])

    def test_only_qualified_maker_declaration_or_verified_store_id_counts(self):
        row={"url":ITEM,"seller":"Rainy Store","shipFrom":"CN","countryOfOrigin":"CN"}
        ref={"url":ITEM,"recordUrl":PAGE,"checkedAt":DATE, "recordLocator":"Product.offer.seller",
             "manufacturerAddressCountry":"CN","manufacturer":"Rainy Store","sellerDeclared":True}
        self.assertIsNone(lookup(row))
        self.assertEqual(lookup({**row,"manufacturerEvidence":ref})["basis"],"item-seller")
        self.assertIsNone(lookup(row,[{**ref,"url":ITEM+"?sku_id=99"}]))
        for change in ({"manufacturerAddressCountry":None},{"sellerDeclared":False},
                       {"checkedAt":None},{"recordLocator":None},{"recordUrl":"javascript:alert()"}):
            self.assertIsNone(lookup(row,[{**ref,**change}]))

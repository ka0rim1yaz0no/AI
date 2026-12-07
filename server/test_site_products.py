import json
import unittest
from site_products import extract_products,MAX_PRODUCTS


PAGE="https://catalog.example/items?view=details"
STAMP="2026-12-07T02:10:00+00:00"


def ld(value):
    return '<script type="application/ld+json">'+json.dumps(value)+'</script>'


def extract(html):
    return extract_products(html,PAGE,STAMP)


class ProductPageTests(unittest.TestCase):
    def test_group_variants_offers_and_price_ranges_keep_their_own_basis(self):
        group={"@type":"ProductGroup","@id":"#family","name":"Weekender","productGroupID":"W","variesBy":"size",
               "hasVariant":[{"@id":"#small"}],"offers":{"@type":"AggregateOffer","lowPrice":40,"highPrice":65,"priceCurrency":"USD","offerCount":3}}
        small={"@type":"Product","@id":"#small","sku":"WS","size":"Small","url":"/weekender-small","offers":{"@id":"#s-offer"}}
        large={"@type":"Product","@id":"#large","sku":"WL","isVariantOf":{"@id":"#family"},"offers":{"@type":"Offer","price":"65","priceCurrency":"USD","availability":"https://schema.org/OutOfStock"}}
        offer={"@type":"Offer","@id":"#s-offer","price":"40","priceCurrency":"USD","availability":"https://schema.org/InStock",
               "priceSpecification":{"@type":"UnitPriceSpecification","price":35,"priceCurrency":"USD","validForMemberTier":{"name":"Gold"}}}
        data=extract('<link rel="canonical" href="/weekender">'+ld({"@graph":[group,small,large,offer]}))
        self.assertEqual(len(data),1)
        family=data[0]
        self.assertEqual(family["canonicalUrl"],"https://catalog.example/weekender")
        self.assertEqual((family["offers"][0]["lowPrice"],family["offers"][0]["highPrice"]),("40","65"))
        self.assertNotIn("price",family["offers"][0])
        self.assertEqual([v["sku"] for v in family["variants"]],["WS","WL"])
        offers=family["variants"][0]["offers"]
        self.assertEqual([o["price"] for o in offers],["40","35"])
        self.assertIn("Gold",offers[1]["fields"][0]["conditions"])
        self.assertEqual(offers[0]["fields"][0]["recordUrl"],PAGE)
        self.assertIn("@graph[3].price",offers[0]["fields"][0]["recordLocator"])
        self.assertEqual(offers[0]["fields"][0]["checkedAt"],STAMP)

    def test_shipping_returns_brand_manufacturer_and_reviews_have_dated_source_locators(self):
        product={"@type":"Product","name":"Cabinet pull","description":"Brushed brass, 90 mm",
                 "brand":{"@type":"Brand","name":"Axis"},"manufacturer":{"@id":"#factory"},
                 "aggregateRating":{"ratingCount":80,"reviewCount":31,"ratingValue":4.4},
                 "review":{"author":{"name":"Reviewer"},"reviewBody":"Matches dimensions."},
                 "offers":{"price":"15.99","priceCurrency":"EUR","shippingDetails":[
                     {"shippingDestination":{"addressCountry":"DE"},"shippingRate":{"value":0,"currency":"EUR"},
                      "deliveryTime":{"transitTime":{"minValue":2,"maxValue":4,"unitCode":"DAY"}}},
                     {"shippingDestination":{"addressCountry":"GB"},"shippingRate":{"value":6,"currency":"GBP"}}],
                     "hasMerchantReturnPolicy":{"applicableCountry":"DE","merchantReturnDays":30,"returnFees":"ReturnFeesCustomerResponsibility"}}}
        p=extract(ld([product,{"@type":"Organization","@id":"#factory","name":"Foundry West"}]))[0]
        self.assertEqual((p["brand"],p["manufacturer"]),("Axis","Foundry West"))
        fields={row["field"]:row for row in p["fields"]}
        self.assertEqual(fields["ratingCount"]["value"],"80")
        self.assertEqual(fields["reviewCount"]["value"],"31")
        self.assertNotIn("sales",fields)
        rows=p["offers"][0]["fields"]
        rates=[r for r in rows if r["field"]=="shippingRate"]
        self.assertEqual([r["currency"] for r in rates],["EUR","GBP"])
        self.assertIn("value 0",rates[0]["value"])
        self.assertIn("DE",rates[0]["conditions"])
        self.assertIn("GB",rates[1]["conditions"])
        self.assertIn("transitTime",{r["field"] for r in rows})
        self.assertIn("merchantReturnDays",{r["field"] for r in rows})
        self.assertTrue(all(r["recordLocator"] and r["source"]==PAGE for r in rows))

    def test_itemlist_position_and_listed_price_are_never_sales(self):
        graph={"@type":"ItemList","itemListElement":[{"@type":"ListItem","position":1,"item":{"@type":"Product","name":"Clamp","sku":"C/1","url":"/c1","offers":{"@type":"Offer","inventoryLevel":{"value":12},"price":8}}},
                                                       {"@type":"ListItem","position":2,"item":{"@id":"#two"}}]}
        data=extract('<link rel="canonical" href="/category">'+ld([graph,{"@id":"#two","@type":"Product","name":"Wrench","url":"/wrench"}]))
        self.assertEqual([p["name"] for p in data],["Clamp","Wrench"])
        self.assertIsNone(data[0]["canonicalUrl"]);self.assertIsNone(data[1]["canonicalUrl"])
        self.assertNotIn("currency",data[0]["offers"][0])
        self.assertFalse(any(r["field"]=="position" for p in data for r in p["fields"]))
        self.assertEqual(data[1]["offers"],[])

    def test_visible_microdata_metadata_conflict_and_missing_facts(self):
        page=('<div itemscope itemtype="https://schema.org/Product"><h1 itemprop="name">Blue cup</h1>'
              '<span itemprop="sku">C01</span><span itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
              '<meta itemprop="priceCurrency" content="USD"><span itemprop="price">12</span>'
              '<link itemprop="availability" href="https://schema.org/OutOfStock"></span></div>'
              '<meta property="og:type" content="product"><meta property="og:title" content="Blue cup">'
              '<meta property="product:price:amount" content="14"><meta property="product:price:currency" content="USD">')
        p,m=extract(page)
        self.assertEqual((p["sku"],p["offers"][0]["price"]),("C01","12"))
        self.assertIn("itemprop=price",next(r for r in p["offers"][0]["fields"] if r["field"]=="price")["recordLocator"])
        self.assertEqual(m["offers"][0]["price"],"14")
        self.assertEqual(m["evidenceKind"],"product-metadata")
        self.assertNotIn("availability",m["offers"][0])
        self.assertNotIn("manufacturer",m)
        self.assertTrue(all(row["recordUrl"]==PAGE for row in m["fields"]))
        self.assertEqual(extract('<title>Trade text</title><p>Offers for our sale</p><meta name="description" content="Buy products">'),[])

    def test_visible_spec_sheet_is_limited_to_named_product_and_never_guesses_currency(self):
        html='<h1>Handle kit</h1><dl><dt>SKU</dt><dd>H20</dd><dt>Price</dt><dd>From $15–$20, depending on color</dd></dl>'
        html+='<table><tr><th>Manufacturer</th><td>North House</td></tr><tr><th>Review count</th><td>92</td></tr></table>'
        p=extract(html)[0]
        self.assertEqual((p["name"],p["sku"],p["manufacturer"]),("Handle kit","H20","North House"))
        price=next(r for r in p["fields"] if r["field"]=="displayPrice")
        self.assertIn("depending on color",price["value"])
        self.assertNotIn("currency",price)
        self.assertIn("dd",price["recordLocator"])
        self.assertEqual(p["offers"],[])
        self.assertEqual(extract(html.replace("<h1>Handle kit</h1>","")),[])

    def test_standalone_linked_offer_and_referenced_conflicts(self):
        item={"@type":"Offer","itemOffered":{"name":"Fixture","sku":"FIX"},"price":"17","priceCurrency":"USD"}
        r=extract(ld(item))
        self.assertEqual(r[0]["sku"],"FIX");self.assertEqual(r[0]["offers"][0]["price"],"17")
        graph=[{"@type":"Product","name":"Fixture","offers":{"@id":"#shared"}},
               {"@id":"#shared","@type":"Offer","price":12},{"@id":"#shared","@type":"Offer","price":14}]
        self.assertEqual([o["price"] for o in extract(ld(graph))[0]["offers"]],["12","14"])

    def test_bounds_non_product_urls_and_cycles(self):
        many=[{"@type":"Product","sku":str(i),"name":"Sample","url":"javascript:alert(1)"} for i in range(MAX_PRODUCTS+20)]
        data=extract(ld(many))
        self.assertEqual(len(data),MAX_PRODUCTS)
        self.assertTrue(all(p["url"] is None for p in data))
        cyclic={"@type":"ProductGroup","@id":"#g","name":"Family","hasVariant":{"@id":"#g"}}
        family=extract(ld(cyclic))[0]
        self.assertEqual(family["name"],"Family");self.assertEqual(family["variants"],[])
        self.assertEqual(extract('<script type="application/ld+json">{!}</script>'),[])
        self.assertEqual(extract_products("<p/>","javascript:alert(1)"),[])


if __name__=="__main__":unittest.main()

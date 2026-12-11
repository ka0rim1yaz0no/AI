import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from threading import Event
from unittest.mock import patch

import evidence_prices as ep
from sources import SourceError


STAMP="2026-12-08T00:15:00+00:00"
MODEL="Huawei Mate 60 Pro"
PRODUCT=MODEL+" 5G Dual SIM 12GB+512GB (China Version)"
ITEM="https://www.ebay.com/itm/123456789012"


def guide():
    return """<h3>建议零售价（首发）</h3><table><tr><th>预售/开售时间</th><th>价格（元）</th></tr>
    <tr><td>Mate 60 Pro</td><td>HUAWEI Mate 60 Pro 12GB+256GB</td><td>开售：2023年09月08日 10:08</td><td>6499</td></tr>
    <tr><td>HUAWEI Mate 60 Pro 12GB+512GB</td><td>开售:2023年08月29日 12:08</td><td>6999</td></tr>
    <tr><td>HUAWEI Mate 60 Pro+ 16GB+512GB</td><td>开售：2023年09月25日 10:08</td><td>8999</td></tr></table>"""


def offer(**changes):
    return {"@type":"Offer","name":PRODUCT+" - Cyan","sku":"XTM803891","url":ep.XTECHZ+"?variant=43957921284312",
            "price":"2,030.00","priceCurrency":"SGD","availability":"http://schema.org/InStock",
            "itemCondition":"http://schema.org/NewCondition","priceValidUntil":"2027-12-08",**changes}


def shop(offers):
    return '<script type="application/ld+json">'+json.dumps({"@type":"Product","name":PRODUCT,"offers":offers})+"</script>"


class NamedEvidence(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(ep._xtechz_last_seen,{},clear=True))

    def test_competitor_search_preserves_independent_publishers_and_partial_failures(self):
        name="DeWalt DCD791"
        manufacturer="https://first.example/products/dewalt-dcd791"
        alias="https://en.shop.first.example/products/dewalt-dcd791-pack"
        retailer="https://second.example/products/dewalt-dcd791"
        interruption=SourceError("The parallel price search did not answer.")
        failures=[]

        def search(query, language, **options):
            if "dealer shop model" in query:
                return [alias, retailer]
            if "retailer buy price" in query:
                return [manufacturer]
            raise interruption

        with patch("evidence_prices.discover",side_effect=search):
            urls=ep.discover_exact(name,sales=True,competitor=True,on_failure=failures.append)

        self.assertEqual(urls,[manufacturer,retailer,alias])
        self.assertEqual(failures,[interruption])

    def test_name_search_pivots_to_a_verified_gtin_and_reopens_a_new_seller(self):
        from test_site_crawl import Publisher, html

        name = "Example Tools Cedar Wrench"
        official = "https://first.example/products/cedar-wrench"
        independent = "https://second.example/products/cedar-wrench-442"
        wrong_pack = "https://third.example/products/cedar-wrench-pack"
        gtin = "012345678905"

        def fixture(url, title, barcode, amount):
            product = {"@type":"Product", "name":title, "gtin12":barcode, "sku":"WT15", "url":url,
                       "offers":{"@type":"Offer", "price":amount, "priceCurrency":"USD",
                                 "itemCondition":"https://schema.org/NewCondition", "availability":"https://schema.org/InStock"}}
            return html(title, '<script>Shopify.shop = "test.myshopify.com"; Shopify.country = "US";</script>'
                        '<script type="application/ld+json">'+json.dumps(product)+'</script>')

        pages = {"https://" + host + "/robots.txt":"User-agent: *\nAllow: /" for host in ("first.example", "second.example", "third.example")}
        pages.update({official:fixture(official,name,gtin,"20.50"),
                      independent:fixture(independent,"Cedar model WT15",gtin,"17.50"),
                      wrong_pack:fixture(wrong_pack,"Cedar model WT15 six-pack","012345678912","12.00")})

        def search(query, language, **options):
            if "made-in-china" in query:
                return []
            if gtin in query:
                self.assertIn("-site:first.example",query)
                return [official, independent, wrong_pack]
            return [official]

        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("ebay_auto.configured",return_value=False), \
             patch("evidence_prices.discover",side_effect=search), patch("site_crawl.pace"), \
             patch("site_crawl.read_public",side_effect=Publisher(pages)):
            result = ep.product_evidence({}, {"name":name,"kind":"user-named"}, "CN_US", competitor=True)
        offers = [r for r in result["observations"] if r["priceRole"] == "merchant-retail-ask"]
        self.assertEqual([(r["recordUrl"],r["amount"]) for r in offers],[(official,"20.50"),(independent,"17.50")],result["attempts"])
        self.assertTrue(all(r["catalogIdentityEvidence"][0]["recordUrl"] == r["recordUrl"] for r in offers))
        self.assertTrue(any(a["sourceName"] == "Exact catalog-ID search" for a in result["attempts"]))
        self.assertFalse(any(r.get("priceRole") == "merchant-buyer-shipping" for r in result["facts"]))

    def test_pivot_requires_current_same_page_ids_and_an_exact_model_package(self):
        stamp = ep.now()
        url = "https://seller.example/products/wrench"
        seed = {"priceRole":"merchant-retail-ask", "status":"sourced", "recordUrl":url, "recordLocator":"offers.price",
                "checkedAt":stamp, "variant":"Example Cedar WT15 with Case", "brand":"Example", "mpn":"WT15", "packQuantity":1}
        proof = [{"field":field,"value":value,"recordUrl":url,"recordLocator":"Product."+field,"checkedAt":stamp}
                 for field,value in (("brand","Example"),("mpn","WT15"))]
        row = {**seed,"catalogIdentityEvidence":proof}
        clock = ep.boundary(stamp)
        self.assertIsNone(ep.verified_catalog_identity([seed],clock))
        self.assertIsNone(ep.verified_catalog_identity([{**row,"recordUrl":"https://other.example/products/wrench"}],clock))
        with patch("evidence_prices.discover") as search:
            self.assertEqual(ep.catalog_followup([row],[],"Example Cedar WT15","CN_US",clock,time.monotonic()),([],[]))
            search.assert_not_called()
        kind,value,_,_ = ep.verified_catalog_identity([row],clock)
        self.assertTrue(ep.same_catalog_offer({**row,"variant":"WT15 Example Cedar with Case"},row,kind,value))
        self.assertFalse(ep.same_catalog_offer({**row,"variant":"Example Cedar WT15 without Case"},row,kind,value))
        self.assertFalse(ep.same_catalog_offer({**row,"packQuantity":2},row,kind,value))
        barcode = "012345678905"
        same_barcode = {**row,"gtin":barcode,"variant":"Example Cedar WT15 black with Case"}
        self.assertFalse(ep.same_catalog_offer({**same_barcode,"variant":"Example Cedar WT15 red with Case"},
                                               same_barcode,"gtin","00"+barcode))

    def test_same_auction_keeps_verified_original_and_separate_amounts(self):
        from ux_auction_export import EXPORT, HAMMER, REFERENCE

        lot = "https://www.govdeals.com/en/asset/736/6259"
        archive = "https://uxsearch.app/sold/example-abcdef123456"
        moment = {"observationDate":"2026-12-04", "amount":"140.00"}
        official = {**moment, "priceRole":HAMMER, "recordUrl":lot}
        mirror = {**moment, "priceRole":HAMMER, "recordUrl":archive, "listingUrl":lot}
        review = {**mirror, "priceRole":REFERENCE, "recordUrl":EXPORT, "marketRecordUrl":archive}
        disagreement = {**review, "amount":"144.00"}
        self.assertEqual(ep.distinct_auction_facts([review, official, mirror, disagreement]), [official, disagreement])

    def test_launch_price_uses_source_date_variant_and_role(self):
        rows=ep.launch_prices(MODEL,guide(),STAMP)
        self.assertEqual([r["value"] for r in rows],["CNY 6499","CNY 6999"])
        self.assertEqual([r["observationDate"] for r in rows],["2023-09-08","2023-08-29"])
        one=ep.launch_prices(MODEL+" 512GB",guide(),STAMP)
        self.assertEqual(len(one),1)
        self.assertEqual(one[0]["priceRole"],"historical-manufacturer-rrp")
        self.assertFalse(one[0]["useForCost"])
        self.assertFalse(ep.launch_prices(MODEL,guide().replace("建议零售价（首发）","二手售价"),STAMP))
        self.assertFalse(ep.launch_prices(MODEL,guide().replace("2023年","2039年"),STAMP))

    def test_primary_merchant_variant_currency_availability_and_validity(self):
        result=ep.xtechz_offers(MODEL+" cyan 512GB",shop([offer()]),STAMP)
        self.assertEqual(len(result),1)
        self.assertEqual((result[0]["value"],result[0]["currency"],result[0]["sku"]),("SGD 2,030.00","SGD","XTM803891"))
        self.assertTrue(result[0]["offerUrl"].endswith("43957921284312"))
        self.assertFalse(result[0]["useForCost"])
        for request in (MODEL+" silver",MODEL+" 1TB",MODEL+" refurbished",MODEL+"+"):
            self.assertFalse(ep.xtechz_offers(request,shop([offer()]),STAMP))
        for changes in ({"priceValidUntil":"2026-12-07"},{"priceCurrency":"USD"},{"availability":"http://schema.org/OutOfStock"},
                        {"itemCondition":"http://schema.org/UsedCondition"},{"priceSpecification":{"minPrice":"1"}},
                        {"name":"Huawei Mate 60 Pro+ - Cyan"},{"price":"20,30.00"}):
            with self.subTest(changes=changes):
                self.assertFalse(ep.xtechz_offers(MODEL,shop([offer(**changes)]),STAMP))
        self.assertFalse(ep.xtechz_offers(MODEL,shop([offer(),offer(price="400.00")]),STAMP))

    def test_stock_is_bound_to_model_sku_and_current_public_label(self):
        body='<h1>Huawei Mate 60 Pro</h1><span itemprop="sku">HWMT60PR</span><span class="stock unavailable">Out of stock</span><meta property="product:price:amount" content="1399">'
        rows=ep.giztop_stock(MODEL,body,STAMP)
        self.assertEqual(rows[0]["value"],"Out of stock")
        self.assertNotIn("amount",rows[0])
        for other in (body.replace("Mate 60 Pro","Mate 60 Pro+"),body.replace("HWMT60PR","other")):
            self.assertFalse(ep.giztop_stock(MODEL,other,STAMP))

    def test_fresh_check_from_empty_history_preserves_sources_roles_and_failure(self):
        def read(url,deadline):
            if url==ep.HUAWEI_GUIDE:return guide()
            if url==ep.XTECHZ:return shop([offer()])
            raise SourceError("The site returned HTTP 429.")
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("evidence_prices.fixed_record",side_effect=read) as probe, \
             patch("evidence_prices.discover",return_value=[]),patch("ebay_auto.configured",return_value=False), \
             patch("auction_sale_sources.discover",return_value=[]), \
             patch("ebay_listings.open_html") as ebay_html:
            dossier=ep.product_evidence({},MODEL,"CN_US",as_of=stamp,marketplace="eBay")
            repeat=ep.product_evidence({"productEvidence":dossier},MODEL,"CN_US",as_of=stamp,marketplace="eBay",refresh=True)
            ebay_html.assert_not_called()
        self.assertEqual(probe.call_count,6)
        self.assertEqual(len(repeat["facts"]),2)
        self.assertEqual(repeat["observations"][0]["currency"],"SGD")
        self.assertIn("Product Research",dossier["nextStep"])
        self.assertEqual({a["sourceName"]:a["status"] for a in dossier["attempts"]},
                         {"Huawei China purchase guide":"confirmed","XTECHZ+ Singapore":"confirmed","Giztop":"unavailable",
                          "Public product-page discovery":"opened-no-match","U.S. completed auction archive":"opened-no-match",
                          "UX Search (uxsearch.app)":"unavailable"})
        self.assertTrue(all(r["recordUrl"] and r["recordLocator"] and r["checkedAt"] and not r["useForCost"] for r in dossier["facts"]+dossier["observations"]))

    def test_ebay_manual_references_keep_exact_listing_and_private_text_local(self):
        refs=ep.ebay_references({"name":MODEL,"productUrl":ITEM})
        self.assertEqual(refs[0]["url"],ITEM)
        self.assertIn("_nkw=Huawei+Mate+60+Pro",refs[1]["url"])
        self.assertIn("LH_Sold=1",refs[1]["url"])
        self.assertTrue(all(row["status"]=="Manual check" for row in refs))
        custom=ep.ebay_references({"name":"Breville Bambino BES450"})
        self.assertIn("_nkw=Breville+Bambino+BES450",custom[0]["url"])
        offscope=ep.ebay_references({"name":"My private supplier order"})
        self.assertTrue(all("private" not in row["url"] for row in offscope))

    def test_private_information_does_not_become_a_search(self):
        self.assertFalse(ep.shareable_model("Huawei Mate 60 Pro Alice Smith"))
        self.assertFalse(ep.shareable_model("please email my supplier"))
        self.assertTrue(ep.shareable_model("Huawei Mate 60 Pro 512GB Black"))
        self.assertFalse(ep.acceptable_model("Huawei Mate 60 Pro Black","Huawei Mate 60 Pro Silver"))

    def test_adafruit_name_and_pronoun_cost_followup_use_the_exact_product(self):
        from conversation import respond
        from test_site_crawl import Publisher, html

        name="Adafruit 4313 display"
        ask="give me the base price of it and the profit that i can make when i sell it to us including the tax and shipping fees"
        url="https://www.adafruit.com/product/4313"
        variant='Adafruit 1.3" 240x240 Wide Angle TFT LCD Display with MicroSD'
        listing={"@type":"Product","name":variant,"sku":"4313","url":url,
                 "offers":{"@type":"Offer","price":"16.95","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        fetch=Publisher({"https://www.adafruit.com/robots.txt":"User-agent: *\nAllow: /",
                         url:html(variant,'<script type="application/ld+json">'+json.dumps(listing)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=fetch), \
             patch("site_crawl.pace"),patch("conversation.interpret_name") as model, \
             patch("evidence_prices.discover",return_value=[]), \
             patch("investment_checks.add_cost_checks",side_effect=lambda report,_:report):
            product=respond({"query":name,"direction":"CN_US"})
            recovered=respond({"query":ask,"direction":"CN_US","messages":[{"role":"user","content":name},
                              {"role":"assistant","content":"It is a monochrome OLED display."}]},
                              {"kind":"general","title":name,"direction":"CN_US"})
            followup=respond({"query":ask,"direction":"CN_US"},product)
        model.assert_not_called()
        for result in (product,recovered,followup):
            self.assertIn("USD 16.95",result["answer"])
            self.assertIn(variant,result["answer"])
            self.assertNotIn("monochrome OLED",result["answer"])
            self.assertEqual(result["productEvidence"]["observations"][0]["recordUrl"],url)
            self.assertNotIn("unitPrice",result["economicInputs"])

    def test_cart_only_page_cannot_supply_its_structured_price_as_a_public_offer(self):
        from test_site_crawl import Publisher, SHOP, html

        url=SHOP+"/products/drive-kit-t200"
        name="Drive Kit T200"
        listing={"@type":"Product","name":name,"url":url,"sku":"T200",
                 "offers":{"@type":"Offer","price":"249.00","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        structured='<script type="application/ld+json">'+json.dumps(listing)+'</script>'
        for block, gated in (("<button>See Price in Cart</button>", True), ("<p>Item price $249.00</p>", False)):
            with self.subTest(gated=gated):
                publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /", url:html(name, structured+block)})
                with patch("site_crawl.read_public", side_effect=publisher), patch("site_crawl.pace"):
                    roles={row["priceRole"] for row in ep.merchant_record(url,name,"CN_US")}
                    if gated:
                        self.assertIn("merchant-conditional-price",roles)
                        self.assertNotIn("merchant-retail-ask",roles)
                    else:
                        self.assertIn("merchant-retail-ask",roles)

    def test_name_only_lookup_keeps_merchant_price_shipping_and_sales_separate(self):
        from conversation import respond
        from test_site_crawl import Publisher, SHOP, html

        url=SHOP+"/products/folding-laptop-stand"
        name="Folding laptop stand"
        today=datetime.now(timezone.utc).date().isoformat()
        listing={"@type":"Product","name":name,"sku":"LS100","url":url,
                 "additionalProperty":{"@type":"PropertyValue","name":"Units sold","value":12,
                                       "periodStart":today,"periodEnd":today,"country":"US"},
                 "aggregateRating":{"@type":"AggregateRating","ratingCount":900},
                 "offers":{"@type":"Offer","price":"24.95","priceCurrency":"USD","availability":"https://schema.org/InStock",
                           "shippingDetails":{"@type":"OfferShippingDetails",
                                              "shippingDestination":{"@type":"DefinedRegion","addressCountry":"US","addressRegion":"WA"},
                                              "shippingRate":{"@type":"MonetaryAmount","value":"5.25","currency":"USD"}}}}
        fetch=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                         url:html(name,'<script type="application/ld+json">'+json.dumps(listing)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=fetch), \
             patch("site_crawl.pace"),patch("evidence_prices.discover_exact",return_value=[url]) as find, \
             patch("investment_checks.add_cost_checks",side_effect=lambda report,_:report):
            r=respond({"query":name,"direction":"CN_US"})
        self.assertTrue(all(ep.subject_name(call.args[0])==name and call.kwargs["sales"] for call in find.call_args_list))
        self.assertEqual({(call.args[1],call.kwargs.get("china_sellers",False)) for call in find.call_args_list},
                         {("CN_US",False),("US_CN",True)})
        dossier=r["productEvidence"]
        self.assertEqual(dossier["observations"][0]["value"],"USD 24.95")
        delivery=next(row for row in dossier["facts"] if row["priceRole"]=="merchant-buyer-shipping")
        sales=next(row for row in dossier["facts"] if row["priceRole"]=="merchant-reported-sold-units")
        self.assertEqual((delivery["value"],delivery["country"],delivery["destinationRegion"]),("USD 5.25","US","WA"))
        self.assertEqual((sales["quantity"],sales["periodStart"],sales["periodEnd"]),(12,today,today))
        self.assertTrue(all(row["recordUrl"]==url and row["recordLocator"] and not row["useForCost"] for row in (delivery,sales)))
        for field in ("unitPrice","sellingPrice","freight","sellable"):
            self.assertNotIn(field,r["economicInputs"])

    def test_county_timeout_keeps_an_exact_merchant_sales_record(self):
        from test_site_crawl import Publisher, SHOP, html

        name="Allagash White 6-Pack"
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        today=stamp[:10]
        url=SHOP+"/products/allagash-white-6-pack"
        wrong_url=SHOP+"/products/allagash-white-12-pack"
        search_started=Event()

        def county(*args,**kwargs):
            self.assertTrue(search_started.wait(3),"The merchant lookup must start before the county request finishes.")
            raise TimeoutError("County request timed out.")

        def search(query,language,**options):
            self.assertIn("Allagash White 6-Pack",query)
            search_started.set()
            return [wrong_url,url]

        def listing(title,product_url,count):
            record={"@type":"Product","name":title,"sku":"test-sku","url":product_url,
                    "additionalProperty":{"@type":"PropertyValue","name":"Units sold","value":count,
                                          "periodStart":today,"periodEnd":today,"country":"US"}}
            return html(title,'<script type="application/ld+json">'+json.dumps(record)+'</script>')

        fetch=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",url:listing(name,url,12),
                         wrong_url:listing("Allagash White 12-Pack",wrong_url,99)})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("county_sales.observations",side_effect=county), \
             patch("site_crawl.read_public",side_effect=fetch),patch("site_crawl.pace"), \
             patch("evidence_prices.discover",side_effect=search),patch("ebay_auto.configured",return_value=False):
            dossier=ep.product_evidence({},name,"CN_US",as_of=stamp)

        sold=[row for row in dossier["facts"] if row["priceRole"]=="merchant-reported-sold-units"]
        self.assertEqual([(row["quantity"],row["periodEnd"],row["recordUrl"]) for row in sold],[(12,today,url)])
        self.assertTrue(any(attempt["sourceName"]=="Montgomery County Alcohol Beverage Services" and attempt["status"]=="unavailable"
                            for attempt in dossier["attempts"]))
        self.assertFalse(any("dated product-level sold count" in summary for summary in dossier["summary"]))

    def test_any_identified_product_checks_exact_public_sales_in_both_trade_directions(self):
        from test_site_crawl import Publisher, SHOP, html

        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        day=stamp[:10]
        for name, route, country in (("Ruffwear Front Range Dog Harness", "CN_US", "US"),
                                      ("Leifheit CleanTenso Steam Mop", "US_CN", "CN")):
            with self.subTest(name=name,route=route):
                subject={"name":name,"kind":"user-named"}
                url=SHOP+"/pdp/50182"
                wrong=SHOP+"/pdp/50187"

                def listing(title, record, volume):
                    item={"@type":"Product","name":title,"url":record,"sku":record.rsplit("/",1)[-1],
                          "additionalProperty":{"@type":"PropertyValue","name":"Units sold","value":volume,
                                                "periodStart":day,"periodEnd":day,"country":country}}
                    return html(title,'<script type="application/ld+json">'+json.dumps(item)+'</script>')

                publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",url:listing(name,url,13),
                                     wrong:listing(name+" Replacement Pad",wrong,999)})
                with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("evidence_prices.discover",return_value=[wrong,url]) as search, \
                     patch("site_crawl.read_public",side_effect=publisher),patch("site_crawl.pace"), \
                     patch("ebay_auto.configured",return_value=False):
                    report=ep.product_evidence({},subject,route,as_of=stamp)
                self.assertTrue(any("units sold" in call.args[0] or "销量" in call.args[0] for call in search.call_args_list))
                self.assertEqual(any("ships from China United States duties included" in call.args[0]
                                     for call in search.call_args_list),route=="CN_US")
                actual=[(r["recordUrl"],r["country"],r["quantity"]) for r in report["facts"] if r["priceRole"]=="merchant-reported-sold-units"]
                self.assertEqual(actual,[(url,country,13)])

    def test_broad_category_opens_a_product_page_for_a_comparable_price(self):
        from test_site_crawl import Publisher, SHOP, html

        category=SHOP+"/collections/vintage-scotch"
        item=SHOP+"/products/vintage-scotch-whisky-1998"
        title="Example Distillery 1998 Vintage Scotch Whisky"
        data={"@type":"Product","name":title,"sku":"W-1998","url":item,
              "offers":{"@type":"Offer","price":"159.99","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        sample=html(title,'<script type="application/ld+json">'+json.dumps(data)+'</script>')
        publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",item:sample,
                             category:html("Vintage Scotch Whisky",f'<a href="{item}">{title}</a>')})
        subject={"name":"Vintage Scotch Whisky","kind":"user-named"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("evidence_prices.discover",return_value=[category]), \
             patch("site_crawl.read_public",side_effect=publisher),patch("site_crawl.pace"), \
             patch("ebay_auto.configured",return_value=False):
            dossier=ep.product_evidence({},subject,"CN_US")
        self.assertEqual(dossier["observations"],[])
        comparable,=[row for row in dossier["facts"] if row["priceRole"]=="merchant-comparable-ask"]
        self.assertEqual((comparable["variant"],comparable["value"],comparable["recordUrl"]),(title,"USD 159.99",item))
        self.assertFalse(comparable["useForCost"])

    def test_refused_product_source_moves_to_independent_publisher(self):
        from sources import SourceHTTPError

        name="DeWalt DCD791"
        stamp=ep.now()
        blocked="https://www.blocked.example/products/dewalt-dcd791"
        alias="https://m.blocked.example/products/dewalt-dcd791"
        empty="https://empty.example/products/dewalt-dcd791"
        valid="https://retailer.example/products/dewalt-dcd791"
        row={"priceRole":"merchant-retail-ask","variant":name,"status":"sourced","value":"USD 120.00",
             "recordUrl":valid,"checkedAt":stamp,"recordLocator":"Product.Offer.price"}

        def read(url,*args,**kwargs):
            if url==blocked:
                raise SourceHTTPError(403)
            if url==alias:
                self.fail("A second address for the publisher that refused access must not be tried")
            return [row] if url==valid else []

        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("evidence_prices.discover_exact",return_value=[blocked,alias,empty,valid]), \
             patch("evidence_prices.merchant_record",side_effect=read),patch("ebay_auto.configured",return_value=False):
            report=ep.product_evidence({},name,"CN_US",as_of=stamp)
        self.assertEqual(report["observations"],[row])
        refusal=next(check for check in report["attempts"] if check["url"]==blocked)
        self.assertEqual((refusal["status"],refusal["httpStatus"]),("blocked",403))

    def test_saved_county_sales_keep_original_check_with_a_fresh_price(self):
        import county_sales

        name="Allagash White 6-Pack"
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        original="2026-12-06T10:00:00+00:00"
        price={"priceRole":"county-retail-ask","status":"sourced","checkedAt":stamp,
               "value":"USD 10.00","variant":name,"packSize":"6-Pack","observationDate":stamp[:10]}
        saved={"priceRole":"county-reported-sold-units","status":"sourced","checkedAt":original,
               "salesEvidenceMode":"saved-publisher-record","label":"Montgomery County retail cases sold",
               "value":"12 cases","variant":name,"packSize":"6-Pack","periodStart":"2026-11-01","periodEnd":"2026-11-30"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("county_sales.observations",return_value=[price,saved]), \
             patch("evidence_prices.discover",return_value=[]),patch("ebay_auto.configured",return_value=False):
            dossier=ep.product_evidence({},name,"CN_US",as_of=stamp)

        attempts=[check for check in dossier["attempts"] if check["sourceName"]==county_sales.PUBLISHER]
        self.assertEqual(len(attempts),1)
        self.assertEqual(attempts[0]["status"],"unavailable")
        self.assertIn("asking price was verified separately",attempts[0]["reason"])
        self.assertEqual(dossier["facts"],[price,saved])
        self.assertEqual(sum(original in summary for summary in dossier["summary"]),1)

    def test_auction_summary_names_the_underlying_publisher(self):
        name = "Example Cedar Precision Wrench"
        record = {"priceRole":"auction-archive-hammer", "status":"sourced", "sourceName":"GovDeals",
                  "recordUrl":"https://www.govdeals.com/en/asset/736/6259", "value":"USD 140.00",
                  "variant":name, "observationDate":"2026-12-04", "conditions":"One used unit. Pickup only."}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("ebay_auto.configured",return_value=False), \
             patch("evidence_prices.discover",return_value=[]), \
             patch("auction_sale_sources.discover_auction_sales",return_value={"rows":[],"attempts":[]}), \
             patch("tool_resale_records.reviewed_tool_records",return_value={"rows":[record],"attempts":[]}):
            dossier = ep.product_evidence({},name,"CN_US",as_of=ep.now())
        self.assertTrue(any(line.startswith("GovDeals records a USD 140.00 hammer price") for line in dossier["summary"]))
        self.assertFalse(any("UX Search" in line for line in dossier["summary"]))

    def test_combined_landed_cost_and_completed_sale_window_filters_the_dossier(self):
        from product_query_scope import market_day

        name = "Example Cedar Precision Wrench"
        stamp = ep.now()
        today, _ = market_day("US", "eBay", ep.boundary(stamp))
        base = {"priceRole":"marketplace-completed-sale", "status":"sourced", "sourceName":"eBay",
                "marketplace":"ebay-us", "variant":name, "recordLocator":"Completed transaction"}
        old = {**base,"recordUrl":"https://www.ebay.com/itm/123456789012", "transactionId":"old",
               "observationDate":(today - timedelta(days=30)).isoformat(), "value":"USD 30.00"}
        current = {**base,"recordUrl":"https://www.ebay.com/itm/123456789013", "transactionId":"new",
                   "observationDate":(today - timedelta(days=29)).isoformat(), "value":"USD 29.00"}
        attempt = {"sourceName":"eBay", "status":"opened"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("ebay_auto.configured",return_value=False), \
             patch("evidence_prices.discover",return_value=[]), \
             patch("auction_sale_sources.discover_auction_sales",return_value={"rows":[],"attempts":[]}), \
             patch("completed_sale_records.reviewed_completed_sales",return_value={"rows":[old,current],"attempts":[attempt]}):
            query = f"{name}: completed sales in the past 30 days and landed cost"
            dossier = ep.product_evidence({},name,"CN_US",as_of=stamp,marketplace="eBay",order_text=query)
            unrestricted = ep.product_evidence({},name,"CN_US",as_of=stamp,marketplace="eBay",order_text=f"{name}: completed sales and landed cost today")
        self.assertNotIn(old,dossier["facts"])
        self.assertIn(current,dossier["facts"])
        self.assertIn(attempt,dossier["attempts"])
        self.assertFalse(any(old["value"] in line for line in dossier["summary"]))
        self.assertTrue(any(current["value"] in line for line in dossier["summary"]))
        self.assertIn(old,unrestricted["facts"])

    def test_live_sale_checks_preserve_prior_dates_and_distinguish_variant_mismatch(self):
        stamp = ep.now()
        prior = ep.boundary(stamp) - timedelta(days=2)
        base = {"priceRole":"marketplace-completed-sale", "status":"sourced", "sourceName":"eBay", "marketplace":"ebay-us",
                "variant":"FNIRSI HS-02A with KU tip, USB-C cable and bag", "recordLocator":"Item 123456789012 · sold price and date",
                "recordUrl":ITEM, "observationDate":(prior.date() - timedelta(days=1)).isoformat(), "checkedAt":prior.isoformat(),
                "market":"eBay US", "value":"USD 63.00"}
        other = {**base, "priceRole":"marketplace-comparable-sale", "variant":"FNIRSI HS-02A with six tips and stand",
                 "recordUrl":"https://www.ebay.com/itm/234567890123", "conditions":"The original listing shows six tips and a stand."}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("evidence_prices.discover",return_value=[]), \
             patch("ebay_auto.configured",return_value=False), \
             patch("ux_auction_export.lookup_ux_auction_sales",return_value={"rows":[],"attempts":[]}), \
             patch("completed_sale_records.reviewed_completed_sales",return_value={"rows":[base,other],"attempts":[]}):
            dossier = ep.product_evidence({},"FNIRSI HS-02A kit","CN_US",as_of=stamp,live_transactions_only=True,
                                          pango_result={"rows":[],"attempts":[]})
        checks = {row["url"]:row for row in dossier["attempts"] if row.get("url") in {ITEM,other["recordUrl"]}}
        exact, mismatch = checks[ITEM], checks[other["recordUrl"]]
        self.assertEqual(exact["status"],"needs transaction record")
        self.assertEqual(mismatch["status"],"different product or edition")
        for check in (exact,mismatch):
            self.assertEqual(check["checkedAt"],prior.isoformat())
            self.assertEqual(check["observationDate"],base["observationDate"])
            self.assertIn(base["observationDate"],check["reason"])
            self.assertNotIn(base["value"],check["reason"])
        self.assertIn("six tips",mismatch["reason"])
        self.assertIn("six tips",mismatch["scope"])
        self.assertFalse(any(row.get("priceRole") == base["priceRole"] for row in dossier["facts"]))
        comparison, = [row for row in dossier["facts"] if row.get("priceRole") == other["priceRole"]]
        self.assertTrue(comparison["comparisonOnly"])
        self.assertEqual(comparison["checkedAt"],prior.isoformat())

    def test_failed_refresh_preserves_only_a_dated_previous_public_observation(self):
        rows=ep.xtechz_offers(MODEL,shop([offer()]),STAMP)
        ep.remember_xtechz(MODEL,rows,STAMP)
        pending=ep.earlier_xtechz(MODEL,"2026-12-08T22:00:00+00:00")
        self.assertEqual(pending["checkedAt"],STAMP)
        self.assertEqual(pending["priceRole"],"previous-merchant-observation")
        self.assertEqual(pending["availabilityStatus"],"not-reconfirmed")
        self.assertIsNone(ep.earlier_xtechz(MODEL,"2026-12-09T00:15:01+00:00"))
        self.assertIsNone(ep.earlier_xtechz(MODEL+" 1TB",STAMP))
        self.assertIsNone(ep.earlier_xtechz(MODEL+" Black",STAMP))
        ep.remember_xtechz(MODEL,[],"2026-12-08T00:25:00+00:00")
        self.assertIsNone(ep.earlier_xtechz(MODEL,STAMP))


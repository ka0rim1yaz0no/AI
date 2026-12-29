"""Offline reproductions of errors found in public seller and marketplace answers."""
import json
import os
import time
import unittest
from unittest.mock import patch

import catalog_scope
import domestic_checkout_records as checkout
import domestic_delivery_lookup as domestic
import evidence_prices
import price_comparison
import product_investment
import product_prices as prices
import shop_import_catalog
import site_analysis
from test_analyst_reasoning import ask
from test_shop_import_catalog import lead, record
from tradelane_identity import filter_product_matches


class ProductIdentity(unittest.TestCase):
    def test_seller_condition_tags_and_selected_variant_override_new_filter(self):
        for grade in ("Used","Used - Good"):
            self.assertEqual(catalog_scope.merchant_issue(record(title=grade),"123456789",6400),"condition-unconfirmed")
        for tags in (["category:cables-power","condition:Used"], "NS,Condition:Game Only"):
            doc = dict(record(title="Default Title"), tags=tags)
            self.assertEqual(catalog_scope.merchant_issue(doc,"123456789",6400),"condition-unconfirmed")
        self.assertIsNone(catalog_scope.merchant_issue(dict(record(title="New"),tags=["Used","New"]),"123456789",6400))
        for shop in ("World ToGo","JustPressPlayOnline"):
            self.assertFalse(prices.matches("Logitech M185","Logitech M185 wireless mouse",{"seller":shop}))
            self.assertTrue(prices.matches("Logitech M185","Logitech M185 wireless mouse · New",{"seller":shop}))

    def test_console_controller_matches_brand_generation_and_condition(self):
        query = "Nintendo Switch Pro Controller"
        for other in ("HARGA Pro Controller for Nintendo Switch Wireless & Rechargeable W028",
                      "Nintendo Switch Pro Controller | (GO) (Nintendo Switch)",
                      "Nintendo Switch Pro Controller [Nintendo Switch] · Loose",
                      "Arctic White Wireless Pro Controller Nintendo Switch 1/2 OLED Lite NFC Amiibo",
                      "Official Nintendo Switch 2 Pro Controller",
                      "MOBAPAD M12 Pro Joy-Con Controller for Nintendo Switch 2"):
            with self.subTest(other=other):
                self.assertFalse(prices.matches(query, other))
        self.assertTrue(prices.matches(query, "Nintendo Switch Official Pro Controller"))
        self.assertTrue(prices.matches("Nintendo Switch 2 Pro Controller", "Official Nintendo Switch 2 Pro Controller"))

    def test_set_components_and_preorders_do_not_undercut_the_product(self):
        query = "LEGO 10328 Bouquet of Roses"
        self.assertFalse(prices.matches(query, "Lego Bouquet of Roses 10328 Light Kit"))
        self.assertTrue(prices.matches(query, "LEGO Icons Bouquet of Roses 10328 Building Set"))
        self.assertEqual(prices.count_basis("LEGO Botanicals #10328 822 Pieces", 822), "component")
        self.assertFalse(prices.matches("Moondrop Aria 2", "Pre-order MOONDROP ARIA 2 Earphones"))

    def test_catalog_unit_amount_is_display_only(self):
        row = {"url":lead("store")["listing"],"title":"Wipes 25 count","price":7.79,"packQuantity":25,
               "countBasis":"piece","unitPrice":0.3116,"retailLinkStatus":"blocked","shippingEstimate":4}
        source = prices.competitor_summary({"name":"Shopify","status":"results","listings":[row]},None)
        analysis = prices.market_analysis({"listings":[]},[source],"97201",True)
        self.assertEqual(analysis["lowestAdvertisedPerPiece"]["unitPrice"],0.3116)
        self.assertNotIn("shippingEstimate",analysis["lowestAdvertised"])
        self.assertIsNone(analysis["lowestPerPiece"])
        self.assertIsNone(analysis["lowestConfirmedItem"])

    def test_standard_and_dsp_have_distinct_connectors(self):
        analog = "MOONDROP CHU II 3.5mm Dynamic Driver In-ear Headphone"
        digital = "MOONDROP CHU II DSP Type-C In-ear Headphone"
        self.assertTrue(prices.matches("Moondrop Chu II", analog))
        self.assertFalse(prices.matches("Moondrop Chu II", digital))
        self.assertFalse(prices.matches("Moondrop Chu II 3.5mm", digital))
        self.assertFalse(prices.matches("Moondrop Chu II DSP USB-C", analog))
        self.assertTrue(prices.matches("Moondrop Chu II DSP USB-C", digital))

    @patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"})
    def test_translation_preserves_connector_revision_and_model(self):
        with patch.object(prices, "local_json") as translate:
            for query in ("Moondrop Chu II DSP USB-C", "Moondrop Chu II 3.5mm", "Moondrop Chu II",
                          "Example II DSP USB-C", "Nike Air Force 1 07 white"):
                self.assertEqual(prices.english_query(query), (query,""))
            translate.assert_not_called()
        for result in ("Headphones II USB-C", "Headphones II DSP", "Headphones III DSP USB-C"):
            with patch.object(prices,"local_json",return_value={"message":{"content":json.dumps({"english":result})}}):
                name = "耳机 II DSP USB-C"
                self.assertEqual(prices.english_query(name)[0],name)
        with patch.object(prices,"local_json",return_value={"message":{"content":'{"english":"Headphones II DSP USB-C"}'}}):
            self.assertEqual(prices.english_query("耳机 II DSP USB-C")[0],"Headphones II DSP USB-C")

    def test_selected_option_has_priority_over_multi_model_headline(self):
        query = "Logitech M185 wireless mouse"
        title = "Logitech M185 wireless office mouse M186 upgraded"
        self.assertFalse(prices.matches(query, title))
        for model in ["M185", "M186"]:
            option = "盒装正品" + model + "-灰色"
            self.assertEqual(prices.matches(query, title+" · "+option, {"selectedOption":option}), model=="M185")

    def test_grades_and_second_hand_stores_do_not_establish_new_condition(self):
        name = "iPhone 15 Pro 128GB"
        for grade in ("Excellent", "Very Good", "Good", "Fair", "Grade A", "Refurbished"):
            self.assertFalse(prices.matches(name, name+" · "+grade))
        self.assertFalse(prices.matches(name, name, {"condition":"new", "seller":"Back Market"}))
        self.assertTrue(catalog_scope.uncertain_new_condition(name, description="This is a pre-owned phone."))
        self.assertTrue(prices.matches(name, name+" Natural Titanium Factory Unlocked"))

    def test_capacity_belongs_to_the_phone_and_pro_max_is_a_different_case(self):
        term, note = prices.english_query("苹果 iPhone 15 Pro 128GB 手机壳")
        self.assertEqual(term, "iPhone 15 Pro case")
        self.assertIn("128GB", note)
        self.assertTrue(prices.matches(term, "Slim case for iPhone 15 Pro"))
        self.assertFalse(prices.matches(term, "Slim case for iPhone 15 Pro Max"))
        self.assertIn("128GB", prices.english_query("iPhone 15 Pro 128GB")[0])

    def test_phone_finish_conflict_is_not_a_new_device_price(self):
        term = "iPhone 15 Pro 128GB"
        title = term+" – Black – Unlocked · Space Gray"
        self.assertFalse(prices.matches(term,title,{"selectedOption":"Space Gray"}))
        self.assertFalse(prices.matches(term,title))
        self.assertFalse(prices.matches(term+" Black",term+" · Black or White",{"selectedOption":"White"}))
        self.assertTrue(prices.matches(term,term+" – Black – Unlocked · Black Titanium"))
        self.assertFalse(catalog_scope.option_conflict("iPhone 15 Pro case","Black iPhone 15 Pro case · Red","Red"))

    def test_flash_drive_is_a_specification_and_addresses_remain_private(self):
        term = "SanDisk Ultra 128GB USB 3.0 flash drive"
        self.assertEqual(prices.safe_name(term), term)
        self.assertFalse(prices.safe_name("123 Flash Drive"))
        self.assertFalse(prices.safe_name("123 Main Drive USB 3.0 flash drive"))
        self.assertTrue(prices.matches(term, "128GB USB 3.0 Flash Drive SanDisk Ultra"))
        self.assertFalse(prices.matches(term, "SanDisk Ultra Flair 128GB USB 3.0 flash drive"))
        dual = "SanDisk Ultra 128GB Dual USB 3.0/microUSB Flash Drive"
        self.assertFalse(prices.matches(term, dual))
        self.assertTrue(prices.matches(dual, dual))

    def test_alternate_edition_and_unrelated_kit(self):
        self.assertFalse(prices.matches("Nike Air Force 1 07 white", "Nike Air Force 1 '07 Premium White"))
        self.assertFalse(prices.matches("FNIRSI HS-02A kit","FNIRSI HS-02A Heat Set Nut Kit"))
        self.assertTrue(prices.matches("FNIRSI HS-02A kit","FNIRSI HS-02A Soldering Iron Kit"))

    def test_books_and_merchandise_are_distinct_even_without_a_completed_sale(self):
        title = "Fourth Wing"
        for product in ("Fourth Wing Book Nook Kit", "Fourth Wing Locket Necklace"):
            self.assertFalse(prices.matches(title, product))
            self.assertTrue(prices.matches(product, product))
        row = {"variant":"Fourth Wing Book Nook Kit","priceRole":"merchant-retail-ask"}
        dossier = {"observations":[row], "facts":[dict(row,priceRole="merchant-buyer-shipping"),
                   {"variant":"Fourth Wing Locket Necklace","priceRole":"shop-catalog-price-reference"}],
                   "summary":["Seller quoted USD 59.99 for Fourth Wing Book Nook Kit."]}
        filter_product_matches(dossier, title)
        for field in ("observations", "facts", "summary"):
            self.assertFalse(dossier[field])


class MerchantEvidence(unittest.TestCase):
    def test_bound_mpn_is_valid_only_for_the_exact_known_seller_and_title(self):
        name = "AeroPress Original 85A01"
        title = "AeroPress Coffee Maker - Original"
        _, url, variant = checkout.LIVE_STORES["aeropress-original-85a01"][0]
        self.assertTrue(prices.matches(name,title,{"url":url+"&utm_source=catalog"}))
        for other in (url.replace(variant,"123456789"),url.replace("aeropress.com","elsewhere.example"),
                      url.replace("coffee-maker","travel-kit"),url+"&variant=123"):
            self.assertFalse(prices.matches(name,title,{"url":other}))
        self.assertFalse(prices.matches(name,title+" XL",{"url":url}))
        self.assertFalse(prices.matches(name,title+" 85A02",{"url":url}))

    def test_restricted_domestic_seller_yields_catalog_only_with_no_checkout(self):
        seller, url, variant = checkout.LIVE_STORES["aeropress-original-85a01"][0]
        product = dict(lead("coffee"),listing=url,title="AeroPress Coffee Maker - Original",seller=seller,
                       origin="https://aeropress.com",variantId=variant,optionLabels=[],catalogPriceCents=3995)
        with patch.object(domestic,"discover_sellers",return_value=([product],[])), \
                patch.object(domestic,"web_sellers",return_value=[]), \
                patch.object(domestic,"oregon_tax_rule",return_value=(None,{})), \
                patch.object(domestic,"read_variant",return_value=(None,{"status":"unavailable"})) as verify, \
                patch.object(domestic,"request_quote") as quote:
            rows,_ = domestic.discover_checkout("AeroPress Original 85A01",time.monotonic()+5)
            self.assertEqual(len(rows),1)
            self.assertTrue(rows[0]["comparisonOnly"] and not rows[0]["useForCost"])
            self.assertEqual(rows[0]["matchedProduct"],"AeroPress Original 85A01")
            self.assertNotIn("availabilityStatus",rows[0])
            self.assertIn("USD 39.95",evidence_prices.catalog_summary(rows))
            self.assertIn("尚未",evidence_prices.catalog_summary(rows,zh=True))
            verify.return_value = (None,{"status":"opened-no-match"})
            self.assertEqual(domestic.discover_checkout("AeroPress Original 85A01",time.monotonic()+5)[0],[])
            quote.assert_not_called()

    def test_catalog_conflicts_never_become_summary_claims(self):
        ref = shop_import_catalog._catalog_reference(lead("alpha"),"Example 25mm F2 Fuji X","2026-12-28",{})
        dossier = {"observations":[],"facts":[ref,dict(ref,amount="70.00",value="USD 70.00")]}
        evidence_prices.merge_catalog_references(dossier)
        self.assertEqual(len(dossier["facts"]),1)
        self.assertTrue(dossier["facts"][0]["priceConflict"])
        self.assertIsNone(evidence_prices.catalog_summary(dossier["facts"]))
        dossier["observations"] = [dict(ref,priceRole="merchant-retail-ask")]
        evidence_prices.merge_catalog_references(dossier)
        self.assertEqual(dossier["facts"],[])

    def test_catalog_summary_uses_the_sample_and_never_counts_a_disputed_amount(self):
        base = shop_import_catalog._catalog_reference(lead("alpha"),"Example 25mm F2 Fuji X","2026-12-28",{})
        rows = [dict(base, seller=seller, amount=value, value="USD "+value, priceConflict=seller=="X")
                for seller,value in [("A","25.00"),("B","25.00"),("C","9.00"),("D","150.00"),("X","1.00")]]
        summary = evidence_prices.catalog_summary(rows)
        self.assertIn("4 matching",summary)
        self.assertIn("USD 9.00 to USD 150.00",summary)
        self.assertIn("A and B each list USD 25.00",summary)
        self.assertNotIn("USD 1.00",summary)
        self.assertIn("USD 9.00 至 USD 150.00",evidence_prices.catalog_summary(rows,zh=True))

    @patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_CHAT":"off","AISSISTLY_VISION":"off"})
    def test_exact_branded_model_skips_model_classification_and_preserves_sales_period(self):
        with patch("conversation.interpret_name",side_effect=AssertionError("unneeded model request")):
            report = ask("How many Logitech M185 wireless mice sold on eBay in the past 30 days?")
        scope = report["productQueryScope"]
        self.assertEqual(scope["metric"],"sales")
        self.assertIn("eBay",scope["scope"])
        self.assertIn(scope["window"],report["answer"])
        self.assertIn("sales export from eBay", report["answer"])
        self.assertFalse(scope["items"])

    def test_blocked_catalog_is_visible_but_excluded_from_all_rankings(self):
        row = {"title":"Fuji X lens","url":lead("alpha")["listing"],"price":64,"retailLinkStatus":"blocked",
               "priceWithShipping":69,"shippingEstimate":5,"shippingPostalCode":"97201"}
        source = prices.competitor_summary({"name":"Shopify","status":"results","listings":[row]},None)
        self.assertEqual(source["count"],0)
        self.assertIsNone(source["lowest"])
        self.assertTrue(source["catalogReferences"][0]["comparisonOnly"])
        self.assertNotIn("priceWithShipping",source["catalogReferences"][0])
        result = prices.market_analysis({"listings":[]},[source],"97201",True)
        self.assertIsNone(result["lowestWithShipping"])
        for status in ("condition-unconfirmed","unavailable","amount-unconfirmed","variant-unconfirmed"):
            source = prices.competitor_summary({"name":"Shopify","status":"results",
                                                "listings":[dict(row,retailLinkStatus=status)]}, None)
            self.assertNotIn("catalogReferences",source)

    def test_orderability_exact_option_and_currency(self):
        check = lambda doc: catalog_scope.merchant_issue(doc, "123456789", 6400)
        self.assertIsNone(check(record()))
        self.assertEqual(check(record(id=987654321)), "variant-unconfirmed")
        self.assertEqual(check(record(price=6900)), "amount-unconfirmed")
        self.assertEqual(check(dict(record(), currency="CAD")), "amount-unconfirmed")
        self.assertEqual(check(record(title="Fuji X · Excellent")), "condition-unconfirmed")
        for change in ({"available":False},{"requires_shipping":False},{"requires_selling_plan":True}):
            self.assertEqual(check(record(**change)), "unavailable")

    def test_seller_amount_disagreement_cannot_be_repaired_by_http_200(self):
        url = lead("alpha")["listing"]
        for document, page, expected in ((record(price=5900),"<html/>","amount-unconfirmed"),
                                         (record(),"<html/>","unconfirmed"),
                                         (record(),'<script>Shopify.currency={"active":"USD"}</script>',"responded")):
            with patch("site_crawl.pace"), patch("sources.read_public", side_effect=[
                    (url,"User-agent: *\nAllow: /"), (url,json.dumps(document)), (url,page)]) as read:
                self.assertEqual(prices.retail_link_status(url,time.monotonic()+5,price=64), expected)
                self.assertEqual(read.call_args_list[1].args[0],"https://alpha.example/products/25mm.js")
                self.assertEqual(read.call_count, 3)
        self.assertIsNone(prices.storefront_variant(url+"&variant=2"))

    def test_disallowed_storefront_record_is_not_requested(self):
        url = lead("alpha")["listing"]
        with patch("site_crawl.pace"), patch("sources.read_public",
                return_value=(url, "User-agent: *\nDisallow: /products/25mm.js")) as read:
            self.assertEqual(prices.retail_link_status(url, time.monotonic()+5, price=64), "blocked")
            read.assert_called_once()

    def test_currency_scoped_price_replaces_old_amount_without_reusing_shipping(self):
        url=lead("alpha")["listing"]
        row={"url":url, "price":64, "title":"Example lens", "packQuantity":2, "unitPrice":32,
             "shippingEstimate":5, "priceWithShipping":69, "shippingPostalCode":"97201"}
        fr='<script>Shopify.currency={"active":"EUR"}</script>'
        us='<script>Shopify.currency={"active":"USD"}</script>'
        link='<link rel="alternate" hreflang="en-US" href="/en-us/products/25mm">'
        with patch("site_crawl.pace"),patch("sources.read_public",side_effect=[
                (url,"User-agent: *\nAllow: /"),(url,json.dumps(record(price=5350,sku="A1"))),
                (url,fr+link),(url,us),(url,json.dumps(record(price=6401,sku="A1")))]) as calls:
            sale,=prices.check_retail_leaders([row],time.monotonic()+10)
        self.assertEqual(calls.call_args_list[-1].args[0],"https://alpha.example/en-us/products/25mm.js")
        self.assertEqual((sale["price"],sale["catalogPrice"],sale["unitPrice"]),(64.01,64,32.005))
        self.assertNotIn("priceWithShipping",sale)
        self.assertNotIn("shippingEstimate",sale)
        self.assertEqual(sale["sellerCurrency"],"USD")
        self.assertEqual(row["price"],64)
        self.assertFalse(catalog_scope.same_seller_variant(record(sku="A1"),record(sku="A2"),'123456789'))
        for other in ("//example.org/en-us/products/25mm","/en-us/products/other","/en-us/products/25mm?variant=4"):
            self.assertIsNone(catalog_scope.us_storefront_url(url,link.replace('/en-us/products/25mm',other)))

    def test_lowest_advertised_keeps_foreign_seller_and_us_price_separate(self):
        url=lead("alpha")["listing"]
        with patch("site_crawl.pace"),patch("sources.read_public",side_effect=[
                (url,"User-agent: *\nAllow: /"), (url,json.dumps(record(price=2999))),
                (url,'<script>Shopify.currency={"active":"GBP"}</script>')]):
            row,=prices.check_retail_leaders([{"title":"Example lens","price":38,"url":url}],time.monotonic()+5)
        seller={"title":"Example lens","price":42,"url":lead("beta")["listing"],"sellerCurrency":"USD",
                "retailLinkStatus":"responded","sellerAmount":42}
        source=prices.competitor_summary({"name":"Shopify","status":"results","listings":[seller,row]},None)
        result=prices.market_analysis({"listings":[]},[source],"97201",True)
        self.assertEqual(result["lowestAdvertised"]["price"],38)
        self.assertTrue(result["lowestAdvertised"]["comparisonOnly"])
        self.assertEqual(result["lowestAdvertised"]["sellerAmount"],29.99)
        self.assertEqual(result["lowestConfirmedItem"]["price"],42)
        self.assertEqual(result["lowestItem"]["price"],42)

    def test_defective_option_cannot_win_even_when_feed_calls_it_new(self):
        self.assertEqual(catalog_scope.merchant_issue(record(title="Defective"),"123456789",6400),
                         "condition-unconfirmed")
        self.assertFalse(prices.matches("Sony WH-1000XM5 headphones","Sony WH-1000XM5 headphones · Defective"))

    def test_price_answer_names_lowest_qualified_seller(self):
        first = {"priceRole":"merchant-retail-ask","status":"sourced","currency":"USD","quantity":1,
                 "seller":"Store A","availabilityStatus":"reported-available","amount":"45"}
        second = dict(first,seller="Store B",amount="25",displayOnly=True,comparisonOnly=False,
                      country="US",recordUrl=lead("b")["listing"],recordLocator="Cart",evidenceMode="live-merchant-cart-quote")
        message = product_investment.asking_price_answer("M185",[first,second,dict(first,priceConflict=True,amount="2")])
        self.assertIn("USD 25.00 to USD 45.00",message)
        self.assertIn("lowest was from Store B",message)

    def test_another_offer_from_a_blocked_host_cannot_win(self):
        def status(url, deadline, price, *, evidence):
            return "blocked" if "alpha.example" in url else "responded"
        rows = [{"url":lead(shop)["listing"]+str(i), "title":"25mm lens", "price":value}
                for i,(shop,value) in enumerate([("alpha",8),("alpha",10.99),("beta",19.95),("gamma",25.99)])]
        with patch.object(prices,"retail_link_status",side_effect=status):
            checked = prices.check_retail_leaders(rows, time.monotonic()+5)
        source = prices.competitor_summary({"name":"Shopify","status":"results","listings":checked}, None)
        self.assertEqual((source["count"],source["excludedCount"],source["lowest"],source["median"]),
                         (2,2,19.95,22.97))
        self.assertEqual(checked[1]["retailLinkStatus"],"unconfirmed")
        self.assertNotIn("retailLinkStatus",rows[1])

    def test_conflicting_reference_is_visible_and_ineligible_for_cost(self):
        def fetch(url, *args, **kwargs):
            return "User-agent: *\nAllow: /" if url.endswith("robots.txt") else json.dumps(record(price=6900))
        with patch.object(shop_import_catalog,"discover_sellers",return_value=([lead("alpha")], [])), \
                patch.object(shop_import_catalog,"fetch_record",side_effect=fetch):
            rows,_ = shop_import_catalog.lookup("Example 25mm F2 Fuji X","Example 25mm F2 Fuji X",time.monotonic()+5)
        self.assertTrue(rows[0]["priceConflict"] and rows[0]["comparisonOnly"])
        self.assertFalse(rows[0]["useForCost"] or rows[0]["actionablePrice"])
        self.assertNotIn("availabilityStatus", rows[0])

    def test_discovery_feed_price_is_not_an_exact_margin_input(self):
        item = {"url":"https://www.ebay.com/itm/336558391120","listingId":"336558391120",
                "price":22.99,"title":"ACME V8 2 pack","packQuantity":2,"checkedAt":"2026-12-28"}
        source = {"name":"eBay","listings":[]}
        price_comparison._merge_retail([source], {"ebay":[item]})
        summary = prices.competitor_summary(source, dict(item,price=10))
        self.assertIn("OneFindMe",summary["reason"])
        self.assertEqual(summary["lowest"],22.99)
        self.assertIsNone(summary["priceGap"])
        self.assertNotIn("comparisonOnly",item)

    def test_rating_merge_preserves_distinct_products(self):
        url = "https://audio.example/products/chu"
        item = {"evidenceKind":"structured-product","name":"Moondrop Chu II","url":url,"sku":"analog"}
        rating = {"evidenceKind":"structured-product","name":item["name"],"url":url+"#product",
                  "fields":[{"label":"Review count","value":50}]}
        merged = site_analysis.consolidate_page_records([rating,item],url)
        self.assertEqual(merged,[dict(item, fields=rating["fields"])])
        for other in (dict(rating,sku="dsp"),dict(rating,url=url+"?variant=2"),dict(rating,gtin="123")):
            self.assertEqual(site_analysis.consolidate_page_records([item,other],url),[item,other])

    def test_metadata_does_not_contradict_explicit_stock_by_omission(self):
        tag = {"type":"Page metadata","recordUrl":"https://example.com/product/4313",
               "currency":"USD","price":"16.95","validityStatus":"unknown","observedAt":"2026-12-28T16:00:00Z"}
        offer = dict(tag,type="Offer",price="16.9500",availability="https://schema.org/PreOrder")
        product = {"offers":[tag, offer]}
        self.assertEqual(site_analysis.summary_offers(product), [offer])
        self.assertEqual(len(site_analysis.priced_offers(product)), 2)
        for change in ({"price":"15.95"}, {"availability":"InStock"}, {"currency":"CAD"}, {"conditionalPrice":True}):
            self.assertEqual(len(site_analysis.summary_offers({"offers":[dict(tag,**change),offer]})),2)

    def test_price_answer_separates_sourcing_and_conflicts_from_retail(self):
        ask_row = {"priceRole":"merchant-retail-ask","status":"sourced","currency":"USD","quantity":1,
                   "amount":"12.16","availabilityStatus":"reported-orderable"}
        excluded = [dict(ask_row,amount="5",**change) for change in
                    ({"priceConflict":True},{"priceRole":"marketplace-completed-sale"},{"quantity":10},
                     {"comparisonOnly":True},{"displayOnly":True},
                     {"currency":"CAD"},{"conditionalPrice":True},{"crossBorderOffer":True},
                     {"appliedDiscount":"USD 2.00 automatic discount applied"},{"couponConditions":"Members only"})]
        self.assertIsNone(product_investment.asking_price_answer("M185",excluded))
        answer = product_investment.asking_price_answer("M185",[ask_row,*excluded,dict(ask_row,amount="24.99")])
        self.assertIn("USD 12.16 to USD 24.99",answer)

    @patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_CHAT":"off","AISSISTLY_VISION":"off"})
    def test_direct_question_leads_with_scoped_catalog_evidence_once(self):
        name = "Logitech M185 wireless mouse"
        seller = dict(lead("mouse"), title=name, optionLabels=[], catalogPriceCents=2563)
        row = shop_import_catalog._catalog_reference(seller,name,"2026-12-28T16:00:00Z",{})
        note = evidence_prices.catalog_summary([row])
        dossier = {"subject":name,"facts":[row],"observations":[],"attempts":[],"summary":[note]}
        with patch("evidence_prices.product_evidence",return_value=dossier):
            result = ask("How much does a Logitech M185 wireless mouse cost?")
        self.assertTrue(result["answer"].startswith(note))
        self.assertEqual(result["answer"].count("USD 25.63"),1)
        self.assertIn("unverified",result["answer"])

    def test_cart_total_belongs_to_same_item_destination_and_time(self):
        shipping = {"recordUrl":"https://example.com/cart","offerRecordUrl":"https://example.com/products/original",
                    "postalCode":"97201","variant":"Original","checkedAt":"2026-12-28T16:00:00Z","currency":"USD",
                    "quantity":1,"priceRole":"merchant-buyer-shipping","evidenceMode":"live-merchant-cart-quote"}
        total = dict(shipping,priceRole="merchant-checkout-delivered-price",status="calculated",value="USD 47.90")
        self.assertEqual(evidence_prices.matching_cart_total(shipping,[total]),"USD 47.90")
        for field in ("recordUrl","offerRecordUrl","postalCode","variant","currency","quantity","checkedAt"):
            self.assertIsNone(evidence_prices.matching_cart_total(shipping,[dict(total,**{field:"other"})]))
        self.assertIsNone(evidence_prices.matching_cart_total(shipping,[total,dict(total,value="USD 50.00")]))

    def test_cart_explains_why_the_item_costs_less_than_its_list_price(self):
        product = {"variant":"iPhone 15 Pro case","brand":"Example","mpn":"X01"}
        quote = {"seller":"Example","listing":"https://example.com/products/case?variant=1",
                 "shippingUrl":"https://example.com/cart","priceLocator":"item","shippingLocator":"delivery",
                 "checkedAt":"2026-12-28T16:00:00Z","mode":checkout.LIVE_MODE,"itemTerms":"","shippingTerms":"",
                 "price":"24.50","shipping":"3.99","discount":"10.49","appliedDiscount":"USD 10.49 automatic discount applied"}
        item, freight, total = checkout.quote_rows(product, quote, include_delivery=True)
        self.assertEqual((item["value"],total["value"]),("USD 24.50","USD 28.49"))
        for language in (False, True):
            answer = evidence_prices.cart_summary(freight,"Example","97201",total["value"],zh=language)
            for value in ("USD 24.50","USD 10.49","USD 3.99","USD 28.49"):
                self.assertIn(value,answer)

    @patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_CHAT":"off","AISSISTLY_VISION":"off"})
    def test_ebay_link_and_search_are_not_transactions(self):
        report = ask("https://www.ebay.com/itm/336558391120")
        self.assertTrue(report["listingVerificationNeeded"])
        self.assertIn("current asking price and availability are unverified", report["answer"])
        self.assertNotIn("USD 22.99", report["answer"])
        sales = ask("How many Logitech M185 wireless mice sold on eBay in the past 30 days?")
        self.assertIn("unverified",sales["answer"])

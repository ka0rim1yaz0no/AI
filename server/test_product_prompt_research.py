import os
import json
import unittest
from unittest.mock import patch

import conversation


class ProductPromptResearch(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))

    def ask(self, query, previous=None, **extra):
        return conversation.respond({"query":query,"direction":"CN_US",**extra},previous)

    def test_shopping_request_keeps_catalog_name_for_chat_and_analyst(self):
        import product_prices
        import tradelane_research as lane

        for query, name in (
            ("find me the cheapest make up wipes on AliExpress and compare competitors", "make up wipes"),
            ("Compare AliExpress and Shopify prices for Neutrogena wipes 25 ct", "Neutrogena wipes 25 ct"),
            ("Check AliExpress first for packing cubes", "packing cubes"),
            ("look up make up wipes", "make up wipes"),
            ("give me a table for makeup wipes", "makeup wipes"),
            ("Find me a ceramic mug", "ceramic mug"),
            ("show me the top 5 cheapest phone cases", "phone cases"),
            ("phone case for iPhone 15 Pro", "phone case for iPhone 15 Pro"),
            ("Neutrogena make up wipes 25 count", "Neutrogena make up wipes 25 count"),
            ("Can you look up the cheapest 6mm yoga mat on AliExpress?", "6mm yoga mat"),
            ("LED strip light with competitor analysis", "LED strip light"),
            ("ceramic mugs price", "ceramic mugs"),
            ("Find the cheapest FNIRSI HS-02A kit to Portland 97201", "FNIRSI HS-02A kit"),
        ):
            with self.subTest(query=query), patch("conversation.local_reply",side_effect=AssertionError("Lost product")), \
                    patch("conversation.interpret_name",side_effect=AssertionError("No model needed for a catalog request")):
                self.assertEqual(conversation.market_price_subject(query),name)
                chat = self.ask(query, _preferAliexpress=True)
                tab = lane.analyze({"query":query,"direction":"CN_US","budget":200})["report"]
                self.assertEqual(tab["investmentContext"]["fields"]["budget"]["amount"],"200")
                for report in (chat,tab):
                    product_prices.attach_search(report, query)
                    self.assertEqual(report["priceSearch"]["query"],name)
                    self.assertFalse(report["priceSearch"]["supplierOnly"])
                    self.assertEqual(report["productEvidence"]["subject"],name)
                    self.assertEqual(report["economicInputs"]["quantity"],1)
                    self.assertEqual(report["productEvidence"]["scope"]["preferredSourcing"],"AliExpress")
                    if "97201" in query:
                        self.assertIn("97201",report["priceSearch"]["deliveryDestination"])

    def test_price_lookups_honor_explicit_source_scope(self):
        import product_prices
        query = "Show me the five cheapest makeup wipes on AliExpress only"
        with patch("conversation.product_look",side_effect=AssertionError("No fallback sellers")):
            result = self.ask(query, _preferAliexpress=True)
        product_prices.attach_search(result,query)
        self.assertEqual(result["sourceScope"],"aliexpress-only")
        self.assertEqual(result["priceSearch"],{"query":"makeup wipes","supplierOnly":True})

    def test_sourcing_phrases_send_only_the_catalog_name_to_the_early_and_final_search(self):
        import product_prices as prices
        import tradelane_research as lane
        for query, name in (
            ("Find sources for packing cubes","packing cubes"),
            ("Source ceramic mugs, prioritize AliExpress","ceramic mugs"),
            ("Find an Ali Express supplier for a 12 oz travel mug","12 oz travel mug"),
            ("Find suppliers on AliExpress for packing cubes and compare competitors","packing cubes"),
            ("Find a supplier for ceramic mugs with shipping, tax and duty","ceramic mugs"),
            ("Look for some sources for mechanical keyboards","mechanical keyboards"),
            ("Research the product FNIRSI HS-02A kit on AliExpress first","FNIRSI HS-02A kit"),
            ("Get product data for Neutrogena makeup wipes 25 ct","Neutrogena makeup wipes 25 ct"),
            ("Priority Ali Express for yoga mats","yoga mats"),
        ):
            with self.subTest(query=query):
                payload={"query":query,"direction":"CN_US"}
                expected={"query":name,"supplierOnly":False}
                self.assertEqual(prices.initial_search(payload),expected)
                for report in (self.ask(query,_preferAliexpress=True),lane.analyze(payload)["report"]):
                    prices.attach_search(report,query)
                    self.assertEqual(report["priceSearch"],expected)
                    self.assertEqual(report["productEvidence"]["subject"],name)
                    self.assertEqual(report["productEvidence"]["scope"]["preferredSourcing"],"AliExpress")

    def test_reference_preserves_the_selected_product_and_restricts_private_or_unresolved_text(self):
        import product_prices as prices
        for query in ("Find sources for this product", "Find the sources for it",
                      "Source packing cubes for my account", "Find sources for mugs and yoga mats",
                      "Source ceramic mugs at 123 Main Street", "Get data for client@example.com"):
            with self.subTest(query=query):
                self.assertIsNone(prices.initial_search({"query":query}))
                report=self.ask(query,_preferAliexpress=True)
                prices.attach_search(report,query)
                self.assertNotIn("priceSearch",report)
        q="Find sources for 50 units of travel mugs on Ali Express only"
        first=self.ask(q,_preferAliexpress=True)
        prices.attach_search(first,q)
        self.assertEqual(first["priceSearch"],{"query":"travel mugs","supplierOnly":True,"orderQuantity":50})
        q="Find sources for it"
        follow=self.ask(q,first,_preferAliexpress=True)
        prices.attach_search(follow,q,first)
        self.assertEqual(follow["priceSearch"],first["priceSearch"])
        self.assertEqual(follow["sourceScope"],"aliexpress-only")
        next_query="Find other sources for it"
        expanded=self.ask(next_query,follow,_preferAliexpress=True)
        prices.attach_search(expanded,next_query,follow)
        self.assertFalse(expanded["priceSearch"]["supplierOnly"])
        self.assertEqual(expanded["priceSearch"]["query"],"travel mugs")
        self.assertEqual(expanded["priceSearch"]["orderQuantity"],50)

    def test_photo_sourcing_identifies_the_new_item_before_lookup(self):
        import product_prices as prices
        import tradelane_research as lane
        old=self.ask("LED strip light",_preferAliexpress=True)
        for query in ("Find sources for this photo","Source this item","Compare suppliers for this"):
            with self.subTest(query=query),patch("research.inspect_product_image",return_value={"name":"coffee grinder"}) as inspect:
                payload={"query":query,"direction":"CN_US","image":"fixture"}
                self.assertIsNone(prices.initial_search(payload))
                chat=self.ask(query,old,image="fixture",_preferAliexpress=True)
                tab=lane.analyze(payload,{"kind":"tradelane","report":old})["report"]
                self.assertEqual(inspect.call_count,2)
                for report in (chat,tab):
                    prices.attach_search(report,query,old)
                    self.assertEqual(report["priceSearch"]["query"],"coffee grinder")
                    self.assertEqual(report["priceSearch"]["photoBasis"],"visual category")

    def test_shopping_query_does_not_publish_private_details_or_swallow_other_intents(self):
        for query in (
            "Show me the cheapest item on AliExpress",
            "Compare Adidas Samba and Nike Air Max on AliExpress",
            "check my AliExpress account",
            "Find the cheapest yoga mat for someone@example.com",
            "Check AliExpress for yoga mat\nEmail: private@example.com",
            "What were the completed sales for yoga mat on AliExpress?",
            "Check the price on eBay",
            "Find cheapest yoga mat on eBay",
            "What is AliExpress?",
            "Show me the latest launches on AliExpress",
            "Find me the lowest price for it on AliExpress",
            "Show me the current price",
            "https://www.aliexpress.com/item/1005006735806317.html",
        ):
            with self.subTest(query=query):
                self.assertFalse(conversation.market_price_subject(query))

    def test_photo_market_lookup_reuses_visual_category_without_claiming_exact_brand(self):
        import product_prices

        photo = {"name":"black baseball cap","mark":"","modelLabel":"","candidates":[]}
        with patch("research.inspect_product_image",return_value=photo) as inspect:
            initial = self.ask("Compare prices for this on AliExpress", image="data:image/png;base64,iVBORw0KGgo=",
                               _preferAliexpress=True)
            follow = self.ask("Find the cheapest for it on AliExpress and compare competitors",initial,_preferAliexpress=True)
        inspect.assert_called_once()
        for report in (initial,follow):
            product_prices.attach_search(report,report["query"])
            self.assertEqual(report["priceSearch"]["query"],"black baseball cap")
            self.assertEqual(report["investmentContext"]["candidates"][0]["kind"],"photo category")

    def test_photo_details_drive_search_across_both_tabs_without_changing_a_guess_into_a_sku(self):
        import product_prices
        import tradelane_research as lane

        for query,photo,expected in (
            ("",{"name":"travel packing cubes"},"travel packing cubes"),
            ("How much?",{"name":"yoga mat"},"yoga mat"),
            ("find the lowest price",{"name":"makeup wipes","brandLabel":"Neutrogena","packLabel":"25 ct"},"Neutrogena makeup wipes 25 ct"),
            ("find similar products",{"name":"Samsung Galaxy earbuds","candidates":["Samsung Galaxy Buds"]},"earbuds"),
            ("How much?",{"name":"white Canon EOS R5 mirrorless camera"},"white mirrorless camera"),
            ("show me the 5 cheapest",{"name":"coffee maker","modelLabel":"KD-104"},"KD-104 coffee maker"),
            ("phone case for iPhone 15 Pro",{"name":"phone case"},"phone case for iPhone 15 Pro"),
        ):
            with self.subTest(query=query),patch("research.inspect_product_image",return_value=photo) as inspect:
                chat = self.ask(query,image="fixture",_preferAliexpress=True)
                tab = lane.analyze({"query":query,"image":"fixture","direction":"CN_US"})["report"]
                self.assertEqual(inspect.call_count,2)
                for report in (chat,tab):
                    product_prices.attach_search(report,query)
                    self.assertEqual(report["priceSearch"]["query"],expected)
                    self.assertEqual(report["investmentContext"]["candidates"][0]["kind"],"photo category")
                    self.assertNotIn("unitPrice",report["economicInputs"])

    def test_photo_caption_conflicts_pause_search_then_allow_numbered_confirmation(self):
        import product_prices
        import tradelane_research as lane

        for query,photo in (
            ("ceramic mug",{"name":"black baseball cap"}),
            ("FNIRSI HS-02A kit",{"name":"soldering iron kit","brandLabel":"FNIRSI","modelLabel":"HS-02B"}),
            ("Neutrogena wipes 25 ct",{"name":"makeup wipes","brandLabel":"Neutrogena","packLabel":"30 ct"}),
        ):
            with self.subTest(query=query),patch("research.inspect_product_image",return_value=photo) as inspect:
                chat = self.ask(query,image="fixture",_preferAliexpress=True)
                tab = lane.analyze({"query":query,"image":"fixture","direction":"CN_US"})["report"]
                for report in (chat,tab):
                    product_prices.attach_search(report,query)
                    self.assertNotIn("priceSearch",report)
                    self.assertTrue(report["suppressDiscovery"])
                    self.assertIn("disagree",report["answer"])
                    choice = report["investmentContext"]["choices"][1]["name"]
                    follow = self.ask("2",report,_preferAliexpress=True)
                    product_prices.attach_search(follow,"2")
                    self.assertEqual(follow["priceSearch"]["query"],choice)
                self.assertEqual(inspect.call_count,2)

    def test_photo_exclusive_lookup_and_failed_vision_never_reuse_an_older_product(self):
        import product_prices
        import tradelane_research as lane
        from sources import SourceError

        prior = self.ask("ceramic mug",_preferAliexpress=True)
        for query, failure, expected in (
            ("Find this on AliExpress only",None,"packing cubes"),
            ("Find this on AliExpress only",SourceError("vision offline"),None),
            ("Neutrogena wipes 25 ct",SourceError("vision offline"),"Neutrogena wipes 25 ct"),
        ):
            with self.subTest(query=query),patch("research.inspect_product_image",return_value={"name":"packing cubes"},side_effect=failure) as inspect:
                chat = self.ask(query,prior,image="fixture",_preferAliexpress=True)
                tab = lane.analyze({"query":query,"image":"fixture","direction":"CN_US"},
                                   {"kind":"tradelane","report":prior})["report"]
                self.assertEqual(inspect.call_count,2)
                for report in (chat,tab):
                    product_prices.attach_search(report,query)
                    self.assertEqual(report.get("priceSearch",{}).get("query"),expected)
                    if failure:
                        self.assertIn("vision offline",report["warnings"])
                    if expected and "only" in query:
                        self.assertEqual(report["sourceScope"],"aliexpress-only")
                        self.assertTrue(report["priceSearch"]["supplierOnly"])

    def test_shopping_switch_keeps_order_count_separate_from_result_count(self):
        import product_prices
        query = "Find the 5 cheapest offers for 20 units of Hario V60 dripper on AliExpress"
        result = self.ask(query,_preferAliexpress=True)
        product_prices.attach_search(result,query)
        self.assertEqual(result["priceSearch"],{"query":"Hario V60 dripper","orderQuantity":20,"supplierOnly":False})
        follow = self.ask("How much does it cost on AliExpress?",result,_preferAliexpress=True)
        self.assertEqual(follow["productEvidence"]["subject"],"Hario V60 dripper")
        self.assertEqual(follow["economicInputs"]["quantity"],20)
        changed = self.ask("Find me the cheapest packing cubes on AliExpress",follow,_preferAliexpress=True)
        self.assertEqual(changed["productEvidence"]["subject"],"packing cubes")
        self.assertEqual(changed["economicInputs"]["quantity"],1)

    def test_bare_catalog_product_starts_estimate_with_evidence_and_context(self):
        r=self.ask("Folding laptop stand")
        self.assertEqual(r["title"],"Folding laptop stand")
        self.assertEqual(r["productCategory"]["label"],"Laptop Stands")
        self.assertEqual(r["investmentContext"]["selected"],0)
        self.assertEqual(r["investmentContext"]["candidates"][0]["name"],"Folding laptop stand")
        self.assertTrue(any(row.get("recordLocator") for row in r["sections"][0]["items"]))
        follow=self.ask("20 units. Supplier unit price USD 4; freight USD 20.",r)
        self.assertIn("USD 80.00",follow["answer"])
        self.assertIn("Folding laptop stand",follow["title"])

    def test_direct_product_research_and_ebay_price_prompt_select_only_the_product(self):
        for question,label in (
                ("Analyze product DeWalt DCD791 for importing and calculate profit.","DeWalt DCD791"),
                ("Check the latest eBay prices, sold counts and shipping for a Breville Bambino BES450?","Breville Bambino BES450"),
                ("How much does Shimano Stradic FL 3000 sell for on eBay?","Shimano Stradic FL 3000")):
            with self.subTest(question=question):
                r=self.ask(question)
                self.assertEqual(r["productEvidence"]["subject"],label)
                self.assertEqual(r["investmentContext"]["selected"],0)
                self.assertNotIn("sellingPrice",r["economicInputs"])

    def test_free_form_commercial_requests_find_the_named_product_on_the_first_turn(self):
        for prompt, product, quantity in (
            ("Adidas Samba: how much would I pay to get it to Portland and what could I make reselling on eBay?", "Adidas Samba", 1),
            ("Can I make money flipping Hario V60 02 White on eBay?", "Hario V60 02 White", 1),
            ("Nalgene Sustain 32 oz bottle - supplier prices, USA shipping, and landed cost please", "Nalgene Sustain 32 oz bottle", 1),
            ("Is Sony WH-1000XM5 in stock?", "Sony WH-1000XM5", 1),
            ("Adidas Samba from China to USA, 5 pairs", "Adidas Samba", 5),
            ("What's the landed cost of a Le Creuset 5.5 qt Dutch oven if I order 12 from China?", "Le Creuset 5.5 qt Dutch oven", 12),
            ("How much is OXO Good Grips Swivel Peeler delivered to California?", "OXO Good Grips Swivel Peeler", 1),
            ("Show me the total with postage to Los Angeles, CA for the OXO Good Grips Swivel Peeler", "OXO Good Grips Swivel Peeler", 1),
        ):
            with self.subTest(prompt=prompt), patch("conversation.local_reply", side_effect=AssertionError("Unstructured market answer")):
                result = self.ask(prompt)
            self.assertEqual(result["productEvidence"]["subject"], product)
            self.assertEqual(result["economicInputs"]["quantity"], quantity)
            self.assertNotIn("sellingPrice", result["economicInputs"])

    def test_variant_change_researches_the_new_size_instead_of_reusing_old_quote(self):
        original = self.ask("Give me a table for Adidas Samba OG B75806 size 9")
        original["investmentContext"]["fields"] = {"unitPrice":{"amount":"99", "currency":"USD"}}
        report = self.ask("What about size 8.5?", original)
        self.assertEqual(report["productEvidence"]["subject"], "Adidas Samba OG B75806 size 8.5")
        self.assertNotIn("unitPrice", report["economicInputs"])
        switched = self.ask("What about an OXO Good Grips Swivel Peeler instead?", original)
        self.assertEqual(switched["productEvidence"]["subject"], "OXO Good Grips Swivel Peeler")
        self.assertNotIn("unitPrice", switched["economicInputs"])

    def test_table_followup_and_item_switch_keep_explicit_delivery_destination(self):
        initial = self.ask("How much is OXO Good Grips Swivel Peeler delivered to California?")
        for query in ("Show me the table for it", "What about Adidas Samba instead?"):
            with self.subTest(query=query):
                report = self.ask(query, initial)
                self.assertEqual(report["investmentContext"]["deliveryDestination"], "California")

    def test_local_product_extractor_can_only_return_a_verbatim_public_label(self):
        query = "Any room for arbitrage? Margin is the concern. Knipex Cobra XS 87 00 100 is the candidate."
        for label, expected in (("Knipex Cobra XS 87 00 100", "Knipex Cobra XS 87 00 100"),
                                ("Knipex Cobra XL", ""), ("Margin is the concern", "")):
            response = {"message":{"content":json.dumps({"product":label})}}
            with self.subTest(label=label), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0", "AISSISTLY_CHAT":"on"}), \
                 patch("conversation.local_json", return_value=response) as local:
                self.assertEqual(conversation.local_product_subject(query), expected)
                self.assertEqual(local.call_args.kwargs["slot_wait"], 0.5)

    def test_explicit_product_tables_use_structured_grounded_evidence_without_model(self):
        for question in ("give me a table for adidas samba", "Show me a price table for Adidas Samba OG in the US."):
            with self.subTest(question=question), patch("conversation.local_reply",side_effect=AssertionError("Raw table generation")), \
                 patch("conversation.interpret_name",side_effect=AssertionError("Unnecessary product inference")):
                report = self.ask(question)
            self.assertEqual(report["query"],question)
            self.assertIn("samba",report["productEvidence"]["subject"].casefold())
            self.assertIn("sections",report)
            self.assertEqual(report["investmentContext"]["selected"],0)
            self.assertEqual(report["economicInputs"]["quantity"],1)
            self.assertNotIn("sellingPrice",report["economicInputs"])

    def test_table_and_invest_on_it_keep_saved_variant_and_user_order_context(self):
        original = self.ask("Give me a table for Adidas Samba OG Cloud White size 9")
        for question in ("Show me the table for it", "Show me a table for it with only verified rows", "I want to invest on it", "I want to invest in it for resale"):
            with self.subTest(question=question), patch("conversation.local_reply",side_effect=AssertionError("Lost selection")):
                report = self.ask(question,original)
            self.assertEqual(report["title"],original["title"])
            self.assertEqual(report["investmentContext"]["candidates"],original["investmentContext"]["candidates"])
            self.assertEqual(report["investmentContext"]["goal"],"profit")

    def test_recovers_only_the_users_product_label_from_a_legacy_raw_table(self):
        legacy = {"kind":"general", "direction":"CN_US", "query":"give me a table for adidas samba",
                  "title":"Unreliable old title", "answer":"| Unit price | $100 in December 2023 |\n| Freight | $6.25 |"}
        messages = [{"role":"user","content":legacy["query"]},{"role":"assistant","content":legacy["answer"]}]
        for question in ("I want to invest on it", "Show me the table for it"):
            with self.subTest(question=question), patch("conversation.local_reply",side_effect=AssertionError("Read fabricated prior data")):
                report = self.ask(question,legacy,messages=messages)
            self.assertEqual(report["productEvidence"]["subject"],"adidas samba")
            self.assertNotIn("unitPrice",report["economicInputs"])
            self.assertNotIn("freight",report["economicInputs"])
            self.assertNotIn("2023",report["answer"])
        with patch("conversation.local_reply",return_value="Which investment do you mean?"):
            detached = self.ask("I want to invest on it",legacy,messages=messages,direction="US_CN",previousDirection="CN_US")
        self.assertNotIn("productEvidence",detached)
        self.assertNotIn("samba",str(detached).casefold())

    def test_noncommercial_tables_and_private_long_inputs_stay_out_of_product_look(self):
        with patch("conversation.local_reply",return_value="Here is a study table."), \
             patch("conversation.interpret_name",side_effect=AssertionError("Explicit educational subject needs no classification")), \
             patch("conversation.product_look",side_effect=AssertionError("Unexpected product lookup")):
            for question in ("Give me a table for the planets", "Create a table about verb conjugation", "Show me a table for photosynthesis",
                             "Give me a table for Apple Inc."):
                with self.subTest(question=question):
                    self.assertEqual(self.ask(question)["kind"],"general")
        self.assertFalse(conversation.bare_name("Darn Tough Men's Hiker Sock ship my order to this private contact address"))
        self.assertIsNone(conversation.table_subject("Give me a price table for person@example.com"))

    def test_unknown_named_product_can_use_only_local_identity_kind_for_table(self):
        label = "Voro Meridian"
        with patch("conversation.interpret_name",return_value=("product","Unverified claim: it costs $500 in 2023.")) as classify, \
             patch("conversation.local_reply",side_effect=AssertionError("Generated a raw table")):
            report = self.ask(f"Give me a table for {label}")
        classify.assert_called_once_with(label)
        self.assertEqual(report["productEvidence"]["subject"],label)
        self.assertNotIn("unitPrice",report["economicInputs"])
        self.assertNotIn("$500",report["answer"])
        with patch("conversation.interpret_name",return_value=("general","A city")) as classify, \
             patch("conversation.local_reply",return_value="Here is a city facts table."), \
             patch("conversation.product_look",side_effect=AssertionError("A city is not a product")):
            ordinary = self.ask("Show me a table for New Amsterdam")
        classify.assert_called_once_with("New Amsterdam")
        self.assertEqual(ordinary["kind"],"general")
        self.assertNotIn("productEvidence",ordinary)
        with patch("conversation.interpret_name",side_effect=conversation.SourceError("Local classifier unavailable")), \
             patch("conversation.local_reply",side_effect=AssertionError("No raw answer for an unresolved possible product")):
            missing = self.ask(f"Give me a table for {label}")
        self.assertIn("Send the model or listing",missing["answer"])
        self.assertFalse(missing["sources"])

    def test_long_public_product_name_keeps_full_style_label(self):
        product = "Darn Tough Men's Hiker Micro Crew Midweight Hiking Sock Charcoal Size Large Style 1466"
        with patch("conversation.interpret_name",side_effect=AssertionError("Unexpected local inference")):
            report = self.ask(product)
        self.assertEqual(report["productEvidence"]["subject"],product)
        self.assertEqual(report["investmentContext"]["candidates"][0]["name"],product)

    def test_structured_report_keeps_existing_comparison_defaults(self):
        r=self.ask("Product: Test bamboo tray")
        self.assertEqual(r["title"],"Test bamboo tray")
        self.assertNotIn("investmentContext",r)

    def test_direct_ebay_offer_import_estimate_keeps_an_unverified_user_link(self):
        url="https://www.ebay.com/itm/New-item/326768847578?var=1234567890&tracking=ignored"
        with patch("site_analysis.analyze",side_effect=AssertionError("eBay HTML was requested")):
            r=self.ask("Estimate cost and profit for "+url+"\n20 units. Supplier unit price USD 4; freight USD 20.")
        candidate=r["investmentContext"]["candidates"][0]
        self.assertEqual(candidate["productUrl"],"https://www.ebay.com/itm/326768847578?var=1234567890")
        self.assertEqual(candidate["itemId"],"326768847578")
        self.assertEqual(candidate["kind"],"user-supplied listing link")
        self.assertNotIn("recordUrl",candidate)
        self.assertIn("USD 80.00",r["answer"])
        self.assertNotIn("sellingPrice",r["economicInputs"])

    def test_pending_intake_preserves_quantity_when_an_ebay_link_arrives(self):
        r=self.ask("Can you estimate my import costs?")
        r=self.ask("Quantity: 16",r)
        r=self.ask("https://www.ebay.com/itm/326768847578",r)
        self.assertEqual(r["investmentContext"]["goal"],"landed-cost")
        self.assertEqual(r["economicInputs"]["quantity"],16)
        self.assertFalse(r["investmentContext"].get("awaitingProduct"))

    def test_non_ebay_product_link_checks_merchant_first_in_the_same_turn(self):
        from test_site_crawl import Publisher, SHOP, html
        import json

        url=SHOP+"/products/olive"
        product={"@context":"https://schema.org","@type":"Product","name":"Olive notebook","sku":"NB-14","url":url,
                 "offers":{"@type":"Offer","url":url,"price":"13.50","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        reader=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                         url:html("Olive notebook",'<script type="application/ld+json">'+json.dumps(product)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=reader),patch("site_crawl.pace"):
            r=self.ask("What would it cost to import this product? "+url)
        self.assertEqual(r["investmentContext"]["candidates"][0]["name"],"Olive notebook")
        self.assertEqual(r["investmentContext"]["candidates"][0]["sku"],"NB-14")
        self.assertTrue(any(row["value"].endswith("13.50") for row in r["productEvidence"]["observations"]))
        self.assertNotIn("unitPrice",r["economicInputs"])

    def test_education_and_named_market_claims_keep_their_existing_routes(self):
        with patch("conversation.interpret_name",return_value=("general","Ada Lovelace was a mathematician.")):
            person=self.ask("Ada Lovelace")
        self.assertEqual(person["kind"],"general")
        rank=self.ask("Is the Breville Bambino the best seller on eBay today?")
        self.assertEqual(rank["marketplace"]["candidate"],"Breville Bambino")
        self.assertNotIn("investmentContext",rank)

    def test_recognized_model_in_an_existing_chat_does_not_require_local_inference(self):
        for name in ("Huawei Mate 60 Pro",):
            with patch("conversation.interpret_name",side_effect=AssertionError("Unexpected model call")):
                result=self.ask(name,messages=[{"role":"user","content":"Think about a product for resale."}])
            self.assertEqual(result["productEvidence"]["subject"],name)

    def test_unknown_bare_product_uses_local_identity_in_an_existing_chat(self):
        name="Northline Trail Torch PX-38"
        messages=[{"role":"user","content":"I need to compare some examples."}]
        with patch("conversation.known_product_name",return_value=False), \
             patch("conversation.interpret_name",return_value=("product","A portable torch.")) as interpret:
            result=self.ask(name,messages=messages,direction="US_CN")
        interpret.assert_called_once_with(name)
        self.assertEqual(result["productEvidence"]["subject"],name)
        self.assertEqual((result["investmentContext"]["selected"],result["direction"]),(0,"US_CN"))

    def test_direct_sales_count_accepts_an_exact_name(self):
        query="How many units did DeWalt DCD791 sell?"
        result=self.ask(query)
        self.assertEqual(result["productEvidence"]["subject"],"DeWalt DCD791")
        self.assertEqual(result["investmentContext"]["selected"],0)
        self.assertIn("did not establish a dated sales count for DeWalt DCD791",result["answer"])

    def test_dated_sales_keep_their_own_market_and_period(self):
        row={"label":"County cases sold","status":"sourced","priceRole":"county-reported-sold-units",
             "value":"45.33 cases","periodStart":"2026-11-01","periodEnd":"2026-11-30",
             "recordUrl":"https://data.montgomerycountymd.gov/resource/county-sales.json?code=35181",
             "recordLocator":"November cases for 35181"}
        dossier={"observations":[],"facts":[row],"summary":[],"attempts":[]}
        with patch("evidence_prices.product_evidence",return_value=dossier):
            result=self.ask("How many units did Smirnoff Vodka 750ml sell on eBay today?")
        self.assertIn("did not establish a dated sales count",result["answer"])
        self.assertEqual(result["productEvidence"]["facts"],[row])
        self.assertFalse(result["productQueryScope"]["items"])

    def test_direct_sales_followup_refreshes_stale_dossier_and_keeps_the_exact_variant(self):
        from datetime import datetime, timedelta, timezone
        from product_query_scope import market_day
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        day=market_day("CN",None,datetime.fromisoformat(stamp))[0]-timedelta(days=1)
        product={"name":"Northline Trail Torch PX-38","kind":"user-confirmed photo candidate","sku":"PX38-W",
                 "productUrl":"https://torch.example/products/northline-px38-white"}
        row={"label":"Merchant-reported units sold","value":"3","status":"sourced","priceRole":"merchant-reported-sold-units",
             "recordUrl":product["productUrl"],"recordLocator":"Offer.sales","periodStart":day.isoformat(),"periodEnd":day.isoformat(),"country":"CN",
             "checkedAt":stamp}
        dossier={"subject":product["name"],"checkedAt":stamp,"facts":[row],"summary":[],"attempts":[],"observations":[]}
        state={"candidates":[product],"selected":0,"destination":"China","chatDirection":"US_CN",
               "channel":None,"fields":{},"dossier":{**dossier,"checkedAt":"2020-01-01T00:00:00Z"}}
        previous={"investmentContext":state,"kind":"trade","direction":"US_CN"}
        with patch("evidence_prices.product_evidence",return_value=dossier) as lookup:
            refreshed=self.ask("How many units did it sell?",previous,direction="US_CN")
            repeat=self.ask("And what's the sold count?",refreshed,direction="US_CN")
        lookup.assert_called_once()
        self.assertEqual(lookup.call_args.args[1:3],(product,"US_CN"))
        self.assertTrue(lookup.call_args.kwargs["refresh"])
        self.assertIn("published sales figures",repeat["answer"])
        self.assertEqual(repeat["productQueryScope"]["items"],[row])
        self.assertEqual(repeat["productEvidence"]["facts"],[row])

    def test_direct_merchant_listing_runs_the_same_product_evidence_flow(self):
        from test_site_crawl import Publisher, SHOP, html
        import json

        url=SHOP+"/products/pine-lantern"
        sku={"@context":"https://schema.org","@type":"Product","name":"Pine lantern NL-42","sku":"NL-42","url":url}
        publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                             url:html(sku["name"],'<script type="application/ld+json">'+json.dumps(sku)+'</script>')})
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=publisher), \
             patch("site_crawl.pace"),patch("evidence_prices.product_evidence",return_value={"observations":[],"facts":[]}) as lookup:
            report=self.ask("How many units were sold? "+url)
        product=report["investmentContext"]["candidates"][0]
        self.assertEqual((product["name"],product["sku"]),(sku["name"],sku["sku"]))
        self.assertEqual(lookup.call_args.args[1],product)

import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import app
import conversation
import evidence


ASK = "what can be the cost and profit if i invest to that product to US"
NAMED = "what can be the cost and profit if i invest Huawei Mate 60 Pro  product to US"
COST_ONLY = "What would it cost to import that product?"
READY = "are u ready to give me the cost and profit of the product that i will discuss with you?"
ORDER = "Product: Glass garden markers\nQuantity: 40\nSupplier unit price: USD 2.50\nFreight: USD 20"
FULL = ("For these same glass garden markers, all 40 units sell. Supplier unit price USD 2.50, freight USD 20 total, "
        "duty USD 8 total, US selling price USD 6 per unit, selling fees USD 0.50 per unit. "
        "All other costs are zero. What is the profit on this order?")


def ask(q, previous=None, **kwargs):
    # Both production chat history and the generated report receive the evidence-annotated result.
    got=conversation.respond({"query":q,"direction":"CN_US",**kwargs},previous)
    return evidence.annotate_report(got)


def quoted():
    return ask(ASK,ask(ORDER))


class ProductInvestment(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))

    def test_order_rounding_and_supplied_fx_match_calculator_bindings(self):
        result=ask("What is my profit importing glass garden markers? Quantity: 1\nSupplier unit price: USD 1.005\n"
                   "Freight: CNY 10\nExchange rate: 0.20 USD per CNY\nExpected units sold: 1\n"
                   "Selling price: USD 10\nAll other costs are zero.")
        rows={item["label"]:item for section in result["sections"] for item in section["items"]}
        self.assertEqual(rows["Projected landed cash cost"]["value"],"USD 3.01")
        self.assertEqual(rows["Projected order contribution"]["value"],"USD 6.99")
        self.assertIn("USD 1.005",rows["Goods cost"]["formula"])
        self.assertEqual(result["economicInputs"]["freight"],2)
        self.assertEqual(result["inputSources"]["freight"]["conversion"]["sourceCurrency"],"CNY")

    def test_one_unit_assumption_enables_cost_scenario_without_filling_other_gaps(self):
        first=ask("Adafruit 4313 display")
        self.assertEqual(first["economicInputs"]["quantity"],1)
        self.assertTrue(first["investmentContext"]["quantityAssumed"])
        self.assertTrue(first["inputSources"]["quantity"]["assumed"])
        self.assertEqual(first["inputSources"]["quantity"]["evidence"]["kind"],"calculation")
        self.assertIn("order quantity of 1 unit",first["answer"])
        for field in ("unitPrice","freight","entryChargeTotal","sellingPrice","sellable"):
            self.assertNotIn(field,first["economicInputs"])

        quoted=ask("Supplier unit price: USD 12. Freight: USD 4 total. What is the import cost?",first)
        self.assertIn("Known upfront subtotal: USD 16.00",quoted["answer"])
        self.assertNotIn("entryChargeTotal",quoted["economicInputs"])
        updated=ask("Quantity: 4",quoted)
        self.assertEqual(updated["economicInputs"]["quantity"],4)
        self.assertFalse(updated["investmentContext"]["quantityAssumed"])
        self.assertNotIn("freight",updated["economicInputs"])
        self.assertIn("Requote the shipment for 4 units",updated["answer"])

    def test_resale_scenario_and_plain_decision_questions_keep_the_selected_product(self):
        selected = ask("Adafruit 4313 display")
        scenario = ask("Estimate import cost and profit for this product. Selling price USD 35.00; target margin 30.0%.", selected)
        self.assertEqual(scenario["productOverview"]["name"], "Adafruit 4313 display")
        self.assertEqual(scenario["economicInputs"]["sellingPrice"], 35)
        self.assertEqual(scenario["investmentContext"]["fields"]["target"]["amount"], "30.0")
        for query in ("Is it worth importing?", "Should I order it?", "Can I make money from it?",
                      "What price would I need to break even?", "What's the most I can spend on freight?"):
            with self.subTest(query=query):
                reply = ask(query, scenario)
                self.assertEqual(reply["productOverview"]["name"], "Adafruit 4313 display")
                self.assertEqual(reply["economicInputs"]["sellingPrice"], 35)
                self.assertEqual(reply["investmentContext"]["goal"], "profit")
                self.assertFalse(any(row["label"] == "Projected order contribution"
                                     for group in reply["sections"] for row in group["items"]))

    def test_explicit_or_quote_quantity_constraints_take_precedence_over_default(self):
        first=ask("Adafruit 4313 display")
        for quantity in ("Quantity: 0","Quantity: -2","Quantity: 1.5","Quantity: 3 to 5"):
            with self.subTest(quantity=quantity):
                invalid=ask(quantity,first)
                self.assertFalse(invalid["investmentContext"]["quantityAssumed"])
                self.assertNotIn("quantity",invalid["economicInputs"])
        inferred=ask("All 4 units sell.",first)
        self.assertEqual(inferred["economicInputs"]["quantity"],4)
        self.assertFalse(inferred["investmentContext"]["quantityAssumed"])
        tier=ask("Supplier unit price: USD 12\nMOQ: 10",first)
        self.assertIn("minimum of 10 units",tier["answer"])
        self.assertNotIn("unitPrice",tier["economicInputs"])

    def test_actual_chat_seller_named_model_proof_investment_and_recheck(self):
        seller=ask("whats the top 1 seller in china based on ebay")
        again=ask("check it",seller)
        named=ask("is the Huawei Mate 60 Pro the best seller today?",again)
        self.assertEqual(named["marketplace"]["candidate"],"Huawei Mate 60 Pro")
        self.assertEqual(named["marketplace"]["geography"],"seller-location")
        self.assertIn("eBay",named["answer"])
        self.assertEqual(named["marketplace"]["status"],"pending")
        for prev in (named,ask("check it",named),ask("Show me the evidence.",named)):
            estimate=ask(ASK,prev)
            self.assertIn("Huawei Mate 60 Pro",estimate["title"])
            self.assertEqual(estimate["direction"],"CN_US")
            self.assertIn("quantity",estimate["answer"])
            self.assertNotIn("unitPrice",estimate["economicInputs"])
            self.assertNotIn("sellingPrice",estimate["economicInputs"])

    def test_readiness_requests_invite_an_item_without_starting_research_or_opening_a_report(self):
        alternatives=(
            READY,
            "Could you estimate the cost and profit for a product I’m about to send?",
            "Can you calculate costs and profits for my product?",
            "Could you estimate my import costs?",
            "你能帮我算成本和利润吗？待会儿发一个商品。",
        )
        with patch.object(conversation,"trained_response",side_effect=AssertionError("A readiness question reached the lesson router")), \
             patch("evidence_prices.product_evidence",side_effect=AssertionError("No product was supplied")):
            for q in alternatives:
                with self.subTest(prompt=q):
                    r=ask(q)
                    self.assertEqual(r["kind"],"general")
                    self.assertTrue(r["investmentContext"]["awaitingProduct"])
                    self.assertFalse(r["sources"])
                    self.assertNotIn("Gross profit per unit",r["answer"])
            self.assertEqual(ask(alternatives[3])["investmentContext"]["goal"],"landed-cost")
            self.assertIn("listing link, or a photo",ask(READY)["answer"])

    def test_a_bare_name_starts_research_and_quotes_are_applied_in_the_same_chat(self):
        started=ask(READY)
        waiting=ask("I am planning to sell it on Etsy. Quantity: 60",started)
        product=ask("It's a glazed stoneware coaster.",waiting)
        self.assertEqual(product["investmentContext"]["channel"],"Etsy")
        self.assertIn("glazed stoneware coaster",product["title"])
        request=("Supplier unit price USD 3.20; freight USD 30; total import charges USD 18; "
                 "selling price USD 7.50 per unit; selling fee 8%; flat selling fee USD 0.40 per unit. "
                 "All other costs are zero. All 60 units sell. What's my profit?")
        report=ask(request,product)
        for total in ("240.00","450.00","60.00","150.00","4.78"):
            self.assertIn("USD "+total,report["answer"])
        self.assertIn("33.3%",report["answer"])
        self.assertEqual(report["economicInputs"]["entryChargeTotal"],18)
        self.assertFalse(report["investmentContext"].get("awaitingProduct"))
        repeated=ask("So how much would I make?",report)
        self.assertIn("USD 150.00",repeated["answer"])
        self.assertIn("glazed stoneware coaster",repeated["title"])

    def test_existing_bad_chat_can_continue_and_an_unrelated_lesson_stays_available(self):
        legacy={"kind":"trade","direction":"CN_US","query":READY,"title":"Margin and unit economics",
                "answer":"Gross profit per unit is the selling price minus the cost of that unit."}
        product=ask("Anker 737 Power Bank",legacy)
        self.assertEqual(product["investmentContext"]["candidates"][0]["name"],"Anker 737 Power Bank")
        self.assertIn("assumes an order quantity of 1 unit",product["answer"])
        self.assertNotIn("Gross profit per unit",product["answer"])
        self.assertEqual(ask("Recheck sources",legacy)["kind"],"general")
        lesson=ask("What is the difference between gross margin and markup?",ask(READY))
        self.assertIn("divides",lesson["answer"])
        different=ask("Can you get me the import cost of a product that I will show you?",quoted())
        self.assertTrue(different["investmentContext"]["awaitingProduct"])
        self.assertNotIn("Glass garden",different["answer"])
        self.assertFalse(different["investmentContext"]["fields"])

    def test_listing_from_an_intake_preserves_published_price_as_comparison(self):
        from test_site_crawl import Publisher, SHOP, html
        url=SHOP+"/products/olive"
        snippet={"@context":"https://schema.org","@type":"Product","name":"Olive notebook","sku":"NB-14","url":url,
                 "offers":{"@type":"Offer","url":url,"price":"13.50","priceCurrency":"USD","availability":"https://schema.org/InStock"}}
        publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",
                             url:html("Olive notebook",'<script type="application/ld+json">'+json.dumps(snippet)+'</script>')})
        started=ask(READY)
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=publisher), \
             patch("site_crawl.pace"),patch("investment_checks.lookup",return_value=([],"Unneeded currency fixture")):
            r=ask("Product: "+url,started)
        self.assertIn("Olive notebook",r["title"])
        product=r["productCandidates"][0]
        self.assertEqual(product["sku"],"NB-14")
        self.assertEqual(product["recordUrl"],url)
        self.assertTrue(product["recordLocator"])
        self.assertEqual(publisher.read.count(url),1)
        self.assertNotIn("unitPrice",r["economicInputs"])
        self.assertNotIn("sellingPrice",r["economicInputs"])
        self.assertTrue(any(str(row["value"]).endswith("13.50") for row in r["productEvidence"]["observations"]))

    def test_photo_waits_for_confirmation_before_using_a_product_match(self):
        intro=ask(READY)
        with patch("research.inspect_product_image",return_value={"name":"","candidates":["Portable label printer","Mini thermal receipt printer"],"question":"Find the model label."}):
            photo=ask("Here's the product photo.",intro,image="test-image")
        self.assertIn("Possible matches",photo["answer"])
        self.assertTrue(photo["investmentContext"]["awaitingProduct"])
        self.assertNotIn("economicInputs",photo)
        selected=ask("2",photo)
        self.assertEqual(selected["productCandidates"][0]["name"],"Mini thermal receipt printer")
        self.assertIn("assumes an order quantity of 1 unit",selected["answer"])
        self.assertNotIn("sellingPrice",selected["economicInputs"])

    def test_blank_photo_and_profit_followups_keep_visual_category_and_hypotheses_separate(self):
        observation={"name":"Black flat-brim baseball cap","candidates":["Tribal T-Star snapback"],"question":"Find the inside label."}
        with patch("research.inspect_product_image",return_value=observation) as vision:
            photo=ask("",image="fixture")
            self.assertEqual(photo["title"],"Black flat-brim baseball cap")
            self.assertIn("Possible matches",photo["answer"])
            self.assertEqual(photo["productCandidates"][0]["kind"],"photo category")
            self.assertEqual(photo["productEvidence"]["subject"],observation["name"])
            self.assertEqual(photo["economicInputs"]["quantity"],1)
            self.assertNotIn("unitPrice",photo["economicInputs"])
            self.assertNotIn("sellingPrice",photo["economicInputs"])
            followup=ask("is this product is best to invest and profitable?",photo)
            vision.assert_called_once_with("fixture", question="")
        item=followup["productCandidates"][0]
        self.assertEqual(item["kind"],"photo category")
        self.assertEqual(followup["productEvidence"]["subject"],observation["name"])
        self.assertEqual(item["photoIdentification"]["candidates"],["Tribal T-Star snapback"])
        self.assertEqual(followup["economicInputs"]["quantity"],1)
        self.assertNotIn("unitPrice",followup["economicInputs"])
        self.assertNotIn("sellingPrice",followup["economicInputs"])
        self.assertIn("Photo-based comparison",followup["productOverview"]["assessment"])
        for query in ("Is it profitable?", "Should I import this product?", "What about import tax?"):
            with self.subTest(query=query):
                report=ask(query,followup)
                self.assertEqual(report["productCandidates"][0]["name"],observation["name"])
                self.assertIn("photoIdentification",report["investmentContext"])
        with patch("research.inspect_product_image",side_effect=AssertionError("The saved photo choices should be reused")):
            selected=ask("choose possible match 1",followup)
        self.assertEqual(selected["productCandidates"][0]["kind"],"user-confirmed photo candidate")
        self.assertEqual(selected["productEvidence"]["subject"],"Tribal T-Star snapback")
        self.assertNotIn("photoIdentification",selected["investmentContext"])

    def test_explicit_product_photo_research_attaches_only_comparable_evidence(self):
        observation={"name":"Ceramic coffee dripper","candidates":[],"modelLabel":"KD-104","question":"Look for a model label."}
        reference={"priceRole":"merchant-comparable-ask","label":"Comparable listing price","value":"USD 25.00",
                   "status":"sourced","variant":"White ceramic coffee dripper","sourceName":"Example merchant",
                   "recordUrl":"https://merchant.example/products/white-ceramic-dripper","recordLocator":"Offer.price",
                   "displayOnly":True,"useForCost":False}
        dossier={"subject":observation["name"],"facts":[reference],"observations":[],"attempts":[],"summary":[]}
        for query in ("Can you check prices for the product in this photo?", "How much is this?"):
            with self.subTest(query=query), patch("research.inspect_product_image",return_value=observation) as vision, \
                 patch("evidence_prices.product_evidence",return_value=dossier) as lookup:
                report=ask(query,image="fixture")
                vision.assert_called_once_with("fixture", question=query)
                self.assertEqual(lookup.call_args.args[1]["kind"],"photo category")
                self.assertEqual(report["productEvidence"]["facts"],[reference])
                self.assertIn("appears to be “KD-104”",report["productOverview"]["assessment"])
                self.assertNotIn("unitPrice",report["economicInputs"])
                self.assertNotIn("sellingPrice",report["economicInputs"])

    def test_model_only_photo_cannot_bind_exact_checkout(self):
        from domestic_checkout_records import checkout_product

        name="AeroPress Original Coffee Maker"
        observation={"name":name,"candidates":[name],"question":"Check the model label."}
        self.assertIsNotNone(checkout_product({"name":name,"kind":"user-named"}))
        self.assertIsNone(checkout_product({"name":name,"kind":"photo category"}))
        with patch("research.inspect_product_image",return_value=observation), \
             patch("evidence_prices.product_evidence",side_effect=AssertionError("Model hypothesis entered exact lookup without confirmation")):
            report=ask("Analyze this product photo",image="fixture")
        self.assertIn("Possible matches",report["answer"])
        self.assertTrue(report["investmentContext"]["awaitingProduct"])
        self.assertNotIn("economicInputs",report)

    def test_commercial_qualifiers_do_not_become_product_names(self):
        from product_investment import requested_names

        for query in ("is this product is best to invest and profitable?", "Would it be safe to invest or profitable?",
                      "Is it worth it to invest?", "Is the product profitable?"):
            with self.subTest(query=query):
                self.assertEqual(requested_names(query),[])
        self.assertEqual(requested_names("Would importing a USB-C hub be profitable?"),["USB-C hub"])
        self.assertEqual(requested_names("Is investing in a Tribal T-Star snapback profitable?"),["Tribal T-Star snapback"])

    def test_expired_or_wrong_tier_quote_stays_visible_without_feeding_the_estimate(self):
        waiting=ask(READY)
        expired=ask("Product: Olive bottles\nQuantity: 120\nSupplier unit price: CNY 14\nQuote valid until: 2021-04-30\nFreight: USD 19",waiting)
        self.assertIn("expired on 2021-04-30",expired["answer"])
        self.assertNotIn("unitPrice",expired["economicInputs"])
        rows=[row for group in expired["sections"] for row in group["items"]]
        quote=next(row for row in rows if row.get("validUntil")=="2021-04-30")
        self.assertFalse(quote["useForCost"])
        initial=ask("Product: Linen carry pouches\nQuantity: 120\nSupplier unit price: USD 4\nPrice tier: 100-150 pieces\nFreight: USD 34",waiting)
        self.assertIn("USD 514.00",initial["answer"])
        revised=ask("Quantity: 180",initial)
        self.assertIn("100-150 pieces",revised["answer"])
        self.assertNotIn("unitPrice",revised["economicInputs"])
        self.assertNotIn("freight",revised["economicInputs"])
        self.assertIn("Requote the shipment for 180 units",revised["answer"])
        repaid=ask("Supplier unit price: USD 3.70\nPrice tier: 151-300 pieces\nFreight: USD 40",revised)
        self.assertIn("USD 706.00",repaid["answer"])

    def test_full_natural_cash_quote_same_answer_and_calculator_after_annotation(self):
        partial=quoted()
        self.assertIn("USD 120.00",partial["answer"])
        self.assertNotIn("projected order contribution",partial["answer"].lower())
        report=ask(FULL,partial)
        for money in ("240.00","128.00","20.00","92.00","3.70"):
            self.assertIn("USD "+money,report["answer"])
        self.assertIn("explicitly sets all other",report["answer"])
        self.assertEqual(report["economicInputs"]["entryChargeQuantity"],40)
        self.assertEqual(report["economicInputs"]["entryChargeTotal"],8)
        self.assertEqual(report["economicInputs"]["fulfillment"],.5)
        self.assertFalse(report["sourceQuality"]["excludedInputs"])
        self.assertEqual(report["decision"]["verdict"],"Pending verification")
        self.assertTrue(any("40 × USD 5.50" in r.get("formula","") for s in report["sections"] for r in s["items"]))

    def test_missing_costs_or_disputed_fee_do_not_generate_net_profit(self):
        partial=quoted()
        for phrase in ("", "Not all other costs are zero.", "Are all other costs zero?"):
            text=FULL.replace("All other costs are zero.",phrase)
            report=ask(text,partial)
            self.assertNotIn("projected order contribution is",report["answer"])
            self.assertIn("before break-even",report["answer"])
            self.assertNotIn("insurance",report["economicInputs"])
        for extra in ("Selling fees USD 1 per unit, selling fees USD 2 per unit",
                      "Freight USD 30, freight USD 40",
                      "All entry charges USD 5, duty USD 8",
                      "Supplier unit price USD 18 per box"):
            with self.subTest(extra=extra):
                report=ask(FULL+"; "+extra,partial)
                self.assertNotIn("projected order contribution is",report["answer"])
                self.assertRegex(report["answer"],r"consistent|conflict")

    def test_percent_plus_fixed_fee_and_explicit_duty_base(self):
        text=FULL.replace("duty USD 8 total","duty 8% on goods value").replace("selling fees USD 0.50 per unit","selling fee 10% plus USD 0.50 per unit")
        report=ask(text,quoted())
        self.assertIn("USD 68.00",report["answer"])
        self.assertEqual(report["economicInputs"]["sellingFee"],10)
        self.assertEqual(report["economicInputs"]["fulfillment"],.5)
        uncertain=ask(text.replace(" on goods value",""),quoted())
        self.assertIn("customs value",uncertain["answer"])
        self.assertNotIn("projected order contribution is",uncertain["answer"])

    def test_explicit_fee_rate_with_separator_survives_other_costs_zero(self):
        scenario=("Quantity: 10. Supplier unit price: USD 12. Freight: USD 18 total. Total import charges: USD 7. "
                  "All 10 units sell at USD 27 per unit. Selling fee rate: 10%. Fulfillment cost USD 1 per sale. "
                  "All other costs are zero. What is the profit on this order?")
        prior=ask("Analyze product Adafruit 4313 display")
        result=ask(scenario,prior)
        self.assertEqual(result["economicInputs"]["sellingFee"],10)
        self.assertIn("Projected landed cash cost: USD 145.00",result["answer"])
        self.assertIn("projected order contribution is USD 88.00",result["answer"])
        for wording in ("Selling fee rate: 120%.","Selling fee rate: 10%. Selling fee rate is 12%."):
            partial=ask(scenario.replace("Selling fee rate: 10%.",wording),prior)
            self.assertNotIn("sellingFee",partial["economicInputs"])
            self.assertNotIn("projected order contribution is",partial["answer"])

    def test_cost_followup_breaks_out_shipping_tax_and_conflicting_tax_values(self):
        prior=quoted()
        followup=ask("What about tax and shipping?",prior)
        self.assertIn("Glass garden markers",followup["title"])
        self.assertIn("international freight USD 20.00",followup["answer"])

        quantified=("Import tax rate: 5%. Tax base: USD 150. Base duty rate: 10% on goods value. "
                    "Total import charges: USD 7. All 40 units sell at USD 6 per unit. All other costs are zero. What is the profit?")
        conflicting_total=ask(quantified,prior)
        self.assertIn("entry total conflicts",conflicting_total["answer"])
        self.assertNotIn("entryChargeTotal",conflicting_total["economicInputs"])
        self.assertNotIn("projected order contribution is",conflicting_total["answer"])

        computed=ask(quantified.replace("Total import charges: USD 7. ",""),prior)
        self.assertEqual(computed["economicInputs"]["entryChargeTotal"],17.50)
        self.assertIn("projected order contribution is USD 102.50",computed["answer"])
        inconsistent=ask(quantified.replace("Total import charges: USD 7.","Import tax: USD 3."),prior)
        self.assertIn("differs from USD 7.50",inconsistent["answer"])
        self.assertNotIn("taxRate",inconsistent["economicInputs"])

    def test_shortlist_choice_by_number_by_name_and_destination_with_linked_row(self):
        records=[{"product":name,"chartUrl":"https://shop.example/rank/"+str(n),"recordLocator":f"Row {n}","checkedAt":"2026-12-07T00:00:00Z"}
                 for n,name in enumerate(("Citrus mug","Glass garden markers"),1)]
        prior={"kind":"trade","direction":"CN_US","trendRoundup":{"records":records}}
        pending=ask(ASK,prior)
        self.assertIn("1. Citrus mug\n2. Glass garden markers",pending["answer"])
        for query,prev in (("the second one",pending),("Glass garden markers",pending),
                           ("Estimate import cost and profit for item 2 from the shortlist to the US.",prior)):
            selected=ask(query,prev)
            self.assertTrue(selected["title"].startswith("Glass garden markers"))
            self.assertEqual(selected["sources"][0]["recordLocator"],"Row 2")
            self.assertEqual(selected["sources"][0]["url"],records[1]["chartUrl"])
            self.assertNotIn("unitPrice",selected["economicInputs"])
        cn=ask("Estimate import cost and profit for item 1 from the shortlist to China.",prior)
        self.assertEqual(cn["direction"],"US_CN")
        self.assertIn("Citrus mug",ask("Quantity: 40",cn)["title"])
        self.assertEqual(ask("Quantity: 40",cn)["economicInputs"]["quantity"],40)
        self.assertIn("Which product",ask("Estimate import cost and profit for item 3 from the shortlist to the US.",prior)["answer"])

    def test_no_subject_does_not_inherit_unverified_assistant_name(self):
        generic={"kind":"general","title":"Archived reply","direction":"CN_US","answer":"Huawei Gen 72 is currently #1."}
        no_subject=ask(ASK,generic,messages=[{"role":"assistant","content":"Huawei Gen 72 is the #1 product today."}])
        self.assertNotIn("Huawei",no_subject["answer"])
        chosen=ask("Product: Blue desk lamp",no_subject)
        self.assertIn("Blue desk lamp",chosen["title"])
        user_named=ask(ASK,generic,messages=[{"role":"user","content":"Is the Huawei Mate 60 Pro the best seller today?"}])
        self.assertIn("Huawei Mate 60 Pro",user_named["title"])

    def test_asking_price_stays_separate_and_expired_or_disputed_input_withheld(self):
        source={"label":"Observed merchant asking price","value":"USD 64.00","status":"sourced","source":"https://shop.example/item/72",
                "recordUrl":"https://shop.example/item/72","recordLocator":"Offer #72","useForCost":False}
        first=ask(ORDER)
        first["inputSources"]["unitPrice"]["expiresAt"]="2020-01-01"
        with patch("evidence_prices.product_evidence",return_value={"observations":[source],"facts":[],"summary":[],"attempts":[]}):
            gotten=ask(ASK,first)
        self.assertNotIn("unitPrice",gotten["economicInputs"])
        self.assertNotIn("sellingPrice",gotten["economicInputs"])
        self.assertTrue(any("comparison only" in g["title"] for g in gotten["sections"]))
        self.assertEqual(gotten["sources"][0]["recordLocator"],"Offer #72")

    def test_completed_cotton_sales_still_offer_evidence_reference_action(self):
        report=ask("What did completed sales of cotton towels on eBay sell for?")
        self.assertIn("selling-price",report["referenceTopics"])
        self.assertTrue(report["referenceChecks"])

    def test_target_margin_uses_indicative_cny_quote_without_reasking_its_price(self):
        query=("If I invest in linen tool rolls from China to the US, what could my profit be?\nQuantity: 120\n"
               "Supplier unit price: CNY 26.50\nFreight: USD 38\nUS selling price: USD 8 per unit\nTarget margin: 20%")
        def checked(report,payload):
            report["sections"].append({"title":"Indicative quote conversion","items":[{"label":"Supplier quote at the published reference rate",
                "value":"USD 3.98","rawRate":"6.6542","observationDate":"2026-11-27","status":"calculated","formula":"26.50 / 6.6542"}]})
            return report
        with patch("investment_checks.add_cost_checks",side_effect=checked):
            r=ask(query)
        self.assertEqual(r["economicInputs"]["target"],20)
        self.assertNotIn("fx",r["economicInputs"])
        self.assertIn("booked USD-per-CNY",r["answer"])
        self.assertNotIn("provide applicable price",r["answer"])
        for figure in ("USD 960.00","USD 768.00","USD 515.89","USD 252.11","2026-11-27"):
            self.assertIn(figure,r["answer"])
        self.assertNotIn("maximum total freight",r["answer"])
        self.assertIn("20%",ask("Freight USD 40",r)["answer"])

    def test_target_margin_missing_revenue_and_exclusive_freight_ceiling(self):
        partial=ask("Target margin: 20%",quoted())
        self.assertIn("positive expected selling price per unit",partial["answer"])
        complete=ask(FULL,partial)
        self.assertIn("total costs at USD 192.00",complete["answer"])
        self.assertIn("USD 44.00 remains",complete["answer"])
        self.assertIn("maximum total freight is USD 64.00",complete["answer"])
        self.assertIn("above the target-cost ceiling",ask("90% target margin",complete)["answer"])

    def test_named_screenshots_choose_literal_model_and_sales_channel_with_no_leaked_seller_or_quote(self):
        seller=ask("whats the top 1 seller in china based on ebay")
        for prior in (None,seller,quoted()):
            for suffix,sales_channel in (("",None),(" on ebay","eBay")):
                with self.subTest(previous=bool(prior),channel=sales_channel):
                    r=ask(NAMED+suffix,prior)
                    state=r["investmentContext"]
                    self.assertEqual(r["productCandidates"][0]["name"],"Huawei Mate 60 Pro")
                    self.assertEqual(state["destination"],"USA")
                    self.assertEqual(state["channel"],sales_channel)
                    self.assertEqual(state["goal"],"profit")
                    self.assertIn("variant",r["answer"])
                    self.assertNotIn("seller ranking",r["answer"])
                    self.assertNotIn("unitPrice",r["economicInputs"])
                    self.assertNotIn("Glass garden",r["answer"])
                    self.assertEqual(r["economicInputs"]["quantity"],1)
                    self.assertTrue(state["quantityAssumed"])
                    self.assertIn("UN 38.3",r["answer"])
                    self.assertTrue(any(x["evidenceRole"]=="guidance" and "FCC-22-84" in x["url"] for x in r["sources"]))
                    self.assertFalse(any(x.get("status")=="sourced" for group in r["sections"] if group["title"]=="Model and shipment checks" for x in group["items"]))

    def test_import_cost_without_a_subject_and_with_quote_has_no_sales_lesson(self):
        no_item=ask(COST_ONLY)
        again=ask(COST_ONLY,no_item)
        self.assertIn("Which product",no_item["answer"])
        self.assertIn("product name",again["answer"])
        self.assertNotIn("quote",again["answer"].casefold())
        self.assertNotEqual(no_item["answer"],again["answer"])
        known=ask(COST_ONLY,ask(ORDER))
        self.assertIn("USD 120.00",known["answer"])
        self.assertIn("import",known["answer"].lower())
        self.assertNotRegex(known["answer"].lower(),r"selling price|resale|units sold|margin|markup|profit")
        old_model={"direction":"CN_US","kind":"general","answer":"Contrived unrelated gross-margin lesson"}
        recovered=ask(COST_ONLY,old_model,messages=[
            {"role":"user","content":"What would it cost to import Glass coffee cups to China?"},
            {"role":"assistant","content":"Apple iPhone 28 makes $300 profit."},
            {"role":"user","content":"How does markup differ from gross profit?"}])
        self.assertEqual(recovered["direction"],"US_CN")
        self.assertIn("Glass coffee cups",recovered["answer"])
        self.assertNotIn("iPhone",recovered["answer"])

    def test_multicategory_models_and_variants_with_ambiguous_or_changed_context(self):
        for request,name,channel,destination in (
                ("If I invest $500 in handwoven cotton towels from China to the US, what might I earn?","handwoven cotton towels",None,"USA"),
                ("How much would it cost me to import a Cedar Bowl C7 from the US to China?","Cedar Bowl C7",None,"China"),
                ("If I buy a TrailPress XP2 and resell it on Etsy, what’s my profit?","TrailPress XP2","Etsy","USA"),
                ("What is the landed cost of Countertop Press MK-8?","Countertop Press MK-8",None,"USA"),
                ("What might I make if I invest in Mate 60 Pro product to US on eBay?","Mate 60 Pro","eBay","USA")):
            with self.subTest(q=request):
                r=ask(request,quoted())
                self.assertEqual(r["productCandidates"][0]["name"],name)
                self.assertEqual(r["investmentContext"]["channel"],channel)
                self.assertEqual(r["investmentContext"]["destination"],destination)
                self.assertNotIn("unitPrice",r["economicInputs"])
                if "$500" in request:self.assertEqual(r["economicInputs"]["budget"],500)
        amb=ask("If I import Core Press P4 or Core Press P5 into the US, would it be profitable?",quoted())
        self.assertIn("1. Core Press P4\n2. Core Press P5",amb["answer"])
        self.assertEqual(ask("2",amb)["productCandidates"][0]["name"],"Core Press P5")
        rows={"direction":"CN_US","kind":"trade","productCandidates":[{"name":"Beacon Reader 128GB","sku":"B128"},{"name":"Beacon Reader 256GB","sku":"B256"}]}
        amb=ask("What would it cost to import Beacon Reader to USA?",rows)
        self.assertIn("1. Beacon Reader 128GB",amb["answer"])
        self.assertIn("2. Beacon Reader 256GB",amb["answer"])
        chosen=ask("Beacon Reader 256GB",amb)
        self.assertEqual(chosen["productCandidates"][0]["sku"],"B256")
        self.assertEqual(chosen["investmentContext"]["goal"],"landed-cost")

    def test_number_and_name_in_profit_questions_run_product_lookup_without_a_quote(self):
        ordinal="how many profit i can get if i choose product 1"
        named="how many profit i can get if i choose product Vintage Scotch Whisky"
        suggestion={"kind":"general","direction":"CN_US","query":"What are some alcohol products?",
                    "answer":"1. **Vintage Scotch Whisky** — It could sell for USD 500.\n2. **German Wheat Beer**: another option.",
                    "title":"Alcohol product ideas"}
        mistaken={"kind":"trade","direction":"CN_US","query":ordinal,"title":ordinal,"economicInputs":{"budget":50}}
        dossier={"observations":[],"facts":[],"attempts":[],"summary":[]}
        for prompt,previous,route in ((ordinal,suggestion,"CN_US"),(named,mistaken,"US_CN")):
            with self.subTest(prompt=prompt),patch("evidence_prices.product_evidence",return_value=dossier) as lookup:
                report=ask(prompt,previous,direction=route)
                lookup.assert_called_once()
                self.assertEqual(lookup.call_args.args[1]["name"],"Vintage Scotch Whisky")
                self.assertEqual(lookup.call_args.args[2],route)
                self.assertEqual(report["investmentContext"]["goal"],"profit")
                self.assertEqual(report["economicInputs"]["quantity"],1)
                self.assertTrue(report["investmentContext"]["quantityAssumed"])
                self.assertNotIn("unitPrice",report["economicInputs"])
                self.assertNotIn("sellingPrice",report["economicInputs"])
                self.assertNotIn("USD 500",report["answer"])
                self.assertNotIn("?",report["answer"])

    def test_numbered_suggestions_do_not_inherit_list_claims_or_invent_a_missing_item(self):
        from product_investment import candidate_rows

        suggestion={"kind":"general","query":"Suggest products for resale",
                    "answer":"1. **Nikon F3**: USD 200 retail.\n2. **Thermos 470 mL Flask**: 200 sales."}
        self.assertEqual([r["name"] for r in candidate_rows(suggestion)],["Nikon F3","Thermos 470 mL Flask"])
        self.assertEqual(candidate_rows({**suggestion,"answer":"2. Nikon F3\n3. Thermos flask"}),[])
        self.assertEqual(candidate_rows({**suggestion,"query":"Summarize this paragraph","answer":"- Our product was described accurately."}),[])
        with patch("evidence_prices.product_evidence",side_effect=AssertionError("Missing selection travelled to research")):
            missing=ask("How much profit can I make if I pick product 3?",suggestion)
        self.assertIsNone(missing["investmentContext"]["selected"])
        self.assertIn("1. Nikon F3",missing["answer"])
        self.assertNotIn("quote",missing["answer"].casefold())

    def test_blocked_listing_research_uses_only_a_supplied_label_or_the_exact_saved_listing(self):
        from product_investment import product_intake
        from test_site_crawl import Publisher, SHOP

        source=SHOP+"/products/olive-nb-14"
        unknown=SHOP+"/products/unverified-name-in-path"
        publisher=Publisher({SHOP+"/robots.txt":"User-agent: *\nAllow: /",source:403,unknown:403})
        known={"name":"Olive notebook", "kind":"record", "sku":"NB-14", "productUrl":source,
               "recordUrl":source,"recordLocator":"Product.name","checkedAt":"2026-12-08T00:00:00Z"}
        previous={"direction":"CN_US","investmentContext":{"candidates":[known],"selected":0,"destination":"USA",
                  "chatDirection":"CN_US","channel":None,"goal":"profit",
                  "fields":{"quantity":{"amount":"3","currency":"units","text":"Quantity: 3"}}}}
        dossier=lambda *_args,**_kwargs:{"observations":[],"facts":[],"attempts":[],"summary":[]}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=publisher), \
             patch("site_crawl.pace"),patch("evidence_prices.product_evidence",side_effect=dossier) as lookup, \
             patch("investment_checks.lookup",return_value=([],"Currency fixture")):
            recovered=product_intake({"query":"What is the import cost? "+source,"direction":"CN_US"},previous,listing_url=source)
            supplied=product_intake({"query":"Product: Cedar notebook\n"+unknown,"direction":"CN_US"},previous,listing_url=unknown)
            lacking=product_intake({"query":"What is the import cost? "+unknown,"direction":"CN_US"},previous,listing_url=unknown)
            later_label=product_intake({"query":"Canvas notebook","direction":"CN_US"},lacking)
        self.assertEqual(lookup.call_count,3)
        self.assertEqual(lookup.call_args_list[0].args[1],known)
        self.assertEqual(lookup.call_args_list[1].args[1],{"name":"Cedar notebook","kind":"user-named"})
        self.assertEqual(recovered["economicInputs"]["quantity"],3)
        self.assertEqual(supplied["economicInputs"]["quantity"],1)
        self.assertEqual(recovered["productEvidence"]["attempts"][0]["status"],"unavailable")
        self.assertIn("HTTP 403",recovered["productEvidence"]["attempts"][0]["reason"])
        self.assertIn("other public records for Olive notebook",recovered["answer"])
        self.assertTrue(lacking["blockedUrl"])
        self.assertIsNone(lacking["investmentContext"]["selected"])
        self.assertNotIn("unverified-name-in-path",lacking["answer"])
        self.assertEqual(later_label["productCandidates"][0]["name"],"Canvas notebook")
        self.assertEqual(later_label["productEvidence"]["attempts"][0]["url"],unknown)
        self.assertEqual(publisher.read.count(source),1)

    def test_anchored_choices_and_cost_followups_use_the_previous_product(self):
        previous={"kind":"trade","direction":"CN_US","productCandidates":[{"name":"Ceramic mug"},{"name":"Wool travel pouch"}]}
        result=ask("Do the same for product 1",previous)
        self.assertEqual(result["productEvidence"]["subject"],"Ceramic mug")
        shipping=ask("Check shipping and taxes for the one we chose",result)
        self.assertEqual(shipping["productEvidence"]["subject"],"Ceramic mug")
        self.assertEqual(shipping["investmentContext"]["goal"],"landed-cost")

    def test_evidence_lookup_uses_current_named_subject_rechecks_and_reuses_for_quote_math(self):
        from sources import now
        dossier={"checkedAt":now(),"observations":[],"facts":[],"attempts":[],"summary":["Matched reference X."],"nextStep":"Confirm quote."}
        with patch("evidence_prices.product_evidence",return_value=dossier) as lookup:
            initial=ask(NAMED+" on ebay")
            self.assertEqual(lookup.call_count,1)
            self.assertEqual(lookup.call_args.args[1:3],({"name":"Huawei Mate 60 Pro","kind":"user-named"},"CN_US"))
            self.assertEqual(lookup.call_args.kwargs["marketplace"],"eBay")
            ask("Selling price USD 500",initial)
            self.assertEqual(lookup.call_count,1)
            second=ask("Quantity: 40",initial)
            self.assertEqual(lookup.call_count,2)
            self.assertEqual(lookup.call_args.kwargs["quantity"],40)
            again=ask("check it",second)
            self.assertTrue(lookup.call_args.kwargs["refresh"])
            self.assertEqual(lookup.call_count,3)
            self.assertIn("Matched reference X.",again["answer"])
            for q in ("double check all unverified sources and get more information","verify the missing numbers"):
                again=ask(q,again)
                self.assertTrue(lookup.call_args.kwargs["refresh"])
                self.assertIn("Huawei Mate 60 Pro",again["title"])
            self.assertEqual(lookup.call_count,5)

    def test_real_private_job_and_reloaded_chat_match_calculator_inputs(self):
        with TemporaryDirectory() as folder,patch.multiple(app,DB=Path(folder)/"state.db",SECRET=None,JOBS={},PUBLIC=False,HOSTED=False):
            app.initialize()
            owner="private-investment-fixture"
            def turn(chat,seq,query):
                data=json.dumps({"mode":"chat","direction":"CN_US","query":query,"chatId":chat,"turnId":str(seq)}).encode()
                env={"CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(data)),"wsgi.input":io.BytesIO(data)}
                code,job=app.api("POST","/api/research",owner,env)
                self.assertEqual(code,202)
                app.PENDING.join()
                completed=app.api("GET","/api/jobs/"+job["id"],owner,{})[1]
                self.assertEqual(completed["status"],"done")
                return completed["result"]
            turn("actual-marker-quote",1,ORDER)
            self.assertIn("USD 120.00",turn("actual-marker-quote",2,ASK)["answer"])
            report=turn("actual-marker-quote",3,FULL)
            self.assertIn("projected order contribution is USD 92.00",report["answer"])
            self.assertEqual(report["economicInputs"]["fulfillment"],.5)
            self.assertEqual(report["economicInputs"]["entryChargeTotal"],8)
            history=app.api("GET","/api/chats/actual-marker-quote",owner,{})[1]
            self.assertEqual(history["turns"][-1]["result"]["answer"],report["answer"])
            for n,q in enumerate(("whats the top 1 seller in china based on ebay","check it","is the Huawei Mate 60 Pro the best seller today?",ASK),1):
                final=turn("actual-seller-followups",n,q)
                if n==3:
                    self.assertEqual(final["marketplace"]["candidate"],"Huawei Mate 60 Pro")
                    self.assertEqual(final["marketplace"]["geography"],"seller-location")
            self.assertIn("Huawei Mate 60 Pro",final["title"])
            self.assertNotIn("unitPrice",final["economicInputs"])
            for n,q in enumerate((NAMED,NAMED+" on ebay"),1):
                for stale in (False,True):
                    chat=f"screenshot-{n}-{int(stale)}"
                    if stale:turn(chat,1,"whats the top 1 seller in china based on ebay")
                    report=turn(chat,2,q)
                    self.assertEqual(report["productCandidates"][0]["name"],"Huawei Mate 60 Pro")
                    self.assertEqual(report["investmentContext"]["channel"],"eBay" if n==2 else None)
                    self.assertEqual(report["direction"],"CN_US")
            turn("cost-only-history",1,ORDER)
            with patch.object(app,"respond",return_value={"kind":"general","direction":"CN_US","title":"Historical lesson","answer":"Markup and gross profit differ."}):
                turn("cost-only-history",2,COST_ONLY)
            cost=turn("cost-only-history",3,COST_ONLY)
            self.assertIn("USD 120.00",cost["answer"])
            self.assertNotRegex(cost["answer"],r"selling price|profit|markup")
            ready=turn("product-readiness",1,READY)
            self.assertEqual(ready["kind"],"general")
            queued=turn("product-readiness",2,"Glass garden markers")
            self.assertIn("Glass garden markers",queued["title"])
            quoted=turn("product-readiness",3,"Quantity: 40\nSupplier unit price: USD 2.50\nFreight: USD 20")
            self.assertIn("USD 120.00",quoted["answer"])
            history=app.api("GET","/api/chats/product-readiness",owner,{})[1]
            self.assertEqual(history["turns"][0]["result"]["investmentContext"],ready["investmentContext"])
            self.assertEqual(history["turns"][-1]["result"]["economicInputs"]["freight"],20)

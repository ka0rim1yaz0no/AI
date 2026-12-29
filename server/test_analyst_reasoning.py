"""Exercise real chat routing, the worksheet and decision summaries without live publishers."""
import os
import unittest
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import analyst_model
import conversation
import product_investment
import research
import tradelane_openai as publisher
import tradelane_research as lane
from analyst_advice import cost_calculation
from delivered_offers import BEFORE_DUTIES
from import_decision import build_import_decision
from sources import SourceError
from test_import_decision import STAMP, delivered, goods, report, sale, transaction_costs
from resale_economics import add_completed_resale


def request(query, **overrides):
    return {"query":query, "direction":"CN_US", "_preferAliexpress":True, **overrides}


def ask(query, previous=None, **overrides):
    return conversation.respond(request(query, **overrides),previous)


def values(result):
    return {row["label"]:row["value"] for row in lane.figures(result) if row["status"]=="calculated"}


class AnalystReasoning(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1","AISSISTLY_CHAT":"off","AISSISTLY_VISION":"off"})
        env.start()
        self.addCleanup(env.stop)

    def test_multiple_revisions_use_only_the_last_committed_operands(self):
        first=ask("Unit cost USD 12. What is my margin?")
        self.assertTrue(first["clarifications"])
        self.assertIn("selling price",first["answer"])
        second=ask("USD 18",first)
        self.assertIn("33.33%",second["answer"])
        third=ask("What if the fee goes up to 5%?",second)
        fourth=ask("And if I sell at USD 15?",third)
        self.assertEqual(values(fourth)["Contribution margin"],"15%")
        explain=ask("How did you get that?",fourth)
        self.assertIn("USD 2.25",explain["answer"])
        self.assertEqual(explain["analystMarginBasis"],fourth["analystMarginBasis"])
        fifth=ask("And if I remove the fee?",explain)
        self.assertEqual(fifth["analystMarginBasis"]["fields"],{"sale":"15","cost":"12"})
        self.assertIn("20%",fifth["answer"])
        self.assertEqual(third["analystMarginBasis"]["fields"]["sale"],"18")
        self.assertFalse(any(reply.get("economicInputs") for reply in (first,second,third,fourth,fifth)))

    def test_job_history_keeps_operands_and_explanation_in_the_originating_chat(self):
        import app
        with TemporaryDirectory() as folder,patch.multiple(app,DB=Path(folder)/"state.db",SECRET=None,JOBS={},PUBLIC=False,HOSTED=False):
            app.initialize()
            def turn(sequence,query,chat="first"):
                data={"mode":"chat","direction":"CN_US","query":query,"chatId":chat,"turnId":str(sequence)}
                job=app.submit("test-user",data)
                app.PENDING.join()
                code,completed=app.api("GET","/api/jobs/"+job["id"],"test-user",{})
                self.assertEqual((code,completed["status"]),(200,"done"))
                return completed["result"]
            self.assertIn("selling price",turn(1,"Unit cost USD 12. What is my margin?")["answer"])
            self.assertIn("33.33%",turn(2,"USD 18")["answer"])
            self.assertIn("28.33%",turn(3,"What if my fee goes up to 5%?")["answer"])
            self.assertIn("USD 0.90",turn(4,"Why?")["answer"])
            self.assertNotIn("analystMarginBasis",turn(1,"What if my fee goes up to 5%?","other"))
            self.assertIn("55%",turn(5,"Actually I sell at USD 30 per unit.")["answer"])

    def test_prompted_sales_count_can_be_short_and_cannot_exceed_stock(self):
        start=ask("I bought 100 units at $5 each. I sell at $12. What is my profit?")
        for answer in ("80","80 units","I sold 80 units"):
            with self.subTest(answer=answer):
                result=ask(answer,start)
                self.assertEqual(values(result)["Cash balance after funding the full order"],"$460.00")
                self.assertIsNone(analyst_model.direct_analysis(request("20"),result))
        self.assertEqual(values(ask("All of them",start))["Cost tied up in unsold inventory"],"$0.00")
        self.assertIn("exceed",ask("101",start)["answer"])
        self.assertIsNone(analyst_model.direct_analysis(request("80 phone cases"),start))
        zh=ask("成本8元，卖价12元，买了100件。利润率多少？")
        self.assertEqual(values(ask("80件",zh))["扣除整批成本后的现金余额"],"CNY 160.00")

    def test_unassigned_numbers_and_missing_cost_prevent_overstated_margin(self):
        partial=ask("I sell at $20, fee 10%. How much margin?")
        self.assertIn("unit cost",partial["answer"])
        done=ask("$12",partial)
        self.assertEqual(values(done)["Contribution margin"],"30%")
        self.assertEqual(values(ask("My unit cost is now $10",done))["Contribution margin"],"40%")
        for response in (ask("Unit cost $5, selling price $12, shipping 3. What's the margin?"),
                         ask("What if the fee is 5% and shipping 3 per unit?",done)):
            self.assertIn("per unit or for the whole order",response["answer"])
            self.assertFalse(values(response))

    def test_barriers_to_using_an_unrelated_scenario(self):
        base=ask("My cost is $10, selling price $30. What is my margin?")
        for prompt,kwargs in [
            ("What if the sale price is $18?",{"direction":"US_CN"}),
            ("What if I sell another product for $18?",{}),
            ("What about Galaxy S24?",{}),
            ("What if I sell a cup for $18 instead?",{}),
            ("What if my fee drops to 5%?",{"previousDirection":"US_CN"}),
            ("What if the sale price is $18?",{"image":"fixture"}),
        ]:
            with self.subTest(prompt=prompt):
                got=analyst_model.direct_analysis(request(prompt,**kwargs),base)
                self.assertFalse((got or {}).get("analystMarginBasis",{}).get("fields",{}).get("cost"))
        self.assertFalse(values(ask("What if I sell for CNY 18 instead?",base)))
        self.assertNotIn("analystMarginBasis",ask("What if I sell for CNY 18 instead?",base))

    def test_break_even_after_revisions_and_failed_revision(self):
        base=ask("Selling price $20, cost $10 and fee 10%. What is the margin?")
        uncertain=ask("What if the fee goes up by 5%?",base)
        self.assertFalse(values(uncertain))
        self.assertTrue(uncertain["clarifications"])
        fixed=ask("Change the fee to 15%",uncertain)
        self.assertEqual(values(fixed)["Contribution margin"],"35%")
        self.assertEqual(values(ask("What is my break-even price?",fixed))["Break-even price rounded up to cents"],"$11.77")

    def test_standalone_percentage_fee_and_short_price_labels(self):
        for text in ("What is the fee on $20 at 10%?", "What's a 10% fee on $20?"):
            result=ask(text)
            self.assertEqual(values(result)["Processing fee per order"],"$2.00")
            self.assertEqual(values(result)["Payout per order after the stated fee"],"$18.00")
        result=ask("How many units to break even with fixed costs $151, cost $5, price $10?")
        self.assertIn("31 units",result["answer"].splitlines()[0])
        self.assertEqual(values(result)["Whole units to cover fixed costs"],"31")

    def test_solve_prices_and_ceilings_against_independent_decimal_calculation(self):
        for price,cost,fee,goal in [("19.99","9.99","12.5","25"),("8","6.25","10","30"),("12.03","0.024","0","0")]:
            with self.subTest(price=price):
                reply=ask(f"Unit cost USD {cost}, selling price USD {price}, {fee}% fee. What is the maximum unit cost for a {goal}% margin?")
                factor=1-(Decimal(fee)+Decimal(goal))/100
                upper=(Decimal(price)*factor).quantize(Decimal(".01"),rounding=ROUND_FLOOR)
                lower=(Decimal(cost)/factor).quantize(Decimal(".01"),rounding=ROUND_CEILING)
                actual=values(reply)
                self.assertEqual(actual["Maximum unit cost rounded down to cents"],f"USD {upper}")
                self.assertEqual(actual["Selling price for the target margin rounded up to cents"],f"USD {lower}")
                self.assertIn("meets" if Decimal(price)>=lower else "falls short",reply["answer"])
        self.assertIn("$12.00",ask("I sell for $20 and want a 30% margin after 10% fees. What is the maximum unit cost?")["answer"])

    def test_sold_quantity_and_unsold_cash_are_separate(self):
        q="I buy 100 units at $5 each and sell 80 units at $12 each. What is my profit?"
        r=ask(q)
        self.assertEqual(values(r)["Revenue from units sold"],"$960.00")
        self.assertEqual(values(r)["Contribution on units sold"],"$560.00")
        self.assertEqual(values(r)["Cost tied up in unsold inventory"],"$100.00")
        self.assertEqual(values(r)["Cash balance after funding the full order"],"$460.00")
        revised=ask("What if I only sell 30 units?",r)
        self.assertEqual(values(revised)["Cash balance after funding the full order"],"$-140.00")
        self.assertFalse(values(ask("What if I sell 101 units?",r)))
        self.assertEqual(values(ask("What if I sell 0 units?",r))["Cash balance after funding the full order"],"$-500.00")
        zh=ask("成本8元，卖价12元，买了100件只卖出70件。利润率多少？")
        self.assertEqual(values(zh)["扣除整批成本后的现金余额"],"CNY 40.00")

    def test_incomplete_or_incompatible_inputs_are_not_sent_to_research(self):
        examples=[
            ("Unit cost CNY 4, selling price USD 6. Margin?","currency"),
            ("Unit cost $10 and selling price $12 for 3 pieces. Calculate my margin.","pack"),
            ("Unit cost $9. How do I price for 80% margin with 25% commission?","100%"),
            ("Unit cost $4, selling price $0. Margin?","zero"),
            ("Unit cost $10–$12, sale price $20. Margin?","single"),
            ("Unit cost $12, selling price $20. How many units to break even?","fixed costs"),
        ]
        with patch.object(conversation,"product_look",side_effect=AssertionError("unrequested lookup")):
            for q,expected in examples:
                with self.subTest(q=q):
                    r=ask(q)
                    self.assertFalse(values(r))
                    self.assertIn(expected,r["answer"])
                    self.assertTrue(r["suppressDiscovery"])
                    self.assertTrue(r["clarifications"])
                    self.assertEqual(research.generate(request(q))["answer"],r["answer"])

    def test_percent_words_and_flat_shipping_cannot_disappear(self):
        r=ask("Unit cost $10 and selling price $30 with a 15 percent platform fee and $3 per item for shipping. What is my profit?")
        self.assertEqual(values(r)["Contribution per unit after the stated variable charges"],"$12.50")
        for q in ("Unit cost $5, selling price $12 and shipping cost $20. Profit?",
                  "Unit cost $5, selling price $12 and a 5 percent fee on cost. Profit?",
                  "Unit cost $5, selling price $12 with 2% discount. Profit?",
                  "Unit cost $.50, selling price $3. Margin?",
                  "Unit cost $5, selling price $12, commission unknown. Profit?"):
            with self.subTest(q=q):
                self.assertIsNone(cost_calculation(q,False,STAMP))

    def test_demand_calculation_requires_a_matched_basis(self):
        for q in ("Our site had 1,000 visitors and 50 orders. What is the conversion rate?",
                  "共有500名访客和25笔订单，转化率是多少？"):
            r=ask(q)
            self.assertIn("5%",values(r).values())
        for q in ("0 visitors and 10 paid orders. What's my conversion rate?",
                  "60 visitors and 100 buyers. What's my conversion rate?",
                  "500 visits and 40 orders on different sites. Calculate conversion."):
            self.assertFalse(values(ask(q)))
        self.assertIn("interest",ask("Do more searches prove that people bought the product?")["answer"])

    def test_shared_quote_quantity_and_freight_change_the_winner(self):
        r=ask("Compare supplier A $4 each plus $90 shipping vs supplier B $5 each plus $20 shipping for 100 units.")
        self.assertIn("A requires $30.00 less",r["answer"])
        self.assertEqual(values(r)["A · subtotal per unit"],"$4.90")
        swapped=ask("Compare supplier A $4 each plus $150 shipping vs supplier B $5 each plus $20 shipping for 100 units.")
        self.assertIn("B requires $30.00 less",swapped["answer"])
        self.assertNotIn("A commits",swapped["answer"])

    def test_answers_survive_tradelane_without_extra_research(self):
        with patch.object(lane,"enabled",return_value=True), patch.object(lane.ai,"ask",side_effect=AssertionError("unneeded network")):
            for q in ("My unit cost is $6. Selling price $10. What is my margin?",
                      "We sold 30 units in 10 days versus 60 units over 30 days. Did demand grow?",
                      "What does MOQ mean?", "What is a SKU?", "How can I validate a product idea?"):
                with self.subTest(q=q):
                    r=lane.analyze(request(q,allowExternalAi=True))
                    self.assertIsNone(r["recommendation"])
                    self.assertEqual(r["sections"][0]["text"],ask(q)["answer"])
                    self.assertIsNone(r["calculatorInputs"])
                    if "SKU" in q:self.assertTrue(r["sections"][0]["citations"])
            start=lane.analyze(request("Unit cost $8, selling price $20. Margin?"))
            update=lane.analyze(request("What if the fee is 10%?"),start)
            self.assertEqual(values(update["report"])["Contribution margin"],"50%")

    def test_research_and_writing_are_not_arithmetic_shortcuts(self):
        for q in ("Find me a phone case I can sell at $20 with a 30% margin.",
                  "Show the latest price for a $20 speaker.",
                  "Find an AliExpress seller with 40% profit margin.",
                  "Product: Clip\nQuantity: 6\nUnit cost $5\nSelling price $10\nWhat is my margin?",
                  "Translate this: My unit cost is $10. How much margin at $20?",
                  "Is shipping to Canada for this model currently $20?",
                  "What is the price of an iPhone 16 on eBay?"):
            with self.subTest(q=q):
                self.assertIsNone(analyst_model.direct_analysis(request(q)))

    def test_interest_signals_need_distinct_purchase_records(self):
        for q,phrase in [("Do page views predict actual sales?", "paid units"),
                         ("商品点击量能推算实际成交件数吗？", "已付款件数")]:
            with self.subTest(q=q):
                self.assertIn(phrase,ask(q)["answer"])
                self.assertIn(phrase,lane.analyze(request(q))["sections"][0]["text"])
        self.assertIsNone(analyst_model.direct_analysis(request("Show me the latest sales and search volume for a lamp.")))

    def test_photo_does_not_discard_explicit_product_evidence(self):
        q="Product: Small folding stand\nMaterial: Aluminum\nCountry of manufacture: China"
        data=request(q,image="unidentified")
        for response in (conversation.respond(data),lane.local_report(data,None,"",False)):
            supplied={r["label"]:r["value"] for r in lane.figures(response) if r.get("status")=="user-provided"}
            self.assertEqual(supplied["Material"],"Aluminum")
            self.assertEqual(supplied["Country of manufacture"],"China")
            self.assertTrue(response["clarifications"])
            self.assertTrue(response["suppressDiscovery"])
        self.assertIsNone(conversation.photo_specification_report(request("A small folding stand",image="photo")))

    def test_shopping_constraints_are_scoped_to_the_requested_product(self):
        from product_prices import attach_search, initial_search
        q="Find me a phone case I can sell at $25 with 12% selling fees and $4 outbound shipping at a 30% margin."
        self.assertEqual(initial_search(request(q))["query"],"phone case")
        chat=ask(q)
        worksheet=lane.local_report(request(q),None,"",False)
        self.assertEqual(chat["title"],"phone case")
        self.assertEqual(chat["investmentContext"]["fields"],worksheet["investmentContext"]["fields"])
        attach_search(chat,q)
        self.assertNotIn("unitPrice",chat["investmentContext"]["fields"])
        self.assertEqual(chat["priceSearch"]["otherCost"],4)
        update="Set my selling fee to 0%"
        revised=ask(update,chat)
        attach_search(revised,update,chat)
        self.assertEqual(revised["priceSearch"]["sellingFeePercent"],0)
        self.assertEqual(revised["priceSearch"]["salePrice"],25)
        self.assertEqual(Decimal(revised["investmentContext"]["fields"]["sellingFee"]["amount"]),0)
        new=ask("I want to buy 12 canvas tote bags with a budget of USD 150",revised)
        self.assertEqual(new["title"],"canvas tote bags")
        self.assertEqual(new["economicInputs"]["quantity"],12)
        self.assertNotIn("sellingPrice",new["investmentContext"]["fields"])
        self.assertTrue(ask("Find a supplier with unit cost below $10 and margin of 20%.")["suppressDiscovery"])


class EvidenceChecks(unittest.TestCase):
    def test_disputed_operands_do_not_return_in_the_visible_trade_summary(self):
        today=lane.day(STAMP)
        cost=delivered()
        self.assertIsNotNone(lane.row_paragraph(cost,today))
        cost["calculationInputs"][0]["disputed"]=True
        self.assertIsNone(lane.row_paragraph(cost,today))
        self.assertIsNone(lane.row_paragraph(sale(conflict=True),today))
        self.assertIn("Comparison only",lane.row_paragraph(sale(comparisonOnly=True),today)["text"])
        case=report({**cost,"source":"Scenario calculation"})
        case["evidenceConflicts"]=[{"material":True,"field":"unitPrice"}]
        case["importDecision"]=build_import_decision(case)
        verdict,sections=lane.build_sections(case,[],today)
        self.assertEqual(verdict,"Pending verification")
        self.assertFalse(any(cost["value"] in section["text"] for section in sections))

    def test_remaining_allowance_accounts_for_selling_costs_once(self):
        case=report(goods("10.00"),sellingPrice={"currency":"USD","amount":"25"},
                    sellingFee={"currency":"%","amount":"12"},fulfillment={"currency":"USD","amount":"4"},
                    target={"currency":"%","amount":"30"})
        allowance=build_import_decision(case)["figures"][-1]
        self.assertEqual(allowance["value"],"USD 0.50")
        self.assertIn("12%",allowance["formula"])
        self.assertEqual(allowance["formula"].count("USD 4.00"),1)
        case["investmentContext"]["fields"]["fulfillment"]["currency"]="CNY"
        self.assertFalse(any(r.get("priceRole")=="one-unit-remaining-cost-allowance"
                             for r in build_import_decision(case)["figures"]))

    def test_missing_and_over_limit_verdict(self):
        self.assertEqual(lane.build_sections(report(),[],lane.day(STAMP))[0],"Pending verification")
        price={"amount":"55","currency":"USD"}
        target={"amount":"20","currency":"%"}
        case=report({**delivered(),"priceRole":BEFORE_DUTIES},sellingPrice=price,target=target)
        case["productOverview"]={"name":case["title"],"assessment":"obsoleted"}
        product_investment.apply_import_decision(case)
        self.assertEqual(case["importDecision"]["status"],"over-cost-limit")
        self.assertIn("USD -6.00",case["productOverview"]["assessment"])
        self.assertEqual(lane.build_sections(case,[],lane.day(STAMP))[0],"Avoid")

    def test_neither_conflicting_nor_disputed_evidence_can_drive_a_profit(self):
        for changes in ({"conflict":True},{"comparisonOnly":True},{"quality":{"status":"expired"}},{"previousVersion":True}):
            case=report(delivered(**changes),sale(),*transaction_costs(),channel="eBay")
            add_completed_resale(case)
            case["productOverview"]={"name":case["title"],"assessment":"obsolete"}
            product_investment.apply_import_decision(case)
            self.assertNotEqual(case["importDecision"]["status"],"modeled-profit")
            self.assertNotIn("projected net",case["productOverview"]["assessment"].lower())
        case=report(goods(),goods("21.00"))
        self.assertEqual(build_import_decision(case)["figures"],[])

    def test_sourced_sales_require_calendar_dates_even_in_chinese(self):
        url="https://store.example/items/1"
        for day in ("2026-02-29","2027-04-12","2026-19-01",""):
            q=f"Model X {day} 已售200件"
            with patch.object(publisher,"open_source",return_value={"title":"X","text":q,"url":url,"checkedAt":STAMP}):
                self.assertRaises(SourceError,publisher.check_extract,"Prices",q,url,product="Model X")
        q="Model X had 30 sales on January 7, 2026."
        with patch.object(publisher,"open_source",return_value={"title":"X","text":q,"url":url,"checkedAt":STAMP}):
            self.assertEqual(publisher.check_extract("Prices",q,url,product="Model X")["citation"]["date"],"2026-01-07")
        self.assertEqual(publisher.annotated_lines({"output":[None,{"type":"web_search_call"},{"type":"message","content":[None]}]}),("",[]))

    def test_model_cannot_substitute_a_link_number_or_earlier_quote(self):
        check=conversation.checked_model_text
        self.assertNotIn("https://",check("Visit https://shop.example/item/4","See https://shop.example/item/45",[]))
        self.assertNotIn("40 units",check("Sold 40 units.","Translate this: Sold 400 units.",[]))
        self.assertNotIn("$14",check("You provided $14.","Tell me about the lamp.",[{"role":"user","content":"A shoe was $14."}]))
        self.assertEqual(check("You provided a price of $14.","My price is $14.",[]),"You provided a price of $14.")
        self.assertNotIn("in stock",check("This is in stock. So buy it.","Tell me about the lamp.",[]))
        self.assertNotIn("buy it",check("This is in stock. So buy it.","Tell me about the lamp.",[]))
        for action in ("Buy it now.","I recommend buying 50 units.","Go ahead and place an order.","You should buy it."):
            result=check("The mug has a wide handle. It is in stock. "+action,"Describe the mug.",[])
            self.assertEqual(result,"The mug has a wide handle.")


if __name__=="__main__":
    unittest.main()

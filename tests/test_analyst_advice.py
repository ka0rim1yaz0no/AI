"""Development regressions for hand-calculated bilingual analyst cases."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"server"))
from analyst_advice import answer_for,is_margin_followup


def respond(label,question,**kwargs):
    return answer_for(label,{"direction":"CN_US","query":question,**kwargs})


class AnalystAdviceTests(unittest.TestCase):
    def test_single_item_natural_margin_and_different_product_guards(self):
        for q in ["My cost for a toy is $4, and the sale price is $9. What's the gross margin?",
                  "I buy a toy for $4 and sell it for $9. What's my margin?",
                  "A toy costs $4 and the same toy sells for $9. What is the markup?"]:
            with self.subTest(q=q):
                a=respond("margin",q)["answer"]
                self.assertIn("55.56%",a)
                self.assertIn("125%",a)
        for q in ["I buy a toy for $4 and sell a mug for $9. Margin?",
                  "I pay $4 for a toy and sell a mug for $9. Margin?",
                  "My cost for a toy is $4, and a mug's selling price is $9. Margin?",
                  "My cost for a pack of toys is $4, and the sale price is $9. Margin?",
                  "My cost for a toy is $4 and I sell a pair for $9. Margin?",
                  "My cost for a toy is $4, and the sale price is $9 for 3 toys. Margin?"]:
            with self.subTest(q=q):self.assertIsNone(respond("margin",q))

    def test_margin_and_markup_use_different_bases(self):
        r=respond("margin","My unit cost is USD 10 and my selling price is USD 16. What is my margin and markup?")
        self.assertIn("37.5%",r["answer"])
        self.assertIn("60%",r["answer"])
        self.assertIn("USD 6.00",r["answer"])
        rows=r["sections"][0]["items"]
        self.assertEqual([x["status"] for x in rows].count("user-provided"),2)
        self.assertTrue(all(x["conditions"] and x["source"] for x in rows))
        self.assertFalse(r["economicInputs"])

    def test_zh_margin_and_target_price(self):
        a=respond("margin","单位成本为8元，售价是12元，毛利率及加价率分别是多少？")["answer"]
        self.assertIn("33.33%",a)
        self.assertIn("50%",a)
        self.assertIn("CNY 4.00",a)
        b=respond("margin","成本12元，佣金率为10%，目标毛利率为30%，应该怎么定价？")["answer"]
        self.assertIn("CNY 20.00",b)
        self.assertIn("10%",b)
        self.assertIn("30%",b)

    def test_break_even_rounds_up_and_skips_unpriced_costs(self):
        a=respond("margin","What is my break-even price with unit cost $10 and a marketplace fee of 15%?")["answer"]
        self.assertIn("$11.77",a)
        self.assertIn("stated costs only",a)

    def test_fixed_costs_and_negative_unit_contribution(self):
        for price,expected in [("7","45 units"),("2","cannot cover")]:
            q=f"Fixed costs $180, variable cost $3, selling price \u0024{price}. How many units to break even?"
            a=respond("margin",q)["answer"]
            if price=="7":
                self.assertIn("= 45.",a)
            else: self.assertIn(expected,a)

    def test_contribution_differs_from_gross(self):
        r=respond("margin","Unit cost $12 and selling price $20 with a 10% marketplace fee. What is my margin?")
        a=r["answer"]
        self.assertIn("40%",a)
        self.assertIn("30%",a)
        self.assertIn("$6.00",a)

    def test_followup_keeps_only_explicit_same_route_inputs(self):
        first=respond("margin","Unit cost USD 9, selling price USD 15 and a 10% marketplace fee. What is my margin?")
        p={"query":"What if I sell for USD 20 instead?","direction":"CN_US"}
        self.assertTrue(is_margin_followup(p,first))
        self.assertFalse(is_margin_followup(dict(p,query="For a different SKU, what if I sell for USD 20?"),first))
        self.assertTrue(is_margin_followup(dict(p,query="Change the selling price to USD 19"),first))
        second=answer_for("margin",p,first)
        self.assertIn("unit cost USD 9.00",second["answer"])
        self.assertIn("selling fee rate 10%",second["answer"])
        self.assertIn("45%",second["answer"])
        fees=answer_for("margin",dict(p,query="What if the marketplace fee is 5% instead?"),second)
        self.assertIn("50%",fees["answer"])
        self.assertIsNone(answer_for("margin",dict(p,direction="US_CN"),first))
        self.assertIsNone(answer_for("margin",dict(p,query="What if I sell for CNY 20 instead?"),first))
        self.assertIsNone(answer_for("margin",p,dict(first,evidenceConflicts=[{"status":"unresolved"}])))

    def test_no_guessed_currency_or_ambiguous_fee_base(self):
        cases=["Unit cost CNY 8, selling price USD 16. What's the margin?",
               "Unit cost $8–$10 and selling price $18. Margin?",
               "Unit cost $100 per box and selling price $20 per item. Margin?",
               "Total cost $100 and selling price $20. Margin?",
               "Unit cost $10 and a 6% fee on cost. What is my break-even?",
               "Unit cost $10k and selling price $11. What is my margin?",
               "Unit cost USD 9 per kilogram and selling price USD 2 per gram. Margin?",
               "Fixed costs $100, unit cost $5 and selling price $20. What is my break-even price?",
               "Unit cost $10, 30% marketplace fee and target margin 75%. What is my target price?"]
        for q in cases:
            with self.subTest(q=q):
                self.assertIsNone(respond("margin",q))

    def test_subcent_inputs_remain_visible_in_substituted_formulas(self):
        a=respond("margin","Unit cost USD 0.004 and selling price USD 0.009. What is the margin?")["answer"]
        self.assertIn("USD 0.009 − USD 0.004 = USD 0.005",a)
        self.assertIn("55.56%",a)

    def test_shipments_use_sellable_units_and_actual_cash(self):
        for q,expected in [
            ("I paid USD 800 for 100 units. Only 80 units are sellable. What is the cost per sellable unit?","USD 10.00"),
            ("Order cash: USD 800. 100 units ordered and 20 were scrapped. Cost per sellable unit?","USD 10.00"),
            ("Total shipment cost USD 960. 80 of 100 units are sellable. Cost per sellable unit?","USD 12.00"),
            ("总支出960元，采购100件，其中80件可售。每件可售成本多少？","CNY 12.00")]:
            with self.subTest(q=q):
                r=respond("margin",q)
                self.assertIn(expected,r["answer"])
                self.assertEqual(r["sections"][0]["items"][-1]["unit"],"per sellable unit")
        missing=respond("margin","I paid USD 800 for 100 units and 20 were returned. Cost per sellable unit?")
        self.assertIn("actually sellable",missing["answer"])
        self.assertEqual(missing["sections"],[])
        zero=respond("margin","Total shipment cost USD 800. 0 units are sellable. Cost per sellable unit?")
        self.assertIn("undefined",zero["answer"])

    def test_demand_normalizes_unequal_periods_before_comparison(self):
        for q in ["We sold 60 units in 10 days versus 120 units over 30 days. Did demand grow?",
                  "10天销量60件，30天销量120件。需求是否增长？"]:
            r=respond("demand",q)
            rows=r["sections"][0]["items"]
            self.assertEqual([row["value"] for row in rows],["6","4"])
            self.assertIn("-33.33%",r["answer"])
        weeks=respond("demand","Sales: 70 units over 2 weeks versus 35 units in 5 days.")
        self.assertIn("70 ÷ 14",weeks["answer"])
        self.assertIn("40%",weeks["answer"])
        ask=respond("demand","We sold 120 and 80 units across different windows. Did demand grow?")
        self.assertIn("exact duration",ask["answer"])

    def test_suppliers_need_equivalent_terms(self):
        r=respond("supplier","A quotes FOB Ningbo and B quotes DDP Denver. How should I compare these suppliers?")
        self.assertIn("FOB / DDP",r["answer"])
        self.assertIn("named places",r["answer"])
        self.assertIn("payee",r["answer"])
        self.assertFalse(r["sources"])
        self.assertEqual(r["decision"]["verdict"],"Pending verification")

    def test_supplier_minimum_cash_and_shipping_reverse_the_known_cost_order(self):
        q=("Supplier A: MOQ 120 units, USD 3.00 each plus USD 90 freight. "
           "Supplier B: MOQ 120 units, USD 3.35 each plus USD 20 shipping. Which offer ties up less cash?")
        r=respond("supplier",q)
        self.assertIn("USD 360.00",r["answer"])
        self.assertIn("USD 402.00",r["answer"])
        self.assertIn("USD 450.00",r["answer"])
        self.assertIn("USD 422.00",r["answer"])
        self.assertIn("B requires USD 28.00 less",r["answer"])
        self.assertIn("when cash is due",r["answer"])
        self.assertEqual(r["decision"]["verdict"],"Pending verification")
        self.assertTrue(all(row["conditions"] for row in r["sections"][0]["items"]))

    def test_supplier_zh_quantity_tiers_and_per_unit_charge(self):
        q="供应商甲：起订量80件，单价12元，每件运费1元。供应商乙：150件起订，单价9元，运费60元。如何比较？"
        r=respond("supplier",q)
        self.assertIn("CNY 960.00",r["answer"])
        self.assertIn("CNY 1,040.00",r["answer"])
        self.assertIn("CNY 1,350.00",r["answer"])
        self.assertIn("CNY 1,410.00",r["answer"])
        self.assertIn("订量不同",r["answer"])

    def test_supplier_quote_basis_guards(self):
        good="Supplier A: MOQ 80 units, USD 5 each. "
        for second in ["Supplier B: MOQ 100 units, USD 3.40 per box.",
                       "Supplier B: MOQ 100 units, USD 3 each at 500 units.",
                       "Supplier B: MOQ 100 units, ordering 40 units at USD 3 each."]:
            with self.subTest(q=second):
                r=respond("supplier",good+second)
                self.assertIn("USD 400.00",r["answer"])
                self.assertIn(second,r["sections"][0]["items"][-1]["source"])
                self.assertNotIn("less cash",r["answer"])
        fx=respond("supplier",good+"Supplier B: MOQ 90 units, CNY 6 each.")
        self.assertIn("CNY 540.00",fx["answer"])
        self.assertIn("dated exchange rate",fx["answer"])
        self.assertNotIn("less cash",fx["answer"])
        scopes=respond("supplier","Supplier A: MOQ 80 units at USD 5 each EXW. Supplier B: MOQ 80 units at USD 6 each DDP.")
        self.assertIn("delivery scopes differ",scopes["answer"])
        self.assertNotIn("less cash",scopes["answer"])

    def test_supplier_shipping_inclusion_keeps_charges_separate(self):
        equal="Supplier A: MOQ 20, USD 4 each with shipping included. Supplier B: MOQ 20, USD 5 each with free shipping."
        r=respond("supplier",equal)
        self.assertIn("counted once",r["answer"])
        mixed=respond("supplier","A: MOQ 20, USD 4 each, freight USD 2 per kg. B: MOQ 20, USD 4 each, freight USD 15.")
        self.assertIn("charging basis",mixed["answer"])
        self.assertNotIn("subtotal with stated charges",str([v["label"] for v in mixed["sections"][0]["items"] if v["label"].startswith("A")]))

    def test_supplier_names_actual_purchases_and_embedded_freight(self):
        q=("Vendor Cedar: MOQ 50, order quantity 100, unit price USD 7 including USD 30 freight. "
           "Vendor Birch: MOQ 60, order quantity 100, unit price USD 8 with free shipping.")
        r=respond("supplier",q)
        self.assertIn("Cedar (order 100)",r["answer"])
        self.assertIn("USD 700.00",r["answer"])
        self.assertIn("USD 800.00",r["answer"])
        self.assertNotIn("USD 730.00",r["answer"])

    def test_global_order_target_does_not_override_a_minimum(self):
        a=respond("supplier","I need 70 units. Supplier A offers USD 5 each with a 60-unit MOQ. Supplier B offers USD 3 each with a 140-unit MOQ.")["answer"]
        self.assertIn("USD 300.00",a)
        self.assertIn("USD 420.00",a)
        self.assertIn("70 units is below the MOQ for B",a)

    def test_compare_packs_without_guessing_variant_or_discount(self):
        r=respond("comparable","Compare the same model: a 2-pack for USD 18 and a 3-pack for USD 24.")
        self.assertIn("USD 9.00 per item",r["answer"])
        self.assertIn("USD 8.00 per item",r["answer"])
        self.assertTrue(all(x["source"] for x in r["sections"][0]["items"]))
        mismatch=respond("comparable","Compare 2件装 12元 和 3件装 USD 20。")["answer"]
        self.assertNotIn("≈",mismatch)
        self.assertIn("优惠",mismatch)

    def test_pack_count_nouns_and_free_shipping_are_distinct_from_price(self):
        for q in ["Compare 8 refill cartridges for USD 18 with 12 refill cartridges for USD 24. Both have free shipping.",
                  "USD 18 for 8 refill cartridges versus USD 24 for 12 refill cartridges; what does each item cost?"]:
            with self.subTest(q=q):
                r=respond("comparable",q)
                self.assertIn("USD 2.25 per item",r["answer"]);self.assertIn("USD 2.00 per item",r["answer"])
                self.assertEqual([row["unit"] for row in r["sections"][0]["items"] if row["status"]=="calculated"],["per item","per item"])
        for q in ["Eight notebooks are USD 18. Delivery in 8 days vs 12 days for USD 24.",
                  "On Jan 8 notebooks cost USD 18 and on Feb 12 notebooks cost USD 24.",
                  "8 cartridges for USD 18 or 12 pencils for USD 24?",
                  "A 2-pack of pens at USD 18 vs a 3-pack of pads at USD 24.",
                  "Model XA: 8 cartridges for USD 18 or Model XB: 12 cartridges for USD 24?",
                  "SKU R4: 8 cartridges for USD 18 or SKU T1: 12 cartridges for USD 24?",
                  "250 ml for USD 18 versus 400 ml for USD 24.",
                  "2-pack of 250 ml bottles for USD 18 vs 3-pack of 500 ml bottles for USD 24."]:
            with self.subTest(q=q):self.assertFalse(respond("comparable",q)["sections"])
        self.assertIn("CNY 2.25",respond("comparable","8支签字笔售价18元，与12支签字笔售价24元，包邮。")["answer"])

    def test_gross_fee_receipts_contribution_and_unknown_cost(self):
        q="My selling price is USD 40. The platform keeps 12% of gross proceeds plus USD 1.20 per piece. Unit cost USD 13. What do I keep?"
        r=respond("margin",q)
        rows={row["label"]:row["value"] for row in r["sections"][0]["items"]}
        self.assertEqual(rows["Percentage selling fee per sale"],"USD 4.80")
        self.assertEqual(rows["Receipts per item after stated selling fees"],"USD 34.00")
        self.assertEqual(rows["Contribution per unit after the stated variable charges"],"USD 21.00")
        self.assertIn("52.5%",r["answer"])
        chinese=respond("margin","售价40元，平台按销售额收取12%佣金，另收1.20元每件，单位成本13元，实收多少？")
        self.assertIn("CNY 4.80",chinese["answer"]);self.assertIn("CNY 34.00",chinese["answer"])
        parcial=respond("margin",q.replace("Unit cost USD 13.",""))
        self.assertIn("USD 34.00",parcial["answer"]);self.assertIn("unit cost is still needed",parcial["answer"])
        for bad in [q.replace("gross proceeds","net profit"),q.replace("per piece","per order"),q.replace("USD 1.20","EUR 1.20")]:
            with self.subTest(q=bad):self.assertIsNone(respond("margin",bad))

    def test_demand_uses_supplied_series_and_zero_baseline(self):
        r=respond("demand","My searches went from 80 to 100. Is that proof of more buyers?")
        self.assertIn("25%",r["answer"])
        self.assertIn("+20",r["answer"])
        self.assertIn("same visitors",r["answer"])
        s=respond("demand","搜索量从0到10，这能说明成交了吗？")
        self.assertIn("基期为零",s["answer"])
        self.assertIn("归因",s["answer"])

    def test_validation_and_scoped_previous_title(self):
        p={"kind":"trade","title":"Wool sleeve","direction":"CN_US"}
        payload={"direction":"CN_US","query":"How do I validate this product before launch?"}
        r=answer_for("validation",payload,p)
        self.assertIn("Wool sleeve",r["title"])
        self.assertIn("paid orders",r["answer"])
        self.assertIn("pilot",r["answer"])
        self.assertNotIn("Wool sleeve",answer_for("validation",dict(payload,direction="US_CN"),p)["title"])
        self.assertIn("试销",respond("validation","如何验证新产品上市后是否有市场？")["answer"])

    def test_abstention_and_report_shape(self):
        self.assertIsNone(respond("other","Morning"))
        self.assertIsNone(respond("demand","What is the latest bestseller?"))
        self.assertIsNone(respond("comparable","Read https://example.com/item"))
        self.assertIsNone(respond("comparable","Compare these.",image="photo"))
        r=respond("margin","What is the difference between margin and markup?")
        self.assertEqual((r["kind"],r["direction"],r["analystMethod"]),("trade","CN_US","margin"))
        self.assertFalse(r["blockedUrl"])
        self.assertTrue(r["checkedAt"])


if __name__=="__main__":
    unittest.main()

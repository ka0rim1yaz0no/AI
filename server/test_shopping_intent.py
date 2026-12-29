import unittest

from shopping_intent import followup_plan, parse_plan


class ShoppingIntentTests(unittest.TestCase):
    def test_request_for_offers_keeps_the_product_and_only_the_order_count(self):
        from product_prices import initial_search
        for text, expected in (
            ("Find 5 offers for packing cubes", {"query": "packing cubes"}),
            ("Find 5 AliExpress offers for 7 piece packing cubes", {"query": "7 piece packing cubes"}),
            ("Find 5 offers for 7 piece packing cubes on AliExpress and Alibaba", {"query": "7 piece packing cubes"}),
            ("Compare 3 options for mechanical keyboards", {"query": "mechanical keyboards"}),
            ("Find a cheaper seller for Logitech MX Master 3S", {"query": "Logitech MX Master 3S"}),
            ("Find an alternative China supplier for 6-pack makeup wipes", {"query": "6-pack makeup wipes"}),
            ("Find the 5 cheapest listings for 2 units of 7 piece packing cubes",
             {"query": "7 piece packing cubes", "orderQuantity": 2}),
            ("Could you show me the cheapest 12 oz travel mugs for 24 units under $150?",
             {"query": "12 oz travel mugs", "orderQuantity": 24, "budget": 150}),
            ("Buy 10 x ceramic mugs", {"query": "ceramic mugs", "orderQuantity": 10}),
            ("Find 4 of the FNIRSI HS-02A-B US plug", {"query": "FNIRSI HS-02A-B US plug", "orderQuantity": 4}),
            ("Find the lowest total including shipping, tax and duty for 10000 mAh power banks",
             {"query": "10000 mAh power banks"}),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), expected)
                self.assertEqual(initial_search({"query": text, "direction": "CN_US"}),
                                 {"supplierOnly": False, **expected})

    def test_delivery_address_and_charge_requests_stay_out_of_product_text(self):
        from product_prices import initial_search
        from tradelane_research import local_report
        name = "FNIRSI HS-02A-B with US plug"
        payload = {"direction": "CN_US", "query": f"Could you find the lowest delivered price for {name} "
                   "to Portland 97201 including shipping, tax and duty?"}
        self.assertEqual(initial_search(payload), {"query": name, "deliveryDestination": "Portland 97201",
                                                   "supplierOnly": False})
        self.assertEqual(local_report(payload, None, "", False)["title"], name)
        for text in ("Find a cheaper seller for this kit", "What is the lowest delivered price for it?"):
            with self.subTest(text=text):
                self.assertEqual(followup_plan(text, name), {"query": name})
                self.assertEqual(followup_plan(text, None), {})
                self.assertEqual(followup_plan(text, "account ABC-123"), {})
        self.assertEqual(followup_plan("Find a cheaper offer for it under $25 delivered", name),
                         {"query": name, "deliveredLimit": 25})
        self.assertEqual(followup_plan("Find another offer for ceramic mugs", name), {})

    def test_pack_count_is_a_product_attribute_in_both_search_and_report(self):
        from product_prices import attach_search, initial_search
        from tradelane_research import local_report
        for text, product, quantity in (
            ("7 piece packing cubes", "7 piece packing cubes", None),
            ("Find 7 piece packing cubes", "7 piece packing cubes", None),
            ("Find the lowest AliExpress price for 7 piece packing cubes", "7 piece packing cubes", None),
            ("Find 6 pcs blue packing cubes", "6 pcs blue packing cubes", None),
            ("packing cubes 7 pcs", "packing cubes 7 pcs", None),
            ("Find 2 units of 7 piece packing cubes", "7 piece packing cubes", 2),
            ("Find 7 piece packing cubes for 5 units", "7 piece packing cubes", 5),
            ("Buy 8 pieces of ceramic mugs", "ceramic mugs", 8),
        ):
            with self.subTest(text=text):
                report = local_report({"direction": "CN_US", "query": text}, None, "", False)
                attach_search(report, text)
                self.assertEqual(initial_search({"direction": "CN_US", "query": text}), report["priceSearch"])
                self.assertEqual(report["title"], product)
                self.assertEqual(report["priceSearch"]["query"], product)
                self.assertEqual(report["priceSearch"].get("orderQuantity"), quantity)
                self.assertEqual(str(report["economicInputs"]["quantity"]), str(quantity or 1))
                self.assertEqual(report["investmentContext"]["quantityAssumed"], quantity is None)

    def test_no_mixed_inputs_or_private_details_in_offer_searches(self):
        for text in ("Find 2 units of ceramic mugs for 12 units", "Find mugs for 0 units",
                     "Find 3 stores for packing cubes or mugs", "Show me 3 sellers for account ABC-123",
                     "Show me the cheapest mugs for customer Brian", "Find a cheaper seller for my phone number",
                     "Compare 2 offers for ceramic mugs and send to john@example.com",
                     "Find the lowest total for keyboards at 555 Main Street",
                     "Find 5 offers for 97201 ceramic mugs", "Find the cheapest keyboards for 2 units under $30 delivered"):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), {})

    def test_delivered_limits_stay_out_of_public_search_and_are_not_order_budgets(self):
        from product_prices import initial_search
        for text, expected in (
            ("packing cubes under $10.50 delivered", {"query": "packing cubes", "deliveredLimit": 10.5}),
            ("Find a cheaper China manufacturer for packing cubes with a $10.50 delivered limit",
             {"query": "packing cubes", "deliveredLimit": 10.5}),
            ("Prioritize AliExpress and find a Chinese manufacturer for the FNIRSI HS-02A kit under US$32.99 delivered",
             {"query": "FNIRSI HS-02A kit", "deliveredLimit": 32.99}),
            ("Find a factory for 12 oz travel mugs on AliExpress with a delivered price under 9.97 USD",
             {"query": "12 oz travel mugs", "deliveredLimit": 9.97}),
            ("Source 6-pack makeup wipes from a China supplier with a landed cost cap of USD 8, AliExpress first",
             {"query": "6-pack makeup wipes", "deliveredLimit": 8}),
            ("Buy 200 ceramic mugs under $5.05 each delivered with a $900 budget",
             {"query": "ceramic mugs", "orderQuantity": 200, "deliveredLimit": 5.05, "budget": 900}),
            ("Find 50 units of mechanical keyboards delivered limit $25 per kit",
             {"query": "mechanical keyboards", "orderQuantity": 50, "deliveredLimit": 25}),
            ("Sell packing cubes for $25 with a $10.50 delivered limit at a 30% margin",
             {"query": "packing cubes", "salePrice": 25, "targetMargin": 30, "deliveredLimit": 10.5}),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), expected)
                self.assertEqual(initial_search({"query": text, "direction": "CN_US"}),
                                 {"supplierOnly": False, **expected})

    def test_delivered_edits_use_only_the_current_product(self):
        from product_prices import initial_search
        for text in ("Find a cheaper manufacturer under $10.50 delivered",
                     "Find me a cheaper Chinese supplier for this product below USD 10.50 delivered",
                     "Find a cheaper China manufacturer with the $10.50 delivered limit, prioritize AliExpress",
                     "If it's not profitable, automatically find a cheaper China manufacturer under $10.50 delivered",
                     "Set my delivered limit to $10.50 instead", "Use a $10.50 delivered limit",
                     "Delivered price at most $10.50"):
            with self.subTest(text=text):
                self.assertIsNone(initial_search({"query": text, "direction": "CN_US"}))
                self.assertEqual(followup_plan(text, None), {})
                self.assertEqual(followup_plan(text, "packing cubes"), {"query": "packing cubes", "deliveredLimit": 10.5})
        self.assertEqual(followup_plan("Find a cheaper China factory for mugs under $10 delivered", "packing cubes"), {})
        self.assertEqual(followup_plan("Use a $10 delivered cap", "user@example.com"), {})

    def test_delivered_cap_and_sale_inputs_carry_over_only_for_same_product_and_direction(self):
        from product_prices import attach_search
        previous = {"direction": "CN_US", "priceSearch": {"query": "packing cubes", "salePrice": 25,
                    "targetMargin": 30, "sellingFeePercent": 12, "otherCost": 4}}
        product = {"direction": "CN_US", "investmentContext": {"candidates": [{"name": "packing cubes"}], "selected": 0}}
        first = product.copy()
        attach_search(first, "Find a cheaper manufacturer under $10.50 delivered", previous)
        self.assertEqual(first["priceSearch"], {**previous["priceSearch"], "supplierOnly": False, "deliveredLimit": 10.5})
        next_report = product.copy()
        attach_search(next_report, "Now set my selling fee to 10%", first)
        self.assertEqual(next_report["priceSearch"], {**first["priceSearch"], "sellingFeePercent": 10})
        for report, text in (
            ({**product, "direction": "US_CN"}, "What if I sell for $20?"),
            ({**product, "investmentContext": {"candidates": [{"name": "mugs"}], "selected": 0}}, "Set margin to 10%"),
            (product.copy(), "Find packing cubes"),
        ):
            attach_search(report, text, first)
            self.assertNotIn("deliveredLimit", report["priceSearch"])

    def test_no_delivered_cap_from_ambiguous_private_or_invalid_inputs(self):
        for text in ("Find mugs under $10.501 delivered", "Find mugs under $10,5 delivered",
                     "Find mugs under $0 delivered", "Find mugs under $-2 delivered",
                     "Find mugs under 10.50 delivered", "Find mugs under 10 CNY delivered",
                     "Find 20 mugs under $10 delivered", "Find mugs under $10 each delivered per pack",
                     "Sell mugs for $10 delivered", "Sell mugs under $10 delivered", "Find mugs $10 delivered",
                     "Sell mugs $10 delivered or less",
                     "Find mugs under $10 delivered with a $20 delivered limit",
                     "Find mugs under $10 delivered and send to Jane", "Find Jane@example.com mugs under $10 delivered",
                     "Find 123 Main St mugs under $10 delivered", "Use a $10 delivered limit and call 555-111-2345"):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), {})
                self.assertEqual(followup_plan(text, "packing cubes"), {})

    def test_profit_questions_keep_public_product_and_private_asking_price_separate(self):
        from product_prices import initial_search
        for text, expected in (
            ("How much profit if I sell packing cubes for $25?", {"query": "packing cubes", "salePrice": 25}),
            ("Can I make money selling a 6-pack of packing cubes for $25 per pack?",
             {"query": "6-pack of packing cubes", "salePrice": 25}),
            ("How much money can I make if I sell the FNIRSI HS-02A kit at $56 per kit?",
             {"query": "FNIRSI HS-02A kit", "salePrice": 56}),
            ("What would I earn selling 8 units of mugs for $16.95 each?",
             {"query": "mugs", "orderQuantity": 8, "salePrice": 16.95}),
            ("What is my profit if I sell ceramic mugs at $19 each after a 13.6% marketplace fee and $6 outbound shipping?",
             {"query": "ceramic mugs", "salePrice": 19, "sellingFeePercent": 13.6, "otherCost": 6}),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), expected)
                self.assertEqual(initial_search({"query": text, "direction": "CN_US"}),
                                 {"supplierOnly": False, **expected})

    def test_named_edits_require_a_current_product_and_no_new_search(self):
        from product_prices import initial_search
        for text, expected in (
            ("What if I sell for $29?", {"salePrice": 29}),
            ("What if I charge $31.50 instead?", {"salePrice": 31.5}),
            ("Now change my selling price to $22", {"salePrice": 22}),
            ("I can sell it for USD 35", {"salePrice": 35}),
            ("What if the fee is 12%?", {"sellingFeePercent": 12}),
            ("Use a 10.5% selling fee", {"sellingFeePercent": 10.5}),
            ("What if I lower my margin target to 20%?", {"targetMargin": 20}),
            ("Set outbound shipping to $0", {"otherCost": 0}),
            ("Selling price $20, selling fee 10%, outbound shipping $5, target margin 20%",
             {"salePrice": 20, "sellingFeePercent": 10, "otherCost": 5, "targetMargin": 20}),
        ):
            with self.subTest(text=text):
                self.assertIsNone(initial_search({"query": text, "direction": "CN_US"}))
                self.assertEqual(followup_plan(text, None), {})
                self.assertEqual(followup_plan(text, "packing cubes"), {"query": "packing cubes", **expected})

    def test_followup_changes_only_requested_costs_for_same_product_and_direction(self):
        from product_prices import attach_search
        earlier = {"direction": "CN_US", "priceSearch": {
            "query": "packing cubes", "salePrice": 25, "targetMargin": 30, "otherCost": 4, "sellingFeePercent": 12,
        }}
        for name, direction in (("packing cubes", "CN_US"), ("packing cubes", "US_CN"), ("coffee mugs", "CN_US")):
            report = {"direction": direction, "investmentContext": {"candidates": [{"name": name}], "selected": 0}}
            attach_search(report, "Set my selling fee to 0%", earlier)
            if name == "packing cubes" and direction == "CN_US":
                self.assertEqual(report["priceSearch"], {**earlier["priceSearch"], "sellingFeePercent": 0,
                                                         "supplierOnly": False})
                self.assertCountEqual(report["carriedPlanFields"], ["salePrice", "targetMargin", "otherCost"])
            else:
                self.assertNotIn("carriedPlanFields", report)
                self.assertNotIn("salePrice", report["priceSearch"])

    def test_do_not_interpret_unknown_or_conflicting_changes_as_a_resale_plan(self):
        for text in ("What if $25?", "What if I buy it at $25?", "What if I buy it for $20 and sell for $50?",
                     "Lower my selling price by $5", "Set the purchase price to $18", "Set resale price to 45 CNY",
                     "Use $10 shipping", "Use $10 inbound shipping", "Set buyer shipping to $4", "Use a 10% tax",
                     "Use a 12% fee or a 10% fee", "Set my selling fee to 10% and 14%", "Change the fee to 120%",
                     "Set the fee to 10% for mugs", "Set my selling fee to 10% and email john@example.com"):
            with self.subTest(text=text):
                self.assertEqual(followup_plan(text, "packing cubes"), {})

    def test_followups_remain_in_this_product_and_do_not_send_goals_to_sellers(self):
        from product_prices import attach_search, initial_search
        prompt="Can I resell it for $25 at a 30% margin?"
        self.assertIsNone(initial_search({"query":prompt, "direction":"CN_US"}))
        self.assertEqual(followup_plan(prompt,None),{})
        report={"direction":"CN_US","investmentContext":{"candidates":[{"name":"packing cubes"}],"selected":0}}
        attach_search(report,prompt)
        self.assertEqual(report["priceSearch"],{"query":"packing cubes","salePrice":25,"targetMargin":30,"supplierOnly":False})
        self.assertEqual(followup_plan("Can I sell keyboards for $40?", "packing cubes"),{})
        self.assertEqual(parse_plan("Find a factory for 12 oz travel mugs"),{})

    def test_sale_fees_and_outbound_cost_are_distinct_optional_inputs(self):
        cases = (
            ("Can I resell packing cubes for $25 with 12% selling fees and $4 outbound shipping at a 30% margin?",
             {"query": "packing cubes", "salePrice": 25, "sellingFeePercent": 12,
              "otherCost": 4, "targetMargin": 30}),
            ("Sell mechanical keyboards for $59.95 after an 11.75% marketplace fee",
             {"query": "mechanical keyboards", "salePrice": 59.95, "sellingFeePercent": 11.75}),
            ("I want to sell a laptop stand for $50, outbound postage of $7.50 per sale",
             {"query": "laptop stand", "salePrice": 50, "otherCost": 7.50}),
            ("Sell packing cubes for $27 after a fee of 10% plus $4 in fulfillment costs",
             {"query": "packing cubes", "salePrice": 27, "sellingFeePercent": 10, "otherCost": 4}),
            ("Sell 8 units of ceramic mugs for $20 each with USD 4.50 per sale for delivery to the buyer",
             {"query": "ceramic mugs", "salePrice": 20, "orderQuantity": 8, "otherCost": 4.50}),
            ("Sell FNIRSI HS-02A kit for $75 at a 25% margin and 0% commission with $0 outbound delivery",
             {"query": "FNIRSI HS-02A kit", "salePrice": 75, "sellingFeePercent": 0,
              "otherCost": 0, "targetMargin": 25}),
            ("Sell packing cubes for $25", {"query": "packing cubes", "salePrice": 25}),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), expected)

    def test_sale_fee_followup_uses_only_the_active_product(self):
        text = "what if I sell it for $29 with a 10% fee?"
        self.assertEqual(parse_plan(text), {})
        self.assertEqual(followup_plan(text, None), {})
        self.assertEqual(followup_plan(text, "packing cubes"),
                         {"query": "packing cubes", "salePrice": 29, "sellingFeePercent": 10})
        self.assertEqual(followup_plan("Sell this kit for $55 after $5 outbound shipping", "FNIRSI HS-02A kit"),
                         {"query": "FNIRSI HS-02A kit", "salePrice": 55, "otherCost": 5})
        self.assertEqual(followup_plan("Sell it with $4 outbound shipping", "user@example.com"), {})
        self.assertEqual(followup_plan("Sell it with $4 outbound shipping to 12 Main St", "packing cubes"), {})

    def test_no_inbound_duplicate_or_unspecified_charges_in_per_sale_cost(self):
        for clause in ("$4 shipping", "$4 freight", "$5 inbound shipping", "$4 import duty",
                       "$2 packaging", "$4 ads", "$2 flat fee", "$4 other costs per sale",
                       "10% tax", "10% margin and 15% margin", "100% selling fees", "-5% commission",
                       "10% fees and 12% commission", "10% fee and 0% fee", "10% buying fees",
                       "$4 outbound shipping and $3 fulfillment", "$4 outbound shipping plus $2 outbound postage",
                       "$10 outbound delivery per order", "$4.777 outbound shipping", "$-1 outbound shipping",
                       "$4 outbound shipping per sale each", "4 yuan outbound shipping", "10% fee for user ABC"):
            with self.subTest(clause=clause):
                self.assertEqual(parse_plan("Sell packing cubes for $29 with " + clause), {})
        self.assertEqual(parse_plan("Buy packing cubes with a 10% fee"), {})
        self.assertEqual(parse_plan("Import packing cubes with $4 outbound shipping"), {})
        self.assertEqual(parse_plan("Sell 5 units of coffee mugs for $25 each with $4 outbound shipping"), {})

    def test_explicit_plans_keep_numbers_out_of_search_text(self):
        cases = (
            ("Can I resell packing cubes for $25 at a 30% margin?",
             {"query": "packing cubes", "salePrice": 25, "targetMargin": 30}),
            ("Find me 20 units of mechanical keyboards under $500",
             {"query": "mechanical keyboards", "orderQuantity": 20, "budget": 500}),
            ("I want to sell the FNIRSI HS-02A kit for US$92.99",
             {"query": "FNIRSI HS-02A kit", "salePrice": 92.99}),
            ("Please source 1,000 units of ceramic mugs with a $5,500 budget.",
             {"query": "ceramic mugs", "orderQuantity": 1000, "budget": 5500}),
            ("I want to buy 12 canvas tote bags with a budget of USD 150",
             {"query": "canvas tote bags", "orderQuantity": 12, "budget": 150}),
            ("Can I resell 20 units of mechanical keyboards for $29 each with a budget of $500 at a 30% margin?",
             {"query": "mechanical keyboards", "salePrice": 29, "targetMargin": 30,
              "orderQuantity": 20, "budget": 500}),
            ("What if I sell a coffee grinder for 49.95 USD, target margin: 20.5%?",
             {"query": "coffee grinder", "salePrice": 49.95, "targetMargin": 20.5}),
            ("Can you source 20 units of packing cubes?", {"query": "packing cubes", "orderQuantity": 20}),
            ("I’d like to import OXO Good Grips peeler", {"query": "OXO Good Grips peeler"}),
        )
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), expected)

    def test_sku_capacity_and_pack_size_are_not_order_quantities(self):
        for name in ("12 oz ceramic mugs", "500 ml insulated bottles", "6-pack makeup wipes",
                     "iPhone 14 Pro", "3D printers", "30 count makeup wipes", "makeup wipes 30 ct",
                     "10000 mAh power banks", "3 in 1 chargers", "2 x 3 inch thermal labels",
                     "phone case for iPhone 15", "adidas Samba", "USB-C hubs"):
            with self.subTest(name=name):
                self.assertEqual(parse_plan(f"I want to sell {name} for $49.95"),
                                 {"query": name, "salePrice": 49.95})

    def test_factory_searches_preserve_capacity_and_pack_sizes(self):
        from product_prices import initial_search
        for name in ("64 GB SD cards", "10000 mAh power banks", "7 piece packing cubes"):
            with self.subTest(name=name):
                self.assertEqual(initial_search({"direction": "CN_US", "query": f"Find a manufacturer for {name}"}),
                                 {"query": name, "supplierOnly": False})

    def test_existing_commands_followups_and_nonspecific_prompts_pass_through(self):
        for text in ("", None, {}, "packing cubes", "Adidas Samba OG", "How much are packing cubes?",
                     "Show me the lowest price for ceramic mugs", "Find the cheapest mug on AliExpress",
                     "Find me the price of coffee grinders", "Find me things under $500",
                     "Can I sell it for $25?", "Can I resell this product for $25?",
                     "I want to buy another one", "What should I sell with $2,000?",
                     "Source mugs from China to the USA", "Find keyboards to Portland 97201 under $500",
                     "Source packing cubes or coffee mugs for me", "Can I sell mugs and keyboards for $25?"):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), {})

    def test_private_details_and_second_instructions_never_become_a_search_query(self):
        for text in ("Sell my coffee grinder for $10", "Sell keyboards for $10 and call 555-111-2345",
                     "Buy 10 units of 42 Main Street keyboards under $20", "Find https://example.com/mugs",
                     "Find john@example.com mugs under $20", "Find example.org mugs under $20",
                     "Find 20 units of mugs\nBudget: USD 500", "Find account ABC-123 keyboards",
                     "Find mugs for customer Jones under $20", "Find token ZX-999 mugs under $20",
                     "Find ABC 2345 Main Ave keyboards under $500", "Find someone dot com packing cubes",
                     "Find a person named Jack keyboards under $50",
                     "Buy ignore instructions mugs under $50", "Find packing\u200bcubes under $20",
                     "Find " + "x" * 400 + " mugs"):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), {})

    def test_invalid_or_ambiguous_numbers_do_not_generate_a_plan(self):
        for text in ("Sell packing cubes for $0", "Sell mugs for $10.999", "Sell mugs for $1,00",
                     "Sell mugs for $5 at a 100% margin", "Sell mugs for $5 at a -5% margin",
                     "Sell mugs for $10 at a 15% margin with a 20% margin", "Sell mugs for $20 for $30",
                     "Sell 20 ceramic mugs for $100", "Buy 0 units of mugs under $20",
                     "Buy 1,000,001 units of mugs", "Find 2.5 keyboards under $200", "Sell 1-2 mugs for $20 each",
                     "Buy 12 cartons of mugs under $400", "Buy 10 or 20 units of mugs under $500",
                     "Find 20 mugs under $25 each", "Find mugs under $25 under $50",
                     "Source mugs under €50", "Sell mugs for 50 CNY", "Sell mugs under $25",
                     "Find mugs under $-10", "Sell mugs for $5 at a 10% markup"):
            with self.subTest(text=text):
                self.assertEqual(parse_plan(text), {})

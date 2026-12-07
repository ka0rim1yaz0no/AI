"""Same-product quantity edits must re-evaluate the applicable quote."""
import os
import unittest
from unittest.mock import patch

from conversation import respond
from evidence import annotate_report


class OrderRevisionTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_CHAT":"off"})
        env.start()
        self.addCleanup(env.stop)

    def reply(self, query, previous=None, route="CN_US"):
        return annotate_report(respond({"query":query,"direction":route}, previous))

    def order(self, extra=""):
        return self.reply("Product: clips\nQuantity: 140\nSupplier unit price: USD 2.50\nFreight: USD 14"+extra)

    def test_absolute_relative_and_quantity_only_preserve_original(self):
        old=self.order()
        updated=self.reply("Change the order from 140 units to 80 units.",old)
        self.assertEqual(updated["economicInputs"]["quantity"],80)
        self.assertIn("$200.00",updated["answer"])
        self.assertIn("$214.00",updated["answer"])
        for text,expected in [("Add 16 more units",96),("Reduce the order by 25%",60),
                              ("72",72),("Order quantity: 64",64),("Make it 90",90),("Double the order",160),
                              ("Drop the order to 30",30),("10 fewer",70),("What would it cost if we order 45 units?",45),
                              ("What if we only need 45 instead of 80?",45),("Instead of 80, can we do 55?",55),
                              ("Cut the order in half",40)]:
            with self.subTest(text=text):
                revised=self.reply(text,updated)
                self.assertEqual(revised["economicInputs"]["quantity"],expected)
                self.assertEqual(revised["economicInputs"]["unitPrice"],2.5)
        self.assertEqual(old["economicInputs"]["quantity"],140)

    def test_chinese_absolute_relative_and_evidence(self):
        old=self.order()
        new=self.reply("把订单数量从140件改为56件。",old)
        self.assertEqual(new["economicInputs"]["quantity"],56)
        self.assertIn("USD 140.00",new["answer"])
        self.assertIn("USD 154.00",new["answer"])
        again=self.reply("再加12件",new)
        self.assertEqual(again["economicInputs"]["quantity"],68)
        self.assertIn("USD 170.00",again["answer"])

    def test_clarification_does_not_persist_an_assumed_quantity(self):
        old=self.order()
        for text in ("Change the order to 90 or 100 units","From 220 units to 100 units","Reduce by 160 units","Make it 12.5 units","Order 20 cartons instead"):
            with self.subTest(text=text):
                clarification=self.reply(text,old)
                self.assertEqual(clarification["kind"],"general")
                self.assertNotIn("$",clarification["answer"])
                self.assertEqual(self.reply("80 units",clarification)["economicInputs"]["quantity"],80)

    def test_new_quantity_must_match_quoted_minimum_and_tier(self):
        old=self.order("\nPrice tier: 100-199\nMOQ: 110")
        for new_quantity in (80,105,220):
            with self.subTest(new_quantity=new_quantity):
                changed=self.reply(f"What if I order {new_quantity} instead?",old)
                self.assertEqual(changed["economicInputs"]["quantity"],new_quantity)
                self.assertNotIn("unitPrice",changed["economicInputs"])
                self.assertNotIn("$",changed["answer"])
        within=self.reply("120 units",old)
        self.assertEqual(within["economicInputs"]["unitPrice"],2.5)
        self.assertIn("$300.00",within["answer"])

    def test_unresolved_supplier_conflict_is_not_reused(self):
        original=self.reply("Product: clips\nQuantity: 140\n\nSupplier unit price: USD 2.50\nSource: Quote A\n\nSupplier unit price: USD 4.00\nSource: Quote B")
        self.assertNotIn("unitPrice",original["economicInputs"])
        revised=self.reply("Change the order to 90 units",original)
        self.assertNotIn("unitPrice",revised["economicInputs"])
        self.assertNotIn("$225.00",revised["answer"])
        self.assertNotIn("$360.00",revised["answer"])

    def test_other_product_and_direction_cannot_inherit_quote(self):
        old=self.order()
        another=self.reply("What if I order 80 notebooks instead?",old)
        self.assertEqual(another["title"],"notebooks")
        self.assertNotIn("unitPrice",another["economicInputs"])
        self.assertNotIn("freight",another["economicInputs"])
        priced=self.reply("What if I order 80 notebooks at $3 each?",old)
        self.assertIn("$240.00",priced["answer"])
        self.assertNotIn("freight",priced["economicInputs"])
        other_route=self.reply("What if I order 80 units instead?",old,route="US_CN")
        self.assertNotIn("unitPrice",other_route.get("economicInputs",{}))

import unittest
from analyst_advice import answer_for


def compare(q):
    return answer_for("supplier",{"direction":"CN_US","query":q})


class OfferLanguageTests(unittest.TestCase):
    def test_natural_english_prose_retains_source_and_partial_cash(self):
        r=compare("Willow Works quotes USD 7 each, MOQ 50, while Pine Valley charges USD 18 per carton with MOQ 70. Which offer works?")
        self.assertIn("Willow Works",r["answer"]);self.assertIn("USD 350.00",r["answer"])
        self.assertIn("Pine Valley",r["answer"]);self.assertNotIn("lower",r["answer"])
        self.assertIn(r["sections"][0]["items"][0]["source"],r["query"])

    def test_natural_chinese_and_freight_scope(self):
        zh=compare("松林实业报价每件12元，起订量80件；青杉商贸报价每件9元，起订量150件。如何比较？")
        self.assertIn("CNY 960.00",zh["answer"]);self.assertIn("CNY 1,350.00",zh["answer"])
        q="Cedar quotes USD 5 each, MOQ 20, shipping included. Birch offers USD 4 each, MOQ 20, freight USD 5. Both deliver to the same warehouse."
        self.assertIn("freight-inclusive subtotals differ by USD 15.00",compare(q)["answer"])
        self.assertNotIn("freight-inclusive subtotals differ",compare(q.replace("Both deliver to the same warehouse.",""))["answer"])

    def test_unlabeled_or_three_vendors_do_not_get_arbitrary_pairs(self):
        self.assertFalse(compare("How do I compare two suppliers?")["sections"])
        q="Elm quotes USD 3 each MOQ 3. Oak offers USD 4 each MOQ 4. Maple offers USD 5 each MOQ 5."
        self.assertFalse(compare(q)["sections"])


if __name__=="__main__":unittest.main()

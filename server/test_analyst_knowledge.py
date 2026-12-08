import json
import sys
import tempfile
import unittest
from pathlib import Path

import conversation
import research
from reference_checks import topics_for
from trade_knowledge import CATALOG, knowledge_answer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import analyst_feedback as feedback


class AnalystKnowledgeTests(unittest.TestCase):
    def test_bilingual_methods_work_through_chat_and_report(self):
        cases = (("What does GTIN mean?", ["gtin"]), ("Compare SKU and GTIN", ["sku", "gtin"]),
                 ("Amazon BSR 是什么意思？", ["bsr"]), ("什么是计费重量？", ["dimensional_weight"]),
                 ("请问什么是美国完税价格？", ["us_value"]), ("Explain the Amazon US referral fee", ["amazon_us_fee"]),
                 ("什么是 Incoterms？", ["incoterms"]), ("Define Google Trends", ["search_interest"]))
        for question, expected in cases:
            for direction in ("CN_US", "US_CN"):
                with self.subTest(question=question, direction=direction):
                    payload = {"query": question, "direction": direction}
                    chat, report = conversation.respond(payload), research.generate(payload)
                    self.assertEqual(chat["answer"], report["answer"])
                    self.assertEqual(chat["knowledgeRecords"], expected)
                    self.assertEqual(len(chat["sources"]), len(expected))
                    self.assertTrue(all(s["checkedAt"] and s["recordLocator"] and s["evidenceRole"] == "guidance" for s in chat["sources"]))
                    self.assertNotIn("economicInputs", chat)

    def test_method_note_cannot_replace_a_live_or_specific_question(self):
        for q in ("What is the GTIN for a 750 mL bottle?", "今天的亚马逊畅销排名是什么？",
                  "What is Amazon US referral fee for my $29 item?", "GTIN 1234567890123", "Translate 什么是计费重量？",
                  "What does BSR mean and which products are selling today?", "Explain https://example.com/item"):
            with self.subTest(q=q):
                self.assertIsNone(knowledge_answer({"query":q, "direction":"CN_US"}))
        self.assertIsNone(knowledge_answer({"query":"What is GTIN?", "direction":"CN_US", "image":{"name":"label.png"}}))

    def test_catalog_ids_aliases_and_locators(self):
        docs = json.loads(CATALOG.read_text(encoding="utf-8"))["records"]
        aliases = [alias.casefold() for doc in docs for alias in doc["aliases"]]
        self.assertEqual(len(aliases), len(set(aliases)))
        for doc in docs:
            self.assertTrue(doc["url"].startswith("https://") and doc["locator"] and all(doc["text"]))

    def test_mixed_market_research_uses_route_and_metric(self):
        self.assertIn("us-duty", topics_for("进口到美国的完税价格怎么确定？", "CN_US"))
        self.assertIn("cn-duty", topics_for("What is the 消费税 for this item?", "US_CN"))
        self.assertIn("shipping-fees", topics_for("比较 this parcel 的计费重量", "CN_US"))
        self.assertIn("supplier", topics_for("Check this factory 营业执照", "US_CN"))

    def test_brand_and_taxonomy_noun_without_a_numeric_model(self):
        for product in ("OXO Good Grips Swivel Peeler", "Stanley Classic Bottle"):
            self.assertTrue(conversation.standalone_product_name(product))
        for other in ("Good Grips", "OXO password for peeler", "Smith and Baker"):
            self.assertFalse(conversation.standalone_product_name(other))

    def test_known_seller_catalog_names_go_directly_to_product_research(self):
        for product in ("MoveArtly Wavecrest wooden whale automaton", "eMoMo RemoP40LA",
                        "OSH Park ColecoVision Composite Video Board v1.3", "Creality Ender-3 V2"):
            self.assertTrue(conversation.standalone_product_name(product), product)


class FeedbackTests(unittest.TestCase):
    def test_review_required_and_conflicting_labels_excluded(self):
        sample = {"kind":"intent", "prompt":"My synthetic wholesale pricing question", "observed":"Wrong route",
                  "correction":"Compare like quotes", "basis":"Operator-authored example", "method":"supplier"}
        with tempfile.TemporaryDirectory() as folder:
            db = feedback.connect(Path(folder)/"feedback.sqlite3")
            try:
                case = feedback.record(db, sample, "operator")
                self.assertEqual(list(feedback.approved_examples(db)), [])
                feedback.review(db, case, "approved", "Reviewed original synthetic example", "reviewer")
                self.assertEqual([tuple(r) for r in feedback.approved_examples(db)], [("supplier",sample["prompt"])])
                with self.assertRaises(ValueError):
                    feedback.review(db, case, "rejected", "change", "reviewer")
                conflict = feedback.record(db, {**sample,"method":"margin"}, "operator")
                feedback.review(db, conflict, "approved", "Conflicting label", "reviewer")
                self.assertEqual(list(feedback.approved_examples(db)), [])
                with self.assertRaises(ValueError):
                    feedback.record(db, {**sample,"prompt":"one\trow"}, "operator")
            finally:
                db.close()

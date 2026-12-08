import os
import unittest
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import conversation
import app
import marketplace


def ask(query,previous=None,**kwargs):
    return conversation.respond({"query":query,"direction":"CN_US",**kwargs},previous)


class CommercialEvidence(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}))
        self.enterContext(patch("trend_roundup.check_charts",return_value=([],[])))

    def test_local_chat_receives_older_context_with_recent_dialogue(self):
        early=[{"role":"user","content":"For my pottery, I picked a matte blue finish."},
               {"role":"assistant","content":"You picked matte blue."}]
        recent=[{"role":"user","content":"Can you write a greeting?"},{"role":"assistant","content":"Hello there."}]
        with patch("conversation.local_reply",return_value="You picked matte blue.") as reply:
            answer=ask("Remind me what I said about the finish earlier.",messages=recent,_chatMemory={"messages":early})
        self.assertEqual(answer["answer"],"You picked matte blue.")
        self.assertEqual(reply.call_args.args[1],early+recent)

    def test_seller_claim_is_attributed_without_treating_user_text_as_proof(self):
        with patch("conversation.local_reply",side_effect=AssertionError("Never ask the model to confirm a seller’s claim")):
            for q in ("The seller says this model sold 60,000 units last week. Can you confirm?",
                      "Does Model ZQ sell one million units per day?", "Why did this shop sell out nationwide?",
                      "这个水杯昨天卖了一万件，是真的吗？"):
                with self.subTest(q=q):
                    got=ask(q)
                    self.assertEqual(got["claimMetric"],"sales")
                    self.assertRegex(got["answer"],r"unverified|未核实")
                    self.assertRegex(got["answer"],r"returns|退货")
                    self.assertFalse(got["sources"])
            self.assertIn("unverified",ask("Can you prove it?",got)["answer"])
        self.assertIn("haven’t verified",ask("Are these earbuds really selling at the current market price of 89 dollars?")["answer"])

    def test_two_matching_sku_sales_counts_require_reconciliation_and_separate_rank_record(self):
        q="Can I report that model AR-78 is number one on JD today? My order log says 40 units and my supplier’s summary says 400 units for the same SKU and date. Which sales total is verified?"
        got=ask(q)
        self.assertIn("40 and 400",got["answer"])
        self.assertIn("Neither total is verified",got["answer"])
        self.assertIn("dated JD ranking",got["answer"])
        self.assertNotRegex(got["answer"],r"eBay|Alibaba|220 units")
        self.assertFalse(got["sources"])

    def test_proof_uses_only_previous_underlying_record_or_user_attribution(self):
        url="https://publisher.example/records/item-86"
        row={"label":"Completed units","value":14,"status":"sourced","source":url,
             "recordLocator":"Transactions 11–24","country":"Japan","unit":"units","observationDate":"2026-06-01"}
        prior={"kind":"trade","title":"Test bowl","direction":"CN_US","sources":[{"url":url,"evidenceRole":"record"}],
               "sections":[{"title":"Dated sales","items":[row]}]}
        got=ask("Show me the source.",prior)
        self.assertIn("Completed units · 14",got["answer"])
        self.assertIn("2026-06-01",got["answer"])
        self.assertEqual(got["sources"][0]["url"],url)
        self.assertEqual(got["sources"][0]["recordLocator"],row["recordLocator"])
        prior["sources"][0]["evidenceRole"]="guidance"
        self.assertFalse(ask("Who says so? Show me your proof.",prior)["sources"])
        prior["sections"][0]["items"]=[{**row,"status":"user-provided","source":"private-orders.csv"}]
        got=ask("What's the evidence?",prior)
        self.assertIn("User-supplied",got["answer"])
        self.assertEqual(got["sources"],[])
        self.assertNotIn("Publisher record",got["answer"])

    def test_new_geography_and_outdated_observations_do_not_silently_inherit_a_winner(self):
        url="https://shop.example/chart"
        record={"label":"Rank 1","value":"Obsolete model","status":"sourced","recordLocator":"row 1","source":url,"observationDate":"2023-01-01"}
        old={"kind":"trade","direction":"CN_US","trendRoundup":{"date":"2023-01-01","scope":{}},"title":"China",
             "sources":[{"url":url,"evidenceRole":"record"}],"sections":[{"title":"Ranking","items":[record]}]}
        for q in ("Show me the evidence.","What about Japan instead?","And in Canada?"):
            with self.subTest(q=q):
                got=ask(q,old)
                self.assertNotIn("Obsolete model",got["answer"])
                self.assertFalse(got["sources"])
        self.assertIn("Japan",ask("What about Japan instead?",old)["answer"])

    def test_general_output_drops_invented_statistics_sources_and_charged_currency(self):
        history=[{"role":"assistant","content":"A previous answer claimed it costs 89 dollars and sold 40,000 units."}]
        hallucination="It is a kitchen utensil. Supplier records confirm it sold one million units. It retails for 89 dollars in Canada. Source: retailtracker.example."
        with patch("conversation.local_json",return_value={"message":{"content":hallucination}}):
            got=ask("What does a wooden spoon do?",messages=history)
        self.assertEqual(got["answer"],"It is a kitchen utensil.")
        with patch("conversation.local_json",return_value={"message":{"content":"Its price is fifty dollars. I verified the seller online."}}):
            reply=conversation.local_reply("Is it made of wood?",[])
        self.assertNotRegex(reply,r"fifty dollars|verified the seller")
        with patch("conversation.local_json",return_value={"message":{"content":"It is $80 today."}}):
            for role,price in [("assistant","$80"),("user","$800"),("user","$80")]:
                reply=conversation.local_reply("Tell me about the spoon.",[{"role":role,"content":"The toaster is "+price}])
                self.assertNotIn("$80",reply)

    def test_model_fallback_requires_evidence_for_market_and_order_claims(self):
        claims = (
            ("No. 1 on JD today — Adidas Samba OG.", "ranking"),
            ("The HS-02A ranks first in electronics on eBay today.", "ranking"),
            ("Demand is high across eBay and Amazon.", "completed-sales record"),
            ("This product sold five hundred units last month.", "completed-sales record"),
            ("The cheapest seller is FNIRSI Official in China.", "dated listing"),
            ("This model was just released on December 8, 2026.", "dated announcement"),
            ("The general duty is 7.5 percent for this item.", "applicable tariff"),
            ("Published shipping usually runs thirteen dollars.", "published rate"),
            ("The seller offers free shipping.", "published rate"),
            ("At launch, this earned a net margin of 32%.", "landed acquisition cost"),
            ("This item will turn a profit.", "landed acquisition cost"),
            ("I checked eBay yesterday.", "underlying record"),
        )
        for claim, expected in claims:
            with self.subTest(claim=claim), patch("conversation.local_json",return_value={"message":{"content":claim}}):
                reply=conversation.local_reply("Can you tell me about this item?",[])
                self.assertNotIn(claim,reply)
                self.assertIn(expected,reply)

    def test_accounting_education_and_attributed_rewrites_survive_model_filter(self):
        explanation = "Under DDP, the seller is responsible for the applicable import tariff. Gross margin is gross profit divided by revenue."
        self.assertEqual(conversation.checked_model_text(explanation,"Explain DDP and gross margin.",[]),explanation)
        caption = "A compact tool for small repairs."
        self.assertEqual(conversation.checked_model_text(caption,"Write a short caption.",[]),caption)
        claim = "The HS-02A ranks first in electronics on eBay today."
        self.assertEqual(conversation.checked_model_text(claim,"Rewrite this sentence: "+claim,[]),claim)

    def test_export_volume_followup_preserves_scope_and_detects_ambiguous_identity(self):
        query="Which items sold most on eBay in my export?\nProduct,Quantity sold,Sale date,Marketplace\nLamp,13,2026-01-14,eBay US"
        record=ask(query)
        got=ask("How many units did it sell?",record)
        self.assertIn("User-supplied",got["answer"])
        self.assertIn("13",got["answer"])
        self.assertIn("2026-01-14",got["answer"])
        record=ask(query+"\nCup,2,2026-01-14,eBay US")
        self.assertIn("Which SKU",ask("How many units did it sell?",record)["answer"])

    def test_actual_order_math_writing_image_and_education_remain_in_their_own_routes(self):
        self.assertIn("$3.45",ask("100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?")["answer"])
        with patch("conversation.local_reply",return_value="A bowl of fruit in soft light.") as local:
            self.assertEqual(ask("Write a caption for this photo.",image="fixture")["kind"],"general")
            self.assertEqual(local.call_args.args[2],"fixture")
        with patch("conversation.local_reply",return_value="Use the areas of the four congruent triangles."):
            self.assertIn("triangles",ask("Could you prove the Pythagorean theorem?")["answer"])
        conceptual=ask("Do product searches prove more sales?")
        self.assertNotIn("claimMetric",conceptual)


SELLER_QUESTION="whats the top 1 seller in china based on ebay"
FABRICATION=("The Xiaomi 14 launched in April 2024. The Huawei Mate60 Pro launched in August 2023. "
             "These manufacturers are the top sellers across China.")
FOLLOWUPS=("check it","verify again","are you sure","check the website again")


class RecheckExchange(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0","AISSISTLY_CHAT":"on"}))
        self.read=self.enterContext(patch("marketplace.open_source",return_value={"url":marketplace.SELLER_GUIDE,"title":"eBay Product Research","text":"A help guide.","checkedAt":"2026-12-08T12:00:00Z"}))
        self.model=self.enterContext(patch("conversation.local_reply",return_value=FABRICATION))
        self.name=self.enterContext(patch("conversation.interpret_name",return_value=("general",FABRICATION)))

    def test_real_queue_and_history_recheck_the_original_evidence_without_the_model(self):
        with TemporaryDirectory() as folder,patch.multiple(app,DB=Path(folder)/"state.db",SECRET=None,JOBS={},PUBLIC=False,HOSTED=False):
            app.initialize()
            def turn(chat_id,sequence,question):
                data=json.dumps({"mode":"chat","direction":"CN_US","query":question,"chatId":chat_id,"turnId":str(sequence)}).encode()
                env={"CONTENT_TYPE":"application/json","CONTENT_LENGTH":str(len(data)),"wsgi.input":io.BytesIO(data)}
                code,job=app.api("POST","/api/research","fixture-user",env)
                self.assertEqual(code,202)
                app.PENDING.join()
                code,completed=app.api("GET","/api/jobs/"+job["id"],"fixture-user",{})
                self.assertEqual(completed["status"],"done")
                return completed["result"]
            initial=turn("fresh-seller",1,SELLER_QUESTION)
            self.assertEqual(initial["marketplace"]["entity"],"seller")
            previous=initial["answer"]
            for index,q in enumerate(FOLLOWUPS,2):
                result=turn("fresh-seller",index,q)
                self.assertEqual(result["marketplace"]["geography"],"seller-location")
                self.assertEqual(result["verification"]["count"],index-1)
                self.assertEqual(result["verification"]["request"],SELLER_QUESTION)
                self.assertNotRegex(result["answer"],r"Xiaomi|Huawei|2023|2024")
                self.assertNotEqual(result["answer"],previous)
                self.assertFalse(result["marketplace"]["highlights"])
                self.assertEqual(result["marketplace"]["attempts"][0]["url"],marketplace.SELLER_GUIDE)
                previous=result["answer"]
            # A saved general-only answer from an earlier release has no structured evidence.
            with patch.object(app,"respond",return_value={"kind":"general","title":"Archived assistant reply","direction":"CN_US","answer":FABRICATION}):
                self.assertEqual(turn("old-seller",1,SELLER_QUESTION)["answer"],FABRICATION)
            restored=turn("old-seller",2,"check it")
            self.assertNotRegex(restored["answer"],r"Xiaomi|Huawei|2023|2024")
            self.assertEqual(restored["marketplace"]["modes"],["seller-rank"])
            self.assertEqual(restored["verification"]["request"],SELLER_QUESTION)
            history=app.api("GET","/api/chats/old-seller","fixture-user",{})[1]["turns"]
            self.assertEqual(history[0]["result"]["answer"],FABRICATION)
            self.assertEqual(history[1]["result"]["answer"],restored["answer"])
        self.assertEqual(self.read.call_count,6)
        self.model.assert_not_called()
        self.name.assert_not_called()

    def test_unsupported_archived_chat_and_no_context_do_not_replay_a_model_answer(self):
        previous={"kind":"general","direction":"CN_US","query":"Who wore the yellow hat?","answer":FABRICATION}
        for q in FOLLOWUPS:
            with self.subTest(q=q):
                result=ask(q,previous)
                self.assertIn("no original record",result["answer"])
                self.assertFalse(result["sources"])
        empty=ask("Please double-check it.")
        self.assertIn("What would you like me to verify",empty["answer"])
        self.model.assert_not_called()
        self.name.assert_not_called()

    def test_direction_change_cannot_recover_seller_question_from_old_history(self):
        old={"kind":"general","direction":"CN_US","query":SELLER_QUESTION,"answer":FABRICATION}
        result=ask("check it",old,direction="US_CN",previousDirection="CN_US",
                   messages=[{"role":"user","content":SELLER_QUESTION},{"role":"assistant","content":FABRICATION}])
        self.assertNotIn("marketplace",result)
        self.read.assert_not_called()

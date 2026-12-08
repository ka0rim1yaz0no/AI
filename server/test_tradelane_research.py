import os
import unittest
from datetime import date
from unittest.mock import patch

import tradelane_openai as ai
import tradelane_research as lane
from sources import SourceError


def request(query, **kwargs):
    return {"query":query, "direction":"CN_US", **kwargs}


def record(**extra):
    return {"label":"Completed sale price","value":"USD 18.00","status":"sourced",
            "recordUrl":"https://market.example/item/1","recordLocator":"Transaction 1",
            "variant":"Model X, black, one pack","observationDate":"2026-08-01",
            "checkedAt":"2026-12-08T12:00:00Z","priceRole":"marketplace-completed-sale",**extra}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_VISION":"off"})
        self.env.start()
        self.addCleanup(self.env.stop)
        with lane.CACHE_LOCK:
            lane.CACHE.clear()

    def test_product_only_quick_actions_and_tab_consent(self):
        with patch.object(ai,"ask",side_effect=AssertionError("no external AI")):
            product = lane.analyze(request("FNIRSI HS-02A kit"))
            self.assertEqual(product["title"],"FNIRSI HS-02A kit")
            self.assertEqual(product["calculatorInputs"]["quantity"],1)
            self.assertEqual([s["title"] for s in product["sections"]],list(ai.HEADINGS))
            trends = lane.analyze(request("Best product trends"))
            self.assertIn("trendRoundup",trends["report"])
            launches = lane.analyze(request("Newest products"))
            self.assertIn("launchResearch",launches["report"])
            self.assertTrue(launches["report"]["launchResearch"]["manufacturers"])
            shortlist = lane.analyze(request("What to sell with $2,000"))
            self.assertTrue(shortlist["report"]["productCandidates"])

    def test_pasted_quote_preserves_values_arithmetic_and_missing_costs(self):
        a = lane.analyze(request("Product: Blue mug\nQuantity: 2\nUnit price: USD 5\nFreight: USD 7\n"
                                 "Insurance: USD 1\nDuty: USD 2\nOther import fees: USD 1\nSelling price: USD 25"))
        seed = a["calculatorInputs"]
        self.assertEqual((seed["quantity"],seed["unitPrice"],seed["freight"],seed["sellingPrice"]),(2,5,7,25))
        self.assertNotIn("landedTotal",seed)
        self.assertIn("Known upfront subtotal: USD 21.00",a["sections"][3]["text"])
        self.assertIn("your supplied assumption",a["sections"][2]["text"])
        self.assertEqual(a["recommendation"],"Test small")
        b = lane.analyze(request("What would it cost to import that product?"),a)
        self.assertIn("Blue mug",b["title"])

    def test_budget_in_calculation_even_when_product_only(self):
        report = lane.analyze(request("FNIRSI HS-02A kit",budget=200))["report"]
        self.assertEqual(report["investmentContext"]["fields"]["budget"]["amount"],"200")

    def test_date_scope_and_missing_transaction_are_preserved(self):
        r = record()
        old = lane.row_paragraph(r,date(2026,12,8))
        self.assertTrue(old["citations"][0]["old"])
        self.assertEqual(old["citations"][0]["date"],"2026-08-01")
        self.assertFalse(lane.row_paragraph({**r,"quality":{"status":"future"}},date(2026,12,8)))
        sale = lane.analyze(request("TTArtisan 50mm f/2 Fujifilm X"))
        self.assertFalse(any(row.get("transactionId")=="157180769165" for row in lane.figures(sale["report"])))
        checks = lane.source_checks({"productEvidence":{"attempts":[{"sourceName":"Example","reason":"HTTP 403","url":"https://example.org/a"}]}}, date(2026,12,8))
        self.assertEqual(checks[0]["status"],"blocked")

    def test_north_american_sale_handoff_uses_only_the_selected_printing_and_cost_basis(self):
        from resale_economics import ALTERNATE_PROCEEDS, BENCHMARK_FEE, BENCHMARK_POSTAGE
        from marketplace_fee_sources import MANA_POOL
        clock = "2026-12-08T22:00:00+00:00"
        sale = record(recordLocator="FIN #248 recent_sales 2026-12-04",observationDate="2026-12-04",checkedAt=clock,
                      value="USD 36.00",amount="36.00",marketplace=MANA_POOL,condition="Near Mint",currency="USD",
                      saleState="completed",saleMarketType="consumer-resale",quantity=1,packQuantity=1,
                      priceBasis="item-only",marketplaceVariantId="variant1",evidenceMode="publisher-api",
                      variant="Example card #248 · Chinese Non-foil",soldAt="2026-12-04T00:00:00Z")
        others = {**sale,"variant":"Example card #248 · English Foil","recordLocator":"Other printing","amount":"100.00"}
        basis = {**sale,"marketplaceName":"Mana Pool","marketBasis":"completed sale","status":"calculated"}
        fee = {**basis,"label":"Modeled selling fee","priceRole":BENCHMARK_FEE,"amount":"3.18","recordUrl":"https://market.example/fee"}
        postage = {**basis,"label":"Modeled seller postage","priceRole":BENCHMARK_POSTAGE,"amount":"1.31","recordUrl":"https://mail.example/postage"}
        r = {"title":"Example card #248 Chinese Near Mint","direction":"CN_US","checkedAt":clock,"economicInputs":{"quantity":1},
             "investmentContext":{"selected":0,"candidates":[{"name":"Example card #248 Chinese Near Mint"}]},
             "sections":[{"title":"Sales","items":[sale,others]},{"title":"Resale costs","items":[fee,postage,
                          {**basis,"priceRole":ALTERNATE_PROCEEDS,"amount":"32.86"}]}]}
        seed = lane.seed_inputs(r)
        self.assertEqual([seed[k] for k in ("sellingPrice","totalSellingFee","sellerShipping","buyerShipping")],[36,3.18,1.31,1.35])
        self.assertIn("Chinese Non-foil",seed["name"])
        self.assertNotIn("freight",seed)
        self.assertNotIn("landedTotal",seed)
        self.assertNotIn("adRate",seed)
        self.assertEqual(seed["sources"][0]["date"],"2026-12-04")
        self.assertEqual(seed["sources"][0]["checked"],"2026-12-08")
        r["sections"].pop()
        self.assertNotIn("sellingPrice",lane.seed_inputs(r))

    def test_caching_is_private_conditional_and_cancellable(self):
        with patch.object(lane,"local_report",return_value={"kind":"general","title":"Example"}) as lookup:
            first = lane.analyze(request("Example"),cache_owner="alpha")
            again = lane.analyze(request("Example"),cache_owner="alpha")
            self.assertFalse(first["cached"])
            self.assertTrue(again["cached"])
            self.assertEqual(again["checkedAt"],first["checkedAt"])
            self.assertFalse(lane.analyze(request("Example"),cache_owner="beta")["cached"])
            self.assertFalse(lane.analyze(request("Example",budget=20),cache_owner="alpha")["cached"])
            self.assertEqual(lookup.call_count,3)
            with self.assertRaises(lane.Cancelled):
                lane.analyze(request("Changed"),cache_owner="alpha",cancelled=lambda:True)
            self.assertEqual(lookup.call_count,3)

    def test_link_and_photo_use_existing_public_and_local_adapters(self):
        with patch("conversation.product_link_request",return_value={"kind":"general","title":"Maker's model"}) as link:
            self.assertEqual(lane.analyze(request("https://merchant.example/products/model"))["title"],"Maker's model")
            link.assert_called_once()
        with patch("research.inspect_product_image",return_value={"name":"black baseball cap","candidates":[],"modelLabel":""}) as vision:
            a=lane.analyze(request("",image="data:image/png;base64,iVBORw0KGgo="))
            vision.assert_called_once()
            self.assertIn("black baseball cap",a["sections"][1]["text"])
            self.assertNotIn("landedTotal",a["calculatorInputs"])


class ResponsesTests(unittest.TestCase):
    def test_key_and_limits_once_only(self):
        settings={"AISSISTLY_ANALYST_AI":"openai","OPENAI_API_KEY":"test-only","AISSISTLY_OFFLINE":"0"}
        with patch.dict(os.environ,settings), patch.object(ai,"send",return_value={}) as send:
            with self.assertRaises(SourceError):
                ai.ask(request("Widget"),"",[])
            ai.ask(request("Widget",allowExternalAi=True,image="data:image/png;base64,iVBORw0KGgo="),"",
                   [{"id":n} for n in range(25)])
            send.assert_called_once()
            body=send.call_args.args[0]
            self.assertEqual(body["max_tool_calls"],3)
            self.assertEqual(body["tool_choice"],"required")
            self.assertEqual(body["tools"][0]["type"],"web_search")
            self.assertEqual(body["input"][0]["content"][1]["type"],"input_image")
            self.assertNotIn('"id": 15',body["input"][0]["content"][0]["text"])
            self.assertFalse(body["store"])

    def test_only_native_reopened_citations_qualify(self):
        text="Photo type: mug\nPrices | Model X is offered at $20.00. [1]\n"
        annotation={"type":"url_citation","url":"https://market.example/x","start_index":text.index("[1]"),
                    "end_index":text.index("[1]")+3}
        response={"output":[{"type":"web_search_call"},{"type":"message","content":[
            {"type":"output_text","text":text,"annotations":[annotation]}]}]}
        photo,leads=ai.annotated_lines(response)
        self.assertEqual(photo,"mug")
        self.assertEqual(len(leads),1)
        heading,quote,url=leads[0]
        with patch.object(ai,"open_source",return_value={"url":url,"text":quote,"title":"Model X","checkedAt":"2026-12-08"}):
            self.assertEqual(ai.check_extract(heading,quote,url,product="Model X")["citation"]["dateKind"],"checked")
            with self.assertRaises(SourceError):
                ai.check_extract(heading,quote,url,product="Model X 750ml")
            with self.assertRaises(SourceError):
                ai.check_extract(heading,"Model X costs $30.00",url,product="Model X")
        response["output"] = response["output"][1:]
        self.assertEqual(ai.annotated_lines(response),("",[]))

    def test_sales_date_must_be_in_published_passage(self):
        passage="Model X reports 7 sold at $75."
        with patch.object(ai,"open_source",return_value={"url":"https://merchant.example/1","text":passage,
                  "title":"Model X","publicationDate":"2026-11-09","checkedAt":"2026-12-08"}):
            with self.assertRaises(SourceError):
                ai.check_extract("Prices",passage,"https://merchant.example/1",product="Model X")

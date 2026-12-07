import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from wsgiref.util import setup_testing_defaults

import app
import conversation
import research
import sources


def dossier(query, **extras):
    with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}):
        return research.generate({"query":query,"direction":"CN_US",**extras})


class EvidenceTests(unittest.TestCase):
    def test_name_model_contract_constrains_allowed_categories(self):
        reply={"message":{"content":json.dumps({"kind":"general","answer":"A landmark in Paris."})}}
        with patch("conversation.local_json",return_value=reply) as model:
            self.assertEqual(conversation.interpret_name("Eiffel Tower"),("general","A landmark in Paris."))
        schema=model.call_args.args[1]["format"]
        self.assertEqual(set(schema["properties"]["kind"]["enum"]),{"product","general","ambiguous"})
        self.assertEqual(set(schema["required"]),{"kind","answer"})

    def test_casual_goods_and_shipping_per_item(self):
        q="100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?"
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            r=conversation.respond({"direction":"CN_US","query":q})
        self.assertEqual(r["title"],"mugs")
        self.assertEqual(r["economicInputs"]["freight"],45)
        self.assertIn("goods plus shipping total $345.00",r["answer"])
        self.assertIn("$3.45 per ordered unit",r["answer"])
        self.assertIn("import tax",r["answer"])
        self.assertNotIn("needs freight",r["answer"])
    def test_names_are_interpreted_privately_before_web_discovery(self):
        names = [("Marie Curie","general","Marie Curie was a scientist who studied radioactivity."),
                 ("Eiffel Tower","general","The Eiffel Tower is a wrought-iron tower in Paris."),
                 ("Jordan","ambiguous","Do you mean a person, the country, or the brand?"),
                 ("Bluetooth speaker","product","A Bluetooth speaker plays audio from a wirelessly paired device.")]
        for name,kind,answer in names:
            with patch("conversation.interpret_name",return_value=(kind,answer)), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
                r=conversation.respond({"direction":"CN_US","query":name})
            self.assertTrue(r["answer"].startswith(answer))
            self.assertEqual(r["kind"],"trade" if kind=="product" else "general")
            if kind!="product":
                self.assertEqual(r["sources"],[])
                self.assertNotIn("sections",r)
    def test_conversational_trade_math_and_followup(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            r=conversation.respond({"direction":"CN_US","query":"Can I afford 250 units of aluminum desk stands at $10 each with a $2,000 budget?"})
            self.assertEqual(r["kind"],"trade")
            self.assertIn("$2,500.00",r["answer"])
            self.assertIn("$500.00 over",r["answer"])
            again=conversation.respond({"direction":"CN_US","query":"What if I only order 100 units instead?"},r)
            self.assertEqual(again["title"],"aluminum desk stands")
            self.assertIn("leaves $1,000.00",again["answer"])
            self.assertNotIn("dutyRate",again["economicInputs"])

    def test_open_ended_conversation_and_local_failure(self):
        history=[{"role":"user","content":"Write a garden caption."},{"role":"assistant","content":"Rain on the roses."}]
        with patch("conversation.local_reply",return_value="Rainy roses are showing off.") as model:
            r=conversation.respond({"direction":"US_CN","query":"Make that caption playful.","messages":history})
        self.assertEqual(r["kind"],"general")
        self.assertNotIn("sections",r)
        model.assert_called_once_with("Make that caption playful.",history,None)
        with patch("conversation.local_reply",side_effect=sources.SourceError("Test unavailable")):
            r=conversation.respond({"direction":"CN_US","query":"Who is Marie Curie?"})
        self.assertIn("local conversation model",r["answer"])
    def test_unknown_duty_and_matched_tier(self):
        r = dossier("Product: Test pen\nPrice tier: 100-199\nQuantity: 120\nUnit price: CNY 3")
        self.assertNotIn("dutyRate", r["economicInputs"])
        self.assertEqual(r["economicInputs"]["unitPrice"], 3)
        self.assertEqual(r["economicInputs"]["tierMax"], 199)
        self.assertEqual(r["economicInputs"]["supplierCurrency"], "CNY")
        self.assertEqual(r["inputSources"]["unitPrice"]["source"], "User-supplied text")

    def test_expiry_and_wrong_tier_preserve_original(self):
        for extra in ("Valid until: 2000-01-01", "Price tier: 200+"):
            r = dossier(f"Product: Test\nQuantity: 100\nUnit price: USD 5\n{extra}")
            self.assertNotIn("unitPrice", r["economicInputs"])
            self.assertIn("USD 5", json.dumps(r["sections"]))
            self.assertTrue(r["warnings"])

    def test_quote_inclusions_and_freight_breakdown(self):
        r = dossier("Product: Test\nQuantity: 100\nAir cost: USD 50\nAir route: CN to US\nAir coverage: door-to-door\nFreight included: yes")
        self.assertIs(r["economicInputs"]["includeFreight"], True)
        self.assertIn("USD 0.5000", json.dumps(r["sections"]))
        self.assertIn("door-to-door", json.dumps(r["sections"]))

    def test_natural_budget_and_goods_floor(self):
        r = dossier("What should I sell with $1,500?")
        self.assertEqual(r["economicInputs"]["budget"], 1500)
        r = dossier("Product: Test\nCash budget: USD 2000\nMOQ: 500\nUnit price: USD 5")
        self.assertIn("exceed", r["decision"]["reason"])

    def test_reversing_route_preserves_quote_only_as_history(self):
        original = "Product: Test cup\nMaterial: steel\nDuty rate: 15%\nCountry of manufacture: China\nSelling price: USD 20\nFreight: USD 70\nBudget: USD 2000"
        r = dossier(original, direction="US_CN", previousDirection="CN_US")
        self.assertEqual(r["previousRouteEvidence"]["query"], original)
        self.assertIn("Material: steel", r["query"])
        self.assertNotIn("15%", r["query"])
        self.assertEqual(set(r["economicInputs"]), {"budget"})
        refreshed = dossier(r["query"], direction="US_CN")
        self.assertNotIn("dutyRate", refreshed["economicInputs"])

    def test_ambiguity_and_unavailable_listing(self):
        r = dossier("What is trending in China?")
        self.assertIn("trendRoundup",r)
        self.assertFalse(r["clarifications"])
        r = dossier("https://example.invalid/product")
        self.assertTrue(r["blockedUrl"])
        self.assertIn("screenshot", " ".join(r["clarifications"]))

    def test_opened_offer_only(self):
        html = """<html><title>Test cup</title><script type="application/ld+json">
            {"@type":"Product","name":"Test cup 12 oz","offers":{"price":"20.00","priceCurrency":"USD"}}
            </script><p>Test product description, from an explicitly synthetic source.</p></html>"""
        with patch("sources.public", return_value=("https://example.test/product", html)):
            page = sources.open_source("https://example.test/product", "cup")
        self.assertEqual(page["offers"][0]["price"], "20.00")
        r = dossier("Test cup")
        research.attach_source(r, "Destination price", page)
        self.assertEqual(r["sections"][-1]["items"][0]["status"], "sourced")
        self.assertNotIn("sellingPrice", r["economicInputs"])

    def test_two_search_languages_exact_source_not_snippet(self):
        calls = []
        def search(term, lang):
            calls.append(lang)
            return ["https://example.test/candidate"]
        with (patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}),
              patch("research.discover", side_effect=search), patch("research.open_source", side_effect=sources.SourceError("Blocked")),
              patch("research.releases.lookup", return_value=([], []))):
            r = research.generate({"query":"What is newest in China?","direction":"US_CN","marketFocus":"suppliers"})
        self.assertEqual(set(calls), {"en-US","zh-CN"})
        self.assertEqual(r["sources"], [])


class StorageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.settings = patch.multiple(app, DB=Path(cls.temp.name)/"test.db", SECRET=None, PUBLIC=False, HOSTED=False)
        cls.settings.start()
        app.initialize()

    @classmethod
    def tearDownClass(cls):
        cls.settings.stop()
        cls.temp.cleanup()

    def request(self, method, path, data=None, cookie=""):
        env = {}
        setup_testing_defaults(env)
        raw = json.dumps(data if data is not None else {}).encode()
        env.update(PATH_INFO=path, REQUEST_METHOD=method, HTTP_COOKIE=cookie, CONTENT_TYPE="application/json",
                   CONTENT_LENGTH=str(len(raw)))
        env["wsgi.input"] = io.BytesIO(raw)
        result = []
        body = json.loads(b"".join(app.application(env, lambda status, hdrs:result.append((status,dict(hdrs))))))
        status, headers = result[0]
        return int(status[:3]), body, headers.get("Set-Cookie", "").split(";")[0] or cookie

    def test_session_isolation_and_immutable_versions(self):
        _,_,a = self.request("GET","/api/status")
        _,_,b = self.request("GET","/api/status")
        r = dossier("Product: Session test")
        data = {"title":r["title"],"direction":"CN_US","report":r,"verdict":"Pending verification","inputs":{"unitPrice":4}}
        code, first, _ = self.request("POST","/api/reports",data,a)
        self.assertEqual(code,201)
        data.update(parentId=first["id"],inputs={"unitPrice":9})
        code, second, _ = self.request("POST","/api/reports",data,a)
        self.assertEqual(second["version"],2)
        self.assertEqual(self.request("GET","/api/reports/"+first["id"],cookie=a)[1]["inputs"]["unitPrice"],4)
        self.assertEqual(self.request("GET","/api/reports/"+first["id"],cookie=b)[0],404)
        self.assertEqual(self.request("GET","/api/reports",cookie=b)[1]["reports"],[])
        self.assertEqual(self.request("POST","/api/reports",data,b)[0],404)

    def test_jobs_have_separate_access(self):
        _,_,a = self.request("GET","/api/status")
        _,_,b = self.request("GET","/api/status")
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}):
            jobs=[self.request("POST","/api/research",{"query":"Test","direction":"CN_US"},cookie) for cookie in (a,b)]
            app.PENDING.join()
        self.assertEqual([j[1]["status"] for j in jobs], ["queued","queued"])
        self.assertEqual(self.request("GET","/api/jobs/"+jobs[0][1]["id"],cookie=b)[0],404)
        self.assertEqual(self.request("GET","/api/jobs/"+jobs[1][1]["id"],cookie=b)[1]["status"],"done")


if __name__ == "__main__":
    unittest.main()

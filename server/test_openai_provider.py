import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, Mock, patch

import app
import conversation
import openai_provider as provider
import research
from sources import SourceError


SETTINGS={"AISSISTLY_AI_PROVIDER":"openai","AISSISTLY_COST_POLICY":"allow-metered-api","OPENAI_API_KEY":"fixture-only","AISSISTLY_OFFLINE":"0",
          "AISSISTLY_CHAT":"on","AISSISTLY_HOSTED":"0","AISSISTLY_OPENAI_IMAGES":"0","AISSISTLY_VISION":"on"}
QUESTION="Describe the color spectrum."


class OptionalOpenAI(unittest.TestCase):
    def setUp(self):
        self.settings=patch.dict(os.environ,SETTINGS)
        self.settings.start()
        self.addCleanup(self.settings.stop)
        self.folder=TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.lock_path=Path(self.folder.name)/"local-only"
        lock=patch.object(provider,"LOCAL_LOCK",self.lock_path)
        lock.start()
        self.addCleanup(lock.stop)
        self.local=Mock(return_value={"message":{"content":"A local answer."}})
        self.fixture={"messages":[{"role":"system","content":"Answer clearly."},{"role":"user","content":QUESTION}]}

    def test_both_operator_setting_and_boolean_turn_consent_required(self):
        for env,consent in [({"OPENAI_API_KEY":""},True),({"AISSISTLY_AI_PROVIDER":"local"},True),({"AISSISTLY_OFFLINE":"1"},True),
                            ({},False),({},"true")]:
            with self.subTest(env=env, consent=consent),patch.dict(os.environ,env),provider.request_scope({"query":QUESTION,"allowExternalAi":consent}),patch.object(provider,"submit",side_effect=AssertionError()):
                result=provider.complete(self.local,"unused",self.fixture,90)
                self.assertEqual(result["message"]["content"],"A local answer.")
        self.assertRaises(app.Problem,app.check_research,{"query":QUESTION,"direction":"CN_US","allowExternalAi":"1"})

    def test_local_installation_wins_over_key_provider_metered_policy_and_visitor_opt_in(self):
        self.lock_path.touch()
        with patch.dict(os.environ,{"AISSISTLY_OPENAI_IMAGES":"1"}),provider.request_scope({"query":QUESTION,"allowExternalAi":True}),patch.object(provider.http.client,"HTTPSConnection",side_effect=AssertionError("no outbound connection")) as network,patch.object(provider.POOL,"submit",side_effect=AssertionError("no external job")) as queue:
            self.assertEqual(provider.availability(),{"costPolicy":"local-only","externalAIAvailable":False,"externalImagesAvailable":False})
            self.assertEqual(provider.complete(self.local,"unused",self.fixture,10)["message"]["content"],"A local answer.")
            with self.assertRaises(SourceError):
                provider.submit({})
            with self.assertRaises(SourceError):
                provider.send({},"fixture-only",5)
            self.assertFalse(network.called or queue.called)
        self.lock_path.unlink()
        with patch.dict(os.environ,{"AISSISTLY_COST_POLICY":""}):
            self.assertEqual(provider.cost_policy(),"local-only")
        with patch.object(Path,"lstat",side_effect=PermissionError()):
            self.assertEqual(provider.cost_policy(),"local-only")

    def test_only_visible_input_and_server_approved_context_are_transmitted(self):
        scope={"query":QUESTION,"allowExternalAi":True,"_externalHistory":[{"role":"user","content":"Earlier shared question."}]}
        with provider.request_scope(scope) as state,patch.object(provider,"submit",return_value="Colors blend through violet.") as wire:
            reply=conversation.local_reply(QUESTION,[{"role":"user","content":"Other private business discussion."}])
        self.assertEqual(reply,"Colors blend through violet.")
        body=wire.call_args.args[0]
        self.assertFalse(body["store"])
        self.assertNotIn("tools",body)
        self.assertNotIn("private business",json.dumps(body))
        self.assertIn("Earlier shared",json.dumps(body))
        self.assertEqual(state["status"],"used")
        with provider.request_scope({**scope,"displayQuery":"Analyze the report"}),patch.object(provider,"submit",side_effect=AssertionError()):
            provider.complete(self.local,"unused",self.fixture,90)

    def test_images_require_separate_operator_opt_in_and_current_approved_image(self):
        image="data:image/png;base64,iVBORw0KGgo="
        payload={"query":"What is this?","image":image,"allowExternalAi":True}
        answers=json.dumps({"observedType":"mug","visibleText":"","mark":"","matches":[],"question":"Does it have a handle?"})
        with provider.request_scope(payload),patch.object(provider,"submit",side_effect=AssertionError()),patch("research.local_json",return_value={"message":{"content":answers}}):
            self.assertEqual(research.identify_image(image)[0],["mug"])
        with patch.dict(os.environ,{"AISSISTLY_OPENAI_IMAGES":"1"}),provider.request_scope(payload),patch.object(provider,"submit",return_value=answers) as wire:
            self.assertEqual(research.identify_image(image)[0],["mug"])
            body=wire.call_args.args[0]
            self.assertEqual(body["input"][0]["content"][-1],{"type":"input_image","image_url":image,"detail":"low"})
            self.assertEqual(body["text"]["format"]["type"],"json_object")

    def test_name_schema_is_preserved_and_failure_uses_quick_bounded_local_fallback(self):
        with provider.request_scope({"query":"Ada Lovelace","allowExternalAi":True}),patch.object(provider,"submit",return_value='{"kind":"general","answer":"A mathematician."}') as wire:
            self.assertEqual(conversation.interpret_name("Ada Lovelace"),("general","A mathematician."))
            self.assertTrue(wire.call_args.args[0]["text"]["format"]["strict"])
        with provider.request_scope({"query":QUESTION,"allowExternalAi":True}) as state,patch.object(provider,"submit",side_effect=SourceError("Unavailable")):
            reply=provider.complete(self.local,"unused",self.fixture,180)
            self.assertEqual(reply["message"]["content"],"A local answer.")
            self.assertEqual(self.local.call_args.kwargs,{"timeout":25,"slot_wait":0.5})
            self.assertEqual(state["status"],"fallback")

    def test_transport_fixed_origin_and_redirect_does_not_receive_key(self):
        connection=MagicMock()
        response=connection.getresponse.return_value
        response.status=302
        with patch.object(provider.http.client,"HTTPSConnection",return_value=connection) as connect:
            with self.assertRaises(SourceError):
                provider.send({"input":[]},"fixture-only",4)
            connect.assert_called_once_with("api.openai.com",timeout=4)
            sent=connection.request.call_args
            self.assertEqual(sent.args,("POST","/v1/responses"))
            self.assertEqual(sent.kwargs["headers"]["Authorization"],"Bearer fixture-only")
            self.assertEqual(connection.request.call_count,1)
            connection.close.assert_called_once()

    def test_hourly_limit_and_no_retry(self):
        with patch.dict(os.environ,{"AISSISTLY_OPENAI_CALLS_PER_HOUR":"1"}),patch.object(provider,"ATTEMPTS",provider.deque()),patch.object(provider,"cooldown_until",0),patch.object(provider,"send",return_value="answer") as send:
            self.assertEqual(provider.submit({}),"answer")
            with self.assertRaises(SourceError):
                provider.submit({})
            self.assertEqual(send.call_count,1)

    def test_completed_response_reads_only_output_text_and_checks_body_cap(self):
        response=MagicMock(status=200)
        response.read.return_value=json.dumps({"status":"completed","output":[{"type":"reasoning","summary":"unused"},
            {"type":"message","content":[{"type":"output_text","text":"Blue."}]}]}).encode()
        connection=MagicMock()
        connection.getresponse.return_value=response
        with patch.object(provider.http.client,"HTTPSConnection",return_value=connection):
            self.assertEqual(provider.send({},"fixture-only",5),"Blue.")
            response.read.assert_called_once_with(131073)
            response.read.return_value=b"0"*131073
            with self.assertRaises(SourceError):
                provider.send({},"fixture-only",5)

    def test_durable_private_scope_excludes_pre_opt_in_and_other_chats(self):
        seen=[]
        def fake(query,messages,image=None):
            if provider.SCOPE.get()["consent"]:
                return provider.complete(self.local,"unused",{"messages":[{"role":"user","content":query}]},15)["message"]["content"]
            return "Private local result."
        def wire(body):
            seen.append(json.dumps(body))
            return "Message from remote."
        with TemporaryDirectory() as folder,patch.multiple(app,DB=Path(folder)/"db",SECRET=None,JOBS={},PUBLIC=False,HOSTED=False),patch.object(provider,"submit",side_effect=wire),patch.object(conversation,"local_reply",side_effect=fake):
            app.initialize()
            def post(chat,turn,q,enabled=False):
                req={"mode":"chat","chatId":chat,"turnId":turn,"query":q,"direction":"CN_US","allowExternalAi":enabled}
                accepted=app.submit("workspace",req)
                app.PENDING.join()
                return app.api("GET","/api/jobs/"+accepted["id"],"workspace",{})[1]["result"]
            post("one","t1","Please write a rhyme about private oranges.")
            post("two","t2","Please write a rhyme about separately shared limes.",True)
            first=post("one","t3","Please write a rhyme about shared plums.",True)
            self.assertEqual(first["modelProvider"],"openai")
            post("one","t4","Please revise the previous rhyme.",True)
            self.assertIn("shared plums",seen[-1])
            self.assertNotIn("private oranges",seen[-1])
            self.assertNotIn("separately shared limes",seen[-1])


if __name__=="__main__":
    unittest.main()

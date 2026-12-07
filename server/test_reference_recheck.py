"""Public-source recheck breadth, permission boundaries and concrete fallbacks."""
import os
import unittest
from unittest.mock import patch

import conversation
import reference_checks as refs
import research
from sources import SourceError, SourceHTTPError


class ReferenceRefreshTests(unittest.TestCase):
    def test_refresh_all_public_references_within_the_original_route(self):
        for direction,excluded in (("CN_US","cn_vat"),("US_CN","us_fees")):
            checks=refs.reference_plan(direction,[],"Full dossier")
            topics=list(dict.fromkeys(c["topicKey"] for c in checks))
            ordinary=refs.reference_calls(checks,topics,"prototype","",direction)
            full=refs.reference_calls(checks,[],"prototype","",direction,fresh=True)
            keys=[key.removeprefix("reference:") for key,_,_ in full]
            self.assertLessEqual(len(ordinary),5)
            self.assertGreater(len(keys),len(ordinary))
            self.assertEqual(len(keys),len(set(keys)))
            self.assertNotIn(excluded,keys)
            for check in checks:
                if check["id"] in ("trade_us","cn_vat","cn_nbs"):
                    self.assertIn(check["id"],keys)
                elif check["status"]=="Manual check":
                    self.assertNotIn(check["id"],keys)
                elif check["id"] not in ("fx_usd","trade_un"):
                    self.assertIn(check["id"],keys)

    def test_explicit_refresh_advances_to_second_exact_official_document(self):
        check=next(c for c in refs.reference_plan("CN_US",["us-duty"],"duties") if c["id"]=="us_fees")
        first="https://www.federalregister.gov/documents/unavailable"
        second="https://www.federalregister.gov/documents/dates-and-fees"
        unrelated="https://example.com/mirrored-schedule"
        page={"url":second,"title":"Public fee notice","text":"The notice describes entry fees.","checkedAt":"2026-12-07"}
        with patch.object(refs,"discover",return_value=[unrelated,first,second]),patch.object(refs,"open_source",side_effect=[SourceHTTPError(404),page]) as calls:
            result=refs.guidance_search(check,"flasks","duties",fresh=True)
        self.assertEqual([c.args[0] for c in calls.call_args_list],[first,second])
        report={"referenceChecks":[check],"sources":[],"sections":[]}
        refs.attach_reference(report,"us_fees",result,None)
        self.assertEqual(check["status"],"Reference opened")
        self.assertEqual([a["status"] for a in check["attempts"]],["unavailable","opened"])
        self.assertFalse(report["sections"])

    def test_an_access_challenge_stops_this_publisher(self):
        check=next(c for c in refs.reference_plan("CN_US",["us-duty"],"duties") if c["id"]=="us_fees")
        with patch.object(refs,"discover",return_value=["https://www.federalregister.gov/documents/x"]),patch.object(refs,"open_source",side_effect=SourceHTTPError(403)) as calls:
            with self.assertRaises(SourceHTTPError):
                refs.guidance_search(check,"flasks","duties",fresh=True)
            self.assertEqual(calls.call_count,1)

    def test_discovery_can_use_different_source_with_original_access_outcome(self):
        urls=["https://shop.example/first","https://shop.example/second","https://manufacturer.example/product","https://another.example/d"]
        with patch.object(research,"open_source",side_effect=[SourceHTTPError(403),{"url":urls[2]}]) as calls:
            page=research.open_candidates(urls,"flask")
        self.assertEqual([c.args[0] for c in calls.call_args_list],[urls[0],urls[2]])
        self.assertEqual(len(page["attempts"]),2)
        with patch.object(research,"open_source",side_effect=SourceError("Connection timed out.")) as calls:
            with self.assertRaisesRegex(SourceError,"No public candidate"):
                research.open_candidates(urls,"flask")
            self.assertEqual(calls.call_count,3)

    def test_chat_recheck_reaches_reference_generator_with_manual_access_preserved(self):
        original="Product: steel flasks\nQuestion: What duty, freight, compliance and demand checks apply?"
        def local(calls,workers=6):
            for key,fn,args in calls:
                yield key,None,"No network during this regression."
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(research,"in_parallel",side_effect=local):
            prior=research.generate({"query":original,"direction":"CN_US","_routed":True})
            prior.update(kind="trade",answer="Earlier source checks")
            refreshed=conversation.respond({"query":"Recheck sources","direction":"CN_US"},prior)
        records={r["id"]:r for r in refreshed.get("referenceChecks",[])}
        self.assertIn("us_fees",records)
        self.assertEqual(records["us_fees"]["status"],"Unavailable")
        self.assertEqual(records["freight_express"]["status"],"Manual check")
        self.assertEqual(records["us_safety"]["status"],"Manual check")
        self.assertEqual(records["trade_un"]["status"],"Input needed")
        self.assertNotIn("there is no original record",refreshed["answer"].lower())

"""First-party AliExpress discovery keeps links apart from offer evidence."""

import os
import unittest
from unittest.mock import patch

import aliexpress_offers as ali
from sources import SourceHTTPError, discover


ITEM = "https://www.aliexpress.us/item/3256806549491565.html"
SECOND = "https://www.aliexpress.com/item/1005009689776263.html"


class AliExpressLinksTests(unittest.TestCase):
    def setUp(self):
        with ali._LOCK:
            ali._CACHE.clear()
            ali._DIRECT_BACKOFF.clear()
        policy = patch.object(ali,"read_public",side_effect=ali.SourceError("Mock source unavailable."))
        policy.start()
        self.addCleanup(policy.stop)

    def test_exact_urls_drop_tracking_and_reject_embedded_accounts_or_spoofed_hosts(self):
        self.assertEqual(ali.item_url(ITEM+"?spm=example&session=private#tab"), ITEM)
        self.assertEqual(ali.item_url(SECOND.replace("www.","m.")),SECOND)
        for invalid in ("https://www.aliexpress.com/store/123456789",
                        "https://www.aliexpress.com/p/account-center/new-account-punish-appeal2.html?token=private",
                        "https://www.aliexpress.us.evil.example/item/3256806549491565.html",
                        "https://www.aliexpress.us@evil.example/item/3256806549491565.html",
                        "https://www.aliexpress.us:443/item/3256806549491565.html",
                        "https://www.aliexpress.us/item/3256806549491565.html/_____tmd_____/punish?security=private",
                        "http://www.aliexpress.us/item/3256806549491565.html"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(ali.item_url(invalid))

    def test_index_sends_only_catalog_name_and_never_adds_amounts_to_result(self):
        subject = {"name":"FNIRSI HS-02A kit","kind":"user-named"}
        return_urls = [ITEM,ITEM.replace(".us/",".com/") + "?currency=USD", "https://www.example.org/offer", SECOND]
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali,"discover",return_value=return_urls) as discover:
            response = ali.lookup(subject,"CN_US",order_text="Send to private@example.org at 97201 and calculate profit")
            again = ali.lookup(subject,"CN_US")
        query,language=discover.call_args.args
        self.assertTrue(query.startswith("site:aliexpress.com "))
        self.assertIn("FNIRSI",query)
        self.assertNotIn("97201",query)
        self.assertNotIn("private@",query)
        self.assertEqual(language,"en-US")
        self.assertEqual(discover.call_count,1)
        self.assertEqual(again["candidates"],response["candidates"])
        self.assertEqual([row["recordUrl"] for row in response["candidates"]],[ITEM,SECOND])
        self.assertTrue(all(row["status"]=="unverified" and row["checkedAt"] for row in response["candidates"]))
        self.assertEqual(response["records"],[])
        self.assertTrue(any(attempt["status"]=="permission required" and attempt["url"]==ali.TERMS for attempt in response["attempts"]))

    def test_offline_private_or_historical_input_has_no_external_search(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"}), patch.object(ali,"discover") as discover:
            outcome = ali.lookup(ITEM+"?password=private", "CN_US")
            self.assertEqual(outcome["candidates"][0]["recordUrl"],ITEM)
            self.assertEqual(outcome["candidates"][0]["basis"],"user-provided-link")
            self.assertEqual(outcome["records"],[])
            discover.assert_not_called()
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali,"discover") as discover:
            for term,stamp in (("please send to my private address",None),("FNIRSI HS-02A kit","2025-04-03")):
                self.assertFalse(ali.lookup(term,"CN_US",as_of=stamp)["candidates"])
            discover.assert_not_called()

    def test_failed_index_is_reported_and_has_an_official_search_link(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali,"discover",side_effect=SourceHTTPError(403)):
            outcome=ali.lookup("FNIRSI HS-02A kit","CN_US")
        self.assertTrue(outcome["searchUrl"].startswith("https://www.aliexpress.us/w/wholesale-"))
        self.assertTrue(any(attempt.get("httpStatus")==403 for attempt in outcome["attempts"]))
        self.assertFalse(outcome["records"])

    def test_photo_queries_only_use_neutral_type_and_single_printed_model(self):
        subject={"name":"compact soldering iron", "kind":"photo category", "photoIdentification":{
            "modelLabel":"HS-02A", "question":"private email address", "candidates":["Invented option"], "image":"private pixels"}}
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}),patch.object(ali,"discover",return_value=[]) as discover:
            outcome=ali.lookup(subject,"CN_US")
            self.assertEqual(discover.call_args_list[0].args[0],'site:aliexpress.com HS-02A compact soldering iron')
            self.assertIn("compact-soldering-iron-HS-02A",outcome["searchUrl"])
            subject["photoIdentification"]["modelLabel"]="SN-123456"
            ali.lookup(subject,"CN_US")
            self.assertEqual(discover.call_args_list[-2].args[0],'site:aliexpress.com compact soldering iron')

    def test_archive_lookup_runs_only_when_no_direct_match(self):
        archive = "https://www.pricearchive.org/aliexpress.com/item/1005009689776263"
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali,"discover",side_effect=[
            ["https://www.aliexpress.com/w/wholesale-fnirsi.html"], [archive, SECOND],
        ]) as discover:
            reply = ali.lookup({"name":"FNIRSI HS-02A","kind":"user-named"}, "CN_US")
        self.assertEqual([row["recordUrl"] for row in reply["candidates"]], [archive])
        self.assertTrue(discover.call_args_list[0].args[0].startswith("site:aliexpress.com "))
        self.assertTrue(discover.call_args_list[1].args[0].startswith("site:pricearchive.org "))

    def test_search_can_recover_indexed_model_link_when_kit_search_is_empty(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali,"discover",side_effect=[[], [ITEM]]) as discover:
            reply = ali.lookup({"name":"FNIRSI HS-02A kit","kind":"user-named"}, "CN_US")
        self.assertEqual(discover.call_args.args[0], "site:aliexpress.com FNIRSI HS-02A")
        self.assertEqual(reply["candidates"][0]["status"], "unverified")
        self.assertFalse(reply["records"])

    def test_aliexpress_index_checks_second_engine_when_first_returns_no_item_urls(self):
        with patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), patch("sources.local_json", side_effect=[
            {"results":[{"url":"https://www.aliexpress.com/w/wholesale-fnirsi.html"}]},
            {"results":[{"url":ITEM}]},
        ]) as engine:
            urls = discover("site:aliexpress.com FNIRSI HS-02A", "en-US", accept=ali.item_url)
        self.assertEqual(urls,[ITEM])
        self.assertIn("engines=bing%2Cyahoo",engine.call_args.args[0])

    def test_direct_source_checks_use_no_listing_body_or_redirects(self):
        policy = "https://www.aliexpress.com/robots.txt"
        with patch.object(ali,"read_public",side_effect=[(policy,"User-agent: *\nAllow: /item/"),(SECOND,302)]) as read, \
                patch("site_crawl.pace"):
            checks = ali.direct_checks([SECOND+"?session=private", "https://example.org/item/123456789.html"])
        self.assertEqual([(row["url"],row["status"]) for row in checks],[(policy,"policy checked"),(SECOND,"redirected")])
        self.assertEqual(checks[1]["httpStatus"],302)
        self.assertEqual(read.call_args.kwargs["redirects"],0)
        self.assertTrue(read.call_args.kwargs["head_only"])
        self.assertEqual(read.call_args.args,(SECOND,))

    def test_disallowed_listing_is_never_requested(self):
        policy = "https://www.aliexpress.com/robots.txt"
        with patch.object(ali,"read_public",return_value=(policy,"User-agent: *\nDisallow: /item/")) as read, patch("site_crawl.pace"):
            checks = ali.direct_checks([SECOND])
        self.assertEqual(checks[-1]["status"],"blocked by crawl policy")
        self.assertEqual(read.call_count,1)

    def test_archive_link_has_provenance_and_does_not_invent_a_storefront_url(self):
        archive="https://pt.pricearchive.org/aliexpress.com/item/1005009689868072"
        duplicate="https://www.pricearchive.org/aliexpress.com/item/1005009689776263"
        bad="https://pt.pricearchive.org.evil.example/aliexpress.com/item/1234567890123"
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}),patch.object(ali,"discover",return_value=[archive,duplicate,SECOND,bad]):
            outcome=ali.lookup("FNIRSI HS-02A kit","CN_US")
        self.assertEqual([row["recordUrl"] for row in outcome["candidates"]],[SECOND,archive])
        self.assertEqual(outcome["candidates"][1]["sourceName"],"PriceArchive")
        self.assertEqual(outcome["candidates"][1]["basis"],"public-pricearchive-index")
        self.assertEqual(outcome["records"],[])


if __name__ == "__main__":
    unittest.main()

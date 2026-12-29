"""First-party AliExpress discovery keeps links apart from offer evidence."""

import os
import time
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

    def test_named_leads_keep_only_relevant_index_titles_and_canonical_item_links(self):
        first = {"url": ITEM + "?tracking=private", "title": "60pcs Makeup Remover Wipes 100 sold $2.80 - AliExpress"}
        second = {"url": SECOND, "title": "Travel Makeup Wipes &amp; Towelettes"}
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch.object(ali, "discover", side_effect=[
            [first, {**first, "url": ITEM.replace(".us/", ".com/")},
             {**second, "title": "Plastic storage holder for makeup wipes"}, {**second, "title": "Phone case"},
             {**second, "url": "https://example.com/item/123456789.html"}, {**second, "title": ""}],
            [second],
        ]) as index, patch.object(ali, "read_public") as storefront:
            rows = ali.indexed_item_leads("makeup wipes", refresh=True)
            self.assertEqual(rows, ali.indexed_item_leads("makeup wipes"))
        self.assertEqual([r["url"] for r in rows], [ITEM, SECOND])
        self.assertEqual([r["title"] for r in rows], ["60pcs Makeup Remover Wipes", "Travel Makeup Wipes & Towelettes"])
        self.assertTrue(all(r["checkedAt"] and r["sourceName"] == "Public search index" and "price" not in r for r in rows))
        self.assertEqual([call.args[0] for call in index.call_args_list],
                         ["site:aliexpress.com/item/ makeup wipes", "site:aliexpress.us makeup wipes"])
        storefront.assert_not_called()

    def test_catalog_paths_and_language_aliases_are_leads_only(self):
        regional = SECOND.replace("www.", "he.")
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(ali, "discover", side_effect=[
                [{"url":regional+"?token=secret", "title":"10 pcs Makeup Remover Wipes US $8.00"},
                 {"url":regional.replace(".com/", ".com.fake/"), "title":"Makeup Wipes"},
                 {"url":ITEM, "title":"Storage Box for Makeup Wipes"}], []]) as index:
            leads = ali.indexed_item_leads("make up wipes")
        self.assertEqual(index.call_args_list[0].args[0], "site:aliexpress.com/item/ makeup wipes")
        self.assertEqual([(r["title"], r["url"]) for r in leads], [("10 pcs Makeup Remover Wipes", SECOND)])
        self.assertNotIn("price", leads[0])
        self.assertIsNone(ali.item_url(regional))
        self.assertIsNone(ali.indexed_url("https://fake.aliexpress.com/item/100500123456789.html"))

    def test_discover_pairs_one_result_anchor_with_its_actual_url(self):
        html = (f'<a class="result__a" href="{ITEM}">Face <b>wipes</b></a>'
                '<a href="https://example.org">Unrelated product snippet</a>'
                f'<a class="result__a" href="//duckduckgo.com/l/?uddg={SECOND}"><b>Second</b> title</a>')
        with patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL": ""}), patch("sources.read_public", return_value=("", html)):
            results = discover("test", "en-US", include_titles=True, accept=ali.item_url, until=time.monotonic() + 2)
            self.assertEqual(results, [{"url": ITEM, "title": "Face wipes"}, {"url": SECOND, "title": "Second title"}])
            self.assertEqual(discover("test", "en-US"), [ITEM, SECOND])

    def test_searx_titles_exclude_snippet_and_no_results_are_invented_on_failure(self):
        with patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL": "http://127.0.0.1:8888"}), \
                patch("sources.local_json", return_value={"results":[{"url":ITEM,"title":"Makeup Wipes","content":"$99"}]}):
            rows = discover("test", "en-US", include_titles=True)
            self.assertEqual(rows, [{"url":ITEM, "title":"Makeup Wipes"}])
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch.object(ali, "discover", side_effect=ali.SourceError("unavailable")):
            self.assertEqual(ali.indexed_item_leads("makeup wipes"), [])

    def test_unknown_titles_preserve_only_direct_navigable_links_without_claiming_a_match(self):
        irrelevant = "https://www.aliexpress.us/item/3256812345678901.html"
        source = [{"url": ITEM, "title": "AliExpress"}, {"url": SECOND, "title": "Makeup wipes"},
                  {"url": irrelevant, "title": ""}, {"url": irrelevant, "title": "Ceramic plate"},
                  {"url": "https://www.pricearchive.org/aliexpress.com/item/1005009689776263", "title": ""}]
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch.object(ali, "discover", return_value=source):
            rows = ali.indexed_item_leads("makeup wipes", True)
        self.assertEqual([r["url"] for r in rows], [SECOND, ITEM])
        self.assertTrue(rows[1]["unnamed"])
        self.assertNotIn("unnamed", rows[0])

    def test_expired_deadline_skips_all_index_requests(self):
        with patch.dict(os.environ, {"AISSISTLY_SEARXNG_URL": "http://127.0.0.1:8888"}), \
                patch("sources.local_json") as local, patch("sources.read_public") as external:
            self.assertEqual(discover("product", "en-US", until=time.monotonic()-1, include_titles=True), [])
            local.assert_not_called()
            external.assert_not_called()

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

    def test_link_evidence_keeps_exact_storefront_and_classifies_only_item_404_410_as_dead(self):
        policy = "https://www.aliexpress.com/robots.txt"
        for code,expected in [(200,"responded"),(204,"unconfirmed"),(302,"unconfirmed"),
                              (404,"dead"),(410,"dead"),(405,"unconfirmed"),(503,"unconfirmed"),
                              (401,"blocked"),(403,"blocked"),(451,"blocked"),(429,"blocked")]:
            with (self.subTest(code=code), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),
                  patch.object(ali,"read_public",side_effect=[(policy,"User-agent: *\nAllow: /item/"),(SECOND,code)]) as read,
                  patch("site_crawl.pace")):
                observed = ali.check_item_links([SECOND],refresh=True)[SECOND]
                self.assertEqual(observed["linkStatus"],expected)
                self.assertEqual(observed["linkHttpStatus"],code)
                self.assertIn("linkCheckedAt",observed)
                self.assertEqual(read.call_args.args[0],SECOND)
                self.assertTrue(read.call_args.kwargs["head_only"])
                self.assertEqual(read.call_args.kwargs["redirects"],0)

    def test_crawl_policy_failure_is_not_a_dead_listing(self):
        for failure, expected in [(ali.SourceHTTPError(404),"unconfirmed"),
                                  (ali.SourceHTTPError(403),"blocked"),(TimeoutError(),"unconfirmed"),
                                  ((ITEM,"User-agent: *\nDisallow: /item/"),"blocked")]:
            with (self.subTest(failure=failure), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),
                  patch.object(ali,"read_public",side_effect=[failure]) as read, patch("site_crawl.pace")):
                checks = ali.check_item_links([ITEM],refresh=True)
                self.assertEqual(checks[ITEM]["linkStatus"],expected)
                self.assertNotIn("linkHttpStatus",checks[ITEM])
                self.assertEqual(read.call_count,1)

    def test_no_untrusted_links_or_private_params_are_requested(self):
        invalid = [ITEM.replace(".us/", ".us.bad/"), ITEM+"?sku_id=1&sku_id=2",
                   ITEM.replace("3256806549491565","００００００００"), "http://www.aliexpress.com/item/12345678.html"]
        url = ITEM+"?sku_id=6001"
        extra = url+"&session=private#token"
        with (patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("site_crawl.pace"),
              patch.object(ali,"read_public",side_effect=[(ITEM,"User-agent: *\nAllow: /"),(url,410)]) as read):
            checks = ali.check_item_links([*invalid,extra,url])
            self.assertTrue(all(checks[bad]["linkStatus"]=="invalid" for bad in invalid))
            self.assertEqual(checks[extra],checks[url])
            self.assertEqual(read.call_args.args[0],url)
            self.assertEqual(ali.check_item_links([url])[url]["linkStatus"],"dead")
            self.assertEqual(read.call_count,2)
            self.assertEqual(ali.check_item_links([SECOND],timeout=0)[SECOND]["linkStatus"],"unconfirmed")
            self.assertEqual(read.call_count,2)

    def test_historical_report_does_not_resurrect_known_missing_items(self):
        with (patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("site_crawl.pace"),
              patch.object(ali,"read_public",side_effect=[(ITEM,"User-agent: *\nAllow: /"),(ITEM,404)])):
            reply = ali.lookup(ITEM,"CN_US",storefront_only=True)
            self.assertEqual(reply["candidates"], [])
            self.assertTrue(any(check["status"]=="dead" for check in reply["directChecks"]))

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

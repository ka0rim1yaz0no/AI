"""Commercial release, identity and market-time boundary tests."""
import os
import json
import unittest
from unittest.mock import patch

import manufacturer_releases as press
import conversation
import research


DAY = "2025-04-03"
US = "https://www.apple.com/newsroom/2025/04/iphone-20-arrives/"
CN = "https://www.apple.com.cn/newsroom/2025/04/iphone-20-arrives/"


def article(statement, published=DAY, name="iPhone 20 Pro"):
    return f'<html><head><meta property="article:published_time" content="{published}"></head><body><h1>{name} arrives in stores</h1><p>{statement}</p></body></html>'


class ReleaseTests(unittest.TestCase):
    def test_midnight_and_independent_market_days(self):
        for stamp,china,ny,la in [
                ("2025-04-02T15:59:59Z","2025-04-02","2025-04-02","2025-04-02"),
                ("2025-04-02T16:00:00Z",DAY,"2025-04-02","2025-04-02"),
                ("2025-04-03T04:20:00Z",DAY,DAY,"2025-04-02"),
                ("2025-04-03T07:00:00Z",DAY,DAY,DAY)]:
            self.assertEqual(press.scope_for("China","newest iPhone",stamp)["to"],china)
            self.assertEqual(press.local_day("USA",stamp).isoformat(),ny)
            self.assertEqual(press.local_day("USA",stamp,"America/Los_Angeles").isoformat(),la)
        scope=press.scope_for("China","new release today","2025-04-02T16:00:00Z")
        self.assertTrue(scope["todayOnly"])
        self.assertEqual(scope["from"],DAY)

    def test_two_week_window_bounds_the_actual_launch_date(self):
        stamp = "2025-04-02T16:05:00Z"
        for query in ("List the newest phones in China.", "List the newest phones in China within 2 weeks."):
            scope = press.scope_for("China",query,stamp,default_days=press.RECENT_LAUNCH_DAYS)
            self.assertEqual((scope["from"],scope["to"]),("2025-03-21",DAY))
            self.assertFalse(scope["todayOnly"])
            for date, allowed in (("March 20, 2025",False),("March 21, 2025",True),
                                  ("April 3, 2025",True),("April 4, 2025",False)):
                html = article("iPhone 20 Pro went on sale in mainland China on "+date+".")
                self.assertEqual(bool(press.event_rows(html,CN,"Apple",scope)),allowed)
        today = press.scope_for("China","List today's new releases in China.",stamp,default_days=press.RECENT_LAUNCH_DAYS)
        explicit = press.scope_for("China","List releases in China in the past 7 days.",stamp,default_days=press.RECENT_LAUNCH_DAYS)
        self.assertEqual(today["from"],DAY)
        self.assertEqual(explicit["from"],"2025-03-28")

    def test_publication_is_independent_and_market_model_are_exact(self):
        scope=press.scope_for("China","What is the latest iPhone 20 Pro in China?",DAY)
        for statement in [
                "iPhone 20 Pro has a new colour.",
                "iPhone 20 Pro went on sale in China on April 2, 2025.",
                "iPhone 20 Pro will launch today in China.",
                "iPhone 20 Pro launched today for pre-orders in mainland China.",
                "iPhone 20 Pro launched today in the UK.",
                "Made in China, iPhone 20 Pro launched today in the UK.",
                "iPhone 20 launched today in mainland China.",
                "iPhone 20 Pro Max launched today in mainland China.",
                "iPhone 20 Pro launched in mainland China on April 4, 2025.",
                "Apple released a statement today about iPhone 20 Pro in China.",
                "The refurbished iPhone 20 Pro went on sale today in mainland China."]:
            with self.subTest(statement=statement):
                self.assertFalse(press.event_rows(article(statement),CN,"Apple",scope))
        claim="iPhone 20 Pro went on sale today in mainland China."
        self.assertFalse(press.event_rows(article(claim,""),CN,"Apple",scope))
        self.assertFalse(press.event_rows(article(claim),"https://seller.example/newsroom/2025/04/iphone-20-arrives/","Apple",scope))
        row=press.event_rows(article(claim),CN,"Apple",scope)[0]
        self.assertEqual((row["effectiveDate"],row["publicationDate"],row["country"],row["variant"]), (DAY,DAY,"China","iPhone 20 Pro"))
        self.assertIn("(p)[1]",row["recordLocator"])
        self.assertEqual(row["excerpt"],claim)
        report=press.event_rows(article("iPhone 20 Pro went on sale in mainland China on April 3, 2025.","2025-04-06"),CN,"Apple",scope)
        self.assertEqual((report[0]["effectiveDate"],report[0]["publicationDate"]),(DAY,"2025-04-06"))

    def test_feed_updated_today_but_original_only_announces_future_sale(self):
        feed=press.directory_url("Apple","China")
        xml=f'<feed><entry><title>iPhone 20 Pro</title><updated>{DAY}</updated><link href="{CN}"/></entry></feed>'
        outputs={feed:xml,CN:article("iPhone 20 Pro will be available on April 4, 2025 in mainland China.")}
        def transport(url,**options):
            options["guard"](url)
            return url,outputs[url]
        with patch.object(press,"read_public",side_effect=transport):
            rows,attempts=press.lookup(press.scope_for("China","Latest iPhone in China?",DAY))
        self.assertEqual(rows,[])
        self.assertEqual([a["url"] for a in attempts],[feed,CN])

    def test_chinese_and_english_front_doors_and_recheck(self):
        query="What is the newest iPhone in China on 2025-04-03?"
        fixtures={press.directory_url("Apple","China"):f'<feed><entry><title>iPhone 20 Pro</title><link href="{CN}"/></entry></feed>',
                  CN:article("2025年4月3日，iPhone 20 Pro 在中国大陆正式发售。")}
        def transport(url,**options):
            options["guard"](url)
            return url,fixtures[url]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("research.discover",return_value=[]),patch.object(press,"read_public",side_effect=transport):
            request={"direction":"CN_US","query":query}
            for fn in (research.generate,conversation.respond):
                report=fn(request)
                self.assertIn("the most recent launch I could verify was iPhone 20 Pro",report["answer"])
                self.assertEqual(report["launchResearch"]["targetMarket"],"China")
                self.assertFalse(report["launchResearch"]["todayOnly"])
                self.assertEqual(report["sources"][0]["url"],CN)
                self.assertEqual(report["launchResearch"]["records"][0]["effectiveDate"],DAY)
            updated=conversation.respond({"direction":"CN_US","query":"Recheck sources"},report)
            self.assertEqual(updated["query"],query)
            self.assertEqual(updated["sources"][0]["url"],CN)
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            pending=conversation.respond({"direction":"US_CN","query":"今天中国有哪些新品上市？"})
        self.assertEqual(pending["launchResearch"]["records"],[])
        self.assertIn("待核实",pending["answer"])
        self.assertFalse(pending["launchResearch"]["attempted"])

    def test_ebay_candidate_matches_pacific_release_and_original_variant(self):
        feed=press.directory_url("Apple","USA")
        fixture={feed:f'<feed><entry><title>iPhone 20 Pro</title><link href="{US}"/></entry></feed>',
                 US:article("iPhone 20 Pro went on sale today in the United States.")}
        with patch.object(press,"read_public",side_effect=lambda url,**kwargs:(url,fixture[url])):
            attempts=[]
            candidate={"title":"Brand New Apple iPhone 20 Pro 256GB", "brand":"Apple","model":"iPhone 20 Pro"}
            def verify(stamp):
                return press.verify_listing_launches([{"title":"Case for iPhone 20 Pro"},candidate,{"title":"Apple iPhone 20 Pro Max"}],"USA",stamp,attempts)
            self.assertEqual(verify("2025-04-03T04:00:00Z"),[])
            hits=verify("2025-04-03T07:00:00Z")
            self.assertEqual([(i,r["variant"]) for i,r in hits],[(1,"iPhone 20 Pro")])
            self.assertIn(US,[s["url"] for s in attempts])
        self.assertFalse(research.launch_report({"query":"What is the newest release on ebay.com?","direction":"CN_US"}))

    def test_lego_set_number_and_market_do_not_infer_a_launch(self):
        url="https://www.lego.com/en-us/aboutus/news/2025/april/new-set"
        scope=press.scope_for("USA","Which new LEGO set 12345 launched in the USA?",DAY)
        claim="LEGO set 12345 launched today in the United States."
        self.assertEqual(press.event_rows(article(claim,name="LEGO set 12345"),url,"LEGO",scope)[0]["variant"],"LEGO set 12345")
        self.assertFalse(press.event_rows(article("LEGO set 12346 launched today in the United States.",name="LEGO set 12346"),url,"LEGO",scope))
        self.assertEqual(press.models("LEGO planning team sold 20000 boxes.","LEGO"),[])

    def test_category_coverage_is_relevant_or_explicitly_uncovered(self):
        for market,prompt,want in (
                ("USA","Which new furniture products launched in the USA today?",["IKEA"]),
                ("China","中国今天上市的化妆品有哪些？",[]),
                ("USA","Which new fishing reels launched in the USA today?",["Shimano"]),
                ("China","What are the newest appliances in China?",["Haier"]),
                ("USA","Which new dog toothbrushes launched today?",[])):
            with self.subTest(prompt=prompt):
                self.assertEqual(press.scope_for(market,prompt)["manufacturers"],want)
        self.assertEqual(press.scope_for("USA","Which office chairs launched today?")["termFilter"],"office chairs")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("research.discover",side_effect=AssertionError("Unrelated sources")):
            report=conversation.respond({"direction":"CN_US","query":"Which new dog toothbrushes launched today?"})
        self.assertIn("no verified issuer source",report["answer"])
        self.assertFalse(report["sources"])
        self.assertNotIn("Apple",report["answer"])

    def test_original_us_physical_edition_crosschecks_isbn_market_and_purchase_date(self):
        url="https://www.penguinrandomhouse.com/books/123456/test-book/"
        isbn="9780593488584"
        ed={"@type":"Book","isbn":isbn,"bookFormat":"https://schema.org/Hardcover","datePublished":DAY,
            "publisher":{"name":"Penguin Random House"},"potentialAction":{"expectsAcceptanceOf":{
                "category":"purchase","availabilityStarts":DAY,"eligibleRegion":{"name":"US"},"availability":"InStock"}}}
        isbn2="9780593488591"
        book={"@type":"Book","@id":url,"name":"Sample Physical Edition","workExample":[ed,
            {**ed,"isbn":isbn2,"bookFormat":"https://schema.org/EBook"}]}
        scope=press.scope_for("USA","Which books were released on "+DAY+" in USA?")
        def check():return press.event_rows('<script type="application/ld+json">'+json.dumps(book)+'</script>',url,"Penguin Random House",scope)
        self.assertEqual([r["isbn"] for r in check()],[isbn])
        def transport(u,**opts):
            opts["guard"](u)
            return u,'<script type="application/ld+json">'+json.dumps(book)+'</script>' if u==url else '<html></html>'
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(press,"read_public",side_effect=transport):
            result=research.generate({"direction":"CN_US","query":"Which books were released in the USA on "+DAY+"? "+url})
        self.assertEqual(result["launchResearch"]["records"][0]["isbn"],isbn)
        ed["potentialAction"]["expectsAcceptanceOf"]["eligibleRegion"]["name"]="CA"
        self.assertFalse(check())
        ed["potentialAction"]["expectsAcceptanceOf"]["eligibleRegion"]["name"]="US"
        ed["potentialAction"]["expectsAcceptanceOf"]["availabilityStarts"]="2025-04-02"
        self.assertFalse(check())
        ed["potentialAction"]["expectsAcceptanceOf"]["availabilityStarts"]=DAY
        ed["potentialAction"]["expectsAcceptanceOf"]["availability"]="PreOrder"
        self.assertFalse(check())

    def test_known_issuer_novel_styles_and_nontech_models_need_actual_events(self):
        url="https://about.nike.com/en/newsroom/releases/new-running-shoe"
        scope=press.scope_for("USA","What running shoes launched today?",DAY)
        claim="Nike Pegasus 42 running shoes went on sale in the United States today."
        self.assertEqual(press.event_rows(article(claim,name="Nike Pegasus 42 arrives in stores"),url,"Nike",scope)[0]["value"],"Pegasus 42" if not press.models("Nike Pegasus 42","Nike")[0].startswith("Nike") else "Nike Pegasus 42")
        scope=press.scope_for("USA","What hiking shoes launched today?",DAY)
        self.assertEqual(press.event_rows(article(claim,name="Nike Pegasus 42 arrives in stores"),url,"Nike",scope),[])
        scope=press.scope_for("USA","Which new furniture products launched in the USA today?",DAY)
        link="https://www.ikea.com/us/en/newsroom/range-news/test-product-pub123abcde/"
        self.assertEqual(press.event_rows(article("The FJALL desk launched today in the USA.",name="FJALL desk"),link,"IKEA",scope)[0]["value"],"FJALL desk")

    def test_unknown_manufacturer_sku_uses_directory_identity_and_exact_catalog_record(self):
        url="https://www.studio.example/catalog/tq123/"
        candidate={"title":"Studio Works Gallery Easel","brand":"Studio Works","model":"TQ123","siteRecord":url}
        p={"@type":"Product","name":"Gallery Easel","url":url,"manufacturer":{"name":"Studio Works"},"mpn":"TQ123","releaseDate":DAY,
           "offers":{"eligibleRegion":{"name":"US"},"availabilityStarts":DAY,"availability":"https://schema.org/InStock"}}
        def read(endpoint,**opts):
            opts["guard"](endpoint)
            if "wbsearchentities" in endpoint:body={"search":[{"label":"Studio Works","description":"US manufacturer","id":"Q1234"}]}
            elif "wbgetentities" in endpoint:body={"entities":{"Q1234":{"claims":{"P856":[{"mainsnak":{"datavalue":{"value":"https://www.studio.example/"}}}]}}}}
            else:
                self.assertEqual(endpoint,url)
                return endpoint,'<script type="application/ld+json">'+json.dumps(p)+'</script>'
            return endpoint,json.dumps(body)
        def apply():return press.verify_listing_launches([candidate],"USA",DAY)
        with patch.object(press,"read_public",side_effect=read),patch.object(press,"discover",return_value=["https://other.example/spoof"]):
            self.assertEqual(apply()[0][1]["recordUrl"],url)
            for key,bad in (("releaseDate","2025-04-02"),("mpn","TQ123X"),("manufacturer",{"name":"Other"})):
                with patch.dict(p,{key:bad}):self.assertEqual(apply(),[])
            for release_day,in_window in (("2025-03-21",True),("2025-03-20",False),("2025-03-32",False)):
                with patch.dict(p,{"releaseDate":release_day}),patch.dict(p["offers"],{"availabilityStarts":release_day}):
                    result=press.verify_listing_launches([candidate],"USA",DAY,start_day="2025-03-21")
                    self.assertEqual([record["releaseDate"] for _,record in result],[release_day] if in_window else [])
            with patch.dict(p["offers"],{"eligibleRegion":{"name":"CN"}}):self.assertEqual(apply(),[])
            with patch.dict(candidate,{"siteRecord":"https://shop.example/retail/tq123"}):self.assertEqual(apply(),[])

    def test_store_launch_only_checks_matching_product_evidence(self):
        site="https://shop.example.test/"
        p={"@type":"Product","name":"Money Plant Desk Kit","url":site,"offers":{"@type":"Offer","price":"87.40","priceCurrency":"USD"}}
        from sources import SourceHTTPError
        def transport(url,**opts):
            if url!=site:raise SourceHTTPError(404)
            opts["guard"](url)
            return url,'<h1>Retail catalog</h1><script type="application/ld+json">'+json.dumps(p)+'</script>'
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=transport):
            report=conversation.respond({"query":"What physical product launched today on "+site+"?","direction":"CN_US"})
        self.assertIn("Pending verification",report["answer"])
        self.assertIn("site pages",report["answer"])
        self.assertNotIn("87.40",report["answer"])
        self.assertNotIn("Money Plant",report["answer"])
        self.assertFalse(report["launchResearch"]["records"])
        self.assertEqual(report["launchResearch"]["pagesRead"],1)

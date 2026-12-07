import json
import os
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfoNotFoundError

import conversation
import ebay_listings as ebay
import marketplace
import site_analysis
from sources import SourceError, SourceHTTPError

QUERY="https://www.ebay.com/\ncheck on ebay on what's the newest launch product on this website"
UTC="2026-12-08T03:00:00+00:00"
DAY="2026-12-07"
ID="123456789012"
LINK=ebay.WEB+"/itm/"+ID
TITLE="Example Model 15"


def page(content):
    parsed=ebay.ListingPage()
    parsed.feed(content)
    return parsed


def item(raw=None,other=None):
    p={"@type":"Product","name":TITLE,"url":LINK,"brand":"Example","model":"Model 15"}
    if raw:p["listingStartDate"]=raw
    if other:p.update(other)
    return page('<link rel="canonical" href="'+LINK+'"><h1>'+TITLE+'</h1><script type="application/ld+json">'+json.dumps(p)+'</script>')


class EbayListings(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0","AISSISTLY_EBAY_BROWSE_TOKEN":""}))
        self.enterContext(patch.object(ebay,"now",return_value=UTC))
        self.enterContext(patch.object(marketplace,"now",return_value=UTC))
        self.links=self.enterContext(patch.object(ebay,"search_links",return_value=[]))

    def test_homepage_discovery_through_original_chat_and_distinct_manufacturer_evidence(self):
        def opened(url,deadline):
            if url==LINK:return url,item("2026-12-08T02:45:00Z")
            return url,page('<li class="s-item"><a href="'+LINK+'">Example seller</a></li>')
        release={"value":TITLE,"country":"USA","effectiveDate":DAY,"recordUrl":"https://maker.example/releases/model15",
                 "recordLocator":"US release date","unit":"release date","checkedAt":UTC,"status":"sourced"}
        with patch.object(ebay,"open_html",side_effect=opened) as fetch,patch("manufacturer_releases.verify_listing_launches",return_value=[(0,release)]) as maker:
            report=conversation.respond({"query":QUERY,"direction":"CN_US"})
        self.assertSetEqual({url for url in [c.args[0] for c in fetch.call_args_list] if "/sch/" in url},
                            {ebay.search_url(cid,"") for cid,_ in ebay.DEPARTMENTS})
        self.assertEqual(maker.call_args.args[0],[{"title":TITLE,"brand":"Example","model":"Model 15"}])
        self.assertEqual(report["marketplace"]["currentDay"],DAY)
        self.assertEqual(report["marketplace"]["marketTimeZone"],"America/Los_Angeles")
        self.assertIn("was listed on "+DAY,report["answer"])
        self.assertIn("manufacturer confirms a US release",report["answer"])
        self.assertNotIn("share a category",report["answer"])
        self.assertEqual([r["recordUrl"] for r in report["marketplace"]["highlights"]],[LINK,release["recordUrl"]])
        self.assertIn(ID,report["marketplace"]["highlights"][0]["recordLocator"])

    def test_redirect_challenge_and_free_search_fallback_check_only_exact_public_item(self):
        self.links.return_value=["https://unrelated.example/itm/"+ID,"https://www.ebay.com/itm/Wrong","https://www.ebay.com/itm/item-name/"+ID+"?tracking=1"]
        def fetch(url,deadline):
            if url==LINK:return url,item("2026-12-08T01:00:00Z")
            raise SourceError("The site returned HTTP 403.")
        with patch.object(ebay,"open_html",side_effect=fetch) as reads,patch("manufacturer_releases.verify_listing_launches",return_value=[]):
            result=marketplace.analyze({"query":QUERY,"direction":"CN_US"})
        self.links.assert_called_once()
        self.assertEqual(reads.call_count,len(ebay.DEPARTMENTS)+1)
        self.assertTrue(all("unrelated.example" not in str(c) for c in reads.call_args_list))
        self.assertIn("remains unverified",result["answer"])
        self.assertEqual(sum("403" in s.get("reason","") for s in result["marketplace"]["attempts"]),len(ebay.DEPARTMENTS))

    def test_blocked_sources_record_search_and_item_url_without_offering_category_handoff(self):
        self.links.return_value=[LINK]
        with patch.object(ebay,"open_html",side_effect=SourceError("HTTP 403")),patch("manufacturer_releases.verify_listing_launches") as maker:
            result=conversation.respond({"query":QUERY,"direction":"CN_US"})
        maker.assert_not_called()
        self.assertIn("HTTP 403",result["answer"])
        self.assertNotIn("share a category",result["answer"])
        self.assertFalse(result["marketplace"]["highlights"])
        self.assertTrue(any(x.get("url")==LINK for x in result["marketplace"]["attempts"]))

    def test_specific_item_goes_straight_to_item_and_rejects_old_or_unrelated_dates(self):
        for stamp,extra in [(DAY+"T01:15:00Z",{}),(None,{"dateModified":DAY,"datePublished":DAY}),
                            ("2026-12-08T03:01:00Z",{}),("2026-12-08T02:10:00Z",{"itemOriginDate":"2026-12-07T13:00:00Z"})]:
            with self.subTest(stamp=stamp),patch.object(ebay,"open_html",return_value=(LINK,item(stamp,extra))) as fetch,patch("manufacturer_releases.verify_listing_launches",return_value=[]) as maker:
                r=conversation.respond({"query":LINK+"\nWas this the newest launch today?","direction":"CN_US"})
                self.assertFalse(r["marketplace"]["highlights"])
                self.assertNotIn(TITLE,r["answer"])
                self.assertIn("unverified",r["answer"])
                self.links.assert_not_called()
                self.assertEqual(fetch.call_count,1)
                self.assertEqual(maker.call_args.args[0][0]["title"],TITLE)

    def test_category_url_and_official_api_id_title_date_validation(self):
        self.assertEqual(ebay.scope({"url":"https://www.ebay.com/b/Cell-Phones-Smartphones/9355/bn_320094","category":""}),[("9355","category 9355","")])
        record={"itemId":"v1|"+ID+"|0","itemOriginDate":"2026-12-08T01:00:00Z","title":TITLE}
        for detail,valid in [({**record,"itemWebUrl":LINK},True),({**record,"itemWebUrl":LINK[:-1]+"4"},False),
                             ({**record,"itemWebUrl":LINK,"itemOriginDate":"2026-12-06T01:00:00Z"},False)]:
            def api(path):
                return ebay.API+path,{"itemSummaries":[record]} if path.startswith("item_summary") else detail
            with self.subTest(detail=detail):
                rows,attempts=ebay.api_scope(api,"9355","Phones","",UTC)
                self.assertEqual(bool(rows),valid)
                self.assertIn("category_ids=9355",attempts[0]["url"])
                if valid:self.assertEqual(rows[0]["period"],DAY)

    def test_no_iana_database_remains_pacific_across_standard_and_daylight_time(self):
        with patch("manufacturer_releases.ZoneInfo",side_effect=ZoneInfoNotFoundError("fixture")):
            for stamp,wanted in [(UTC,DAY),("2026-07-03T07:15:00Z","2026-07-03"),("2026-12-07T07:15:00Z","2026-12-06")]:
                self.assertEqual(ebay.market_day(stamp),wanted)
                self.assertEqual(marketplace.export_day(ebay.instant(stamp),ebay.MARKET_ZONE),wanted)
            with patch.object(ebay,"open_html",side_effect=SourceError("403")):
                r=conversation.respond({"query":QUERY,"direction":"CN_US"})
            self.assertTrue(r["marketplace"]["attempts"])
            self.assertNotIn("share a category",r["answer"])

    def test_search_discovery_cannot_assign_unrelated_item_to_requested_category(self):
        self.links.return_value=[LINK]
        def fetch(url,deadline):
            if url==LINK:return url,item("2026-12-08T01:00:00Z",{"name":"Travel case for headphones"})
            raise SourceError("HTTP 403")
        with patch.object(ebay,"open_html",side_effect=fetch):
            r=conversation.respond({"query":"Newest headphones on eBay?", "direction":"CN_US"})
        self.assertFalse(r["marketplace"]["highlights"])
        self.assertNotIn("Travel case",r["answer"])
        self.assertTrue(any("confirm the requested category" in a.get("reason","") for a in r["marketplace"]["attempts"]))

    def test_marketplace_fresh_rank_uses_statistics_date_and_export_local_date(self):
        record={"entity":"Old contender","title":"eBay item search measure","style":"search","url":marketplace.COLLECTED,
                "period":"Fall 2026","scope":"eBay US","unit":"rank by searches","recordLocator":"Rank row","checkedAt":UTC}
        for day,eligible in [(None,False),("2026-12-06",False),("2026-12-08",False),(DAY,True)]:
            with self.subTest(day=day),patch.object(marketplace,"editorial_report",return_value={**record,"periodEnd":day}):
                r=marketplace.analyze({"direction":"CN_US","query":"What is trending on eBay today?"})
                self.assertEqual(record["entity"] in r["answer"],eligible)
                self.assertEqual(bool(r["sections"]),eligible)
        q="Which items sold most in my eBay export today?\nProduct,Quantity sold,Sale date,Marketplace\nOld,90,2026-12-07T01:00:00Z,eBay US\nToday,3,2026-12-08T02:00:00Z,eBay US"
        r=marketplace.analyze({"query":q,"direction":"CN_US"})
        self.assertIn("Today had the highest units sold (3)",r["answer"])
        self.assertNotIn("Old",r["answer"])

    def test_arbitrary_website_scan_keeps_catalog_identity_separate_from_current_rank(self):
        shop="https://shop.example.test/merch"
        sample={"@type":"Product","name":"Example lamp","sku":"SKU-88","offers":{"@type":"Offer","price":"14","priceCurrency":"USD"}}
        def read(target,**opts):
            if target!=shop:raise SourceHTTPError(404)
            opts["guard"](target)
            return target,'<title>Shop</title><script type="application/ld+json">'+json.dumps(sample)+'</script>'
        with patch("site_crawl.read_public",side_effect=read):
            regular=site_analysis.analyze({"query":shop,"direction":"CN_US"})
            target=site_analysis.analyze({"query":"What's the #1 product today on "+shop+"?","direction":"CN_US"})
        self.assertIn("Example lamp",regular["answer"])
        self.assertNotIn("Example lamp",target["answer"])
        self.assertNotIn("Example lamp",target["title"])
        self.assertIn("ranking remains unverified",target["answer"])
        self.assertTrue(target["websiteScan"]["rankOnly"])
        self.assertEqual(target["websiteScan"]["highlights"],[])

    def test_screenshot_seller_geography_never_uses_older_search_and_fashion_ranks(self):
        q="whats the top 1 seller in china based on ebay"
        with patch.object(marketplace,"editorial_report",side_effect=AssertionError("Wrong rank or market")),patch.object(
                marketplace,"open_source",return_value={"url":marketplace.SELLER_GUIDE,"checkedAt":UTC}):
            r=marketplace.analyze({"direction":"CN_US","query":q})
        s=r["marketplace"]
        self.assertEqual((s["entity"],s["geography"],s["marketTimeZone"],s["currentDay"]),("seller","seller-location","Asia/Shanghai","2026-12-08"))
        self.assertIn("seller based in China can sell abroad",r["answer"])
        self.assertEqual(s["highlights"],[])
        self.assertEqual([v["evidenceRole"] for v in r["sources"]],["guidance"])
        self.assertNotRegex(r["answer"],"Jan|2023|Huawei|fashion|collectibles")

    def test_transaction_export_compares_named_sellers_on_requested_geography_day(self):
        table=("Transaction ID,Seller ID,Seller country,Buyer country,Units sold,Units returned,Sale date,Marketplace,Status\n"
             "A1,Lotus,CN,US,14,1,2026-12-08T02:00:00Z,eBay US,paid\n"
             "A2,Jade,CN,CN,9,0,2026-12-07T18:00:00Z,eBay US,paid\n"
             "A3,Aster,US,CN,35,0,2026-12-08T02:15:00Z,eBay US,paid\n"
             "A4,Old,CN,CN,99,0,2026-12-07T09:00:00Z,eBay US,paid\n"
             "A5,Fake,CN,CN,200,0,2026-12-08T01:00:00Z,eBay US,cancelled")
        for prompt,winner,count in (("top seller in China on eBay","Lotus",13),("top eBay seller among buyers in China","Aster",35),
                                   ("top eBay seller for domestic purchases in China","Jade",9)):
            with self.subTest(prompt=prompt):
                r=marketplace.analyze({"direction":"CN_US","query":prompt+"\n\n"+table})
                state=r["marketplace"]
                self.assertEqual(state["status"],"supplied")
                self.assertEqual((state["highlights"][0]["value"],state["highlights"][0]["quantity"]),(winner,count))
                self.assertIn("only the supplied records",r["answer"])
                self.assertNotIn("Fake",r["answer"])

    def test_category_narrowing_directory_fallback_and_unrelated_navigation(self):
        for text,cat,keyword in [
                ("newest fishing reels on eBay?","261030","fishing reels"),("eBay今天新上架的渔轮有哪些？","261030","fishing reels"),
                ("What new Cuisinart espresso machines launched on eBay today?","","Cuisinart espresso machines")]:
            request=marketplace.request(text)
            route=ebay.scope(request)
            self.assertEqual((route[0][0],route[0][2]),(cat,keyword))
        disabled=lambda u,d:(u,page('<nav><a href="'+LINK+'">Recommended phone</a></nav>'))
        with patch.object(ebay,"open_html",side_effect=disabled):
            records,checks=ebay.html_scope("261030","fishing reels","fishing reels",UTC,1e12)
        self.assertEqual(records,[])
        self.assertIn("no identifiable",checks[0]["reason"])
        with patch.object(ebay,"open_html",side_effect=SourceError("HTTP 403")):
            result=marketplace.analyze({"query":QUERY,"direction":"CN_US"})
        self.assertGreaterEqual(len(result["marketplace"]["departments"]),6)
        self.assertTrue(all(a.get("category") for a in result["marketplace"]["attempts"] if a["publisher"]=="eBay US"))

    def test_broad_listings_show_multiple_distinct_products_and_preserve_departments(self):
        names=[("Kite Tail","KT-26","Toys & Hobbies"),("Trail Flask","TF-7","Sporting Goods"),("Trail Flask","TF-7","Sporting Goods"),("Table Linen","TL-9","Home & Garden")]
        records=[]
        for index,(name,model,section) in enumerate(names):
            identity=str(120000000000+index)
            url=ebay.WEB+"/itm/"+identity
            records.append(ebay.record({"name":name,"brand":"Studio","model":model},identity,url,"itemOriginDate",
                           "2026-12-08T02:30:00Z",url,section,UTC))
        batch={"records":records,"attempts":[],"departments":[s for _,_,s in names],"currentDay":DAY,"timeZone":ebay.MARKET_ZONE,"checkedAt":UTC}
        with patch.object(marketplace,"newest_public",return_value=batch):
            report=marketplace.analyze({"direction":"CN_US","query":"What are the newest products on eBay?"})
        self.assertEqual([r["value"] for r in report["marketplace"]["highlights"]],["Kite Tail","Trail Flask","Table Linen"])
        self.assertIn("the dated listings I could verify",report["answer"])

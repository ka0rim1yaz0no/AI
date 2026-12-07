"""In-memory publisher fixtures for the bounded public storefront reader."""
import json
import os
import unittest
from email.message import Message
from unittest.mock import patch

import site_crawl
from site_analysis import analyze, assemble
from sources import SourceError, SourceHTTPError


SHOP="https://catalog.example.com"
JSON_PRODUCT={"@context":"https://schema.org","@type":"Product","name":"Olive notebook","sku":"NB-14",
              "offers":{"@type":"Offer","price":"13.50","priceCurrency":"USD"}}


def html(title,inside=""):
    return f"<html><head><title>{title}</title></head><body><h1>{title}</h1>{inside}</body></html>"


class Publisher:
    def __init__(self, pages):
        self.pages=pages
        self.read=[]

    def __call__(self,url,*,guard,limit,until,on_bytes,on_headers):
        while True:
            guard(url)
            self.read.append(url)
            value=self.pages.get(url,404)
            if isinstance(value,int):
                raise SourceHTTPError(value)
            if isinstance(value,tuple):
                url=value[1]
                continue
            data=value.encode()
            on_bytes(min(len(data),limit+1))
            if len(data)>limit:
                raise SourceError("Page exceeds scan byte limit")
            headers=Message()
            headers["Content-Type"]="text/html"
            on_headers(url,headers)
            return url,value


class SiteCrawlTests(unittest.TestCase):
    def setUp(self):
        state=patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"})
        state.start()
        self.addCleanup(state.stop)
        delay=patch("site_crawl.pace")
        delay.start()
        self.addCleanup(delay.stop)

    def crawl(self,publisher,seed=SHOP+"/",**opts):
        with patch("site_crawl.read_public",side_effect=publisher):
            return site_crawl.scan_site(seed,**opts)

    def test_follows_products_tables_and_policy_once_and_preserves_page_evidence(self):
        publisher=Publisher({
            SHOP+"/robots.txt":"User-agent: *\nDisallow: /internal",
            SHOP+"/":html("Daybook",'<a href="/products/olive?utm_source=x#detail">Olive notebook</a><a href="/products/olive">More</a><a href="/shipping">Shipping</a><a href="/internal">Private area</a><a href="https://other.example/sale">Other</a>'),
            SHOP+"/products/olive":html("Olive notebook",'<script type="application/ld+json">'+json.dumps(JSON_PRODUCT)+'</script><table><caption>Size</caption><tr><th>Width</th><td>12 cm</td></tr></table>'),
            SHOP+"/shipping":html("Shipping",'<p>Delivery normally takes five working days.</p>'),
        })
        scan=self.crawl(publisher)
        self.assertEqual(scan["coverage"]["pagesRead"],3)
        item=next(p for p in scan["pages"] if p["kind"]=="product")
        self.assertEqual(item["requestedUrl"],SHOP+"/products/olive")
        self.assertTrue(item["products"])
        self.assertIn("Olive notebook",json.dumps(item["products"]))
        self.assertEqual(item["tables"][0]["rows"],[["Width","12 cm"]])
        self.assertEqual(publisher.read.count(SHOP+"/products/olive"),1)
        self.assertNotIn(SHOP+"/internal",publisher.read)
        self.assertEqual(scan["coverage"]["skipCounts"]["robots"],1)
        self.assertEqual(scan["nextUrls"],[])

    def test_resume_preserves_scope_and_never_refetches_opened_pages(self):
        links="".join(f'<a href="/products/p{n}">p{n}</a>' for n in range(4))
        pages={SHOP+"/robots.txt":404,SHOP+"/":html("Four products",links)}
        pages.update({SHOP+f"/products/p{n}":html(f"Product {n}") for n in range(4)})
        first=self.crawl(Publisher(pages),max_pages=2)
        self.assertEqual(first["coverage"]["pagesRead"],2)
        self.assertEqual(first["status"],"partial")
        self.assertIn("Page limit",first["coverage"]["stopReason"])
        previous=[p["url"] for p in first["pages"]]
        resume=Publisher(pages)
        second=self.crawl(resume,frontier=[*first["nextUrls"],previous[0],"https://unrelated.example/p",SHOP+"/checkout"],
                          visited=previous,max_pages=4)
        self.assertEqual(second["coverage"]["pagesRead"],3)
        self.assertFalse(set(previous).intersection(resume.read))
        self.assertEqual(second["nextUrls"],[])
        self.assertEqual(second["coverage"]["robotsStatus"],"absent")

    def test_collection_prefers_its_product_cards_over_storewide_navigation(self):
        seed=SHOP+"/category/27"
        nav="".join(f'<a href="/product/promo-{n}">Promotion</a>' for n in range(362))
        card='<li itemscope itemtype="https://schema.org/Product"><a href="/product/promo-3">Quilt motif</a></li>'
        page=html("Quilt patterns","<nav>"+nav+"</nav><main>"+card+"</main>")
        pub=Publisher({seed:page, SHOP+"/product/promo-3":html("Quilt motif")})
        result=self.crawl(pub,seed,query="Scan the products in this category "+seed,max_pages=2)
        self.assertEqual([entry["url"] for entry in result["pages"]],[seed,SHOP+"/product/promo-3"])

    def test_follows_structured_same_shop_variant_and_omits_external_variant(self):
        seed=SHOP+"/collections/ribbons"
        item={"@context":"https://schema.org","@type":"ProductGroup","name":"Ribbons",
              "hasVariant":[{"@type":"Product","sku":"RB-S","name":"Silk","url":SHOP+"/products/rb-s"},
                            {"@type":"Product","sku":"RB-X","name":"Partner","url":"https://other.example/products/rb-x"}]}
        pub=Publisher({seed:html("Ribbons",'<script type="application/ld+json">'+json.dumps(item)+'</script>'),
                       SHOP+"/products/rb-s":html("Silk ribbon")})
        scan=self.crawl(pub,seed,max_pages=2)
        self.assertIn(SHOP+"/products/rb-s", [entry["url"] for entry in scan["pages"]])
        self.assertFalse(any("other.example" in url for url in pub.read))

    def test_redirects_never_contact_cross_origin_or_disallowed_destinations(self):
        for destination,kind in [("https://other.example/product","scope"),(SHOP+"/private","robots"),(SHOP+"/login","login")]:
            with self.subTest(destination=destination):
                publisher=Publisher({SHOP+"/robots.txt":"User-agent: AISSISTLY\nDisallow: /private",
                                     SHOP+"/":("redirect",destination), destination:html("Hidden")})
                result=self.crawl(publisher)
                self.assertEqual(result["pages"],[])
                self.assertEqual(result["skipped"][0]["kind"],kind)
                self.assertNotIn(destination,publisher.read)
                self.assertTrue(result["recovery"])

    def test_robots_group_precedence_wildcards_and_literal_query_mark(self):
        policy=site_crawl.Robots("User-agent: *\nDisallow: /\nUser-agent: AISSISTLY\nDisallow: /*draft*\n"
                                 "Allow: /draft/ok$\nDisallow: /p?hidden=*\nUser-agent: AISSISTLY\nDisallow: /member/")
        self.assertTrue(policy.allows(SHOP+"/draft/ok"))
        self.assertFalse(policy.allows(SHOP+"/draft/okay"))
        self.assertFalse(policy.allows(SHOP+"/p?hidden=yes"))
        self.assertTrue(policy.allows(SHOP+"/p_hidden=yes"))
        self.assertFalse(policy.allows(SHOP+"/member/item"))

    def test_login_http_challenge_and_failed_robots_stop(self):
        blocked=Publisher({SHOP+"/robots.txt":503,SHOP+"/":html("Should not open")})
        r=self.crawl(blocked)
        self.assertEqual(blocked.read,[SHOP+"/robots.txt"])
        self.assertEqual(r["status"],"blocked")
        self.assertTrue(r["blocked"])
        for body,kind in [(html("Sign in to continue",'<input type=password>'),"login"),(html("Verify you are human"),"challenge"),(401,"login"),(429,"access")]:
            with self.subTest(kind=kind):
                r=self.crawl(Publisher({SHOP+"/robots.txt":404,SHOP+"/":body}))
                self.assertTrue(r["blocked"])
                self.assertEqual(r["skipped"][0]["kind"],kind)
                self.assertEqual(r["loginRequired"],kind=="login")

    def test_unavailable_robots_policy_prevents_public_page_attempts(self):
        publisher=Publisher({SHOP+"/robots.txt":403,SHOP+"/":html("Should not open")})
        batch=self.crawl(publisher)
        self.assertEqual(publisher.read,[SHOP+"/robots.txt"])
        self.assertEqual(batch["coverage"]["robotsStatus"],"unavailable")
        denied,=batch["skipped"]
        self.assertEqual((denied["kind"],denied["httpStatus"],denied["purpose"]),("robots",403,"robots"))
        report=assemble({"query":SHOP,"direction":"CN_US"},batch)
        self.assertEqual(report["websiteScan"]["skipped"],[denied])
        self.assertIn("crawl policy returned HTTP 403",report["answer"])
        for page,kind in ((html("Access denied"),"challenge"), (html("Publisher home"),"robots")):
            replacement=Publisher({SHOP+"/robots.txt":page,SHOP+"/":html("Should not open")})
            batch=self.crawl(replacement)
            self.assertEqual(replacement.read,[SHOP+"/robots.txt"])
            self.assertEqual(batch["skipped"][0]["kind"],kind)

    def test_403_redirect_target_is_not_retried_and_other_links_continue(self):
        denied_url=SHOP+"/products/denied"
        allowed_url=SHOP+"/products/olive"
        publisher=Publisher({SHOP+"/robots.txt":404,
            SHOP+"/":html("Catalog",'<a href="/products/first">First</a><a href="/products/denied">Original</a>'
                                   '<a href="/products/second">Second</a><a href="/products/olive">Different product</a>'),
            SHOP+"/products/first":("redirect",denied_url),
            SHOP+"/products/second":("redirect",denied_url),
            denied_url:403,
            allowed_url:html("Olive notebook",'<script type="application/ld+json">'+json.dumps(JSON_PRODUCT)+'</script>'),
        })
        batch=self.crawl(publisher)
        self.assertEqual(publisher.read.count(denied_url),1)
        self.assertEqual(batch["status"],"partial")
        self.assertEqual(batch["pages"][-1]["url"],allowed_url)
        denied=next(row for row in batch["skipped"] if row.get("httpStatus")==403)
        self.assertEqual((denied["url"],denied["kind"],denied["purpose"]),(denied_url,"access","page"))
        report=assemble({"query":SHOP,"direction":"CN_US"},batch)
        self.assertIn("Some requests returned HTTP 403",report["answer"])
        self.assertEqual(report["websiteScan"]["products"][0]["name"],"Olive notebook")

    def test_sitemap_403_keeps_only_products_from_eligible_public_links(self):
        sitemap=SHOP+"/sitemap.xml"
        product=SHOP+"/products/olive"
        publisher=Publisher({SHOP+"/robots.txt":f"User-agent: *\nSitemap: {sitemap}",sitemap:403,
                             SHOP+"/":html("Index",'<a href="/products/olive">Olive notebook</a>'),
                             product:html("Olive notebook")})
        result=self.crawl(publisher)
        denied,=result["skipped"]
        self.assertEqual((denied["url"],denied["kind"],denied["purpose"],denied["httpStatus"]),(sitemap,"access","sitemap",403))
        self.assertEqual([row["url"] for row in result["pages"]],[SHOP+"/",product])

    def test_continuing_preserves_denial_without_reopening_blocked_link(self):
        denied=SHOP+"/products/private-offer"
        allowed=SHOP+"/products/public-offer"
        publisher=Publisher({SHOP+"/robots.txt":404,
                             SHOP+"/":html("Catalog",f'<a href="{denied}">First</a><a href="{allowed}">Second</a>'),
                             denied:403,allowed:html("Public offer",f'<a href="{denied}">Earlier offer</a>')})
        first=assemble({"query":SHOP,"direction":"CN_US"},self.crawl(publisher,max_pages=2))
        self.assertEqual(first["websiteScan"]["nextUrls"],[allowed])
        with patch("site_crawl.read_public",side_effect=publisher):
            more=analyze({"query":"Continue website scan","direction":"CN_US"},first)
        self.assertEqual(publisher.read.count(denied),1)
        self.assertEqual([page["url"] for page in more["websiteScan"]["pages"]],[SHOP+"/",allowed])
        self.assertEqual(more["websiteScan"]["skipped"][0]["httpStatus"],403)

    def test_same_merchant_paths_and_non_public_inputs(self):
        shop="https://www.ebay.com"
        entry=shop+"/str/olive"
        publisher=Publisher({shop+"/robots.txt":404,entry:html("Olive",'<a href="/str/olive/about">About</a><a href="/str/other/about">Other merchant</a><a href="/itm/123">Unscoped recommendation</a>'),
                             entry+"/about":html("Olive seller")})
        r=self.crawl(publisher,seed=entry)
        self.assertEqual({p["url"] for p in r["pages"]},{entry,entry+"/about"})
        for bad in ("file:///tmp/report","http://127.0.0.1/","http://localhost:8000/","https://user:pw@example.com/a","https://example.com/?access_token=private"):
            with self.subTest(url=bad):
                pub=Publisher({})
                self.assertEqual(self.crawl(pub,seed=bad)["status"],"blocked")
                self.assertEqual(pub.read,[])

    def test_declared_sitemap_handles_single_product_shard_and_byte_limits(self):
        pages={SHOP+"/robots.txt":f"User-agent: *\nSitemap: {SHOP}/sitemap.xml",SHOP+"/":html("Index"),
               SHOP+"/sitemap.xml":f"<sitemapindex><sitemap><loc>{SHOP}/sitemap_products.xml</loc></sitemap></sitemapindex>",
               SHOP+"/sitemap_products.xml":f"<urlset><url><loc>{SHOP}/products/seed</loc></url></urlset>",
               SHOP+"/products/seed":html("Seed packet")}
        result=self.crawl(Publisher(pages),max_pages=3)
        self.assertEqual(result["coverage"]["sitemapsRead"],2)
        self.assertEqual([p["title"] for p in result["pages"]],["Index","Seed packet"])
        pages[SHOP+"/"]="A"*5000
        limited=self.crawl(Publisher(pages),max_bytes=1024)
        self.assertLessEqual(limited["coverage"]["totalBytes"],1024)
        self.assertEqual(limited["pages"],[])

    def test_no_follow_and_time_budget(self):
        isolated=html("Summary",'<a href="/products/hidden">hidden</a>').replace("<head>",'<head><meta name="robots" content="nofollow">')
        p=Publisher({SHOP+"/robots.txt":404,SHOP+"/":isolated})
        self.assertEqual(self.crawl(p)["coverage"]["pagesRead"],1)
        self.assertNotIn(SHOP+"/products/hidden",p.read)
        def at_limit(*_):
            raise site_crawl.ScanStop("The scan reached its time budget.")
        with patch("site_crawl.pace",side_effect=at_limit):
            r=self.crawl(Publisher({}))
        self.assertEqual(r["status"],"blocked")
        self.assertIn("time",r["coverage"]["stopReason"])

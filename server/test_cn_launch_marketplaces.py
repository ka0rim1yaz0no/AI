"""China launch discovery and the separation of marketplace and brand evidence."""
import os
import unittest
from unittest.mock import patch

import cn_launch_marketplaces as markets
import research


CHECKED = "2025-04-03T04:00:00Z"
JD_RECORD = "https://item.jd.com/100012345678.html"
TMALL_RECORD = "https://detail.tmall.com/item.htm?id=123456789012"
TAOBAO_RECORD = "https://item.taobao.com/item.htm?id=678901234567"
BRAND_RECORD = "https://www.apple.com.cn/newsroom/2025/04/iphone-20-arrives/"


def brand_release(matches):
    return {
        "label": "Apple verified market release", "value": "iPhone 20 Pro", "variant": "iPhone 20 Pro",
        "releaseDate": "2025-04-01", "effectiveDate": "2025-04-01", "publicationDate": "2025-04-02",
        "country": "China", "checkedAt": CHECKED, "recordLocator": "Brand article first paragraph",
        "source": BRAND_RECORD, "recordUrl": BRAND_RECORD, "status": "sourced",
        "excerpt": "iPhone 20 Pro went on sale April 1 in mainland China.", "marketplaceMatches": matches,
    }


class ChinaLaunchMarketplaceTests(unittest.TestCase):
    def test_only_official_marketplace_domains_identify_product_records(self):
        mobile_jd = "https://item.m.jd.com/product/100012345678.html"
        for url, provider in ((JD_RECORD, "JD"), (mobile_jd, "JD"),
                              (TMALL_RECORD, "Tmall"), (TAOBAO_RECORD, "Taobao")):
            with self.subTest(url=url):
                self.assertEqual(markets.marketplace_for(url), provider)
        for url in (
            "https://[invalid",
            "https://item.jd.com.evidence.example/100012345678.html",
            "https://detail.tmall.com@store.example/item.htm?id=123456789012",
            "https://record.example/item.taobao.com/item.htm?id=678901234567",
            "https://www.jd.com/brand/131536ac3a0d97e52af5.html",
            "https://detail.tmall.com/item.htm?item=123456789012",
            "https://item.taobao.com/item.htm?id=not-a-record",
            "https://item.taobao.com/item.htm?id=123456789012&id=678901234567",
        ):
            with self.subTest(url=url):
                self.assertIsNone(markets.marketplace_for(url))

    def test_public_lookup_reopens_listing_and_reports_blocked_attempt(self):
        scope = {"from": "2025-03-21", "to": "2025-04-03"}
        hub = markets.PLATFORMS["JD"][1]
        blocked = "https://item.jd.com/100099999999.html"
        bodies = {
            hub: f'<a href="{JD_RECORD}">iPhone 20 Pro 新品首发</a>',
            JD_RECORD: '<script type="application/ld+json">{"@type":"Product","name":"Apple iPhone 20 Pro",'
                       '"brand":{"name":"Apple"},"model":"iPhone 20 Pro"}</script>',
        }

        def public_page(url, provider, policies, deadline):
            if url == blocked:
                raise markets.SourceHTTPError(403)
            return url, bodies[url]

        with patch.object(markets, "discover", return_value=["https://[invalid", blocked]), \
                patch.object(markets, "public_page", side_effect=public_page):
            listings, attempts = markets.check_platform("JD", scope, ())

        self.assertEqual([(row["title"], row["recordUrl"]) for row in listings], [("Apple iPhone 20 Pro", JD_RECORD)])
        failure = next(row for row in attempts if row["url"] == blocked)
        self.assertEqual((failure["status"], failure["httpStatus"]), ("blocked", 403))
        self.assertTrue(failure["checkedAt"])

    def test_attach_exact_listing_only_and_never_promote_unverified_candidate(self):
        scope = {"from": "2025-03-21", "to": "2025-04-03", "timezone": "Asia/Shanghai"}
        exact = {"marketplace": "JD", "title": "Apple iPhone 20 Pro 大陆版", "recordUrl": JD_RECORD, "checkedAt": CHECKED}
        other = {"marketplace": "Tmall", "title": "Apple iPhone 20 Pro Max", "recordUrl": TMALL_RECORD, "checkedAt": CHECKED}
        accessory = {"marketplace": "Taobao", "title": "iPhone 20 Pro case", "recordUrl": TAOBAO_RECORD, "checkedAt": CHECKED}
        listings = {entry["marketplace"]: entry for entry in [exact, other, accessory]}
        original = brand_release([])
        with patch.object(markets, "check_platform", side_effect=lambda name, *_: ([listings[name]], [])), \
                patch.object(markets.releases, "verify_listing_launches", return_value=[]) as verify:
            rows, _ = markets.lookup(scope, brand_records=[original])

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["marketplaceMatches"], [exact])
        self.assertEqual(rows[0]["releaseDate"], original["releaseDate"])
        self.assertFalse(original["marketplaceMatches"], "Attaching listings should preserve the original record")
        attempted, market, through, _ = verify.call_args.args
        self.assertIn(other, attempted)
        self.assertEqual((market, through, verify.call_args.kwargs["start_day"]), ("China", "2025-04-03", "2025-03-21"))

    def test_catalog_entry_remains_distinct_when_detail_page_is_blocked(self):
        scope = {"from":"2025-03-21", "to":"2025-04-03", "timezone":"Asia/Shanghai", "marketplaces":["JD"]}
        hub = markets.PLATFORMS["JD"][1]
        original = brand_release([])

        def public_page(url, provider, policies, deadline):
            if url == JD_RECORD:
                raise markets.SourceHTTPError(403)
            return url, f'<a href="{JD_RECORD}">iPhone 20 Pro</a>'

        with patch.object(markets,"discover",return_value=[]),patch.object(markets,"public_page",side_effect=public_page):
            rows, attempts = markets.lookup(scope,brand_records=[original])

        self.assertFalse(rows[0]["marketplaceMatches"])
        catalog = rows[0]["marketplaceCatalogMatches"][0]
        self.assertEqual((catalog["recordUrl"],catalog["itemUrl"]),(hub,JD_RECORD))
        self.assertTrue(any(check.get("httpStatus")==403 for check in attempts))

    def test_tradelane_checks_marketplaces_without_using_listing_date_for_brand_launch(self):
        matches = [
            {"marketplace": "JD", "title": "iPhone 20 Pro", "recordUrl": JD_RECORD, "checkedAt": CHECKED},
            {"marketplace": "Tmall", "title": "iPhone 20 Pro", "recordUrl": TMALL_RECORD, "checkedAt": CHECKED},
        ]
        blocked = {"publisher": "Taobao", "url": TAOBAO_RECORD, "status": "unavailable",
                   "checkedAt": CHECKED, "reason": "HTTP 403"}
        payload = {"query": "List product releases across different categories in China in the past 14 days as of 2025-04-03.",
                   "direction": "CN_US", "_tradelaneLiveRecords": True}
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}), patch.object(research, "discover", return_value=[]), \
                patch.object(research.releases, "lookup", return_value=([], [])), \
                patch("cn_huawei_launches.lookup", return_value=([], [])), \
                patch("cn_brand_social_launches.lookup", return_value=([], [])), \
                patch.object(markets, "lookup", return_value=([brand_release(matches)], [blocked])) as lookup:
            report = research.launch_report(payload)

        scope = lookup.call_args.args[0]
        self.assertEqual((scope["targetMarket"], scope["from"], scope["to"]), ("China", "2025-03-21", "2025-04-03"))
        launch = report["launchResearch"]
        self.assertEqual(launch["verifiedProductCount"], 1)
        verified = launch["records"][0]
        self.assertEqual((verified["recordUrl"], verified["releaseDate"]), (BRAND_RECORD, "2025-04-01"))
        self.assertEqual(verified["marketplaceMatches"], matches)
        self.assertIn(blocked, launch["attempts"])
        self.assertIn(blocked, launch["marketplaceAttempts"])
        self.assertEqual(report["productCandidates"][0]["date"], "2025-04-01")


if __name__ == "__main__":
    unittest.main()

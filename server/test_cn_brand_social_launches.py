import json
import unittest
from datetime import datetime

from cn_brand_social_launches import CN, ISSUERS, candidates, from_post


SCOPE = {"from": "2026-11-26", "to": "2026-12-09", "targetMarket": "China"}
NOW = datetime(2026, 12, 9, 8, 0, tzinfo=CN)
POST = "https://www.sina.cn/news/detail/1234567890123456.html"


def record(issuer, text, date="2026-12-01 12:00", uid=None, certification=None, location="北京"):
    _, publisher_uid, account, verification, _ = issuer
    data = {"@graph": [{"@type": "NewsArticle", "url": POST, "datePublished": date,
                        "author": {"name": account, "url": "https://weibo.com/u/" + (uid or publisher_uid)}}]}
    return (f'<script type="application/ld+json">{json.dumps(data)}</script>'
            f'<div class="user-meta">微博认证：{certification or verification}</div>'
            f'<article class="article-content"><p>{text}</p><div class="publish-info">发布于 {location}</div></article>')


class ChinaBrandSocialLaunchesTest(unittest.TestCase):
    def test_same_day_on_sale_reports_the_exact_product_and_source(self):
        xiaomi = next(issuer for issuer in ISSUERS if issuer[0] == "Xiaomi")
        html = record(xiaomi, "#米家漫反射吊灯# 今日正式开售！")
        rows = from_post(html, POST, xiaomi, SCOPE, NOW)
        self.assertEqual([(row["value"], row["releaseDate"], row["launchBasis"], row["category"], row["recordUrl"]) for row in rows],
                         [("米家漫反射吊灯", "2026-12-01", "brand-reported-on-sale", "lighting", POST)])

    def test_passed_brand_schedule_preserves_exact_time_and_evidence_limit(self):
        toy = ISSUERS[0]
        html = record(toy, "❄Q宝冬日暖宝宝系列毛绒挂件盲盒<br>⏰12.1 20:00 正式开售")
        self.assertEqual(from_post(html, POST, toy, SCOPE, datetime(2026, 12, 1, 19, 59, tzinfo=CN)), [])
        rows = from_post(html, POST, toy, SCOPE, NOW)
        self.assertEqual([(row["releaseDate"], row["launchAt"], row["launchBasis"]) for row in rows],
                         [("2026-12-01", "2026-12-01T20:00:00+08:00", "brand-announced-date")])

    def test_profile_links_are_discovery_only(self):
        body = ('<a class="post-link" href="/news/detail/1234567890123456.html"><div class="time">2026-12-01 12:00</div>'
                '<div class="post-text">FUGA EX4 今日正式开售</div></a>')
        self.assertEqual(candidates(body, "12345", SCOPE), [POST])
        self.assertEqual(candidates(body.replace('/news/detail/', 'https://example.com/news/detail/'), "12345", SCOPE), [])

    def test_wrong_issuer_market_category_preorder_restock_and_old_dates_are_excluded(self):
        toy = ISSUERS[0]
        name = "Q宝冬日暖宝宝系列毛绒挂件盲盒"
        sale = f"{name}<br>2026年12月1日 正式开售"
        for html in (record(toy, sale, uid="1234567890"), record(toy, sale, certification="热心网友"),
                     record(toy, sale, location="香港"), record(toy, f"{name}<br>今日正式开售（现已补货）"),
                     record(toy, f"{name}<br>12月5日开始预售"), record(toy, sale.replace("12月1日", "11月25日"))):
            with self.subTest(html=html):
                self.assertFalse(from_post(html, POST, toy, SCOPE, NOW))
        self.assertFalse(from_post(record(toy, sale), POST, toy, {**SCOPE, "categories": ["lighting"]}, NOW))


if __name__ == "__main__":
    unittest.main()

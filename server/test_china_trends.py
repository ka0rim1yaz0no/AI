import os
import time
import unittest
from unittest.mock import patch

import china_trends as trends
from evidence import annotate_report
from sources import SourceError


QUERY = "give me the number 1 trending smartphone in china"


def row(rank="1",name="测试机 A（移动版）",link="//detail.zol.com.cn/cell_phone/index12345.shtml"):
    return f"""<div class="rank-list__item clearfix"><div class="rank__number number-n{rank}"><i></i></div>
    <div class="rank__pic"><a href="/ad">Promo elsewhere</a></div>
    <div class="rank__name"><a href="{link}"><b>{name}</b></a></div><span style="width: 100%"></span></div>"""


def chart(category="手机",metric="上升最快",rows=None,period=""):
    heading = metric+"的"+category+"排行榜"
    return f"""<title>【2026{heading}】-ZOL</title><div class="section__head">其他榜单 统计区间：近10天</div>
    <aside><div class="rank__name"><a href="/nav">Advertised device</a></div></aside>
    <div class="section__head"><h3>{heading}</h3>数据来源：ZDC {period}</div>
    <div class="rank-list">{rows if rows is not None else row()}</div>"""


def payload(q):
    return {"query":q,"direction":"CN_US"}


class ChinaTrends(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(trends,"now",return_value="2026-12-07T16:42:00+00:00"))
        trends.CACHE.clear()
        self.addCleanup(trends.CACHE.clear)

    def test_exact_first_row_links_and_evidence(self):
        url = trends.chart_url("smartphone","rising")
        html = chart(rows=row("2","Wrong model")+row(),period="统计时间：2026-12-01 至 2026-12-08")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",return_value=(url,html)) as transport:
            report = annotate_report(trends.analyze(payload(QUERY)))
        transport.assert_called_once_with(url)
        self.assertIn("ranks No. 1",report["answer"])
        self.assertIn("测试机 A（移动版）",report["answer"])
        record = report["chinaTrend"]
        self.assertEqual(record["rank"],1)
        self.assertEqual(record["periodEnd"],"2026-12-08")
        self.assertNotIn("100%",str(report))
        self.assertEqual(report["sources"][1]["url"],"https://detail.zol.com.cn/cell_phone/index12345.shtml")
        evidence = report["sections"][0]["items"][0]["evidence"]
        self.assertEqual((evidence["kind"],evidence["recordUrl"],evidence["country"]),("record",url,"China"))
        self.assertIn("测试机",evidence["recordLocator"])

    def test_rank_one_and_product_identity_are_both_required(self):
        for rows in [row("2"), row("1")+row("1","Conflicting first"), row(link="//other.test/cell_phone/index12345.shtml"),
                     row(link="//detail.zol.com.cn/cell_phone/index12345.shtml?ad=abc"),row(link="//detail.zol.com.cn/notebook/index12345.shtml")]:
            with self.subTest(rows=rows),self.assertRaises(ValueError):
                trends.extract(chart(rows=rows),"smartphone","rising")
        with self.assertRaises(ValueError):
            trends.extract(chart(metric="热门"),"smartphone","rising")

    def test_scope_metric_and_window_are_separate(self):
        for q in ["top-selling product in China","number 1 trending toy in China","China's top gaming laptop",
                  "top trending smartphones on JD.com in China","top China smartphone last month",
                  "中国全国销量第一的产品是什么？","中国排名第一的手机壳是什么？","top 10 trending products in China"]:
            with self.subTest(q=q),patch.object(trends,"public",side_effect=AssertionError("unrelated chart fetched")):
                self.assertNotIn("chinaTrend",trends.analyze(payload(q)) or {})
        self.assertFalse(trends.matches("What is the top import duty in China?"))
        self.assertIsNone(trends.analyze(payload("Bluetooth speaker")))
        self.assertEqual(trends.extract(chart(period="统计周期：2026-10-01 至 2026-10-30"),"smartphone","rising")["period"],"2026-10-01 至 2026-10-30")

    def test_chinese_category_and_followup(self):
        q = "中国目前最受欢迎的耳机是什么？"
        record = chart("耳机","热门",row(link="//detail.zol.com.cn/microphone/index999.shtml"),period="统计周期：2026-12-01 至 2026-12-08")
        url = trends.chart_url("headphone","popular")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",return_value=(url,record)) as fetch:
            report=trends.analyze(payload(q))
        fetch.assert_called_once_with(url)
        self.assertEqual(report["chinaTrend"]["metric"],"popular")
        self.assertIn("耳机",report["answer"])
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",side_effect=SourceError()) as fetch:
            report = trends.analyze(payload("What about laptops?"),report)
        self.assertEqual(fetch.call_args_list[0].args[0],trends.chart_url("laptop","rising"))
        self.assertNotIn("chinaTrend",report)

    def test_keeps_existing_focus_and_marketplace_routes(self):
        with patch.object(trends,"public",side_effect=AssertionError("unexpected lookup")):
            for q in ["What is trending in China?", "What is the number one trending product in China on eBay?",
                      "Most popular products in China at example.org/shop", "最新中国供应商的热门商品"]:
                self.assertIsNone(trends.analyze(payload(q)))
            self.assertIsNone(trends.analyze({**payload(QUERY),"marketFocus":"buyers"}))
        for q in ["Which product is trending among Chinese buyers right now?", "Name the top trending product to import from China."]:
            self.assertTrue(trends.matches(q))
            self.assertIsNone(trends.requested_category(trends.normalized(q),None))

    def test_fallback_popularity_does_not_claim_price_growth_or_rising_rank(self):
        url=trends.chart_url("smartphone","popular")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",side_effect=[SourceError(),(url,chart(metric="热门",period="统计时间：2026-12-01 至 2026-12-08"))]):
            report=trends.analyze(payload(QUERY))
        self.assertEqual(report["chinaTrend"]["metric"],"popular")
        self.assertIn("current popularity",report["answer"])
        self.assertIn("fastest-rising chart was unavailable",report["answer"])

    def test_bounded_last_observation_and_no_invented_name_when_expired(self):
        url=trends.chart_url("smartphone","rising")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",return_value=(url,chart(period="统计时间：2026-12-01 至 2026-12-08"))):
            report=trends.analyze(payload(QUERY))
        saved=report["chinaTrend"]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}),patch.object(trends,"public",side_effect=AssertionError()):
            trends.CACHE[url]=time.monotonic()-1000,saved
            fallback=trends.analyze(payload(QUERY))
            self.assertEqual(fallback["pendingChart"]["checkedAt"],saved["checkedAt"])
            self.assertNotIn(saved["product"],fallback["answer"])
            trends.CACHE[url]=time.monotonic()-trends.MAX_STALE-100,saved
            self.assertNotIn("chinaTrend",trends.analyze(payload(QUERY)))

    def test_capture_date_does_not_make_old_or_future_periods_current(self):
        url=trends.chart_url("smartphone","rising")
        for period,status in [("","unknown"),("2020-01-01 至 2020-02-01","historical"),("2099年1月1日 至 2099年1月7日","future"),
                              ("2026-09-07 至 2026-08-07","conflicting")]:
            with self.subTest(period=period),patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(trends,"public",return_value=(url,chart(period="统计时间："+period))):
                report=annotate_report(trends.analyze({**payload(QUERY),"_freshSources":True}))
                self.assertIn("No. 1 remains unverified",report["answer"])
                self.assertEqual(report["pendingChart"]["measurementStatus"],status)
                self.assertEqual(report["sections"],[])
                self.assertNotIn("测试机",report["answer"])


if __name__ == "__main__":
    unittest.main()

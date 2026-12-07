import json
import unittest
from unittest.mock import patch

import cn_market_charts as charts


STAMP="2026-07-16T17:05:00+00:00"
ITEM='<li><h2 class="name"><a href="/125430.htm">River Cities</a></h2><div class="num red">01</div></li>'
BOOKS='<div class="bookTopTit"><h2>畅销榜TOP1000</h2>本榜单为零售图书销售排行，不含淘书团产品</div><div class="timeItem"><li class="cur">近24小时</li></div><div class="discountItem"><li class="cur">全部折扣</li></div><div class="bookList"><ul>'+ITEM+'</ul></div>'
PEN='百色速写笔（蓝色）'
WX='<div class="bread"><a class="bread-item">文轩网</a><a class="bread-item">图书榜</a><a class="bread-item">文创</a></div><div class="rank-top-nav"><p class="title">图书畅销榜 <span>TOP100</span></p><ul class="rank-top-nav-list"><li class="active"><a href="//www.winxuan.com/front/ranklist/category/90120">文创</a></li></ul></div><div class="right-column"><div class="rank-item"><span class="rank-num">1</span><p class="book-title"><a href="//item.winxuan.com/14567890">'+PEN+'</a></p></div></div>'
PAID={"feed":{"id":charts.APPLE_URL,"title":"付费 App 排行","country":"cn","author":{"name":"Apple"},"updated":"Thu, 16 Jul 2026 16:05:00 +0000","results":[{"id":"567890","kind":"apps","name":"Night Maps","url":"https://apps.apple.com/cn/app/night-maps/id567890","releaseDate":"2016-03-01"}]}}


def spec(key):
    return next(item for item in charts.CHARTS if item["id"]==key)


class ChinaCommerceChartTests(unittest.TestCase):
    def test_retail_sales_window_and_first_row_exclude_sidebar_and_reviews(self):
        chart=spec("bookschina-books-24h")
        body='<aside>'+ITEM.replace("River Cities","Sponsored book")+'</aside>'+BOOKS
        with patch.object(charts,"read_public",return_value=(chart["url"],body)),patch.object(charts,"now",return_value=STAMP):
            row=charts.fetch_chart(chart)
        self.assertEqual((row["rank"],row["product"],row["period"],row["productUrl"]),(1,"River Cities","last 24 hours","https://www.bookschina.com/125430.htm"))
        self.assertEqual((row["country"],row["checkedAt"],row["chartUrl"]),("China",STAMP,chart["url"]))
        self.assertIn(".num = 01",row["recordLocator"])
        self.assertNotIn("periodEnd",row);self.assertNotIn("observationDate",row)

    def test_ambiguous_or_incorrect_store_period_and_off_domain_cannot_supply_rank(self):
        chart=spec("bookschina-books-24h")
        for body in (BOOKS.replace("近24小时","近1月"),BOOKS.replace("全部折扣","5折以下"),BOOKS.replace(ITEM,ITEM+ITEM),BOOKS.replace(">01<",">02<"),
                     BOOKS.replace("/125430.htm","https://example.org/125430.htm"),BOOKS.replace("零售图书销售排行","促销商品")):
            with self.subTest(body=body),self.assertRaises(ValueError):charts.books_china(chart,body)

    def test_winxuan_scopes_selected_category_and_retains_undated_position(self):
        chart=spec("winxuan-cultural-goods")
        row=charts.winxuan(chart,WX)
        self.assertEqual((row["product"],row["productUrl"]),(PEN,"https://item.winxuan.com/14567890"))
        self.assertIsNone(row["period"]);self.assertIn("文创",row["chartTitle"])
        self.assertNotIn("observationDate",row)
        for body in (WX.replace("文创</a>","童书</a>",1),WX.replace("rank-num","sponsored"),WX.replace("90120","10000"),
                     WX.replace("item.winxuan.com","winxuan.com.unrelated.org")):
            with self.subTest(body=body),self.assertRaises(ValueError):charts.winxuan(chart,body)

    def test_apple_china_chart_date_uses_shanghai_and_is_distinct_from_app_release(self):
        row=charts.apple(spec("apple-cn-paid-apps"),json.dumps(PAID),STAMP)
        self.assertEqual((row["product"],row["publicationDate"],row["publisherUpdatedAt"]),("Night Maps","2026-07-17","2026-07-16T16:05:00+00:00"))
        self.assertIsNone(row["period"])
        self.assertNotIn("observationDate",row)
        self.assertIn("results[0]",row["recordLocator"])
        self.assertIn("digital",row["limitation"])

    def test_apple_chart_declines_wrong_store_kind_identity_future_and_date_omission(self):
        good=json.dumps(PAID)
        for body in (good.replace('"cn"','"us"'),good.replace('/cn/app/','/hk/app/'),good.replace("id567890","id1999"),
                     good.replace('"kind": "apps"','"kind":"songs"'),good.replace("2026 16:05:00","2027 16:05:00"),good.replace("Thu, 16 Jul 2026 16:05:00 +0000","n/a")):
            with self.subTest(body=body),self.assertRaises(ValueError):charts.apple(spec("apple-cn-paid-apps"),body,STAMP)

    def test_fetch_contract_uses_catalog_only_restricts_redirect_and_exposes_source_failure(self):
        chart=spec("bookschina-books-24h")
        def wrong_chart(url,**kwargs):
            self.assertEqual(url,chart["url"]);self.assertLessEqual(kwargs["limit"],900_000)
            kwargs["guard"]("https://www.bookschina.com/login")
        with patch.object(charts,"read_public",side_effect=wrong_chart),self.assertRaises(charts.SourceError):
            charts.fetch_chart({**chart,"url":"https://example.org/"})
        with self.assertRaises(ValueError):charts.fetch_chart({"id":"missing"})

    def test_china_feed_tolerates_minor_clock_skew_inside_same_local_date(self):
        row=charts.apple(spec("apple-cn-paid-apps"),json.dumps(PAID),"2026-07-16T16:04:57Z")
        self.assertEqual(row["publicationDate"],"2026-07-17")
        with self.assertRaises(ValueError):
            charts.apple(spec("apple-cn-paid-apps"),json.dumps(PAID).replace("16:05:00","16:00:01"),"2026-07-16T15:59:59Z")


if __name__=="__main__":
    unittest.main()

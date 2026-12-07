"""Source-shape fixtures with invented product names, SKUs, prices and board sightings."""
import json
from concurrent.futures import Future,ThreadPoolExecutor
import threading
import unittest
from unittest.mock import patch

import cn_retail_charts as charts
from sources import SourceError


def get_chart(key):
    return next(s for s in charts.CHARTS if s["id"]==key)


def jd_page(spec, *, amount=1, sku="100012345678", visible="Fern test pool chair", advertised=False, extra=(), title=None):
    name="Fern test pool chair"
    label=title or spec["categoryLabel"]
    row={"rankNum":amount,"itemId":sku,"rankId":spec["boardId"],"rankType":spec["boardType"],
         "title":name,"advertiseFlag":advertised}
    card={"rankId":spec["boardId"],"rankType":spec["boardType"],"rankChannelTitle":label,"itemList":[row,*extra]}
    data={"activityData":{"floorList":[{"providerData":{"feedsList":[card]}}]}}
    return (f'<title>京东排行榜</title><div class="cross-rank-card-item"><div class="goods-title">{label}</div>'
            f'<div class="goods-item"><div class="info-bottom-title"><div class="info-title">{visible}</div></div>'
            '<div class="top-icon top-icon-1"></div></div></div><script data-type="react_data">'
            'window.__react_data__ = '+json.dumps(data,ensure_ascii=False)+';</script>')


def deal_page(window="12小时", badge="排行榜第1名", url="/p/11223344/", name="Pine bath towel set"):
    return ('<title>购买参考 · 什么值得买</title><section class="ranking-section"><img alt="好价热榜">'
            f'<span>{window}</span><article class="ranking-card ranking-card--goods"><article>'
            f'<a href="{url}"><img alt="{name}"></a><h3><a href="{url}">{name}</a></h3><span>京东</span>'
            f'</article><span class="ranking-badge"><img alt="{badge}"></span></article></section>')

def coupon_page(counts=("2500","1950","120")):
    def tile(i,quantity):
        return (f'<li class="goods-block topsell"><p class="salesnum">2小时热销 <b>{quantity}</b></p>'
                f'<a class="goods-title" href="/item/tb/7700{i}" title="Test item {i}">Test item {i}</a>'
                '<div class="goods-sale">销量80万+</div><a class="goods-rank">莓果｜热销第2名</a>'
                '<i class="tag-tmall" title="天猫"></i><a class="shopname" title="Example Shop">Example Shop</a></li>')
    return ('<title>实时销量榜</title><a class="type-item active" href="/rank/realtime">'
            '<p class="tit">实时销量榜</p><p class="des">近两小时热卖的商品</p></a>'
            '<a class="item active" href="?cid=3">美妆</a><div class="datalist-box"><ul class="data-list">'
            +''.join(tile(i,v) for i,v in enumerate(counts))+'</ul></div>')


class RetailChartTests(unittest.TestCase):
    def setUp(self):
        self.jd=get_chart("jd-pool-loungers")

    def test_original_chart_matches_explicit_first_rank_sku_and_name(self):
        with patch.object(charts,"read_chart",return_value=jd_page(self.jd)):
            r=charts.fetch_chart(self.jd)
        self.assertEqual((r["product"],r["sku"],r["rank"],r["metricType"]),("Fern test pool chair","100012345678",1,"sales"))
        self.assertEqual(r["chartUrl"],charts.JD_URL)
        self.assertIn(".itemList[0].rankNum=1",r["recordLocator"])
        self.assertIsNone(r["period"])
        self.assertFalse(r.get("observationDate") or r.get("periodEnd"))

    def test_wrong_category_wrong_sku_injected_ad_and_name_disagreement(self):
        for options in ({"sku":"not-a-sku"},{"visible":"Sponsored other item"},{"amount":2},{"advertised":True},{"title":"装饰挂牌复购榜"}):
            with self.subTest(options=options),self.assertRaises((ValueError,SourceError)):
                charts.jd_record(self.jd,jd_page(self.jd,**options))

    def test_rank_one_ambiguity_and_refusal_to_use_a_js_only_source(self):
        duplicate={"rankNum":1,"rankId":self.jd["boardId"],"rankType":self.jd["boardType"],
                   "itemId":"100023456789","title":"Other model","advertiseFlag":False}
        for page in (jd_page(self.jd,extra=[duplicate]),"<title>请登录</title>"):
            with self.assertRaises((ValueError,SourceError)):
                charts.jd_record(self.jd,page)

    def test_review_and_repeat_purchase_metrics_stay_distinct_from_sales(self):
        for k in ("jd-shopping-baskets","jd-bed-benches"):
            spec=get_chart(k)
            with patch.object(charts,"read_chart",return_value=jd_page(spec)):
                row=charts.fetch_chart(spec)
            self.assertNotEqual(row["metricType"],"sales")
            self.assertNotIn("sales rank",row["metric"].lower())

    def test_selected_deal_and_rolling_window_based_on_publisher(self):
        r=charts.smzdm_record(deal_page())
        self.assertEqual((r["product"],r["retailer"],r["period"],r["rollingHours"]),("Pine bath towel set","京东","12 hours",12))
        self.assertEqual(r["productUrl"],"https://www.smzdm.com/p/11223344/")
        self.assertFalse(r.get("periodEnd") or r.get("observationDate"))

    def test_do_not_read_different_windows_wrong_ranks_links_or_other_sections(self):
        for page in (deal_page("30天"),deal_page(badge="排行榜第2名"),deal_page(url="https://outside.example/p/11223344/"),
                     deal_page().replace("好价热榜","文章热榜"),deal_page().replace("<span>12小时</span>","<span>12小时</span><span>24小时</span>")):
            with self.assertRaises((ValueError,SourceError)):
                charts.smzdm_record(page)

    def test_simultaneous_jd_categories_share_a_read_then_later_recheck_reopens(self):
        started=threading.Event()
        joined=threading.Event()
        class JoiningFuture(Future):
            def result(self,timeout=None):
                joined.set()
                return super().result(timeout)
        def source(url):
            started.set()
            self.assertTrue(joined.wait(1))
            return "same public document"
        with patch.object(charts,"Future",JoiningFuture),patch.object(charts,"read_chart",side_effect=source) as read:
            with ThreadPoolExecutor(2) as pool:
                first=pool.submit(charts.read_jd_hub)
                self.assertTrue(started.wait(1))
                second=pool.submit(charts.read_jd_hub)
                self.assertEqual(first.result(2),second.result(2))
            self.assertEqual(read.call_count,1)
            self.assertEqual(charts.read_jd_hub(),"same public document")
            self.assertEqual(read.call_count,2)

    def test_offer_publication_stays_separate_and_requires_same_deal_identity(self):
        r=charts.smzdm_record(deal_page())
        content=(f'<link rel="canonical" href="{r["productUrl"]}"><h1>{r["product"]}</h1>'
                 '<meta property="article:published_time" content="2024-05-10T10:21:12+08:00">')
        self.assertEqual(charts.deal_publication(r,content),"2024-05-10T10:21:12+08:00")
        self.assertEqual(charts.deal_date_evidence(r,content)[1],'meta[property="article:published_time"]@content')
        self.assertIsNone(charts.deal_publication(r,content.replace("Pine bath towel set","Other deal")))
        self.assertIsNone(charts.deal_publication(r,content.replace("2024-05-10","2099-05-10")))
        self.assertIsNone(charts.deal_publication(r,content.replace("article:published_time","article:modified_time")))
        self.assertNotIn("observationDate",r)

    def test_affiliate_two_hour_counts_have_independent_scope_and_record(self):
        spec=get_chart("renrenquan-beauty-2h")
        with patch.object(charts,"read_chart",return_value=coupon_page()):
            row=charts.fetch_chart(spec)
        self.assertEqual((row["platform"],row["shop"],row["retailer"]),("RenRenQuan","Example Shop","天猫"))
        self.assertEqual((row["product"],row["rank"],row["rollingHours"]),("Test item 0",1,2))
        self.assertEqual(row["productUrl"],"https://www.rrquan.com/item/tb/77000")
        self.assertEqual(row["signalValue"],"2500")
        self.assertIn("p.salesnum > b",row["signalLocator"])
        self.assertIn("2,500 sales",row["signal"])
        self.assertFalse(row.get("periodEnd") or row.get("observationDate"))
        self.assertNotIn("80万",str(row))
        self.assertNotIn("merchantPlatforms",row)

    def test_only_catalogued_affiliate_board_gets_extended_background_read(self):
        spec=get_chart("renrenquan-beauty-2h")
        with patch.object(charts.time,"monotonic",return_value=40),patch.object(charts,"read_public",return_value=(spec["url"],coupon_page())) as read:
            charts.fetch_chart(spec)
        self.assertEqual(read.call_count,1)
        self.assertEqual(read.call_args.kwargs["until"],52)
        self.assertEqual(read.call_args.kwargs["socket_timeout"],8.5)
        with self.assertRaises(SourceError):
            read.call_args.kwargs["guard"]("https://www.rrquan.com/login")
        for url in (charts.JD_URL,charts.SMZDM_URL,charts.RRQUAN_URL+"?cid=999"):
            with self.subTest(url=url),patch.object(charts,"read_public",return_value=(url,"body")) as read:
                self.assertEqual(charts.read_chart(url,46),"body")
                self.assertNotIn("socket_timeout",read.call_args.kwargs)

    def test_dated_deal_jsonld_requires_article_and_matching_canonical_and_headline(self):
        r=charts.smzdm_record(deal_page())
        article={"@type":"Article","headline":r["product"]+" 好价爆料","datePublished":"2024-07-01T08:51+08:00",
                 "dateModified":"2024-07-01T10:35+08:00","mainEntityOfPage":{"@type":"WebPage","@id":r["productUrl"]}}
        def page(node):
            return (f'<link rel="canonical" href="{r["productUrl"]}"><h1>{r["product"]}</h1>'
                    +'<script type="application/ld+json">'+json.dumps({"@graph":[node]})+'</script>')
        published,where=charts.deal_date_evidence(r,page(article))
        self.assertEqual(published,"2024-07-01T08:51:00+08:00")
        self.assertIn("@graph[0].datePublished",where)
        for changes in ({"headline":"Some other deal"},{"@type":"Product"},{"mainEntityOfPage":{"@id":"https://other.example/"}}):
            self.assertIsNone(charts.deal_date_evidence(r,page({**article,**changes})))
        self.assertIsNone(charts.deal_date_evidence(r,page(article)+'<meta itemprop="datePublished" content="2023-03-03">'))

    def test_affiliate_chart_requires_unique_lead_and_whole_published_two_hour_field(self):
        spec=get_chart("renrenquan-beauty-2h")
        for counts in (("180","180","10"),("199","201"),("120",),("2千","1000"),("100","80万+"),("201","")):
            with self.subTest(counts=counts),self.assertRaises((ValueError,SourceError)):
                charts.rrquan_record(spec,coupon_page(counts))

    def test_ignore_other_chart_types_unverified_urls_and_inconsistent_product_title(self):
        spec=get_chart("renrenquan-beauty-2h")
        for old,new in [('近两小时','近一天'),('?cid=3','?cid=4'),('>美妆','>美食'),('/item/tb/77000','https://other.example/12345'),
                        ('title="Test item 0"','title="Different article"'),('2小时热销','总销量'),('class="salesnum"','class="goods-sale"')]:
            with self.subTest(changed=old),self.assertRaises((ValueError,SourceError)):
                charts.rrquan_record(spec,coupon_page().replace(old,new))


if __name__=="__main__":
    unittest.main()

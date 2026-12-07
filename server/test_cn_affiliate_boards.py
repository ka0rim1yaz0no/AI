"""Invented retailer records for scope, evidence, dates and request-sharing checks."""
import json
import unittest
from unittest.mock import patch

import cn_affiliate_boards as boards
import cn_retail_charts as charts
from sources import SourceError
from test_cn_retail_charts import coupon_page, get_chart


def yun_page(items,stamp="2025-06-05 16:15"):
    dataset={"updated":stamp,"tabs":[{"id":"hot2h","name":"2小时热销榜","items":items}]}
    return ('<title>京东热销榜_云方格</title><h1>京东热销榜</h1>数据更新时间 商品来自京东联盟'
            '<script type="application/json" id="jdrank-data">'+json.dumps(dataset,ensure_ascii=False)
            +'</script><script>function filter(x){return x.cat===curCat} /* jd-rank (idx+1) */</script>')


def item(n,title,category="个护美妆"):
    return {"id":f"JD_public_id_{n}","cat":category,"title":title,"sales":99999,"link":"https://union-click.jd.com/jdc?e=token"}


def solo_page(stamp="2025-06-05T16:00:00.000Z",visible="06/06 00:00",title="North farm test apples",rank=1):
    sku="jd_item_12345"
    href="https://jingfen.jd.com/detail/"+sku+".html"
    data={"rows":[{"key":sku,"target":{"platformKey":"jd-rank-24h","site":"cn","category":"rank-200005","itemKey":sku,
                                      "capturedAt":stamp},"title":title}]}
    payload=json.dumps("e:"+json.dumps(data))
    return ('<title>神州通 · 选品研发</title><h3>京东 · 24小时热销榜 联盟实时热销榜 · 24 小时</h3>'
            '<a href="/board?platform=jd-rank-24h&amp;site=cn&amp;category=rank-200005" style="border-bottom:1px solid">生鲜</a>'
            f'<span class="status-pill">快照 {visible}</span><table class="rank-table">'
            '<thead><tr><th>#</th><th>商品</th><th>价格</th><th>评分</th><th>评论数</th></tr></thead>'
            f'<tbody><tr class="row"><td>{rank:02}</td><td><a href="{href}">North farm test apples</a></td>'
            '<td>5.00</td><td>98</td><td>20000</td></tr></tbody></table>'
            '<script>self.__VINEXT_RSC_CHUNKS__.push('+payload+');</script>')


class AffiliateBoardTests(unittest.TestCase):
    def test_named_entitlement_types_and_phone_accessories_do_not_become_physical_handsets(self):
        for name in ("京东E卡100元电子卡","腾讯视频VIP季卡","手游点券直充","云盘扩容2TB年费","在线心理咨询一次","软件授权序列号 W11"):
            with self.subTest(name=name):
                self.assertFalse(boards.physical_title(name))
        phones=boards.match_terms("phones")
        self.assertTrue(boards.product_matches("北辰5G智能手机 256GB",phones))
        for name in ("北辰5G手机壳","北辰手机贴纸","智能手机充电线","MK2 phone mount"):
            with self.subTest(name=name):
                self.assertFalse(boards.product_matches(name,phones))
    def test_dated_jd_keeps_observed_platform_position_and_omits_ambiguous_units(self):
        spec=get_chart("yunfangge-jd-beauty-2h")
        page=yun_page([item(1,"上门清洗服务"),item(2,"水壶","数码家电"),item(3,"North test facial cream")])
        row=boards.yun_record(spec,page)
        self.assertEqual((row["rank"],row["sourcePosition"],row["matchedRows"]),(3,3,1))
        self.assertEqual(row["observationDate"],"2025-06-05")
        self.assertIn("items[2]",row["recordLocator"])
        self.assertNotIn("99999",str(row))
        self.assertIsNone(row["productUrl"])
        self.assertNotIn("union-click",str(row))

    def test_jd_refuses_other_chart_tab_missing_identity_or_unattributed_update(self):
        spec=get_chart("yunfangge-jd-beauty-2h")
        base=yun_page([item(0,"North test facial cream")])
        for original,changed in (("2小时热销榜","高佣榜"),("hot2h","other"),("2025-06-05","2199-06-05"),
                                ("商品来自京东联盟","其他来源"),("union-click.jd.com","jd.example"),("个护美妆","图书文娱")):
            with self.subTest(changed=original),self.assertRaises((SourceError,ValueError)):
                boards.yun_record(spec,base.replace(original,changed))

    def test_market_specific_lower_chart_position_and_same_row_badge(self):
        spec=get_chart("renrenquan-taobao-beauty-2h")
        page=coupon_page().replace('class="tag-tmall" title="天猫"','class="tag-taobao" title="淘宝"',1)
        page=page.replace('title="Test item 0">Test item 0','title="网课兑换码">网课兑换码')
        page=page.replace('class="tag-tmall" title="天猫"','class="tag-taobao" title="淘宝"',1)
        row=charts.rrquan_record(spec,page)
        self.assertEqual((row["rank"],row["retailer"],row["signalValue"],row["product"]),(2,"淘宝","1950","Test item 1"))
        self.assertIn("nth-of-type(2)",row["signalLocator"])
        self.assertIn('i[title="淘宝"]',row["retailerLocator"])
        with self.assertRaises(SourceError):
            charts.rrquan_record(spec,page.replace('class="tag-taobao" title="淘宝"','class="tag-tmall" title="淘宝"'))

    def test_keyword_requires_verbatim_named_title_and_excludes_accessory_and_wallet_card(self):
        spec=get_chart("yunfangge-jd-sports-2h")
        (narrow,reader),=charts.catalog_for_terms("fishing reels",[(spec,charts.fetch_chart)])
        rows=[item(1,"渔线轮专用保护套","运动户外"),item(2,"渔线轮购物卡","运动户外"),item(3,"Lake brand 渔线轮 R21","运动户外")]
        with patch.object(charts,"read_chart",return_value=yun_page(rows)) as opened:
            row=reader(narrow)
        self.assertEqual((row["product"],row["rank"]),("Lake brand 渔线轮 R21",3))
        self.assertTrue(narrow["skipPersistentCache"])
        self.assertNotIn("fishing",opened.call_args.args[0])
        with patch.object(charts,"read_chart",return_value=yun_page(rows[:2])),self.assertRaises(SourceError):
            reader(narrow)
        self.assertTrue(boards.product_matches("可折叠宠物航空箱 K-5",boards.match_terms("pet carriers")))
        self.assertFalse(boards.product_matches("普通旅行箱 K-5",boards.match_terms("pet carriers")))

    def test_one_source_read_per_batch_recheck_reads_again_and_no_old_failure_is_retried(self):
        s1=get_chart("renrenquan-taobao-beauty-2h")
        s2=get_chart("renrenquan-tmall-beauty-2h")
        page=coupon_page().replace('class="tag-tmall" title="天猫"','class="tag-taobao" title="淘宝"',1)
        with patch.object(charts,"read_chart",return_value=page) as opened:
            for spec in [s1,s2,s1]:
                charts.fetch_chart({**spec,"_readBatch":"test-batch-one"})
            self.assertEqual(opened.call_count,1)
            charts.fetch_chart({**s1,"_readBatch":"test-batch-two"})
            self.assertEqual(opened.call_count,2)
        with patch.object(charts,"read_chart",side_effect=SourceError("unavailable")) as blocked:
            for spec in (s1,s2):
                with self.assertRaises(SourceError):
                    charts.fetch_chart({**spec,"_readBatch":"test-unavailable-batch"})
            self.assertEqual(blocked.call_count,1)

    def test_dated_snapshot_requires_same_jd_row_and_both_publisher_clocks(self):
        spec=get_chart("shenzhoutong-jd-fresh-food-24h")
        row=boards.solo_record(spec,solo_page())
        self.assertEqual((row["rank"],row["product"],row["observationDate"]),(1,"North farm test apples","2025-06-06"))
        self.assertIn("jingfen.jd.com/detail",row["productUrl"])
        self.assertNotIn("signalValue",row)
        self.assertNotIn("20000",row["detail"])
        for kwargs in ({"visible":"06/05 00:00"},{"title":"A different apple"},{"rank":2},
                       {"stamp":"2199-06-05T16:00:00Z"},{"stamp":"2025-06-05T16:00:00"}):
            with self.subTest(kwargs=kwargs),self.assertRaises((ValueError,SourceError)):
                boards.solo_record(spec,solo_page(**kwargs))


if __name__=="__main__":
    unittest.main()

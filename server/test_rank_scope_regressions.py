"""Exercise real physical-rank extraction and output with a local publisher page."""
import json
import os
import unittest
from unittest.mock import patch

import cn_diuji_charts as publisher
import trend_roundup


class RetailScopeRegressions(unittest.TestCase):
    def rendered(self,question,title,department,tab="all"):
        checked="2026-10-10T16:20:00Z"
        listing={"k":"f"*32,"n":title,"sn":"","cat1":department,"tmall":0,"s2h":17,"ut":"2026-10-11 00:05:15"}
        record=json.dumps({"ok":True,"page":1,"size":20,"total":1,"items":[listing]},ensure_ascii=False)
        surface=(f'<title>淘宝天猫热推榜</title><button data-tab="{tab}" onclick="pickTab(this)">{publisher.TABS[tab][0]}</button>淘宝联盟'
                 "<script>const startRank=1; const rk=(i+startRank); const badge=x.deal_id?'唯品会':(x.tmall?'天猫':'淘宝');"
                 "const v=fmtSales(x.s2h); header=d.items[0].ut; const u='/api/hot-rank?type=2h';</script>")
        spec=publisher.BY_ID["diuji-taobao-"+tab+"-2h"]
        def documents(url,*args):
            self.assertIn(url,(publisher.SURFACE,spec["url"]))
            return (surface if url==publisher.SURFACE else record),checked
        with patch.object(trend_roundup,"catalog",return_value=[(spec,publisher.fetch_chart)]),patch.object(publisher,"shared_document",side_effect=documents),\
                patch.object(trend_roundup,"now",return_value=checked),patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),\
                patch.object(trend_roundup,"OBSERVATIONS",{}),patch.object(trend_roundup,"FAILURES",{}):
            report=trend_roundup.analyze({"direction":"CN_US","query":question})
        return (report or {}).get("trendRoundup",{}).get("records",[])

    def test_item_generation_and_dimensions_survive_rank_request(self):
        question="What's the top iPhone 15 on Taobao in China today?"
        self.assertFalse(self.rendered(question,"旗舰 Apple iPhone 16 Pro 智能手机 256GB","手机","digital"))
        matched=self.rendered(question,"旗舰 Apple iPhone 15 智能手机 256GB","手机","digital")
        self.assertEqual([row["rank"] for row in matched],[1])
        self.assertEqual(matched[0]["dateProof"]["day"],"2026-10-11")

    def test_asked_rank_positions_cannot_be_replaced_by_rank_one(self):
        self.assertFalse(self.rendered("What are the #2 and #3 baby products on Taobao?","婴儿奶瓶 160ml","婴童用品","baby"))

    def test_exclusion_followed_by_positive_clause_keeps_both_scopes(self):
        self.assertFalse(self.rendered("What's trending in China, exclude baby but include toys?","婴儿奶瓶 160ml","婴童用品","baby"))

    def test_foreign_city_is_a_market_not_a_merchant_title_search(self):
        self.assertFalse(self.rendered("What is trending in New York today?","New York 图案马克杯水杯","家居用品"))

    def test_accessory_cleaner_or_miniature_cannot_be_the_ranked_device(self):
        cases=(("What's the #1 gaming laptop on Taobao in China today?","游戏笔记本 Gaming laptop cooling pad 笔记本散热器","电脑硬件/显示器/电脑周边","all"),
               ("What's the top iPhone 15 on Taobao in China today?","旗舰 Apple iPhone 15 miniatures 智能手机模型玩具","手机","digital"),
               ("淘宝最热门的咖啡机是什么？","手冲咖啡机清洗液","厨房电器","all"))
        for case in cases:
            with self.subTest(case=case):self.assertFalse(self.rendered(*case))

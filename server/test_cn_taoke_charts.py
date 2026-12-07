import unittest
from unittest.mock import patch

import cn_taoke_charts as source
from sources import SourceError


def card(rank,title,count,market="天猫",extra=""):
    icon={"天猫":"ico_tmall","淘宝":"ico_taobao","天猫超市":"ico_chaoshi","":"ico_none"}[market]
    return f'''<li class="choices_list" data-id="{100+rank}">
    <div class="choices_list_title"><span>近2小时销量</span><span class="choices_list_num">{count}</span><span>件</span></div>
    <div class="goods_item_title"><a href="detail?id={100+rank}">{title}</a></div>
    <span class="goods_ico_img {icon}" data-title="{market}"></span>{extra}
    <div class="goods_ranking_index"><em>{rank}</em></div></li>'''


def page(*cards):
    return ('<title>实时销量排行榜-淘客易</title><div class="ranking_nav"><li data-id="0">'
            '<h4>实时销量榜</h4><em>近2小时销量排行榜</em></li></div><div class="itemlist">'
            +''.join(cards)+'</div>')


def spec(key):
    return next(s for s in source.CHARTS if s["id"]=="taokeyi-"+key+"-2h")


class TaoKeYiTests(unittest.TestCase):
    def test_market_positions_count_and_primary_page(self):
        doc=page(card(1,"会员卡兑换码","3000"),card(2,"酸奶 原味","1,860"),card(3,"持妆眉笔 五色","500","淘宝"))
        with patch.object(source,"shared_document",return_value=(doc,"2026-12-07T08:02:07Z")):
            row=source.fetch_chart(spec("tmall-food"))
            self.assertEqual((row["marketplace"],row["rank"],row["productUrl"]),("Tmall",2,"https://www.tky.com/goods/detail?id=102"))
            self.assertEqual((row["signalValue"],row["rollingHours"],row["checkedAt"]),("1,860",2,"2026-12-07T08:02:07Z"))
            self.assertFalse(row.get("observationDate"))
            self.assertIn('data-id="102"',row["recordLocator"])
            beauty=source.fetch_chart(spec("taobao-beauty"))
            self.assertEqual((beauty["rank"],beauty["sourceRank"],beauty["sourcePosition"]),(3,3,3))

    def test_badge_required_and_no_cross_platform_substitution(self):
        doc=page(card(1,"保湿面膜","3000",""),card(2,"补水面膜","2500","天猫",' <span class="goods_ico_img ico_taobao" data-title="淘宝"></span>'))
        for merchant in ("taobao","tmall"):
            with self.assertRaises(SourceError):
                source.record_from_page(spec(merchant+"-beauty"),doc,"test")

    def test_literally_matching_title_and_safe_rejection(self):
        doc=page(card(4,"便携智能手表","100","天猫超市"))
        boards=[(spec("tmall-all"),source.fetch_chart)]
        (lookup,_),=source.catalog_for_terms(["智能手表"],boards)
        with patch.object(source,"shared_document",return_value=(doc,"test")):
            self.assertEqual(source.fetch_chart(lookup)["product"],"便携智能手表")
            with self.assertRaises(ValueError):
                source.fetch_chart({**lookup,"matchTerms":["耳机"]})
            with self.assertRaises(SourceError):
                source.fetch_chart(source.catalog_for_terms(["空气炸锅"],boards)[0][0])

    def test_count_not_monthly_or_commission_and_link_matches_row(self):
        doc=page(card(2,"牛奶","200"))
        for wrong in [doc.replace("近2小时销量</span>","日销量</span>"),
                      doc.replace("件</span>","元</span>"),doc.replace('href="detail?id=102"','href="detail?id=333"'),
                      doc.replace("实时销量排行榜-淘客易","挑战"),page(card(2,"牛奶","220"),card(2,"纯奶","200"))]:
            with self.assertRaises((SourceError,ValueError)):
                source.record_from_page(spec("tmall-food"),wrong,"test")

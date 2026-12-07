import unittest
from datetime import date

import cn_diuji_charts as diuji
import retail_scope as retail
import trend_roundup as roundup
from cn_affiliate_boards import match_terms, product_matches
from retail_taxonomy import compatible_scope, english_item_type, title_in_family
from test_cn_diuji_charts import CHECK, OLD, body, item


class GeneralRetailTests(unittest.TestCase):
    def scope(self,text,previous=None):
        return roundup.scoped({"query":text},previous)

    def test_broad_idioms_and_exclusions_keep_the_actual_market(self):
        for text in ("What's moving off the shelves in China?", "What are people buying in China?",
                     "Which products have the highest sales on Taobao?"):
            with self.subTest(text=text):
                scope=self.scope(text)
                self.assertEqual(scope["categories"],[])
                self.assertTrue(scope["salesOnly"])
        broad=self.scope("What products are trending across categories in China today, excluding phones?")
        self.assertEqual(broad["categories"],[])
        self.assertEqual(broad["excludedCategories"],["phones"])
        self.assertTrue(retail.excluded_row({"product":"Apple iPhone Pro","category":"electronics"},["phones"]))
        self.assertFalse(retail.excluded_row({"product":"Garden pruning shears","category":"garden"},["phones"]))
        self.assertEqual(self.scope("What's trending in China today except on JD?")["platforms"],["taobao","tmall"])

    def test_department_inflection_compounds_and_followups(self):
        broad=self.scope("List trending physical products across categories in China today, with multiple products in each category where available.")
        self.assertEqual(broad["categories"],[])
        previous={"trendRoundup":{"scope":self.scope("What's trending on JD in China today?")}}
        for text,category in (("And sporting goods?","sports"),("Show me today’s household goods trends on JD in China.","household"),
                              ("Which kitchen and dining products are trending?","kitchen & dining"),
                              ("今天京东哪些体育用品卖得最快？","体育用品")):
            with self.subTest(text=text):
                scope=self.scope(text,previous)
                self.assertEqual(scope["categories"],[category])
        for q in ("prove it","show me the source","What's trending in Italy?","What is trending in Argentina?"):
            self.assertIsNone(self.scope(q,previous))

    def test_broad_search_includes_every_physical_diuji_tab(self):
        scope=self.scope("What is trending in China today?")
        charts=roundup.physical_charts(scope)
        self.assertEqual({s["boardTab"] for s,_ in charts if s["platform"]=="DiuJi"},set(diuji.TABS))
        self.assertFalse(any(s.get("digital") or s["category"]=="smartphones" for s,_ in charts))

    def test_hierarchy_requires_concrete_product_and_compatible_department(self):
        self.assertTrue(title_in_family("Garden pruning shears",("hg-12",)))
        self.assertTrue(title_in_family("女士自行车头盔",("sg",)))
        self.assertFalse(title_in_family("Apple iPhone with digital contract",("fb-2",)))
        self.assertFalse(title_in_family("dog leashes for walking",("bt",)))
        brand_moisturizer="凡士林积雪草保湿润肤补水保湿针对肌肤干燥"
        self.assertIsNone(english_item_type(brand_moisturizer,("hb-3",)))
        self.assertFalse(product_matches(brand_moisturizer,match_terms("petroleum jelly")))
        self.assertFalse(compatible_scope(match_terms(["pet supplies"]),("fb-1","fb-2")))
        board=diuji.BY_ID["diuji-taobao-all-2h"]
        self.assertTrue(diuji.matching_item(item(title="山地自行车头盔",cat1="户外/运动"),board))
        self.assertFalse(diuji.matching_item(item(title="山地自行车头盔",cat1="网游装备"),board))
        self.assertFalse(diuji.matching_item(item(title="到店服务",sn="山地自行车头盔",cat1="户外/运动"),board))

    def test_compatible_parts_do_not_become_full_products(self):
        for accessory,product in (("Wall mount for an aquarium","aquarium"),("Helmet mount for an action camera","action camera"),
                                  ("fishing reel cover","fishing reels"),("Coffee grinder cleaning brush","coffee grinder"),("除垢剂 电水壶清洗剂","electric kettle"),
                                  ("咖啡机专用收纳盒","咖啡机"),("Carry bag for a telescope","telescope")):
            self.assertFalse(product_matches(accessory,match_terms(product)),accessory)
        self.assertTrue(product_matches("Compact wall mount for an aquarium",match_terms("wall mount")))

    def test_variant_numbers_and_qualifiers_survive_routing(self):
        for query,label in (("Top iPhone 15 on JD in China today","iphone 15"),
                            ("China’s most popular AirPods 4 today","airpods 4"),
                            ("Top 5 trending 256 GB phones in China","256 gb phones"),
                            ("Best-selling red and gold balloons on Taobao","red and gold balloons")):
            with self.subTest(query=query):
                self.assertEqual(self.scope(query)["categories"],[label])

    def test_first_place_and_today_require_consistent_source_fields(self):
        row={"rank":1,"sourcePosition":6,"chartUrl":"https://example.org/chart","product":"Garden pruning shears",
             "chartTitle":"Garden tools","recordLocator":"row 6","checkedAt":"2026-12-08T00:30:00+08:00","metric":"sales"}
        self.assertFalse(roundup.valid_row(row,{"usesSourceRank":True,"url":row["chartUrl"]}))
        dated={**row,"platform":"DiuJi","observationDate":"2026-12-08","dateLocator":"row.ut",
               "rowUpdatedAt":"2026-12-07T23:59:00+08:00","chartUpdatedAt":row["checkedAt"]}
        self.assertIsNone(roundup.today_proof(dated,date(2026,12,8)))

    def test_each_listing_keeps_its_own_date_price_conditions_and_rank(self):
        board=diuji.BY_ID["diuji-taobao-food-2h"]
        products=body(item(1,title="薄荷巧克力",cat1="零食/坚果/特产",now="12.30",c="满20减5"),
                      item(2,title="榛果巧克力",cat1="零食/坚果/特产",ut=OLD,now="11.00",c=""),
                      item(3,title="燕麦饼干",cat1="零食/坚果/特产",now="8.50",c="直降1元"))
        base={**board,**diuji.extract(board,products,CHECK,price_fields=True)}
        observations=[r for _,r in roundup.chart_items([base],[(board,None)]) if roundup.today_proof(r,date(2026,10,11))]
        self.assertEqual([(r["rank"],r["product"],r["displayPrice"]) for r in observations],
                         [(1,"薄荷巧克力","¥12.30"),(3,"燕麦饼干","¥8.50")])
        self.assertEqual(observations[1]["offerCondition"],"直降1元")
        self.assertIn("items[2].now",observations[1]["priceLocator"])
        self.assertNotIn("displayPrice",diuji.extract(board,products,CHECK))
        self.assertEqual(len({r["id"] for r in observations}),2)

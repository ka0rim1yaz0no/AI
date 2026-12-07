import os
import unittest
from unittest.mock import patch

from cn_market_charts import ChartPage
import ebay_bestsellers as eb
from sources import SourceError, SourceHTTPError


NAME,PATH,_=eb.CATEGORIES[0]
URL=eb.ORIGIN+"/t/"+PATH
BROWSE=eb.ORIGIN+"/b/"+PATH
TITLE="ACME 41 Industrial Sewing Machine"


def card(n=1,title=TITLE,product="https://www.ebay.com/p/123456789",badge=None):
    return f'''<article class="x-card"><a href="{product}">
      <div class="x-card_label"><span aria-hidden="true">{n}</span><span class="clipped">Rank {badge or n}</span></div>
      <div class="x-card_details-title">{title}</div>
      <span>500 sold</span><span>(105 reviews)</span><span>$21 New</span></a></article>'''


def chart(items,heading=NAME,url=URL,pivot="Bestselling"):
    return ChartPage(f'<h1>Best selling products: Best {heading}</h1><a href="{url}">{pivot}</a>'+
                     '<div class="x-prp-top-products_grid">'+items+'</div>').root


class PublishedBestsellers(unittest.TestCase):
    def test_real_question_and_contextual_narrowing(self):
        broad=eb.category_scope("check ebay the top 1 best seller when it comes to machine")
        self.assertEqual(broad["scopeKind"],"broad-machinery")
        self.assertIn("Washing Machines",broad["categories"])
        self.assertIn("CNC Metalworking Machining Centers & Milling Machines",broad["categories"])
        self.assertEqual(eb.category_scope("What about espresso machines specifically?")["categories"],["Espresso & Cappuccino Machines"])
        self.assertEqual(eb.category_scope("eBay上销量最高的缝纫机是什么")["categories"],[NAME])
        self.assertEqual(eb.category_scope("rank #2 in Espresso & Cappuccino Machines")["requestedRank"],2)
        self.assertEqual(eb.category_scope("rank #2 in Espresso & Cappuccino Machines")["categories"],["Espresso & Cappuccino Machines"])
        self.assertEqual(eb.category_scope("top selling smartphones on ebay")["categories"],["Cell Phones & Smartphones"])
        self.assertEqual(eb.category_scope("top products on eBay today")["scopeKind"],"broad")
        for question in ("best selling camping espresso machine in eBay","sewing machines under $100","pet carrier embroidery machines",
                         "machinery in China on eBay","UK sewing machines","most sold Samsung smartphones"):
            with self.subTest(question=question):self.assertEqual(eb.category_scope(question)["scopeKind"],"unresolved")
        url="https://www.ebay.com/t/Pottery-Wheels/99999/bn_1234567"
        self.assertEqual(eb.category_scope("check "+url)["categories"],["Pottery Wheels"])
        for bad in (url+"/tr",url+"?brand=ABC",url.replace(".com/",".co.uk/")):
            self.assertEqual(eb.category_scope("check",bad)["scopeKind"],"unresolved")

    def test_real_rank_and_title_are_linked_on_exact_category(self):
        r=eb.numbered(chart(card()),URL,NAME)
        self.assertEqual((r["product"],r["rank"],r["position"],r["rankType"]),(TITLE,1,1,"publisher-rank"))
        self.assertEqual(r["productUrl"],"https://www.ebay.com/p/123456789")
        self.assertIsNone(r["period"]);self.assertIsNone(r["salesCount"])
        self.assertNotIn("price",r)
        self.assertIn("Rank 1",r["recordLocator"])
        second=eb.numbered(chart(card()+card(2,"ACME 20 Sewing Machine","https://www.ebay.com/p/234567891")),URL,NAME,2)
        self.assertEqual((second["rank"],second["position"],second["product"]),(2,2,"ACME 20 Sewing Machine"))

    def test_industrial_qualifier_survives_and_other_categories_do_not_receive_machine_results(self):
        for q in ("best selling industrial machines on eBay","industrial machinery","eBay上最畅销的工业设备"):
            with self.subTest(q=q):
                scope=eb.category_scope(q)
                self.assertEqual(scope["scopeKind"],"broad-machinery")
                self.assertEqual(set(scope["categories"]),{"CNC Metalworking Machining Centers & Milling Machines","Commercial Laser Engraving Machines","Industrial Sewing Machines"})
        for q in ("industrial sewing machines","commercial sewing machine","工业缝纫机"):
            self.assertEqual(eb.category_scope(q)["categories"],["Industrial Sewing Machines"])
        self.assertEqual(eb.category_scope("top gym machines")["categories"],["Rowing Machines"])
        for q,c in (("headphones","Headphones"),("which fishing reels sell the most on eBay","Fishing Reels"),("consumer electronics","Consumer Electronics")):
            self.assertEqual(eb.category_scope(q)["categories"],[c])
        for q in ("industrial food packaging machinery","industrial gases","gym apparel","sewing machine repair kits","industrial safety headphones"):
            self.assertEqual(eb.category_scope(q)["categories"],[])

    def test_website_wording_and_economics_tail_keep_the_hardware_scope(self):
        from marketplace import request

        query="Find a top selling hardware machine in eBay website and its price, profit, tax and shipping."
        scope=eb.category_scope(query)
        self.assertEqual(scope["scopeKind"],"broad-machinery")
        self.assertEqual(scope["categories"],list(eb.HARDWARE_CATEGORIES))
        plan=request(query)["categoryRanking"]
        self.assertEqual(plan["selection"],"hardware machine")
        self.assertEqual(plan["analysisRequest"],"price, profit, tax and shipping.")
        self.assertEqual(request("https://www.ebay.com/\nCheck rank #2 cordless drills on eBay website.")["categoryRanking"]["requestedRank"],2)
        for query in ("top selling used hardware machines on eBay", "top selling angle grinders under $100 on eBay website",
                      "top selling air compressors for Chinese buyers on eBay website"):
            self.assertEqual(eb.category_scope(query)["scopeKind"],"unresolved")

    def test_ranked_hardware_accessory_is_not_replaced_by_a_lower_rank(self):
        name="Air Compressors"
        url=eb.ORIGIN+"/t/"+eb.BY_CATEGORY[name][0]
        root=chart(card(title="Air Compressor Replacement Regulator")+card(2,"ACME 150 PSI Air Compressor"),heading=name,url=url)
        with self.assertRaises(SourceError):
            eb.numbered(root,url,name)
        self.assertEqual(eb.numbered(root,url,name,2)["rank"],2)

    def test_reject_wrong_heading_unranked_sponsored_cards_parts_duplicates_external_identifiers(self):
        for page in (chart(card(),heading="CNC machinery"),chart(card(),pivot="Top Rated"),chart(card(2)),
                     chart(card()+card()),chart(card(product="https://bad.example/p/123456789")),chart(card(title="Sewing Machine Bobbin Case")),
                     chart(card(badge="2")),chart(card(product="https://www.ebay.com/sch/i.html")),chart(card(),url=URL+"/tr")):
            with self.assertRaises(SourceError):eb.numbered(page,URL,NAME)
        injected=ChartPage(f'<h1>Best selling products: Best {NAME}</h1><a href="{URL}">Bestselling</a>'+
                           card()+'<div class="x-prp-top-products_grid">'+card(2)+'</div>').root
        with self.assertRaises(SourceError):eb.numbered(injected,URL,NAME)

    def test_plain_modules_retain_display_order_only(self):
        html=f'''<h1>{NAME}</h1><section><h2>Sponsored listings</h2><a href="https://www.ebay.com/p/99999"><h3>Sponsored one</h3></a></section>
        <section><h2>Best selling</h2><a href="/p/111111"><h3>Machine A sewing</h3></a>
        <a href="/p/222222"><h3>Machine B sewing</h3></a></section>'''
        row=eb.module_first(ChartPage(html).root,BROWSE,NAME,2)
        self.assertEqual((row["product"],row["rankType"],row["position"],row["rank"]),("Machine B sewing","module-order",2,None))
        with self.assertRaises(SourceError):eb.module_first(ChartPage(html.replace("Best selling","Featured")).root,BROWSE,NAME)

    def test_discovery_only_uses_exact_directory_matches_and_opened_chart(self):
        directory=ChartPage('<a href="/b/Pottery-Wheels/99999/bn_1234567">Pottery Wheels</a>'+
                            '<a href="/b/Pottery-Wheel-Accessories/88888/bn_9876543">Pottery Wheel Accessories</a>').root
        url=eb.ORIGIN+"/t/Pottery-Wheels/99999/bn_1234567"
        def load(target,deadline):
            if target==eb.DIRECTORY:return directory
            self.assertEqual(target,url)
            return chart(card(title="Model T Pottery Wheel"),heading="Pottery Wheels",url=url)
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(eb,"fetch_document",side_effect=load):
            r=eb.category_rank("what are the best selling pottery wheels on eBay?")
            self.assertEqual((r["scopeKind"],r["categories"],r["records"][0]["product"]),("category",["Pottery Wheels"],"Model T Pottery Wheel"))
            missing=eb.category_rank("best selling pink pottery wheels on eBay")
            self.assertFalse(missing["records"])
            self.assertEqual(len(missing["attempts"]),1)

    def test_access_denial_stops_and_offline_does_not_fetch(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(eb,"fetch_document",side_effect=SourceHTTPError(403)) as read:
            blocked=eb.category_rank("sewing")
            self.assertEqual(read.call_count,1)
            self.assertEqual(blocked["attempts"][0]["status"],"unavailable")
            self.assertFalse(blocked["records"])
            eb.category_rank("Rank 1 sewing machines",offline=True)
            self.assertEqual(read.call_count,1)

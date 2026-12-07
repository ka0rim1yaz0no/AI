import json
import os
import unittest
from unittest.mock import patch

import conversation
import evidence
import marketplace as market
import research
import sources


def chat(query,**extra):
    with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
        return conversation.respond({"query":query,"direction":"CN_US",**extra})


class MarketplaceTests(unittest.TestCase):
    def test_csv_ranking_returns_ties_and_exact_references(self):
        data=("Which items sold most on eBay in this export?\n\nsold.csv\nTransaction ID,Product,Quantity sold,Units returned,Sale date,Marketplace,Status\n"
              "a,Desk stand,10,1,2026-03-03,eBay US,paid\nb,Travel mug,9,0,2026-03-04,eBay US,paid\n"
              "c,Bottle,99,0,2026-03-04,eBay US,unpaid\nb,Travel mug,9,0,2026-03-04,eBay US,paid")
        r=evidence.annotate_report(chat(data))
        self.assertIn("highest units sold (9)",r["answer"])
        self.assertIn("lead is tied",r["answer"])
        self.assertIn("supplied rows only",r["answer"])
        self.assertIn("Excluded 2",str(r["warnings"]))
        self.assertEqual(r["sections"][0]["items"][0]["evidence"]["kind"],"user-evidence")
        self.assertEqual(r["economicInputs"],{})
        self.assertFalse(r["sources"])

    def test_conflicting_transaction_ids_excluded(self):
        q=("eBay most bought\nTransaction ID,Product,Quantity sold,Sale date\none,A,900,2026-01-01\n"
           "one,A,2,2026-01-01\ntwo,B,4,2026-01-01")
        r=chat(q)
        self.assertIn("B had the highest units sold (4)",r["answer"])
        self.assertIn("Excluded 2",str(r["warnings"]))

    def test_newest_sale_and_listing_dates_are_different(self):
        r=chat("Which is the newest eBay item?\nProduct,Sale date,Listing date,Item ID\nModel A,2026-03-18,2026-01-01,123\n"
               "Model B,2026-02-12,2026-02-01,124")
        self.assertIn("2026-02-01, for Model B",r["answer"])
        self.assertIn("does not establish a manufacturer launch",r["answer"])
        self.assertNotIn("2026-03-18, for Model A",r["answer"])

    def test_unknown_product_model_cannot_supply_manufacturing_claims(self):
        with patch("conversation.interpret_name",return_value=("product","It is a titanium, waterproof 200-watt unit made in Germany.")):
            r=chat("Zerona XT-24")
        self.assertEqual(r["productEvidence"]["subject"],"Zerona XT-24")
        self.assertEqual(r["economicInputs"]["quantity"],1)
        self.assertNotIn("titanium",r["answer"])
        self.assertNotIn("Germany",r["answer"])
        self.assertNotIn("200-watt",r["answer"])

    def test_unsupported_category_does_not_reuse_other_professions_reports(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("marketplace.editorial_report",side_effect=AssertionError("Wrong category")):
            r=conversation.respond({"query":"What's trending on eBay for gardening tools?", "direction":"CN_US"})
        self.assertEqual(r["marketplace"]["category"],"gardening tools")
        self.assertIn("couldn't verify",r["answer"])

    def test_chinese_table(self):
        q="易贝上哪些商品销量最高？\n\n销售.csv\n交易编号,商品名称,售出数量,成交日期,站点\nA,保温杯,6,2026-04-01,美国\nB,耳机,3,2026-04-01,美国"
        r=chat(q)
        self.assertIn("保温杯",r["answer"])
        self.assertIn("6 件",r["answer"])
        self.assertIn("仅覆盖此表",r["answer"])

    def test_date_range_and_mixed_market(self):
        q=("eBay most bought 2026-03-01 to 2026-03-04\nProduct,Quantity sold,Sale date,Marketplace\n"
           "Mugs,500,2026-02-28,eBay US\nPens,4,2026-03-04,eBay US")
        r=chat(q)
        self.assertIn("Pens had the highest units sold (4)",r["answer"])
        r=chat(q+"\nPens,100,2026-03-03,eBay UK")
        self.assertIn("Choose one marketplace",str(r["clarifications"]))
        self.assertIn("unverified",r["answer"])

    def test_equal_adjacent_trend_windows_and_noncomparable_periods(self):
        q=("eBay sales trend\nProduct,Units sold,Period start,Period end,Marketplace\nMug,10,2026-04-01,2026-04-07,eBay US\n"
           "Mug,14,2026-04-08,2026-04-14,eBay US")
        r=chat(q)
        self.assertIn("+4 units",r["answer"])
        self.assertNotIn("unverified",r["answer"])
        r=chat(q.replace("2026-04-14","2026-04-18"))
        self.assertNotIn("+4 units",r["answer"])
        self.assertIn("did not establish",r["answer"])

    def test_shared_page_article_is_not_a_marketplace_winner(self):
        collected="<title>Collected</title><h2>The top 10 most-searched collectibles of 2026:</h2><p>Method</p><p>*Rankings based on searches in eBay.com’s Collectibles category from Jan–Sep 2026.</p><ol><li>Alpha</li><li>Beta</li><li>Gamma</li></ol>"
        with patch("marketplace.public",return_value=(market.COLLECTED,collected)):
            report=market.editorial_report(market.COLLECTED,"collectibles")
        self.assertEqual(report["unit"],"rank by searches")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("marketplace.editorial_report",return_value=report):
            r=conversation.respond({"query":"eBay","direction":"CN_US"})
        self.assertIn("Alpha, Beta, Gamma",r["answer"])
        self.assertIn("most-bought item is unverified",r["answer"])
        self.assertIn("manufacturer announcement",r["answer"])
        with patch("marketplace.public",return_value=(market.COLLECTED,"<title>eBay Collected</title>")),self.assertRaises(sources.SourceError):
            market.editorial_report(market.COLLECTED,"collectibles")

    def test_opened_product_exact_asking_and_accessory(self):
        html='<title>Test merchant listing</title><script type="application/ld+json">'+json.dumps({
             "@type":"Product","name":"Bottle lid","sku":"L-2","brand":{"name":"Fixture"},"material":"silicone",
             "offers":{"@type":"Offer","price":"4.50","priceCurrency":"USD"}})+'</script>'
        url="https://shop.example.test/products/bottle-lid"
        def listing_page(target, **limits):
            if target!=url:
                raise sources.SourceHTTPError(404)
            limits["guard"](target)
            return target,html
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("site_crawl.read_public",side_effect=listing_page):
            r=conversation.respond({"query":url,"direction":"CN_US"})
        self.assertIn("Bottle lid",r["answer"])
        self.assertIn("L-2",r["answer"])
        self.assertIn("Published asking price: Bottle lid",r["answer"])
        self.assertFalse(r["economicInputs"])
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            bottle=research.generate({"query":"Product: water bottle","direction":"CN_US"})
        research.attach_source(bottle,"Destination price",r["sources"][0])
        self.assertEqual(bottle["sections"][-1]["items"][0]["comparableKind"],"accessory")

    def test_listing_block_returns_specific_recovery(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("marketplace.newest_public",side_effect=sources.SourceError("HTTP 403")):
            r=conversation.respond({"query":"Newest headphones on eBay?", "direction":"CN_US"})
        self.assertTrue(r["blockedUrl"])
        self.assertIn("403",str(r["warnings"]))
        self.assertIn("HTTP 403",r["answer"])
        self.assertTrue(r["marketplace"]["attempts"])
        self.assertNotIn("newest dated listing I could verify",r["answer"])

    def test_uploaded_rows_stay_available_to_followup(self):
        q="Which are the most bought on eBay?\n\nsales.csv\nProduct,Quantity sold,Sale date,Listing date\nCup,7,2026-06-02,2026-06-01\nBowl,2,2026-06-01,2026-03-01"
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}),patch("marketplace.public",side_effect=AssertionError("No upload may be sent out")):
            first=conversation.respond({"query":q,"direction":"CN_US"})
            second=conversation.respond({"query":"And the newest?","direction":"CN_US"},first)
            third=conversation.respond({"query":"And the most bought?","direction":"CN_US"},second)
        self.assertIn("2026-06-01, for Cup",second["answer"])
        self.assertIn("Cup had the highest units sold (7)",third["answer"])

    def test_screenshot_is_transcription_not_confirmed_sale(self):
        image="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAOjyYV8AAAAASUVORK5CYII="
        model={"message":{"content":json.dumps({"lines":["Example X, $9.99, 85 sold"]})}}
        with patch("product_grounding.receipt_engine",return_value=None),patch("product_grounding.local_json",return_value=model),patch.dict(os.environ,{"AISSISTLY_VISION":"on","AISSISTLY_HOSTED":"0"}):
            r=chat("eBay most bought? Read this screenshot.", image=image)
        self.assertIn("Unconfirmed text",r["answer"])
        self.assertIn("most-bought item is unverified",r["answer"])
        self.assertEqual(r["economicInputs"],{})
        self.assertFalse(r["sources"])

    def test_followup_uses_saved_edited_price_without_adopting_ui_defaults(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            first=conversation.respond({"query":"Can I afford 5 units of mugs at $3 each with a $50 budget?","direction":"CN_US"})
            first["economics"]={"scenario":"Base","scenarios":{"Base":{"unitPrice":4,"supplierCurrency":"USD","currency":"USD","quantity":100,"freight":0}},
                 "history":{"Base":{"unitPrice":{"value":3}}},"evidence":{"Base":{"unitPrice":{"value":4,"status":"user-provided","source":"Calculator entry","checkedAt":"2026-12-07"}}}}
            again=conversation.respond({"query":"What if I order 10 instead?","direction":"CN_US"},first)
        self.assertEqual(again["economicInputs"]["unitPrice"],4)
        self.assertEqual(again["economicInputs"]["quantity"],10)
        self.assertIn("$40.00",again["answer"])
        self.assertNotIn("freight",again["economicInputs"])

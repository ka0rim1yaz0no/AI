import json
import os
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode

import evidence_prices as ep
from sources import SourceError


STAMP="2026-12-08T00:15:00+00:00"
MODEL="Huawei Mate 60 Pro"
PRODUCT=MODEL+" 5G Dual SIM 12GB+512GB (China Version)"
SOLD_URL=ep.EBAY+"?"+urlencode({"_nkw":MODEL,"LH_Sold":"1","LH_Complete":"1"})
ITEM="https://www.ebay.com/itm/123456789012"


def guide():
    return """<h3>建议零售价（首发）</h3><table><tr><th>预售/开售时间</th><th>价格（元）</th></tr>
    <tr><td>Mate 60 Pro</td><td>HUAWEI Mate 60 Pro 12GB+256GB</td><td>开售：2023年09月08日 10:08</td><td>6499</td></tr>
    <tr><td>HUAWEI Mate 60 Pro 12GB+512GB</td><td>开售:2023年08月29日 12:08</td><td>6999</td></tr>
    <tr><td>HUAWEI Mate 60 Pro+ 16GB+512GB</td><td>开售：2023年09月25日 10:08</td><td>8999</td></tr></table>"""


def offer(**changes):
    return {"@type":"Offer","name":PRODUCT+" - Cyan","sku":"XTM803891","url":ep.XTECHZ+"?variant=43957921284312",
            "price":"2,030.00","priceCurrency":"SGD","availability":"http://schema.org/InStock",
            "itemCondition":"http://schema.org/NewCondition","priceValidUntil":"2027-12-08",**changes}


def shop(offers):
    return '<script type="application/ld+json">'+json.dumps({"@type":"Product","name":PRODUCT,"offers":offers})+"</script>"


class NamedEvidence(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(ep._xtechz_last_seen,{},clear=True))

    def test_launch_price_uses_source_date_variant_and_role(self):
        rows=ep.launch_prices(MODEL,guide(),STAMP)
        self.assertEqual([r["value"] for r in rows],["CNY 6499","CNY 6999"])
        self.assertEqual([r["observationDate"] for r in rows],["2023-09-08","2023-08-29"])
        one=ep.launch_prices(MODEL+" 512GB",guide(),STAMP)
        self.assertEqual(len(one),1)
        self.assertEqual(one[0]["priceRole"],"historical-manufacturer-rrp")
        self.assertFalse(one[0]["useForCost"])
        self.assertFalse(ep.launch_prices(MODEL,guide().replace("建议零售价（首发）","二手售价"),STAMP))
        self.assertFalse(ep.launch_prices(MODEL,guide().replace("2023年","2039年"),STAMP))

    def test_primary_merchant_variant_currency_availability_and_validity(self):
        result=ep.xtechz_offers(MODEL+" cyan 512GB",shop([offer()]),STAMP)
        self.assertEqual(len(result),1)
        self.assertEqual((result[0]["value"],result[0]["currency"],result[0]["sku"]),("SGD 2,030.00","SGD","XTM803891"))
        self.assertTrue(result[0]["offerUrl"].endswith("43957921284312"))
        self.assertFalse(result[0]["useForCost"])
        for request in (MODEL+" silver",MODEL+" 1TB",MODEL+" refurbished",MODEL+"+"):
            self.assertFalse(ep.xtechz_offers(request,shop([offer()]),STAMP))
        for changes in ({"priceValidUntil":"2026-12-07"},{"priceCurrency":"USD"},{"availability":"http://schema.org/OutOfStock"},
                        {"itemCondition":"http://schema.org/UsedCondition"},{"priceSpecification":{"minPrice":"1"}},
                        {"name":"Huawei Mate 60 Pro+ - Cyan"},{"price":"20,30.00"}):
            with self.subTest(changes=changes):
                self.assertFalse(ep.xtechz_offers(MODEL,shop([offer(**changes)]),STAMP))
        self.assertFalse(ep.xtechz_offers(MODEL,shop([offer(),offer(price="400.00")]),STAMP))

    def test_stock_is_bound_to_model_sku_and_current_public_label(self):
        body='<h1>Huawei Mate 60 Pro</h1><span itemprop="sku">HWMT60PR</span><span class="stock unavailable">Out of stock</span><meta property="product:price:amount" content="1399">'
        rows=ep.giztop_stock(MODEL,body,STAMP)
        self.assertEqual(rows[0]["value"],"Out of stock")
        self.assertNotIn("amount",rows[0])
        for other in (body.replace("Mate 60 Pro","Mate 60 Pro+"),body.replace("HWMT60PR","other")):
            self.assertFalse(ep.giztop_stock(MODEL,other,STAMP))

    def test_fresh_check_from_empty_history_preserves_sources_roles_and_failure(self):
        def read(url,deadline):
            if url==ep.HUAWEI_GUIDE:return guide()
            if url==ep.XTECHZ:return shop([offer()])
            raise SourceError("The site returned HTTP 429.")
        stamp=datetime.now(timezone.utc).isoformat(timespec="seconds")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch("evidence_prices.fixed_record",side_effect=read) as probe, \
             patch("ebay_listings.open_html",side_effect=SourceError("The site returned HTTP 403.")):
            dossier=ep.product_evidence({},MODEL,"CN_US",as_of=stamp,marketplace="eBay")
            repeat=ep.product_evidence({"productEvidence":dossier},MODEL,"CN_US",as_of=stamp,marketplace="eBay",refresh=True)
        self.assertEqual(probe.call_count,6)
        self.assertEqual(len(repeat["facts"]),2)
        self.assertEqual(repeat["observations"][0]["currency"],"SGD")
        self.assertIn("Product Research",dossier["nextStep"])
        self.assertEqual({a["sourceName"]:a["status"] for a in dossier["attempts"]},
                         {"Huawei China purchase guide":"confirmed","XTECHZ+ Singapore":"confirmed","Giztop":"unavailable",
                          "eBay.com sold and completed listings":"unavailable"})
        self.assertTrue(all(r["recordUrl"] and r["recordLocator"] and r["checkedAt"] and not r["useForCost"] for r in dossier["facts"]+dossier["observations"]))

    def test_actual_settled_record_and_rejections(self):
        search=SimpleNamespace(result_links={"123456789012":ITEM})
        def run(title=MODEL+" 512GB Black",lines=None,final=SOLD_URL):
            detail=SimpleNamespace(heading=[title],record_id="123456789012",parts=lines or
                                    ["Sold for: US $521.50","Sold on: 2026-12-07","Condition: Used"])
            with patch("ebay_listings.open_html",side_effect=[(final,search),(ITEM,detail)]),patch("evidence_prices.now",return_value=STAMP):
                return ep.ebay_completions(MODEL,SOLD_URL,float("inf"))
        rows,checks=run()
        self.assertEqual((rows[0]["value"],rows[0]["priceRole"],rows[0]["observationDate"]),("USD 521.50","completed-marketplace-sale","2026-12-07"))
        self.assertFalse(rows[0]["useForCost"])
        for title in ("Huawei Mate 60 Pro+ 512GB","Huawei Mate 60 Pro protective case"):
            self.assertFalse(run(title=title)[0])
        for extras in (["Listed at: US $499","Sold on: 2026-12-07","Condition: New"],
                       ["Sold for: US $499","Sold on: 2026-12-07","Condition: New","Best offer accepted"],
                       ["Sold for: US $499","Sold on: 2025-06-01","Condition: New"]):
            self.assertFalse(run(lines=extras)[0])
        with self.assertRaises(SourceError):run(final=ep.EBAY)

    def test_private_information_does_not_become_a_search(self):
        self.assertFalse(ep.shareable_model("Huawei Mate 60 Pro Alice Smith"))
        self.assertFalse(ep.shareable_model("please email my supplier"))
        self.assertTrue(ep.shareable_model("Huawei Mate 60 Pro 512GB Black"))
        self.assertFalse(ep.acceptable_model("Huawei Mate 60 Pro Black","Huawei Mate 60 Pro Silver"))

    def test_failed_refresh_preserves_only_a_dated_previous_public_observation(self):
        rows=ep.xtechz_offers(MODEL,shop([offer()]),STAMP)
        ep.remember_xtechz(MODEL,rows,STAMP)
        pending=ep.earlier_xtechz(MODEL,"2026-12-08T22:00:00+00:00")
        self.assertEqual(pending["checkedAt"],STAMP)
        self.assertEqual(pending["priceRole"],"previous-merchant-observation")
        self.assertEqual(pending["availabilityStatus"],"not-reconfirmed")
        self.assertIsNone(ep.earlier_xtechz(MODEL,"2026-12-09T00:15:01+00:00"))
        self.assertIsNone(ep.earlier_xtechz(MODEL+" 1TB",STAMP))
        self.assertIsNone(ep.earlier_xtechz(MODEL+" Black",STAMP))
        ep.remember_xtechz(MODEL,[],"2026-12-08T00:25:00+00:00")
        self.assertIsNone(ep.earlier_xtechz(MODEL,STAMP))


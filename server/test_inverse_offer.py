"""Seller evidence can point from a standalone Offer to its Product."""
import unittest

import ali_sourcing
import alibaba_delivery
from manufacturer_public import _page_offers
from sources import now
import test_alibaba_delivery as wholesale
from test_ali_dispatch import SELECTED
from test_manufacturer_public import PAGE, markup
from test_marketplace_order_evidence import LABEL, QUERY, TITLE


class InverseOrderTests(unittest.TestCase):
    def setUp(self):
        self.fx = wholesale.PublishedAlibabaDelivery()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.product = dict(self.fx.product, name=TITLE)
        self.product.pop("offers")
        self.product["@id"] = "#kit"
        self.offer = dict(self.fx.offer, name=LABEL, itemOffered={"@id":PAGE+"#kit"})
        self.checked = now()

    def select_ali(self):
        self.offer["url"] = SELECTED
        self.product["sku"] = self.offer["sku"] = SELECTED.partition("=")[2]

    def publish(self, extra=(), postal="97201", quantity=1):
        refs = []
        alibaba_delivery._PAGES.clear()
        html = markup(self.product,self.fx.maker,[self.offer,*extra])
        self.assertEqual(_page_offers(QUERY,PAGE,html,self.checked,ali_references=refs), [])
        ali = ali_sourcing.classify({},refs,postal,quantity,self.checked)["offers"]
        b2b = self.fx.catalog(term=QUERY,postal=postal,quantity=quantity).get("offers",[])
        return [row for row in [*ali,*b2b] if row.get("total")]

    def test_bound_aliexpress_shipping_retains_original_source(self):
        self.select_ali()
        row, = self.publish()
        self.assertEqual((row["url"],row["variant"],row["total"]), (SELECTED,LABEL,5))
        self.assertTrue(row["dutyIncluded"])
        self.assertFalse(row.get("checkoutVerified"))
        for key in ("goodsEvidence","taxEvidence","dutyEvidence","freightEvidence"):
            self.assertEqual(row[key]["recordUrl"], PAGE)
            self.assertEqual(row[key]["checkedAt"], self.checked)
            self.assertIn("@graph[2]", row[key]["recordLocator"])
        self.assertFalse(self.publish(postal="97202"))
        self.assertFalse(self.publish(quantity=2))

    def test_bound_alibaba_shipping_uses_offer_sku_and_route(self):
        self.offer["itemOffered"] = "#kit"
        row, = self.publish()
        self.assertEqual((row["url"],row["sku"],row["total"]), (wholesale.LINK,"777",5))
        self.assertTrue(row["dutyIncluded"])
        self.assertFalse(row["checkoutVerified"])
        self.assertEqual(row["priceEvidence"]["checkedAt"], self.checked)
        self.assertEqual(row["priceEvidence"]["url"], PAGE)
        self.assertIn("@graph[2]", row["priceEvidence"]["locator"])
        self.assertFalse(self.publish(postal="97202"))
        self.assertFalse(self.publish(quantity=2))

    def test_ambiguous_unresolved_and_conflicting_links_fail_closed(self):
        for market in ("Alibaba","AliExpress"):
            if market == "AliExpress":
                self.select_ali()
            with self.subTest(market=market):
                self.assertFalse(self.publish([dict(self.offer,price="9.99")]))
                self.assertFalse(self.publish([{"@id":"#kit","name":"Other"}]))
                self.product["offers"] = {"@id":"#missing"}
                self.assertFalse(self.publish())
                del self.product["offers"]
                for target in ("#missing", ["#kit","#missing"], {"@id":"#kit","sku":"777"}):
                    self.offer["itemOffered"] = target
                    self.assertFalse(self.publish())
                self.offer["itemOffered"] = "#kit"
                self.assertEqual(len(self.publish()), 1)

    def test_unrelated_merchant_expired_or_wrong_selection_cannot_price_product(self):
        for market in ("Alibaba","AliExpress"):
            if market == "AliExpress":
                self.select_ali()
            for key,value in (("seller",{"@id":"#unknown"}),("sku","888"),
                              ("name","TM-123A-B EU plug"),("priceValidUntil","2020-01-01")):
                with self.subTest(market=market,key=key):
                    original = self.offer.copy()
                    self.offer[key] = value
                    self.assertFalse(self.publish())
                    self.offer = original

    def test_recommendations_and_cross_page_edges_are_not_offer_sources(self):
        self.offer["@id"] = "#offer"
        self.assertFalse(self.publish([{"@type":"ItemList","itemListElement":[{"@id":"#offer"}]}]))
        self.assertFalse(self.publish([{"@type":"Product","name":"Other","offers":{"@id":"#offer"}}]))
        self.assertFalse(self.publish([{"@id":"#offer","price":"2.00"}]))
        self.assertEqual(len(self.publish()), 1)
        original = self.offer
        self.offer = {"@type":"ListItem","item":original}
        self.assertFalse(self.publish())
        self.offer = original
        self.offer["itemOffered"] = self.product["@id"] = "https://other.example/#kit"
        self.assertFalse(self.publish())

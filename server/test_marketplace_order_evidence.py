"""No-network checks for seller-published offers with a family page title."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import alibaba_delivery as delivery
import ali_sourcing
from manufacturer_public import _page_offers
from manufacturer_search import matches_selection,excludes_product
from sources import now
import test_alibaba_delivery as fixtures
from test_ali_dispatch import SELECTED
from test_alibaba_nested import BUNDLE
from test_manufacturer_public import PAGE,markup


QUERY="Example TM-123A-B US plug"
TITLE="Example TM-123 portable device"
LABEL="TM-123A-B / US plug"


class MarketplaceOrderTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixtures.PublishedAlibabaDelivery()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.product=self.fixture.product
        self.offer=self.product["offers"]
        self.product.update(name=TITLE)
        self.offer.update(name=LABEL)
        self.checked=now()

    def publish(self,query=QUERY):
        refs=[]
        delivery._PAGES.clear()
        html=markup(self.product,self.fixture.maker)
        rows=_page_offers(query,PAGE,html,self.checked,ali_references=refs)
        self.assertEqual(rows,[])
        return refs

    def ali(self):
        self.product["sku"]=self.offer["sku"]=SELECTED.split("=")[1]
        self.offer["url"]=SELECTED
        return ali_sourcing.classify({},self.publish(),"97201",1,self.checked)["offers"]

    def test_linked_selection_completes_family_name_only(self):
        offer,=self.ali()
        self.assertEqual((offer["variant"],offer["total"],offer["quantity"]),(LABEL,5,1))
        self.assertTrue(offer["dutyIncluded"])
        self.assertEqual(offer["goodsEvidence"]["recordUrl"],PAGE)
        self.assertNotIn("checkoutVerified",offer)
        for variant in ("TM-123A-B / EU plug","TM-123A / US plug","TM-123A-C / US plug","US plug",""):
            with self.subTest(variant=variant):
                self.offer["name"]=variant
                self.assertFalse(self.ali())

    def test_seller_price_not_promoted_on_conflicting_identity(self):
        for title in ("Other TM-123 portable device","Example TM-123C","Example TM-123 case only"):
            self.assertFalse(matches_selection(QUERY,title,LABEL))
        self.product["variant"]="TM-123A-C / US plug"
        self.offer["variant"]=LABEL
        self.assertFalse(self.ali())

    def test_alibaba_bundle_combines_only_declared_option_with_its_own_order(self):
        self.offer["shippingDetails"]=deepcopy(BUNDLE)
        self.publish()
        row,=self.fixture.catalog(term=QUERY)["offers"]
        self.assertEqual(row["total"],5)
        self.assertEqual(row["bundleBinding"]["sku"],"777")
        self.assertEqual(row["bundleBinding"]["referenceUrl"],PAGE)
        self.assertIsNone(row["shipping"])
        self.assertTrue(row["dutyIncluded"])
        for wrong in ("Example TM-123A-C US plug","Example TM-123A-B EU plug","Other TM-123A-B US plug"):
            self.assertFalse(self.fixture.catalog(term=wrong).get("offers"))
        self.assertNotIn("total",self.fixture.catalog(term=QUERY,postal="97202")["offers"][0])

    def test_listed_zips_leave_gaps_and_reject_wildcards(self):
        region=self.fixture.route["shippingDestination"]
        for codes,accept in ((["97201","97203"],True),(["97200","97202"],False),
                             (["97201","97*"],False),(["97201","972011"],False)):
            region["postalCode"]=codes
            self.publish()
            rows=self.fixture.catalog(term=QUERY).get("offers",[])
            self.assertEqual(any(row.get("total")==5 for row in rows),accept,codes)
            self.assertFalse(any(row.get("total") for row in self.fixture.catalog(term=QUERY,postal="97204").get("offers",[])))

    def test_disclaimer_excludes_accessory_only_offer(self):
        for note in ("Just sale for Iorn Tip (Not Including The Machine)",
                     "Charger only. Main unit sold separately.","The device is not included."):
            self.product["description"]=note
            self.publish()
            self.assertNotIn(PAGE,delivery._PAGES)
            self.assertFalse(self.ali())
        self.assertFalse(excludes_product("replacement tips","Replacement tips only"))
        self.assertFalse(excludes_product(QUERY,"Handpiece with 6 tips, no carrying case"))

    def test_authorized_receipt_needs_every_field_even_with_no_feed(self):
        self.fixture.route["shippingDestination"]["postalCode"]="97204"
        self.publish()
        entry=dict(listingId=fixtures.ID,sku="777",seller=self.fixture.maker["name"],
                   variant=LABEL.lower(),quantity=1,unit="piece",currency="USD",shipsFrom="CN",packQuantity=1,
                   postalCode="97201",publicTerms=True,priceBasis="regular",marketplace="Alibaba.com",destination="US",
                   goodsTotal="1.85",shipping="3.15",tax="0.00",duty="0.00",total="5.00",dutyIncluded=True,
                   checkedAt=self.checked,url=fixtures.LINK,service="Parcel")
        for change in ({},{"sku":"778"},{"publicTerms":False},{"postalCode":"97202"},{"total":"4.99"}):
            with patch("alibaba_prices._receipts",return_value=[{**entry,**change}]):
                row,=self.fixture.catalog(term=QUERY)["offers"]
                self.assertEqual(row.get("total"),None if change else 5,change)
                self.assertEqual(row["checkoutVerified"],not change)

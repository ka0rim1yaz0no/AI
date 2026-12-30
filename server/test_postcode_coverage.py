"""A published ZIP zone scopes one seller's rate, never the duty policy."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from ali_sourcing import classify
import alibaba_delivery
import test_alibaba_delivery as wholesale
from factory_delivery import summarize_delivery
from manufacturer_public import _page_offers
from test_ali_dispatch import DDP, SELECTED, refs
from test_manufacturer_public import NAME, PAGE, PRODUCT, STAMP, markup


def region(prefix, **fields):
    return {"@type":"DefinedRegion", "addressCountry":"US", "postalCodePrefix":prefix, **fields}


def route(shipment, destination, nested):
    detail = {**shipment, "shippingDestination":destination}
    if not nested:
        return detail
    detail["@type"] = "ShippingConditions"
    return {"@type":"OfferShippingDetails", "hasShippingService":{
        "@type":"ShippingService", "shippingConditions":detail}}


class PostalCoverageTests(unittest.TestCase):
    def setUp(self):
        self.case = wholesale.PublishedAlibabaDelivery()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def publish(self, destination, nested):
        self.case.offer["shippingDetails"] = route(self.case.route, destination, nested)
        alibaba_delivery._PAGES.clear()
        self.case.publish()
        self.ali = refs(route(DDP, destination, nested), offer_changes={"url":SELECTED})

    def check(self, postal, covered):
        ali = classify({}, self.ali, postal, 500, STAMP)["offers"]
        b2b = self.case.catalog(postal=postal).get("offers", [])
        for rows, total in ((ali, 937.50), (b2b, 5.00)):
            quotes = [r for r in rows if r.get("total")]
            self.assertEqual([r["total"] for r in quotes], [total] if covered else [])
            if covered:
                self.assertTrue(quotes[0]["dutyIncluded"])
                self.assertFalse(quotes[0].get("checkoutVerified"))

    def test_direct_and_nested_match_only_declared_zones(self):
        for nested in (False,True):
            self.publish(region(["9720","974","009"]), nested)
            for postal in ("97200","97201","97209","97400","97499","00901"):
                with self.subTest(postal=postal, nested=nested):
                    self.check(postal, True)
            for postal in ("97199","97210","97300","97500","09000"):
                with self.subTest(postal=postal, nested=nested):
                    self.check(postal, False)
            self.publish(region("972"), nested)
            self.check("97201", True)
            self.assertFalse(classify({}, self.ali, "97201", 499, STAMP)["offers"])
            self.assertFalse(any(r.get("total") for r in self.case.catalog(quantity=2).get("offers", [])))

    def test_invalid_or_qualified_zones_cannot_cover_a_shipment(self):
        invalid = [region(p) for p in (None, 972, "97", "97201", "972*", "９７２", "972 ", [],
                                      ["972","97*"], ["972"]*9)]
        invalid.extend([region("972", postalCode="97201"), region("972", postalCodeRange={
            "postalCodeBegin":"97200","postalCodeEnd":"97299"}), region("972", addressRegion="CA"),
            region("972", addressCountry="CA"), region("972", validThrough="2020-01-01"),
            region("972", **{"@type":"PostalAddress"}), [region("972"),{"@id":"#missing"}],
            {"addressCountry":"US"}])
        for nested in (False,True):
            for destination in invalid:
                with self.subTest(destination=destination,nested=nested):
                    self.publish(destination, nested)
                    self.check("97201", False)

    def test_exclusion_cannot_be_undone_by_a_wider_prefix(self):
        product = deepcopy(PRODUCT)
        product["offers"]["eligibleQuantity"] = {"value":500,"unitCode":"H87"}
        detail = route(DDP, region("972"), False)
        excluded = {"@type":"OfferShippingDetails", "doesNotShip":True,
                    "shippingDestination":region("9720")}
        product["offers"]["shippingDetails"] = [detail, excluded]
        def matched(postal):
            rows = [dict(row, appliesToQuantity=True, manufacturerStatus="manufacturer-declared")
                    for row in _page_offers(NAME, PAGE, markup(product), STAMP)]
            return summarize_delivery(rows, postal, 500)["matches"]
        with patch("factory_delivery.now", return_value=STAMP):
            self.assertFalse(matched("97201"))
            self.assertTrue(matched("97210"))
            excluded["shippingDestination"] = region(["9720","97*"])
            self.assertFalse(matched("97210"))

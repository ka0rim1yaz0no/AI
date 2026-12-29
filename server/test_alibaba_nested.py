"""Public Alibaba SKU terms can be nested or quoted as a single order total."""
from copy import deepcopy
from datetime import timedelta
import unittest

import alibaba_delivery as delivery
import test_alibaba_delivery as fixtures
from manufacturer_public import _page_offers
from site_products import boundary
from sources import now
from test_factory_bundled_ddp import DESCRIPTION, DETAILS
from test_manufacturer_public import NAME, PAGE, markup


BUNDLE={**DETAILS,"orderQuantity":1,"description":DESCRIPTION.replace("1,285.00","5.00")}


class AlibabaServiceTests(unittest.TestCase):
    def setUp(self):
        self.case=fixtures.PublishedAlibabaDelivery()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        terms=deepcopy(self.case.route)
        terms["@type"]="ShippingConditions"
        self.service={"@type":"ShippingService","name":terms.pop("name"),
                      "shippingTerms":terms.pop("shippingTerms"),
                      "fulfillmentType":"https://schema.org/FulfillmentTypeDelivery",
                      "shippingConditions":terms}
        self.detail={"@type":"OfferShippingDetails","shippingOrigin":terms.pop("shippingOrigin"),
                     "hasShippingService":self.service}

    def publish(self,route,extras=()):
        self.case.offer["shippingDetails"]=route
        delivery._PAGES.clear()
        _page_offers(NAME,PAGE,markup(self.case.product,self.case.maker,extras),now())

    def reject(self,route,extras=()):
        self.publish(route,extras)
        self.assertNotIn(PAGE,delivery._PAGES)
        self.assertNotIn("offers",self.case.catalog())

    def test_keyless_service_uses_same_sku_shipping_tax_and_zip(self):
        self.publish(self.detail)
        row,=self.case.catalog()["offers"]
        self.assertEqual((row["total"],row["shipping"],row["tax"]),(5,3.15,0))
        self.assertTrue(row["dutyIncluded"])
        self.assertFalse(row["checkoutVerified"])
        for entry in row["deliveryEvidence"]:
            self.assertEqual(entry["url"],PAGE)
            self.assertIn(".hasShippingService.shippingConditions",entry["locator"])
        self.assertNotIn("total",self.case.catalog(postal="90210")["offers"][0])
        self.assertNotIn("offers",self.case.catalog(quantity=2))
        self.case.check()
        self.assertEqual(self.case.row["total"],5)

    def test_connected_service_and_condition_preserve_expiry_and_zip_range(self):
        expiry=(boundary(now())+timedelta(minutes=8)).isoformat()
        terms={**self.service["shippingConditions"],"@id":"#terms","validThrough":expiry,
               "shippingDestination":{"addressCountry":"US",
                    "postalCodeRange":{"postalCodeBegin":"97200","postalCodeEnd":"97202"}}}
        service={**self.service,"@id":"#parcel","shippingConditions":{"@id":"#terms"}}
        route={**self.detail,"hasShippingService":{"@id":"#parcel"}}
        self.publish(route,[terms,service])
        row,=self.case.catalog()["offers"]
        self.assertEqual(row["total"],5)
        self.assertEqual(row["expiresAt"],expiry)
        self.assertNotIn("total",self.case.catalog(postal="97203")["offers"][0])
        self.reject(route,[terms,terms,service])
        self.reject(route,[service])

    def test_nested_unknown_charges_mismatch_or_partial_service_never_mix(self):
        for change in (dict(shippingRate={"currency":"USD","value":0}),dict(doesNotShip=True),
                       dict(shippingDestination={"addressCountry":"US","postalCode":"97209"}),
                       dict(shippingOrigin={"addressCountry":"HK"}),dict(orderQuantity=3),
                       dict(handlingFee=1),dict(sku="999"),dict(shippingTerms="DAP")):
            with self.subTest(detail=change):
                self.reject({**self.detail,**change})
        for change in (dict(validThrough="2020-01-01"),dict(description="Buyer pays customs fees"),
                       dict(fulfillmentType="FulfillmentTypePickUp"),dict(validForMemberTier="Prime"),
                       dict(name="Members only"),dict(sku="999"),dict(shippingConditions=[{},{}])):
            with self.subTest(service=change):
                self.reject({**self.detail,"hasShippingService":{**self.service,**change}})
        for change in (dict(weight=1),dict(shippingTerms="DDU"),dict(shippingRate=None),
                       dict(purchaseTax=None),dict(orderQuantity=0),dict(sku="999"),dict(doesNotShip=True),
                       dict(eligibleQuantity={"minValue":1,"maxValue":2}),
                       dict(shippingDestination={"addressCountry":"US"})):
            with self.subTest(condition=change):
                invalid=deepcopy(self.detail)
                invalid["hasShippingService"]["shippingConditions"].update(change)
                self.reject([self.detail,invalid])

    def test_service_conflicts_are_unranked_but_distinct_services_compete(self):
        other=deepcopy(self.detail)
        other["hasShippingService"]["shippingConditions"]["shippingRate"]["value"]="1.25"
        self.publish([self.detail,other])
        self.assertNotIn("total",self.case.catalog()["offers"][0])
        other["hasShippingService"]["name"]="Surface parcel"
        self.publish([self.detail,other])
        self.assertEqual(self.case.catalog()["offers"][0]["total"],3.10)

    def test_bundled_quote_preserves_included_charges_and_evidence(self):
        self.publish(BUNDLE)
        row,=self.case.catalog()["offers"]
        self.assertEqual((row["total"],row["goodsTotal"]),(5,1.85))
        self.assertTrue(row["shippingIncluded"] and row["taxIncluded"] and row["dutyIncluded"])
        self.assertIsNone(row["shipping"])
        self.assertFalse(row["checkoutVerified"])
        self.assertEqual(len(row["deliveryEvidence"]),4)
        for entry in row["deliveryEvidence"]:
            self.assertEqual(entry["url"],PAGE)
            self.assertTrue(entry["locator"].endswith(".shippingDetails.description"))
        self.assertNotIn("total",self.case.catalog(postal="97205")["offers"][0])
        self.assertNotIn("offers",self.case.catalog(quantity=2))

    def test_bundled_terms_require_one_exact_order_with_no_exceptions(self):
        for change in (dict(orderQuantity=0),dict(doesNotShip=True),dict(sku="999"),
                       dict(shippingDestination={"addressCountry":"US"}),dict(shippingTerms="DAP"),
                       dict(shippingOrigin={"addressCountry":"CN","addressLocality":"Hong Kong"}),
                       dict(name="Minimum order only"),dict(purchaseTax={"currency":"USD","value":0}),
                       dict(eligibleQuantity={"minValue":8}),dict(validThrough="2020-01-01"),
                       dict(handlingFee=2),dict(shippingRate={"currency":"USD","value":"1.25"})):
            with self.subTest(bundle=change):
                self.reject({**BUNDLE,**change})
        for extra in (" Buyer pays duties.", " Customs deposit.", " Extra shipping fees apply.",
                      " DDP total: USD 8.20."," Add local tax."):
            with self.subTest(extra=extra):
                self.reject({**BUNDLE,"description":BUNDLE["description"]+extra})
        self.publish({**BUNDLE,"description":BUNDLE["description"].replace("5.00","1.00")})
        self.assertNotIn("total",self.case.catalog()["offers"][0])

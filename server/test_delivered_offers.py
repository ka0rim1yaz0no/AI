import json
import os
import unittest
from datetime import timedelta
from unittest.mock import patch

from delivered_offers import BEFORE_DUTIES, DELIVERED, FREIGHT, PREPAID, SPREAD, add_delivered_spread, bind_delivery
from evidence_prices import merchant_record
from site_products import boundary
from sources import now
from test_site_crawl import Publisher, SHOP, html


URL = SHOP + "/products/larch-travel-mug"
NAME = "Larch Travel Mug"
TERMS = "All import duties, taxes, and customs clearance fees are included."
POLICY = SHOP + "/pages/shipping-policy"
PAYMENT_TERMS = SHOP + "/policies/terms-of-service"
US_PREPAID = "Duties: to US addresses, import duties and customs fees are prepaid (DDP), so nothing is charged at your door."


class PublishedDeliveredOffers(unittest.TestCase):
    def split_offer(self):
        stamp = now()
        known = {"seller":"Larch Supply", "sourceName":"Larch Supply", "status":"sourced", "checkedAt":stamp,
                 "variantId":"50419237847397", "variant":NAME, "currency":"USD"}
        price = {**known, "priceRole":"merchant-retail-ask", "availabilityStatus":"reported-available", "recordUrl":URL,
                 "recordLocator":"Product.offers.price", "value":"USD 140.80", "amount":"140.80"}
        shipping = {**known, "priceRole":"merchant-buyer-shipping", "offerAvailability":"reported-available", "recordUrl":POLICY,
                    "recordLocator":"US Shipping table > standard rate", "shippingOption":"US Standard DDP",
                    "amount":"7.95", "value":"USD 7.95", "offerRecordLocator":"Product.offers", "offerRecordUrl":URL,
                    "quantity":1, "shipsFromCountry":"CN", "country":"US", "destinationRegion":"Contiguous United States",
                    "shippingTerms":"DDP", "importCoverage":{"recordUrl":POLICY, "recordLocator":"US prepaid duties sentence",
                                                                "conditions":US_PREPAID, "checkedAt":stamp}}
        return price,shipping

    def fetch(self, direction="US_CN", **updates):
        origin, target = ("US", "CN") if direction == "US_CN" else ("CN", "US")
        currency = "CNY" if target == "CN" else "USD"
        shipping = {"@type":"OfferShippingDetails","shippingLabel":"Courier DDP front door",
                    "shippingRate":{"@type":"MonetaryAmount","value":"4.50","currency":currency},
                    "shippingOrigin":{"@type":"DefinedRegion","addressCountry":origin},
                    "shippingDestination":{"@type":"DefinedRegion","addressCountry":target,"postalCode":"200001" if target=="CN" else "90012"},
                    "eligibleQuantity":{"@type":"QuantitativeValue","value":1,"unitCode":"C62"},
                    "description":TERMS, **updates}
        product = {"@type":"Product","name":NAME,"sku":"LM-01","gtin12":"036000291452","url":URL,
                   "offers":{"@type":"Offer","price":"14.25","priceCurrency":currency,
                             "availability":"https://schema.org/InStock","shippingDetails":shipping}}
        pages={SHOP+"/robots.txt":"User-agent: *\nAllow: /",
               URL:html(NAME, '<script type="application/ld+json">'+json.dumps(product)+'</script>')}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), patch("site_crawl.pace"), \
             patch("site_crawl.read_public",side_effect=Publisher(pages)):
            return merchant_record(URL,NAME,direction,us_sellers=direction=="US_CN")

    def test_exact_crossborder_ddp_offer_and_resale_scenario_on_both_routes(self):
        for direction, country, currency in (("US_CN","CN","CNY"),("CN_US","US","USD")):
            with self.subTest(direction=direction):
                rows=self.fetch(direction)
                freight, = [r for r in rows if r["priceRole"]==FREIGHT]
                tax, = [r for r in rows if r["priceRole"]==PREPAID]
                delivered, = [r for r in rows if r["priceRole"]==DELIVERED]
                self.assertEqual(freight["value"], currency+" 4.50")
                self.assertEqual(tax["value"], "Included by seller")
                self.assertIsNone(tax["amount"])
                self.assertEqual(delivered["value"],currency+" 18.75")
                self.assertEqual(len(delivered["calculationInputs"]),3)
                self.assertEqual(len({row["recordLocator"] for row in delivered["calculationInputs"]}),3)
                resale={"label":"Independent retail listing","priceRole":"merchant-retail-ask","status":"sourced",
                        "recordUrl":"https://independent.example/products/larch-mug","recordLocator":"offers.price",
                        "variant":NAME,"currency":currency,"value":currency+" 16.00","country":country,"unit":"listed offer",
                        "checkedAt":now(),"observationDate":now()[:10],"gtin":delivered["gtin"]}
                report={"direction":direction,"checkedAt":now(),"economicInputs":{"quantity":1},
                        "sections":[{"items":[*rows,resale]}]}
                add_delivered_spread(report)
                spread=report["sections"][-1]["items"][0]
                self.assertEqual((spread["priceRole"],spread["value"]),(SPREAD,currency+" -2.75"))
                for different in ({**resale,"variant":NAME+" replacement lid"},{**resale,"recordUrl":URL},
                                  {**resale,"gtin":"0021299044430"},{**resale,"packQuantity":6}):
                    report["sections"]=[{"items":[*rows,different]}]
                    add_delivered_spread(report)
                    self.assertEqual(len(report["sections"]),1)

    def test_local_or_unpriced_scope_never_becomes_a_delivered_total(self):
        for changes in ({"shippingOrigin":{"addressCountry":"CN"}},{"eligibleQuantity":None},
                        {"shippingRate":{"@type":"MonetaryAmount","maxValue":"8","currency":"CNY"}},
                        {"shippingDestination":{"addressCountry":"CN"}},
                        {"description":TERMS+" VAT may be charged."},{"shippingLabel":"Courier DAP"},
                        {"validForMemberTier":{"@type":"MemberProgramTier","name":"Gold"}}):
            with self.subTest(changes=changes):
                self.assertFalse(any(r["priceRole"]==DELIVERED for r in self.fetch(**changes)))

    def test_split_seller_policy_and_public_variant_id_show_delivered_price(self):
        price,shipping = self.split_offer()
        freight, taxes, total = bind_delivery([price,shipping],"CN_US")
        self.assertEqual((freight["priceRole"],taxes["priceRole"],total["priceRole"]),(FREIGHT,PREPAID,DELIVERED))
        self.assertEqual((freight["recordUrl"],taxes["recordUrl"],total["value"]),(POLICY,POLICY,"USD 148.75"))
        self.assertEqual(taxes["recordLocator"],"US prepaid duties sentence")
        self.assertIsNone(taxes["amount"])
        self.assertIn("before any local sales tax",total["conditions"])
        self.assertEqual([term["recordUrl"] for term in total["calculationInputs"]],[URL,POLICY,POLICY])

    def test_reopened_old_offer_does_not_become_current_and_precise_dates_survive(self):
        price, shipping = self.split_offer()
        original = boundary(shipping["checkedAt"]) - timedelta(minutes=22)
        yesterday = (boundary(shipping["checkedAt"]).date() - timedelta(days=1)).isoformat()
        for old_price, old_shipping in (
            ({**price, "observationDate": yesterday}, shipping),
            (price, {**shipping, "observationDate": yesterday}),
            (price, {**shipping, "validFrom": "2100-01-01"}),
            ({**price, "previousVersion": True}, shipping),
        ):
            self.assertEqual(bind_delivery([old_price, old_shipping], "CN_US"), [])
        shipping["observationDate"] = original.isoformat()
        freight, _, total = bind_delivery([price, shipping], "CN_US")
        self.assertEqual(freight["observationDate"], original.isoformat())
        self.assertEqual(total["observationDate"], original.isoformat())
        self.assertNotEqual(total["observationDate"], total["checkedAt"])

    def test_conflicting_seller_terms_remain_visible_and_block_certified_total(self):
        price,shipping = self.split_offer()
        shipping["importConflict"] = {"recordUrl":PAYMENT_TERMS, "recordLocator":"§4 Pricing and Payment",
                                     "conditions":"The buyer must pay applicable import duties and taxes.", "checkedAt":now()}
        freight, subtotal = bind_delivery([price,shipping],"CN_US")
        self.assertEqual((freight["priceRole"],subtotal["priceRole"]),(FREIGHT,BEFORE_DUTIES))
        self.assertIn("disagree",subtotal["conditions"])
        self.assertEqual(subtotal["calculationInputs"][-1]["recordUrl"],PAYMENT_TERMS)

    def test_split_policy_with_same_seller_needs_exact_fresh_variant_and_region(self):
        price,shipping = self.split_offer()
        for changed in ({"offerRecordUrl":"https://other.example/products/example"}, {"seller":"Other Store"},
                        {"variantId":"999"}, {"quantity":True}, {"quantity":2}, {"checkedAt":"2020-01-01"},
                        {"expiresAt":"2020-01-01"}, {"currency":"CNY"}, {"recordLocator":""}):
            with self.subTest(changed=changed):
                self.assertEqual(bind_delivery([price,{**shipping,**changed}],"CN_US"),[])
        for changed in ({"destinationRegion":""}, {"shippingTerms":"DDU"}, {"deliveryDescription":"Import taxes not included."},
                        {"importCoverage":{**shipping["importCoverage"],"recordUrl":"https://other.example/policy"}},
                        {"importCoverage":{**shipping["importCoverage"],"checkedAt":"2020-01-01"}},
                        {"importCoverage":{**shipping["importCoverage"],"conditions":"DDP delivery - no additional tariffs"}}):
            with self.subTest(changed=changed):
                rows = bind_delivery([price,{**shipping,**changed}],"CN_US")
                self.assertEqual([row["priceRole"] for row in rows],[FREIGHT,BEFORE_DUTIES])

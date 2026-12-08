import json
import os
import unittest
from unittest.mock import patch

from delivered_offers import DELIVERED, FREIGHT, PREPAID, SPREAD, add_delivered_spread
from evidence_prices import merchant_record
from sources import now
from test_site_crawl import Publisher, SHOP, html


URL = SHOP + "/products/larch-travel-mug"
NAME = "Larch Travel Mug"
TERMS = "All import duties, taxes, and customs clearance fees are included."


class PublishedDeliveredOffers(unittest.TestCase):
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

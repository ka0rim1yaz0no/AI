import json
import os
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import evidence_prices as ep
from investment_checks import market_offer
from test_site_crawl import Publisher, SHOP, html


class USRetailSource(unittest.TestCase):
    name = "OXO Good Grips Swivel Peeler"
    url = SHOP + "/swivel-peeler-349.html"

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch("site_crawl.pace"))
        self.pages = {SHOP + "/robots.txt": "User-agent: *\nAllow: /"}
        self.enterContext(patch("site_crawl.read_public", side_effect=Publisher(self.pages)))

    def listing(self, *, title=None, country="US", shipping_country=None, **offer_changes):
        offer = {"@type":"Offer", "price":"13.99", "priceCurrency":"USD", "availability":"https://schema.org/InStock", **offer_changes}
        if shipping_country:
            offer["shippingDetails"] = {"@type":"OfferShippingDetails",
                "shippingDestination":{"@type":"DefinedRegion","addressCountry":shipping_country},
                "shippingRate":{"@type":"MonetaryAmount","value":"3.00","currency":"USD"}}
        product = {"@type":"Product", "name":title or self.name, "sku":"20081", "url":self.url, "offers":offer}
        storefront = f'<script>Shopify.shop = "cookware.myshopify.com";\nShopify.country = "{country}";</script>' if country else ""
        self.pages[self.url] = html(product["name"], storefront + '<script type="application/ld+json">' + json.dumps(product) + '</script>')

    def test_origin_discovery_opens_a_separate_us_offer(self):
        self.listing()
        subject = {"kind":"user-named","name":self.name}
        def search(query, language, **kwargs):
            return [self.url] if "US retail" in query else []
        with patch("evidence_prices.discover",side_effect=search):
            dossier = ep.product_evidence({},subject,"US_CN")
        price, = [r for r in dossier["facts"] if r["priceRole"] == "us-source-retail-ask"]
        self.assertFalse(dossier["observations"])
        self.assertEqual((price["recordUrl"],price["value"],price["variant"],price["country"]),(self.url,"USD 13.99",self.name,"US"))
        self.assertIn("Shopify.country", price["marketRecordLocator"])
        self.assertTrue(price["displayOnly"])
        self.assertFalse(price["useForCost"])
        stamp = datetime.now(timezone.utc)
        self.assertIsNone(market_offer(price, [], "CNY", {"CN"}, stamp))
        self.assertIsNone(market_offer(price, [], "USD", {"US"}, stamp))

    def test_only_exact_active_us_offers_qualify(self):
        for changes in ({"country":"CA"},{"country":None},{"title":"OXO Good Grips Pro Swivel Peeler"},
                        {"title":self.name+" 3-Pack"},{"availability":"https://schema.org/OutOfStock"},
                        {"priceValidUntil":"2021-12-31"},{"priceCurrency":"CAD"}):
            with self.subTest(changes=changes):
                self.listing(**changes)
                self.assertFalse(ep.merchant_record(self.url,self.name,"US_CN",us_sellers=True))
        self.listing(country=None,shipping_country="US")
        price, = ep.merchant_record(self.url,self.name,"US_CN",us_sellers=True)
        self.assertIn("shippingDestination",price["marketRecordLocator"])
        self.listing(country="CA",shipping_country="US")
        self.assertFalse(ep.merchant_record(self.url,self.name,"US_CN",us_sellers=True))

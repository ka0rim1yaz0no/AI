import json
import os
import unittest
from unittest.mock import patch

import pololu_shipping as pololu
from sources import SourceError


TITLE = "3pi+ 32U4 OLED Robot - Standard Edition (30:1 MP Motors), Assembled"
NAME = "Pololu " + TITLE
PRODUCT = pololu.ORIGIN + "/product/4975"
ALTERNATIVE = pololu.ORIGIN + "/product/4974"
CATEGORY = pololu.ORIGIN + "/category/280/3pi-plus-32u4-oled-robot"
ROBOTS = pololu.ORIGIN + "/robots.txt"
POLICY = ("<h3>Free shipping within the United States</h3><ul><li>Some items are offered with individual free shipping. "
          "Orders containing only these items are eligible for free shipping.</li></ul>")
STAMP = "2026-12-08T02:03:00+00:00"


def listing(*, title=TITLE, sku=4975, availability="InStock", badge="Free shipping in USA", form_sku=4975, order_url=PRODUCT, offer_fields=None):
    record = {"@type": "Product", "name": title, "sku": sku, "brand": "Pololu", "offers": {
        "@type": "Offer", "priceCurrency": "USD", "price": "194.95", "URL": order_url, "availability": availability, **(offer_fields or {})}}
    return (f'<h1>{title}</h1><script type="application/ld+json">{json.dumps(record)}</script>'
            f'<form data-product-id="{form_sku}" data-product-ui="short_order_form">'
            '<input name="product[quantity]" value="1">'
            f'<a class="shipping_info_popup_link" href="{pololu.FREE_LINK}" title="{badge}"></a></form>')


class PololuDelivery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch("pololu_shipping.pace"))
        self.pages = {ROBOTS: "User-agent: *\nDisallow: /search\n", PRODUCT: listing(), pololu.ORDERING: POLICY,
                      CATEGORY: f'<a href="{PRODUCT}">{TITLE}</a><a href="{ALTERNATIVE}">Different variant</a>'}
        self.opened = self.enterContext(patch("pololu_shipping.read_public", side_effect=self.read_page))

    def read_page(self, url, **_):
        body = self.pages[url]
        if isinstance(body, Exception):
            raise body
        return url, body

    def test_exact_catalog_name_binds_offer_and_shipping_policy(self):
        ask, delivery = pololu.observations(NAME, "CN_US", STAMP)
        self.assertEqual([call.args[0] for call in self.opened.call_args_list], [ROBOTS, CATEGORY, PRODUCT, pololu.ORDERING])
        self.assertEqual((ask["amount"], delivery["amount"], delivery["country"]), ("194.95", "0", "US"))
        self.assertEqual(delivery["sku"], "4975")
        self.assertEqual(delivery["recordUrl"], PRODUCT)
        self.assertEqual(delivery["guidanceUrl"], pololu.ORDERING+"#freeshipping")
        self.assertEqual(delivery["checkedAt"], STAMP)
        self.assertFalse(delivery["useForCost"])

    def test_sku_lookup_skips_category_with_no_native_search(self):
        self.assertEqual(len(pololu.observations("Pololu 4975", "CN_US", STAMP)), 2)
        self.assertEqual([call.args[0] for call in self.opened.call_args_list], [ROBOTS, PRODUCT, pololu.ORDERING])

    def test_source_market_retail_uses_separate_market_policy_and_has_no_export_shipping(self):
        self.pages[PRODUCT]=listing(badge="")
        offer,=pololu.us_retail("Pololu 4975",STAMP,source_only=True)
        self.assertEqual((offer["marketRecordUrl"],offer["availabilityStatus"]),(pololu.ORDERING+"#freeshipping","reported-available"))
        for terms in ({'priceValidUntil':'2020-01-01'},{'validFrom':'2040-01-01'},{'eligibleQuantity':2},
                      {'priceSpecification':{'price':5}},{'description':'Members only price'},{'seller':{'name':'Third party'}}):
            with self.subTest(terms=terms):
                self.pages[PRODUCT]=listing(offer_fields=terms)
                self.assertEqual(pololu.us_retail("Pololu 4975",STAMP,source_only=True),[])
        self.pages[PRODUCT]=listing(offer_fields={"@id":"#offer","description":"Current offer","seller":{"name":"Pololu"},"priceValidUntil":"2028-01-01"})
        self.assertEqual(pololu.us_retail("Pololu 4975",STAMP,source_only=True)[0]["expiresAt"],"2028-01-01")
        self.pages[PRODUCT]=listing()
        self.pages[pololu.ORDERING]="US dollars"
        self.assertEqual(pololu.us_retail("Pololu 4975",STAMP,source_only=True),[])

    def test_short_edition_name_is_exact_and_conflicting_ratio_is_rejected(self):
        short = "Pololu 3pi+ 32U4 OLED Robot Standard Edition Assembled"
        self.assertEqual(len(pololu.observations(short, "CN_US", STAMP)), 2)
        wrong = NAME.replace("30:1", "75:1")
        self.assertEqual(pololu.observations(wrong, "CN_US", STAMP), [])

    def test_shipping_boundary_rejects_unscoped_or_qualifying_threshold_badges(self):
        for product in (listing(badge="Free add-on shipping in USA"), listing(badge="Free shipping in USA over $100"),
                        listing(form_sku=4974), listing().replace('value="1"', 'value="5"')):
            with self.subTest(product=product):
                self.pages[PRODUCT] = product
                ask, = pololu.observations(NAME, "CN_US", STAMP)
                self.assertEqual(ask["priceRole"], "merchant-retail-ask")
        self.pages[PRODUCT] = listing()
        for invalid_policy in ("<h3>Free shipping within the United States</h3>", SourceError("Access denied")):
            with self.subTest(invalid_policy=invalid_policy):
                self.pages[pololu.ORDERING] = invalid_policy
                self.assertEqual(len(pololu.observations(NAME, "CN_US", STAMP)), 1)

    def test_offer_availability_variant_and_url_must_all_match(self):
        for product in (listing(availability="OutOfStock"), listing(title="A different product"),
                        listing(order_url=ALTERNATIVE), listing(sku=4974)):
            with self.subTest(product=product):
                self.pages[PRODUCT] = product
                self.assertEqual(pololu.observations(NAME, "CN_US", STAMP), [])

    def test_ambiguous_catalog_and_foreign_destinations(self):
        self.pages[CATEGORY] += f'<a href="{ALTERNATIVE}">{TITLE}</a>'
        self.assertEqual(pololu.observations(NAME, "CN_US", STAMP), [])
        self.opened.reset_mock()
        self.assertEqual(pololu.observations(NAME, "US_CN", STAMP), [])
        self.opened.assert_not_called()

    def test_robots_deny_before_product_access(self):
        self.pages[ROBOTS] = "User-agent: *\nDisallow: /product\n"
        with self.assertRaisesRegex(SourceError, "crawler policy excludes"):
            pololu.observations("Pololu 4975", "CN_US", STAMP)
        self.assertEqual([call.args[0] for call in self.opened.call_args_list], [ROBOTS])

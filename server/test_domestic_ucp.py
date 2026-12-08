import json
import unittest
from copy import deepcopy
from unittest.mock import patch

import domestic_ucp as ucp
from sources import SourceError, SourceHTTPError


ORIGIN = "https://aeropress.com"
LISTING = ORIGIN + "/products/aeropress-coffee-maker?variant=43833842598131"
VARIANT = "43833842598131"
CART_ID = "gid://shopify/Cart/test_cart?key=test_key"
LINE_ID = "gid://shopify/CartLine/test_line"
ENDPOINT = "https://aeropress-coffee.myshopify.com/api/ucp/mcp"


def money_rows(**values):
    return [{"type": key, "amount": value} for key, value in values.items()]


def cart(**changes):
    return {"currency":"USD", "id":CART_ID,
            "line_items":[{"id":LINE_ID, "quantity":1, "item":{"id":"gid://shopify/ProductVariant/"+VARIANT, "sku":"85A01"},
                           "totals":money_rows(subtotal=3995,items_discount=-799,total=3196)}],
            "totals":money_rows(subtotal=3995,items_discount=-799,fulfillment=795,tax=0,duty=0,total=3991),
            "fulfillment":{"methods":[{"type":"shipping", "selected_destination_id":"portland",
                                       "destinations":[{"id":"portland", **ucp.ADDRESS}],
                                       "groups":[{"selected_option_id":"standard", "options":[{"id":"standard",
                                                  "title":"Standard", "totals":money_rows(total=795)}]}]}]}, **changes}


class DomesticUcpTests(unittest.TestCase):
    def test_verified_quote_separates_item_discount_tax_shipping_and_total(self):
        quote = ucp.parse_quote(cart(),VARIANT,expected_mpn="85A01")
        self.assertEqual((quote["itemSubtotal"],quote["price"],quote["discount"],quote["shipping"],quote["tax"],quote["total"]),
                         ("39.95","31.96","7.99","7.95","0.00","39.91"))

    def test_reconciled_quote_preserves_omitted_tax_and_duty_as_null(self):
        got = ucp.parse_quote(cart(totals=money_rows(subtotal=3995,items_discount=-799,fulfillment=795,total=3991)),VARIANT)
        self.assertIsNone(got["tax"])
        self.assertIsNone(got["duty"])

    def test_wrong_variant_bundle_and_unbound_or_unpublished_shipping_are_rejected(self):
        original = cart()
        wrong_model = deepcopy(original)
        wrong_model["line_items"][0]["item"].update(sku="85C05", gtin="085276000855")
        wrong_zip = deepcopy(original)
        wrong_zip["fulfillment"]["methods"][0]["destinations"][0]["postal_code"] = "10001"
        bad_total = cart(totals=money_rows(subtotal=3995,items_discount=-799,fulfillment=795,tax=0,total=3992))
        no_freight = cart(totals=money_rows(subtotal=3995,items_discount=-799,tax=0,duty=0,total=3196))
        for invalid in (wrong_model, wrong_zip, bad_total, no_freight):
            with self.subTest(invalid=invalid):
                with self.assertRaises(SourceError):
                    ucp.parse_quote(invalid,VARIANT,expected_mpn="85A01",expected_gtin="085276000855")

    def test_configured_profile_from_same_shop_and_no_redirect_override(self):
        profile = {"ucp":{"version":ucp.VERSION,"capabilities":{"dev.ucp.shopping.cart":[],"dev.ucp.shopping.fulfillment":[]},
                          "services":{"dev.ucp.shopping":[{"endpoint":ENDPOINT,"version":ucp.VERSION,"transport":"mcp"}]}}}
        with patch.object(ucp,"read_public",return_value=(ORIGIN+ucp.PROFILE_PATH,json.dumps(profile))) as read:
            self.assertEqual(ucp.merchant_profile(ORIGIN,100),ENDPOINT)
            self.assertEqual(read.call_args.kwargs["redirects"],0)
        profile["ucp"]["services"]["dev.ucp.shopping"][0]["endpoint"] = "https://other.myshopify.com/api/ucp/mcp"
        with patch.object(ucp,"read_public",return_value=(ORIGIN+ucp.PROFILE_PATH,json.dumps(profile))):
            with self.assertRaises(SourceError):
                ucp.merchant_profile(ORIGIN,100)

    def test_updates_and_cancels_only_the_one_quote_without_buyer_data(self):
        commands = []

        def rpc(endpoint, tool, details, profile, deadline):
            commands.append((tool,deepcopy(details)))
            if tool == "create_cart":
                return cart(fulfillment={"methods":[]})
            if tool == "update_cart":
                return cart()
            return {"id":CART_ID}

        with patch.object(ucp,"merchant_profile",return_value=ENDPOINT),patch.object(ucp,"rpc_cart",side_effect=rpc):
            result = ucp.lookup_domestic_ucp(ORIGIN,LISTING,VARIANT)
        self.assertEqual(result["quote"]["total"],"39.91")
        self.assertEqual([command for command,_ in commands],["create_cart","update_cart","cancel_cart"])
        destination = commands[1][1]["cart"]["fulfillment"]["methods"][0]
        self.assertEqual(destination["line_item_ids"],[LINE_ID])
        self.assertEqual(set(destination["destinations"][0]),{"address_locality","address_region","postal_code","address_country"})
        self.assertEqual(commands[2][1],{"id":CART_ID})
        self.assertNotIn(CART_ID,str(result))

    def test_unknown_scope_and_restricted_publisher_fail_without_a_quote(self):
        with patch.object(ucp,"merchant_profile",side_effect=SourceHTTPError(403)) as open_profile:
            self.assertIsNone(ucp.lookup_domestic_ucp(ORIGIN,LISTING,VARIANT,postal_code="10001")["quote"])
            self.assertIsNone(ucp.lookup_domestic_ucp(ORIGIN,"https://example.net/products/other",VARIANT)["quote"])
            open_profile.assert_not_called()
            result = ucp.lookup_domestic_ucp(ORIGIN,LISTING,VARIANT)
        self.assertIsNone(result["quote"])
        self.assertEqual(result["attempts"][0]["httpStatus"],403)

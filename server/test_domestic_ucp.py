import json
import socket
import time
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


def catalog(**changes):
    product = {"title":"AeroPress Coffee Maker - Original", "url":ORIGIN+"/products/aeropress-coffee-maker",
               "variants":[{"id":"gid://shopify/ProductVariant/"+VARIANT, "sku":"85A01", "title":"Default Title",
                            "price":{"currency":"USD","amount":3995}, "availability":{"available":True}}], **changes}
    return {"products":[product]}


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

    def test_catalog_rejects_product_domain_model_pack_condition_and_ambiguous_variant(self):
        original = catalog()
        other_site = catalog(url="https://attacker.example/products/clone")
        bulk = catalog(title="AeroPress Coffee Maker - 20 Pack")
        conflicting = deepcopy(original)
        conflicting["products"][0]["variants"][0].update(sku="85C05",gtin="085276000855")
        used = deepcopy(original)
        used["products"][0]["variants"][0]["condition"] = ["secondhand"]
        minimum = deepcopy(original)
        minimum["products"][0]["variants"][0]["quantity_rule"] = {"min": 2}
        ambiguous = deepcopy(original)
        duplicate = {**ambiguous["products"][0]["variants"][0]}
        ambiguous["products"][0]["variants"].append(duplicate)
        for response in (other_site, bulk, conflicting, used, minimum, ambiguous):
            self.assertIsNone(ucp.matched_catalog_variant(response,ORIGIN,LISTING,VARIANT,"85A01","00085276000855"))

    def test_discovered_variant_requires_matching_official_domain_before_cart(self):
        document = {"ucp":{"version":ucp.VERSION,"capabilities":{key:[] for key in ucp.CART_CAPABILITIES},
                           "services":{"dev.ucp.shopping":[{"endpoint":ENDPOINT,"version":ucp.VERSION,"transport":"mcp"}]}}}
        with patch.object(ucp,"read_public",return_value=(ORIGIN+ucp.PROFILE_PATH,json.dumps(document))), \
             patch.object(ucp,"rpc_cart",side_effect=[cart(),{"id":CART_ID}]) as rpc:
            miss = ucp.quote_discovered_variant(ORIGIN,LISTING,VARIANT,merchant_domain="other.myshopify.com",expected_mpn="85A01")
            self.assertIsNone(miss["quote"])
            rpc.assert_not_called()
            got = ucp.quote_discovered_variant(ORIGIN,LISTING,VARIANT,merchant_domain="aeropress-coffee.myshopify.com",expected_mpn="85A01")
        self.assertEqual(got["quote"]["price"],"31.96")
        self.assertTrue(got["quote"]["cartCancelled"])
        self.assertEqual([call.args[1] for call in rpc.call_args_list],["create_cart","cancel_cart"])

    def test_public_rpc_rejects_private_and_mixed_addresses_without_opening_socket(self):
        public = (socket.AF_INET,socket.SOCK_STREAM,6,"",("8.8.8.8",443))
        local = (socket.AF_INET,socket.SOCK_STREAM,6,"",("127.0.0.1",443))
        with patch.object(ucp,"public_addresses",return_value=[public,local]),patch.object(ucp.socket,"socket") as connect:
            with self.assertRaisesRegex(SourceError,"public address"):
                ucp.post_public_rpc(ENDPOINT,b"{}",time.monotonic()+5)
            connect.assert_not_called()
            with self.assertRaisesRegex(SourceError,"supported HTTPS"):
                ucp.post_public_rpc(ENDPOINT+"?redirect=1",b"{}",time.monotonic()+5)

    def test_dynamic_profile_rejects_non_merchant_hosts_subdomains_and_redirect_paths(self):
        for endpoint in ("https://unrelated.example/api/ucp/mcp", "https://one.two.myshopify.com/api/ucp/mcp",
                         ENDPOINT+"/", "https://127.0.0.1/api/ucp/mcp", "https://aeropress.com:443/api/ucp/mcp"):
            self.assertFalse(ucp.scoped_endpoint(ORIGIN,endpoint))
        self.assertTrue(ucp.scoped_endpoint(ORIGIN,ENDPOINT))
        self.assertTrue(ucp.scoped_endpoint(ORIGIN,ORIGIN+ucp.RPC_PATH))

    def test_web_discovered_variant_checks_exact_catalog_pdp_before_cart(self):
        bound = catalog(url="https://www.aeropress.com/products/aeropress-coffee-maker")
        variant = bound["products"][0]["variants"][0]
        variant["inputs"] = [{"id":variant["id"],"match":"exact"}]
        with patch.object(ucp,"resolve_merchant_profile",return_value=ENDPOINT) as profile, \
             patch.object(ucp,"merchant_rpc",return_value=bound) as lookup, \
             patch.object(ucp,"rpc_cart",side_effect=[cart(),{"id":CART_ID}]) as cart_rpc:
            result = ucp.quote_verified_storefront_variant(ORIGIN,LISTING,VARIANT,expected_mpn="85A01")
        self.assertTrue(profile.call_args.kwargs["lookup"])
        self.assertEqual(lookup.call_args.args[1:3],("lookup_catalog",{"catalog":{"ids":[variant["id"]],
                         "context":{"address_country":"US","language":"en-US","currency":"USD"}}}))
        self.assertEqual(result["quote"]["catalogRecordUrl"],ENDPOINT)
        self.assertIn(VARIANT,result["quote"]["catalogRecordLocator"])
        self.assertTrue(result["quote"]["cartCancelled"])
        self.assertEqual([call.args[1] for call in cart_rpc.call_args_list],["create_cart","cancel_cart"])

    def test_web_discovered_variant_never_opens_cart_with_proxy_or_changed_listing(self):
        offsite = catalog(url="https://other.example/products/aeropress-coffee-maker")
        wrong_slug = catalog(url=ORIGIN+"/products/other-coffee-maker")
        wrong_variant = catalog(url=ORIGIN+"/products/aeropress-coffee-maker?variant=43833842598132")
        unavailable = catalog()
        unavailable["products"][0]["variants"][0]["availability"]["available"] = False
        wrong_currency = catalog()
        wrong_currency["products"][0]["variants"][0]["price"]["currency"] = "CAD"
        for response in (offsite,wrong_slug,wrong_variant,unavailable,wrong_currency):
            with patch.object(ucp,"resolve_merchant_profile",return_value=ENDPOINT), \
                 patch.object(ucp,"merchant_rpc",return_value=response), patch.object(ucp,"rpc_cart") as rpc:
                result = ucp.quote_verified_storefront_variant(ORIGIN,LISTING,VARIANT,expected_mpn="85A01")
            self.assertIsNone(result["quote"])
            self.assertEqual(result["attempts"][0]["status"],"opened-no-match")
            rpc.assert_not_called()

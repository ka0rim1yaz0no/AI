import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import ebay_auto
from delivered_offers import DELIVERED, same_catalog_item
from site_products import boundary
from sources import SourceError, SourceHTTPError
import tradelane_ebay as ebay


STAMP = "2026-12-09T02:00:00+00:00"
ITEM = "v1|123456789012|0"
URL = "https://www.ebay.com/itm/123456789012"
TITLE = "Example MR20 Cordless Drill"
CARD = {"marketplace":"mana-pool-us","status":"sourced","priceRole":"marketplace-completed-sale","packQuantity":1,
        "variant":"Nykthos, Shrine to Nyx · THS #223 · Simplified Chinese · Non-foil","condition":"Near Mint",
        "brand":"Wizards of the Coast","mpn":"834b27a0-dfd7-4f96-8cde-cacac4b24acc","bundleKey":"mtg-CS-NF"}


def rate(postal="97201", quantity=1, service="US_StandardSppedPAK", amount="10.00", country="US"):
    return {"shipToLocationUsedForEstimate":{"country":country,"postalCode":postal},"quantityUsedForEstimate":quantity,
            "shippingServiceCode":service,"shippingCost":{"value":amount,"currency":"USD"}}


def item(**fields):
    return {"itemId":ITEM,"itemWebUrl":URL,"title":TITLE,"buyingOptions":["FIXED_PRICE"],"conditionId":"1000",
            "estimatedAvailabilities":[{"estimatedAvailabilityStatus":"IN_STOCK"}],"seller":{"username":"sample-store"},
            "itemLocation":{"country":"CN","city":"Shanghai"}, "price":{"value":"29.99","currency":"USD"},
            "shippingOptions":[rate()], **fields}


class TradeLaneBrowseTests(unittest.TestCase):
    def test_requires_approved_api_and_excludes_other_destinations(self):
        with patch.object(ebay_auto,"configured",return_value=False), patch.object(ebay_auto,"browse_record") as request:
            result = ebay.duty_paid_lookup({"name":TITLE},"CN_US",product_urls=[URL])
            self.assertEqual(result["rows"],[])
            self.assertEqual((result["attempts"][0]["status"],result["attempts"][0]["url"]),("requires-approved-api",URL))
            self.assertEqual(ebay.duty_paid_lookup({"name":TITLE},"CN_US",postal_code="85032"),{"rows":[],"attempts":[]})
            request.assert_not_called()

    def test_returned_location_and_service_bind_the_total_to_exact_portland_order(self):
        def browse(path, **kwargs):
            self.assertEqual(kwargs["postal_code"],"97201")
            self.assertTrue(kwargs["shipping"])
            if path.startswith("item_summary/search?"):
                args = parse_qs(urlsplit(path).query)
                self.assertEqual(args["q"],[TITLE])
                self.assertIn("itemLocationCountry:CN",args["filter"][0])
                data = {"itemSummaries":[{"itemId":ITEM}]}
            else:
                self.assertIn("quantity_for_shipping_estimate=1",path)
                data = item(shippingOptions=[rate("85032",amount="0"),rate(quantity=2,amount="0"),
                                             rate(service="US_SPEEDPAK_EU_DDU",amount="0"),rate()])
            return ebay_auto.API+path,data
        with patch.object(ebay_auto,"configured",return_value=True), patch.object(ebay_auto,"browse_record",side_effect=browse), \
             patch.object(ebay,"now",return_value=STAMP), patch.object(ebay,"policy_proof"):
            result = ebay.duty_paid_lookup({"name":TITLE},"CN_US")
        total = next(row for row in result["rows"] if row["priceRole"] == DELIVERED)
        self.assertEqual((total["amount"],total["postalCode"],total["seller"],total["variant"]),("39.99","97201","sample-store",TITLE))
        self.assertEqual(len(total["calculationInputs"]),5)
        self.assertIn("shippingOptions[3]",total["formula"] + " " + total["recordLocator"])
        self.assertIn("2025",total["calculationInputs"][2]["conditions"])
        self.assertTrue(total["offerRecordEndpoint"].startswith(ebay_auto.API+"item/"))

    def test_catalog_identifier_can_bind_a_selected_merchant_variant(self):
        variant = "v1|123456789012|123456789"
        gtin = "00856789012345"
        record = item(itemId=variant,title="Kitchen Example hand grinder, steel burr",gtin=gtin,
                      localizedAspects=[{"name":"Color","value":"Black"}],primaryItemGroup={"itemGroupId":"group"})
        product = {"name":"Kitchen Example grinder","gtin":gtin,"color":"Black"}
        landed = ebay.evidence(variant,ebay_auto.API,ebay.validate_offer(variant,record,product,[],"97201",boundary(STAMP)),
                              product["name"],STAMP,"97201")[-1]
        self.assertEqual(landed["recordUrl"],URL+"?var=123456789")
        self.assertEqual(landed["gtin"],gtin)
        with self.assertRaises(SourceError):
            ebay.validate_offer(variant,record,{**product,"color":"Blue"},[],"97201",boundary(STAMP))
        with self.assertRaises(SourceError):
            ebay.validate_offer(variant,{**record,"gtin":"99856789012345"},product,[],"97201",boundary(STAMP))

    def test_missing_duty_terms_or_permission_yields_no_total(self):
        with patch.object(ebay_auto,"configured",return_value=True), patch.object(ebay,"now",return_value=STAMP):
            with patch.object(ebay_auto,"browse_record",return_value=(URL,item())), \
                 patch.object(ebay,"policy_proof",side_effect=SourceError("Missing fee terms")):
                self.assertFalse(ebay.duty_paid_lookup({"name":TITLE},"CN_US",product_urls=[URL])["rows"])
            with patch.object(ebay_auto,"browse_record",side_effect=SourceHTTPError(429)) as request:
                self.assertFalse(ebay.duty_paid_lookup({"name":TITLE},"CN_US",product_urls=[URL])["rows"])
                request.assert_called_once()

    def test_ambiguous_card_language_printing_and_condition_are_rejected(self):
        name = "Nykthos, Shrine to Nyx THS #223 Simplified Chinese Near Mint"
        book = {"name":name}
        exact = "Nykthos, Shrine to Nyx THS-223 Simplified Chinese Regular Near Mint"
        for title in (exact.replace("Simplified Chinese","Chinese"),exact.replace("THS-223","THS-222"),
                      exact.replace("Simplified","Traditional"),exact.replace("Regular","Foil"),exact+" playset",
                      exact+" damaged",exact+" reprint"):
            with self.subTest(title=title), self.assertRaises(SourceError):
                ebay.validate_offer(ITEM,item(title=title,conditionId="4000",condition="Ungraded"),book,[CARD],"97201",boundary(STAMP))
        verified = ebay.validate_offer(ITEM,item(title=exact,conditionId="4000",condition="Ungraded"),book,[CARD],"97201",boundary(STAMP))
        landed = ebay.evidence(ITEM,ebay_auto.API,verified,name,STAMP,"97201")[-1]
        self.assertTrue(same_catalog_item(landed,CARD))

    def test_inactive_lots_wrong_products_and_tax_exceptions_are_rejected(self):
        for delta in ({"itemLocation":{"country":"US"}},{"lotSize":2},{"title":TITLE+" storage case"},
                      {"conditionId":"3000","condition":"Used"},{"itemEndDate":"2026-12-08T02:00Z"},
                      {"estimatedAvailabilities":[]},{"price":{"value":"2490","currency":"USD"}},
                      {"shippingOptions":[rate("85032")]},{"shippingOptions":[{**rate(),"importCharges":{"value":"3"}}]}):
            with self.subTest(delta=delta),self.assertRaises(SourceError):
                ebay.validate_offer(ITEM,item(**delta),{"name":TITLE},[],"97201",boundary(STAMP))
        with self.assertRaisesRegex(SourceError,"Oregon"):
            ebay.validate_offer(ITEM,item(title="Example Bourbon Whiskey"),{"name":"Example Bourbon Whiskey"},[],"97201",boundary(STAMP))

    def test_existing_browse_transport_applies_selected_zip_header(self):
        path = "item/v1%7C123456789012%7C0?quantity_for_shipping_estimate=1"
        with patch.object(ebay_auto,"access_token",return_value="test"), patch.object(ebay_auto,"http_json",return_value={}) as http:
            ebay_auto.browse_record(path,shipping=True,postal_code="97201")
        self.assertEqual(http.call_args.args[1]["X-EBAY-C-ENDUSERCTX"],"contextualLocation=country%3DUS%2Czip%3D97201")

    def test_policies_require_current_text_covering_duty_fees_and_state_tax(self):
        rules = "13th june'2025 · less than us$2,500 (including shipping costs) · all shipments use delivered duty paid"
        terms = "speedpak from china, buyers will see prices that include all tariffs and fees"
        tax = "oregon doesn't have a general sales or use/transaction tax"
        with patch.object(ebay,"policy_text",side_effect=[rules,terms,tax]):
            ebay.policy_proof(1)
        with patch.object(ebay,"policy_text",side_effect=[rules,terms,"check checkout"]):
            with self.assertRaisesRegex(SourceError,"Oregon"):
                ebay.policy_proof(1)

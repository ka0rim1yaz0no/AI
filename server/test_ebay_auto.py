import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from urllib.parse import parse_qs, quote, urlsplit

import ebay_auto as ebay
import conversation
import marketplace
from sources import SourceError, SourceHTTPError


ITEM = "v1|123456789012|0"
TITLE = "ACME 100 Cordless Drill"
ITEM_URL = "https://www.ebay.com/itm/123456789012"
ITEM_API = ebay.API+"item/"+quote(ITEM,safe="")+"?quantity_for_shipping_estimate=1"
SCOPE = ("184655","Cordless Drills","")
STAMP = "2026-12-08T19:00:00+00:00"


def listing(**fields):
    return {"itemId":ITEM, "itemWebUrl":ITEM_URL, "title":TITLE, "conditionId":"1000", "categoryId":"184655",
            "buyingOptions":["FIXED_PRICE"], "price":{"currency":"USD", "value":"1234.50"}, **fields}


def option(postal, value, quantity=1):
    return {"shippingCost":{"currency":"USD", "value":value}, "quantityUsedForEstimate":quantity,
            "shipToLocationUsedForEstimate":{"country":"US", "postalCode":postal}}


class EbayBrowse(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_EBAY_BROWSE_TOKEN":"", "EBAY_CLIENT_ID":"", "EBAY_CLIENT_SECRET":""}))
        self.enterContext(patch.object(ebay,"_token_cache",None))

    def test_credentials_are_optional_and_api_rejects_unsupported_targets(self):
        with patch.object(ebay,"http_json") as send:
            self.assertFalse(ebay.configured())
            with self.assertRaises(SourceError):
                ebay.browse_record("https://example.com/")
            with self.assertRaises(SourceError):
                ebay.browse_record("item_summary/search?q=drills")
            send.assert_not_called()

    def test_concurrent_requests_reuse_one_application_token(self):
        with patch.dict(os.environ,{"EBAY_CLIENT_ID":"id", "EBAY_CLIENT_SECRET":"secret"}), \
             patch.object(ebay,"http_json",return_value={"access_token":"v^mock#token", "expires_in":7200}) as send:
            self.assertTrue(ebay.configured())
            with ThreadPoolExecutor(max_workers=5) as pool:
                self.assertEqual(list(pool.map(ebay.access_token,[time.monotonic()+5]*5)),["v^mock#token"]*5)
            send.assert_called_once()
            url, headers, _, data = send.call_args.args
            self.assertEqual(url,ebay.OAUTH)
            self.assertEqual(headers["Authorization"],"Basic aWQ6c2VjcmV0")
            self.assertEqual(parse_qs(data.decode())["grant_type"],["client_credentials"])

    def test_static_token_and_exact_shipping_request(self):
        path = urlsplit(ITEM_API).path.split("/buy/browse/v1/",1)[1]+"?quantity_for_shipping_estimate=1"
        with patch.dict(os.environ,{"AISSISTLY_EBAY_BROWSE_TOKEN":"configured-token"}), \
             patch.object(ebay,"http_json",return_value=listing()) as send:
            source, _ = ebay.browse_record(path,shipping=True)
        self.assertEqual(source,ITEM_API)
        self.assertEqual(send.call_args.args[1]["X-EBAY-C-ENDUSERCTX"],"contextualLocation=country%3DUS%2Czip%3D10001")
        self.assertEqual(send.call_args.args[1]["Authorization"],"Bearer configured-token")

    def test_asking_price_and_shipping_have_independent_evidence(self):
        row = ebay.listing(ITEM,TITLE,listing(price={"currency":"USD","value":"1234.5"},
                            shippingOptions=[option("90001","0"),option("10001","0",quantity=2),option("10001","8.1")],
                            estimatedAvailabilities=[{"estimatedSoldQuantity":0}]),ITEM_API,SCOPE,STAMP)
        self.assertEqual((row["price"],row["sales"]["count"]),("1234.50",0))
        self.assertEqual(row["shipping"]["amount"],"8.10")
        self.assertEqual(row["shipping"]["locator"],"shippingOptions[2].shippingCost")
        self.assertEqual(row["sales"]["locator"],"estimatedAvailabilities[0].estimatedSoldQuantity")
        self.assertIsNone(ebay.shipping_estimate({"shippingOptions":[option("90001","0")]}))
        self.assertEqual(ebay.shipping_estimate({"shippingOptions":[option("10001","0")]})["amount"],"0.00")
        for invalid in ("NaN","Infinity","-5","1,234.50","1e2","9.999",4):
            self.assertIsNone(ebay.usd({"currency":"USD","value":invalid}))
        self.assertIsNone(ebay.usd({"currency":"CAD","value":"9.95"}))

    def test_missing_and_conflicting_estimates_are_not_zero_or_a_winner(self):
        item = listing(price={"currency":"USD","value":"12.34"},
                       estimatedAvailabilities=[{"estimatedSoldQuantity":True},{"estimatedSoldQuantity":4},{"estimatedSoldQuantity":9}])
        row = ebay.listing(ITEM,TITLE,item,ITEM_API,SCOPE,STAMP)
        self.assertNotIn("count",row["sales"])
        self.assertEqual([c["count"] for c in row["sales"]["conflicts"]],[4,9])
        self.assertEqual(ebay.estimated_sales(listing(estimatedAvailabilities=[{}, None, {"estimatedSoldQuantity":-1}])),{})

    def test_variants_wrong_ids_and_expired_offers_are_rejected(self):
        for fields in ({"itemId":ITEM.replace("|0","|1")}, {"primaryItemGroup":{"itemGroupId":"group"}},
                       {"itemEndDate":"2026-12-07T00:00:00Z"}, {"itemWebUrl":"https://example.com/itm/123456789012"},
                       {"categoryId":"42"}, {"conditionId":"3000"}, {"buyingOptions":["AUCTION"]}):
            with self.subTest(fields=fields), self.assertRaises(SourceError):
                ebay.listing(ITEM,TITLE,listing(**fields),ITEM_API,SCOPE,STAMP)

    def test_search_keeps_successful_details_when_another_search_is_unavailable(self):
        def browse(path, **kwargs):
            if "category_ids=42275" in path:
                raise SourceHTTPError(403)
            if path.startswith("item_summary/"):
                params = parse_qs(urlsplit(path).query)
                self.assertIn("deliveryPostalCode:10001",params["filter"][0])
                row = {"itemId":ITEM,"title":TITLE}
                return ebay.API+path,{"itemSummaries":[row,row]}
            return ITEM_API,listing(price={"currency":"USD","value":"34.50"})
        with patch.object(ebay,"browse_record",side_effect=browse), patch.object(ebay,"now",return_value=STAMP):
            batch = ebay.collect([SCOPE,("42275","Angle Grinders","")])
        self.assertEqual(len(batch["records"]),1)
        self.assertEqual(batch["checkedCount"],1)
        self.assertEqual([entry["status"] for entry in batch["attempts"]],["opened","unavailable","opened"])
        self.assertNotIn("count",batch["records"][0]["sales"])

    def test_conversation_preserves_evidence_and_reopens_it_on_recheck(self):
        row = ebay.listing(ITEM,TITLE,listing(estimatedAvailabilities=[{"estimatedSoldQuantity":12}],
                           shippingOptions=[option("10001","0")]),ITEM_API,SCOPE,STAMP)
        batch = {"records":[row], "attempts":[], "searched":[SCOPE[1]], "checkedCount":1}
        chart = {"categories":[SCOPE[1]], "records":[], "attempts":[], "scopeKind":"category"}
        ask = {"direction":"CN_US", "query":"Compare estimated units sold for cordless drills on eBay"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0", "AISSISTLY_EBAY_BROWSE_TOKEN":"mock-token"}), \
             patch.object(ebay,"collect",return_value=batch) as collect, \
             patch.object(marketplace.ebay_bestsellers,"category_rank",return_value=chart):
            report=conversation.respond(ask)
            repeated=conversation.respond({**ask,"query":"Recheck sources"},report)
        self.assertEqual(collect.call_count,2)
        self.assertEqual(collect.call_args.args[0],[SCOPE])
        self.assertEqual(repeated["verification"]["request"],ask["query"])
        self.assertEqual(report["marketplace"]["status"],"opened")
        self.assertEqual(report["productCandidates"][0]["productUrl"],ITEM_URL)
        rows=report["marketplace"]["highlights"]
        self.assertEqual([(r["label"],r["value"],r["recordUrl"],r["condition"]) for r in rows],
                         [("Asking price","USD 1234.50",ITEM_API,"New"),("Buyer shipping to ZIP 10001","USD 0.00",ITEM_API,"New"),
                          ("Estimated sold","12",ITEM_API,"New")])
        self.assertNotIn("sellingPrice",report["economicInputs"])

    def test_no_browse_lookup_for_a_dated_or_location_filtered_rank(self):
        chart = {"categories":[SCOPE[1]], "records":[], "attempts":[], "scopeKind":"category"}
        for query in ("Compare estimated units sold today for cordless drills on eBay",
                      "Best selling cordless drills on eBay for buyers in China",
                      "Compare estimated units sold for cordless drills on eBay in the last 30 days"):
            with self.subTest(query=query), patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0", "AISSISTLY_EBAY_BROWSE_TOKEN":"mock-token"}), \
                 patch.object(ebay,"collect") as collect, patch.object(marketplace.ebay_bestsellers,"category_rank",return_value=chart):
                r=conversation.respond({"direction":"CN_US", "query":query})
                collect.assert_not_called()
                self.assertEqual(r["decision"]["verdict"],"Pending verification")

    def test_inline_profit_uses_scenario_inputs_and_requires_the_fixed_ebay_fee(self):
        subject={"name":TITLE,"productUrl":ITEM_URL,"recordUrl":ITEM_API,"recordLocator":ITEM+" · title","checkedAt":STAMP}
        base={"marketplace":{"platform":"eBay","categoryRanking":{}}, "query":"Check eBay drills and profit.",
              "productCandidates":[subject], "answer":"Research answer", "sections":[], "sources":[]}
        payload={"direction":"CN_US", "query":base["query"]}
        fields=("profit. Quantity 10, supplier unit price USD 20, freight USD 40, insurance USD 0, all entry charges USD 30, "
                "selling price USD 50, eBay fee 10%, fulfillment USD 2 per sale, sell all units.")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            base["marketplace"]["categoryRanking"]["analysisRequest"]=fields
            incomplete=marketplace.estimate_ranked_item(payload,base)
            self.assertEqual(incomplete["investmentContext"]["channel"],"eBay")
            self.assertIn("confirmed flat selling fee per sale",incomplete["answer"])
            self.assertNotIn("projected order contribution is",incomplete["answer"])
            base["marketplace"]["categoryRanking"]["analysisRequest"]=fields+"\nFlat selling fee USD 0.40 per sale."
            complete=marketplace.estimate_ranked_item(payload,base)
        self.assertIn("projected order contribution is USD 156.00",complete["answer"])
        self.assertEqual(complete["investmentContext"]["candidates"][0]["name"],TITLE)

    def test_inline_ranked_product_costing_starts_without_supplier_inputs(self):
        subject={"name":TITLE,"productUrl":ITEM_URL,"recordUrl":ITEM_API,"recordLocator":ITEM+" · title","checkedAt":STAMP}
        base={"marketplace":{"platform":"eBay","categoryRanking":{"analysisRequest":"profit for product 1"}},
              "query":"Check eBay drills and profit for product 1.","productCandidates":[subject,{"name":"Other fixture model"}],
              "answer":"Research answer","sections":[],"sources":[]}
        payload={"direction":"CN_US","query":base["query"]}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            report=marketplace.estimate_ranked_item(payload,base)
            base["marketplace"]["categoryRanking"]["analysisRequest"]="complete details"
            descriptive=marketplace.estimate_ranked_item(payload,base)
            base["marketplace"]["categoryRanking"]["analysisRequest"]="profit"
            ambiguous=marketplace.estimate_ranked_item(payload,base)
        self.assertEqual(report["investmentContext"]["selected"],0)
        self.assertEqual(report["productEvidence"]["subject"],TITLE)
        self.assertEqual(report["economicInputs"]["quantity"],1)
        self.assertNotIn("unitPrice",report["economicInputs"])
        self.assertNotIn("inlineEstimate",descriptive)
        self.assertNotIn("inlineEstimate",ambiguous)

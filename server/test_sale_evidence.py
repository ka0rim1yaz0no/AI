import unittest

from sale_evidence import sales_for_offers

STAMP="2026-12-15T00:00:00+00:00"
STORE={"url":"https://example.com/products/mug","price":20,"condition":"new","brand":"Example","mpn":"AB23",
       "packQuantity":1,"dutyTreatment":"included","shippingPostalCode":"97201","shippingLocator":"catalog option",
       "dutyEvidence":{"recordUrl":"https://example.com/policy"},"taxEvidence":{"recordUrl":"https://example.gov/tax"},
       "expiresAt":"2026-12-15T00:05:00Z","salesTax":0,"shippingEstimate":6,"deliveredEstimate":26}
SOURCE={"checkedAt":STAMP,"observationDate":"2026-12-13","marketplace":"ebay-us","country":"US",
        "status":"sourced","currency":"USD","recordUrl":"https://example.com/item/10","recordLocator":"sold item 10",
        "transactionId":"10","quantity":1}
SALE={**SOURCE,"priceRole":"marketplace-completed-sale","brand":"Example","condition":"new","mpn":"AB23",
      "saleMarketType":"consumer-resale","saleState":"completed","priceBasis":"item-only","packQuantity":1,
      "variant":"Example AB23 ceramic mug","amount":"50.00"}
POSTAGE={**SOURCE,"amount":"6.00","sourceName":"USPS"}
CHARGES=[{**SOURCE,"priceRole":"marketplace-sale-buyer-shipping","amount":"0.00"},
         {**SOURCE,"priceRole":"marketplace-sale-fulfillment","amount":"4.25"},
         {**SOURCE,"priceRole":"marketplace-completed-sale-fee","amount":"7.20"}]


def check(rows, store=STORE, qty=1, stamp=STAMP):
    result={"translatedQuery":"ceramic mug","chinaStores":{"quantity":1,"postalCode":"97201","listings":[store]}}
    evidence=sales_for_offers(result,{"rows":rows},qty,POSTAGE,stamp=stamp)
    return evidence["byOffer"].get(STORE["url"],{})


class TestSaleEvidence(unittest.TestCase):
    def test_complete_transaction_charges(self):
        item=check([SALE,*CHARGES])
        self.assertEqual(item["projectedNet"],"12.55")
        self.assertNotIn("screen",item)

    def test_missing_charge_is_not_zero(self):
        for bad in [{**CHARGES[0],"transactionId":"11"}, {**CHARGES[0],"currency":"CNY"}]:
            item=check([SALE,bad,*CHARGES[1:]])
            self.assertNotIn("projectedNet",item)
            self.assertEqual(item["screen"]["modeledNet"],"10.80")
        self.assertNotIn("projectedNet",check([SALE,*CHARGES,CHARGES[0]]))

    def test_reject_expired_changed_or_incomplete_delivery(self):
        for change in ({"dutyTreatment":"checkout"},{"expiresAt":STAMP},{"shippingPostalCode":"90210"},
                       {"salesTax":1},{"shippingEstimate":None},{"deliveredEstimate":23},{"shippingLocator":""}):
            self.assertEqual(check([SALE,*CHARGES],{**STORE,**change}),{})
        self.assertEqual(check([SALE,*CHARGES],qty=2),{})

    def test_reject_wrong_sku_or_wrong_market_and_category_statistics(self):
        for change in ({"color":"red"},{"condition":"used"},{"brand":"Other"},{"packQuantity":2},
                       {"mpn":"AB24"},{"country":"CA"},{"comparisonOnly":True},{"priceRole":"category-sold-benchmark"},
                       {"observationDate":"2026-12-17"},{"observationDate":"2026-08-06"},{"saleState":"cancelled"}):
            item=check([{**SALE,**change},*CHARGES])
            self.assertNotIn("sale",item)
            self.assertNotIn("modeledNet",item["screen"])
        self.assertNotIn("sale",check([SALE,{**SALE,"amount":"1.50"},*CHARGES]))

    def test_older_fees_and_postage_expire(self):
        self.assertNotIn("screen",check([], {**STORE,"expiresAt":"2027-01-01"},stamp="2026-12-22T00:00:00Z"))

    def test_category_records_not_attributed_to_an_unrelated_pack(self):
        result={"translatedQuery":"packing cubes","chinaStores":{"quantity":1,"postalCode":"97201","listings":[STORE]}}
        evidence=sales_for_offers(result,{"rows":[]},1,POSTAGE,stamp=STAMP)
        self.assertIn("206548908994",[s["transactionId"] for s in evidence["sales"]])
        self.assertNotIn("sale",evidence["byOffer"][STORE["url"]])

    def test_matched_sample_is_exact_recent_same_venue_and_newest_first(self):
        earlier = {**SALE,"amount":"38.00","transactionId":"11","observationDate":"2026-12-10"}
        other = {**earlier, "marketplace":"other-market"}
        wrong = {**earlier, "transactionId":"12", "packQuantity":2}
        item = check([earlier, SALE, dict(SALE), other, wrong, *CHARGES])
        self.assertEqual([r["transactionId"] for r in item["sampleSales"]], ["10","11"])
        self.assertEqual(item["sale"], SALE)
        self.assertEqual(item["projectedNet"], "12.55")

    def test_repeated_transaction_cannot_hide_a_conflict_or_cancellation(self):
        for change in ({"saleState":"cancelled"}, {"quantity":True}, {"condition":"used"},
                       {"color":"blue"}, {"amount":"12.345"}, {"currency":"EUR"},
                       {"disputed":True}, {"refunded":True}, {"brand":"Other"}, {"checkedAt":"2026-12-17"}):
            with self.subTest(change=change):
                for rows in ([SALE,{**SALE, **change}], [{**SALE, **change},SALE]):
                    self.assertNotIn("sale", check([*rows,*CHARGES]))

    def test_normalizes_gtin_without_counting_placeholder_identifiers(self):
        row = {**SALE,"gtin":"719812200811","mpn":None}
        offer = {**STORE,"gtin":"00719812200811","mpn":None}
        self.assertEqual(check([row],offer)["sale"],row)
        for bad in ("unknown","000000000000","719812200812"):
            self.assertNotIn("sale",check([{**row,"gtin":bad}],{**offer,"gtin":bad}))
        self.assertNotIn("sale",check([{**SALE,"mpn":"N/A"}],{**STORE,"mpn":"N/A"}))

    def test_known_package_too_heavy_for_default_or_wrong_currency(self):
        item=check([{**SALE,"packagedWeightLb":"6.1"}])
        self.assertIn("sale",item)
        self.assertNotIn("screen",item)
        self.assertFalse(check([SALE],{**STORE,"currency":"CNY"}))
        self.assertFalse(check([],{**STORE,"packagedWeightLb":"2"}))
        self.assertFalse(check([],{**STORE,"dutyEvidence":None}))
        self.assertFalse(check([],qty=True))

    def test_documented_weight_never_uses_a_lighter_band_or_mixed_dates(self):
        heavier = {**STORE,"packagedWeightLb":"1.4"}
        two = {**POSTAGE,"amount":"7.50","weightLb":2,"zone":1}
        rate = {**POSTAGE,"weightLb":1,"alternatives":[two,{**two,"weightLb":5,"amount":"11.80"}]}
        result = {"translatedQuery":"ceramic mug","chinaStores":{"quantity":1,"postalCode":"97201","listings":[heavier]}}
        pair = sales_for_offers(result,{},1,rate,stamp=STAMP)["byOffer"][STORE["url"]]
        self.assertEqual(pair["screen"]["postage"]["weightLb"],2)
        self.assertEqual(pair["screen"]["postage"]["alternatives"][0]["weightLb"],5)
        for bad in ({"checkedAt":"2026-12-13"},{"zone":2},{"sourceName":"Other"},{"amount":0}):
            self.assertFalse(sales_for_offers(result,{},1,{**rate,"alternatives":[{**two,**bad}]},stamp=STAMP)["byOffer"])

    def test_no_cross_package_or_postage_substitution(self):
        matched = {**SALE,"packQuantity":6,"countBasis":"pack"}
        offer = {**STORE,"packQuantity":6,"countBasis":"pack"}
        self.assertEqual(check([matched],offer)["sale"],matched)
        for basis in (None, "piece","component"):
            self.assertNotIn("sale",check([{**matched,"countBasis":basis}],offer))
        result={"translatedQuery":"ceramic mug","chinaStores":{"quantity":1,"postalCode":"97201","listings":[STORE]}}
        for changed in ({"effectiveDate":"2026-12-16"},{"sourceName":"Other"},{"country":"CA"},{"amount":"14.555"}):
            self.assertFalse(sales_for_offers(result,{},1,{**POSTAGE,**changed},stamp=STAMP)["byOffer"])

    def test_exact_book_requires_the_publisher_copy_check(self):
        code="9781649374042"
        book={**SALE,"marketplace":"pangobooks-us","mpn":None,"variant":"Fourth Wing · ISBN "+code,
              "isbn":code,"gtin":code,"bookTitle":"Fourth Wing","standardCopyConfirmed":True}
        store={**STORE,"gtin":code,"mpn":None}
        def lookup(term,sale):
            result={"translatedQuery":term,"chinaStores":{"quantity":1,"postalCode":"97201","listings":[store]}}
            return sales_for_offers(result,{"rows":[sale]},1,POSTAGE,stamp=STAMP)
        for term in (code, "Fourth Wing by Rebecca Yarros"):
            item=lookup(term,book)["byOffer"][store["url"]]
            self.assertEqual(item["sale"],book)
            self.assertNotIn("screen",item)
        self.assertFalse(lookup("Other Title",book)["sales"])
        self.assertNotIn("sale", lookup(code,{**book,"standardCopyConfirmed":False})["byOffer"][store["url"]])

    def test_references_are_separate_and_hold_original_market_and_currency(self):
        def query(term):
            result={"translatedQuery":term,"chinaStores":{"quantity":1,"postalCode":"97201","listings":[STORE]}}
            evidence=sales_for_offers(result,archive,1,POSTAGE,stamp=STAMP)
            self.assertFalse(evidence["sales"])
            self.assertNotIn("sale",evidence["byOffer"][STORE["url"]])
            return evidence["references"]
        foreign={**SALE,"priceRole":"camera-archive-completed-sale","currency":"GBP","market":"United Kingdom",
                 "value":"GBP 50.00","variant":"Fujifilm X-Pro2","recordLocator":"Row 23"}
        bid={**SALE,"priceRole":"auction-archive-hammer","marketplace":"GovDeals","location":"Toledo, Ohio",
             "recordLocator":"Auction proof","variant":"Creality Ender-3 V2 3D Printer"}
        card={**SALE,"marketplace":"mana-pool-us","marketplaceVariantId":"some-card","evidenceMode":"publisher-api",
              "variant":"Vivi Ornitier · FIN #248 · English · Non-foil",
              "soldAt":"2026-12-13T01:05:00Z","recordLocator":"Row 25","market":"United States and Canada"}
        del card["country"],card["transactionId"]
        archive={"rows":[foreign,bid,card,{**foreign,"observationDate":"2025-11-01","recordLocator":"Row 22"}]}
        self.assertFalse(query("ceramic mugs"))
        for term, currency in [("Fujifilm X-Pro2","GBP"),("Creality Ender-3 V2 3D Printer","USD"),
                               ("MTG Vivi Ornitier FIN #248","USD")]:
            row, = query(term)
            self.assertEqual(row["currency"],currency)
            self.assertTrue(row["comparisonOnly"] and row["specialistSale"] and not row["useForCost"])
        archive["rows"].append({**card,"amount":"60.00"})
        self.assertFalse(query("MTG Vivi Ornitier FIN #248"))

    def test_package_count_and_aliases_resolve_without_relabeling_kits(self):
        def result(query):
            return sales_for_offers({"translatedQuery":query},{},1,stamp=STAMP)
        self.assertEqual(result("packing cubes 6 pack")["sales"][0]["packQuantity"],6)
        self.assertFalse(result("packing cubes 8 pack")["sales"])
        self.assertEqual(result("OXO Swivel Peeler 20081")["sales"][0]["mpn"],"20081")
        self.assertFalse(result("new Rigol DS1054Z")["sales"])
        kit=result("FNIRSI HS-02A kit")
        self.assertFalse(kit["sales"])
        self.assertEqual(kit["references"][0]["priceRole"],"marketplace-comparable-sale")
        self.assertTrue(kit["references"][0]["comparisonOnly"])
        self.assertNotIn("_aliases", kit["references"][0])
        self.assertFalse(result("FNIRSI HS-02B kit")["references"])

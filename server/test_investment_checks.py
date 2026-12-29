import os
import unittest
from datetime import date
from unittest.mock import patch

import county_sales
import investment_checks as checks


class CostChecks(unittest.TestCase):
    def market_report(self, *records, quantity=1, destination="USA"):
        return {"checkedAt":"2026-12-08T10:00:00Z", "description":"Packing cube", "answer":"Existing analysis.",
                "investmentContext":{"goal":"profit","destination":destination}, "economicInputs":{"quantity":quantity},
                "productEvidence":{"facts":list(records)}}

    def test_category_checkout_is_retail_evidence_without_a_profit_or_cost_ceiling(self):
        from evidence_prices import scope_destination_retail
        from resale_economics import public_resale_basis
        from site_products import boundary

        offer = {"priceRole":"merchant-retail-ask", "status":"sourced", "country":"US", "currency":"USD",
                 "checkedAt":"2026-12-08T10:00:00Z", "observationDate":"2026-12-08", "unit":"one retail pack",
                 "value":"USD 6.99", "amount":"6.99", "brand":"Acme", "variant":"Acme Makeup Wipes, 30 count",
                 "recordUrl":"https://retailer.example/products/wipes", "recordLocator":"variant 12",
                 "evidenceMode":"live-merchant-cart-quote"}
        shipping = {**offer, "priceRole":"merchant-buyer-shipping"}
        total = {**offer, "priceRole":"merchant-checkout-delivered-price"}
        imported = {**offer, "crossBorderOffer":True, "shipsFromCountry":"CN"}
        anonymous = {**offer, "brand":"", "variant":"makeup wipes"}
        exact = dict(offer)
        report = self.market_report(offer, shipping, total, imported, anonymous)
        scope_destination_retail(report["productEvidence"], {"name":"makeup wipes"}, "CN_US")
        self.assertTrue(all(row["comparisonOnly"] and row["evidenceScope"] == "destination-retail"
                            for row in (offer, shipping, total, anonymous)))
        self.assertNotIn("evidenceScope", imported)
        self.assertNotIn("sections", checks.add_market_break_even(report))
        self.assertIsNone(public_resale_basis([offer, shipping, total], {}, boundary(report["checkedAt"])))

        scope_destination_retail({"facts":[exact]}, {"name":offer["variant"]}, "CN_US")
        self.assertFalse(exact["comparisonOnly"])
        self.assertEqual(checks.add_market_break_even(self.market_report(exact))["sections"][0]["items"][0]["value"], "USD 6.99")

    def test_named_item_uses_a_single_merchant_htsus_code_as_a_base_rate_lead(self):
        report = self.market_report()
        report["direction"] = "CN_US"
        row = {"label":"Merchant’s US tariff classification", "priceRole":"merchant-us-tariff-code", "status":"sourced",
               "recordUrl":"https://seller.example/products/packing-cube", "recordLocator":"Product › HTSUS",
               "checkedAt":report["checkedAt"], "matchedProduct":report["description"], "variant":report["description"],
               "value":"4202.92.31.31"}
        report["sections"] = [{"title":"Product evidence", "items":[row]}]
        tariff = {"label":"USITC published General column", "tariffLine":"4202.92.31", "value":"17.6%",
                  "recordLocator":"4202.92.31 · General column", "recordUrl":"https://hts.usitc.gov/?query=42029231",
                  "checkedAt":report["checkedAt"], "sourceName":"USITC", "status":"sourced"}
        with (patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(checks, "lookup", return_value=([], None)),
              patch.object(checks, "customs_record", return_value=([tariff], None)) as official):
            checks.add_cost_checks(report, {"query":"Packing cube"})
        official.assert_called_once_with("4202.92.31.31", checks.HTS)
        self.assertIn("merchant’s published", report["answer"])
        self.assertEqual(tariff["calculationInputs"][0]["recordUrl"], row["recordUrl"])
        self.assertEqual(report["economicInputs"], {"quantity":1})

    def test_recent_county_catalog_price_supports_a_source_linked_ceiling(self):
        row={"priceRole":"county-catalog-price","status":"sourced","checkedAt":"2026-12-08T10:00:01+00:00",
             "observationDate":"2026-11-29","country":"US","currency":"USD","value":"USD 12.99",
             "variant":"Packing cube","unit":"listed package","availabilityStatus":"out-of-stock",
             "recordUrl":"https://catalog.example/item/123","recordLocator":"Item 123 · catalog price"}
        report=checks.add_market_break_even(self.market_report(row,quantity=3))
        figure=report["sections"][0]["items"][0]
        self.assertEqual(figure["label"],checks.BREAK_EVEN)
        self.assertEqual(figure["value"],"USD 38.97")
        self.assertEqual(figure["formula"],"3 × USD 12.99 = USD 38.97")
        self.assertEqual(figure["recordUrl"],row["recordUrl"])
        self.assertEqual(figure["observationDate"],row["observationDate"])
        self.assertEqual(report["economicInputs"],{"quantity":3})
        self.assertIn("If 3 listed units sell",report["answer"])
        self.assertIn("dated catalog price",report["answer"])
        self.assertFalse(figure["useForCost"])

    def test_exact_offer_delivery_can_establish_market_but_currency_alone_cannot(self):
        offer={"priceRole":"merchant-retail-ask","status":"sourced","checkedAt":"2026-12-08T10:00:00Z",
               "observationDate":"2026-12-08","currency":"USD","value":"USD 19.95","variant":"Packing cube",
               "unit":"listed offer","sku":"135","recordUrl":"https://store.example/products/packing-cube",
               "recordLocator":"Product.Offer.price"}
        matching={**offer,"priceRole":"merchant-buyer-shipping","country":"US"}
        for candidate in (offer,{**offer,"country":"CA"},{**matching,"sku":"136"},
                          {**matching,"variant":"Packing cube 2-pack"}):
            self.assertNotIn("sections",checks.add_market_break_even(self.market_report(offer,candidate)))
        report=checks.add_market_break_even(self.market_report(offer,matching))
        self.assertEqual(report["sections"][0]["items"][0]["value"],"USD 19.95")
        self.assertNotIn("sections",checks.add_market_break_even(self.market_report(offer,matching,destination="China")))

    def test_unverified_stale_or_expired_offer_cannot_support_a_ceiling(self):
        current={"priceRole":"merchant-retail-ask","status":"sourced","checkedAt":"2026-12-08T10:00:00Z",
                 "observationDate":"2026-12-08","country":"US","currency":"USD","value":"USD 18.50",
                 "variant":"Packing cube","unit":"listed item","recordUrl":"https://store.example/products/cube",
                 "recordLocator":"Product.Offer.price"}
        for changed in ({"status":"unverified"},{"observationDate":"2026-11-28"},{"expiresAt":"2026-12-07"}, {"crossBorderOffer":True},
                        {"checkedAt":"2026-12-06T10:00:00Z"},{"value":"USD 0.00"},{"quantity":2}):
            with self.subTest(changed=changed):
                self.assertNotIn("sections",checks.add_market_break_even(self.market_report({**current,**changed})))
        declared=self.market_report(current)
        declared["economicInputs"]["sellingPrice"]=28
        self.assertNotIn("sections",checks.add_market_break_even(declared))

    def test_valid_upfront_subtotal_sets_a_conditional_allowance(self):
        current={"priceRole":"merchant-retail-ask","status":"sourced","checkedAt":"2026-12-08T10:00:00Z",
                 "observationDate":"2026-12-08","country":"US","currency":"USD","value":"USD 18.50",
                 "variant":"Packing cube","unit":"listed item","recordUrl":"https://store.example/products/cube",
                 "recordLocator":"Product.Offer.price"}

        def estimate(valid_until):
            report=self.market_report(current)
            report.update(kind="trade",direction="CN_US")
            basis={"label":"Supplier cost per purchased unit","status":"user-provided","value":"USD 12.00",
                   "unit":"item","currency":"USD","validUntil":valid_until,"checkedAt":report["checkedAt"]}
            subtotal={"label":"Known upfront subtotal","status":"calculated","value":"USD 17.00","unit":"USD",
                      "formula":"USD 12.00 goods + USD 5.00 freight","source":"Scenario calculation","checkedAt":report["checkedAt"]}
            report["economicInputs"].update(unitPrice=12.0,freight=5.0)
            report["inputSources"]={"unitPrice":basis}
            report["sections"]=[{"title":"Quoted scenario inputs","items":[basis]},
                                {"title":"Scenario calculations","items":[subtotal]}]
            return checks.add_market_break_even(report)

        report=estimate("2026-12-09")
        _, allowance = report["sections"][-1]["items"]
        self.assertEqual(allowance["label"],checks.REMAINING_ALLOWANCE)
        self.assertEqual(allowance["value"],"USD 1.50")
        self.assertEqual(allowance["formula"],"USD 18.50 − USD 17.00 = USD 1.50")
        self.assertIn("selling fees and other charges",allowance["conditions"])
        self.assertNotIn("sellingPrice",report["economicInputs"])
        self.assertEqual(len(estimate("2026-12-07")["sections"][-1]["items"]),1)

    def test_break_even_prefers_published_goods_and_excise_over_goods_alone(self):
        current={"priceRole":"county-catalog-price","status":"sourced","checkedAt":"2026-12-08T10:00:00Z",
                 "observationDate":"2026-12-08","country":"US","currency":"USD","value":"USD 18.50",
                 "variant":"Example spirits","unit":"listed bottle","recordUrl":"https://store.example/products/spirits",
                 "recordLocator":"Product.Offer.price"}
        report=self.market_report(current)
        report["direction"]="CN_US"
        goods={"label":"Mainland acquisition","priceRole":"china-goods-scenario","status":"calculated","amount":"15.00",
               "quantity":1,"currency":"USD","checkedAt":report["checkedAt"],"formula":"USD 15.00 acquisition"}
        subtotal={**goods,"label":"Published-cost subtotal","priceRole":"published-cost-subtotal","amount":"17.14",
                  "formula":"USD 15.00 + USD 2.14 = USD 17.14","calculationInputs":[{"label":"Standard excise"}]}
        report["sections"]=[{"items":[goods,subtotal]}]
        checks.add_market_break_even(report)
        _, allowance = report["sections"][-1]["items"]
        self.assertEqual(allowance["value"],"USD 1.36")
        self.assertIn("the standard federal excise scenario",allowance["conditions"])
        self.assertEqual(allowance["calculationInputs"],subtotal["calculationInputs"])

    def test_mainland_retail_purchase_scenario_converts_without_setting_quote_or_profit_inputs(self):
        offer={"priceRole":"china-seller-ask","status":"sourced","checkedAt":"2026-12-08T10:00:00Z",
               "observationDate":"2026-12-08","currency":"CNY","country":"CN","value":"CNY 56.00",
               "variant":"Packing cube","unit":"listed item","recordUrl":"https://cn.example/products/cube",
               "recordLocator":"Product.Offer.price"}
        resale={**offer,"priceRole":"merchant-retail-ask","currency":"USD","country":"US","value":"USD 20.00",
                "recordUrl":"https://us.example/products/cube"}
        fx={"rawRate":"7","observationDate":"2026-12-04","recordUrl":checks.H10}
        report={**self.market_report(offer,resale),"direction":"CN_US"}
        checks.add_china_goods_scenario(report,fx)
        checks.add_market_break_even(report)
        goods,=report["sections"][0]["items"]
        _,allowance=report["sections"][1]["items"]
        self.assertEqual((goods["value"],goods["recordUrl"],goods["guidanceUrl"]),("USD 8.00",offer["recordUrl"],checks.H10))
        self.assertEqual(allowance["value"],"USD 12.00")
        self.assertEqual(report["economicInputs"],{"quantity":1})
        without_market={**self.market_report({**offer,"country":"HK"}),"direction":"CN_US"}
        checks.add_china_goods_scenario(without_market,fx)
        self.assertNotIn("sections",without_market)

    def test_name_only_report_gets_fee_references_without_assuming_applicability(self):
        report = self.market_report()
        report["checkedAt"] = "2026-12-08T15:00:00Z"
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(checks, "lookup", return_value=([], "No FX")) as lookup:
            checks.add_cost_checks(report, {})
        lookup.assert_called_once_with("fx", False)
        rows = report["sections"][-1]["items"]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["generalReference"] and not row["useForCost"] for row in rows))
        self.assertEqual(report["economicInputs"], {"quantity": 1})

    def test_reference_conversion_leaves_transaction_inputs_intact(self):
        state={"goal":"landed-cost","destination":"USA","fields":{"unitPrice":{"amount":"35","currency":"CNY","text":"CNY 35 per piece"},
               "quantity":{"amount":"10"},"freight":{"amount":"8.50","currency":"USD","text":"USD 8.50 per shipment"}}}
        report={"description":"Packing cube","investmentContext":state,"answer":"Goods quote received.","economicInputs":{}}
        record={"url":checks.H10,"checkedAt":"2026-12-08T10:00:00Z","text":"1 USD = 7.0 CNY",
                "effectiveDate":"2026-12-04","publishedDate":"2026-12-07","provider":"Federal Reserve H.10"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"now",return_value="2026-12-08T10:00:00Z"),patch.object(checks,"federal_exchange",return_value=record):
            checks.add_cost_checks(report,{"_freshSources":True})
        self.addCleanup(checks._records.clear)
        self.assertIn("USD 5.00 per unit",report["answer"])
        self.assertIn("USD 58.50 before remaining import charges",report["answer"])
        self.assertEqual(report["economicInputs"],{})
        row=report["sections"][-1]["items"][0]
        self.assertEqual(row["observationDate"],"2026-12-04")
        self.assertEqual(row["unit"],"USD per quoted unit")
        self.assertFalse(row["useForCost"])

    def test_unavailable_reference_retains_the_order(self):
        report={"description":"Linen napkins","investmentContext":{"goal":"landed-cost"},"answer":"Existing calculation"}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],"Publisher unavailable")):
            checks.add_cost_checks(report,{})
        self.assertEqual(report["costSourceChecks"][0]["status"],"unavailable")
        self.assertEqual(report["answer"],"Existing calculation")

    def test_cost_report_opens_the_exact_hts_line_without_using_its_rate(self):
        report={"description":"Packing cube","economicInputs":{},
                "investmentContext":{"goal":"landed-cost","destination":"USA"},"answer":"Existing order."}
        url="https://hts.usitc.gov/reststop/exportList?from=4202.92.31.31"
        record={"url":url,"generalRate":"17.6%","description":"Specific scoped product",
                "row":{"checkedAt":"2026-12-08T00:16:00+00:00","status":"sourced"}}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],None)), \
             patch.object(checks,"exact_tariff_line",return_value=record) as reader:
            checks.add_cost_checks(report,{"query":"Check tariff and shipping for HTS 4202923131"})
        reader.assert_called_once_with("4202.92.31.31")
        row=report["sections"][0]["items"][0]
        self.assertEqual(row["recordUrl"],url)
        self.assertFalse(row["useForCost"])
        self.assertIn("17.6% in the General column",report["answer"])
        self.assertEqual(report["economicInputs"],{})

    def test_statistical_suffix_and_parent_have_distinct_record_links(self):
        prefix="https://hts.usitc.gov/reststop/exportList?from="
        child,parent="4202.92.31.31","4202.92.31"
        with patch.object(checks,"exact_tariff_line",side_effect=[
            {"url":prefix+child,"generalRate":""},
            {"url":prefix+parent,"generalRate":"17.6%","description":"Scope","row":{"status":"sourced"}},
        ]) as read:
            rows,error=checks.customs_record(child,checks.HTS)
        self.assertIsNone(error)
        self.assertEqual([call.args[0] for call in read.call_args_list],[child,parent])
        self.assertEqual(rows[0]["recordUrl"],prefix+parent)
        self.assertEqual(rows[0]["guidanceUrl"],prefix+child)
        self.assertFalse(rows[0]["useForCost"])

    def test_general_column_scenario_uses_only_a_stated_customs_value(self):
        row={"value":"17.6%","recordUrl":"https://hts.usitc.gov/reststop/exportList?from=4202.92.31","useForCost":False}
        result=checks.general_duty_example(row,{"amount":"250","currency":"USD"})
        self.assertEqual(result["value"],"USD 44.00")
        self.assertEqual(result["recordUrl"],row["recordUrl"])
        self.assertFalse(result["useForCost"])
        self.assertIsNone(checks.general_duty_example(row,{"amount":"250","currency":"CNY"}))
        self.assertIsNone(checks.general_duty_example({**row,"value":"3¢/kg + 17.6%"},{"amount":"250","currency":"USD"}))

    def test_china_import_vat_reference_is_attributed_and_kept_out_of_cost_inputs(self):
        url="https://shanghai.chinatax.gov.cn/zcfw/zcfgk/zzs/202412/t474694.html"
        html=("<p>第十四条 进口货物的组成计税价格为关税计税价格加上关税和消费税。"
              "国务院另有规定的，从其规定。</p><p>第十五条</p><p>自2026年1月1日起施行</p>")
        report={"description":"Ceramic mug","economicInputs":{},
                "investmentContext":{"goal":"landed-cost","destination":"China"},"answer":"Existing order."}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],None)), \
             patch("reference_checks.public",return_value=(url,html)) as reader:
            checks.add_cost_checks(report,{"query":"What about import VAT and shipping?"})
        reader.assert_called_once_with(url)
        row=report["sections"][0]["items"][0]
        self.assertEqual(row["sourceName"],"PRC VAT Law")
        self.assertEqual(row["effectiveDate"],"2026-01-01")
        self.assertFalse(row["useForCost"])
        self.assertEqual(report["sources"][0]["url"],url)
        self.assertIn("Under Article 14 of the PRC VAT Law",report["answer"])
        self.assertEqual(report["economicInputs"],{})

    def test_product_name_alone_checks_the_prc_standard_vat_rate(self):
        url="https://shanghai.chinatax.gov.cn/zcfw/zcfgk/zzs/202412/t474694.html"
        html=("<p>第十条 增值税税率：</p><p>（一）纳税人销售货物，进口货物，除本条第二项、第四项、第五项规定外，税率为百分之十三。"
              "</p><p>第十一条</p><p>第十四条 进口货物的组成计税价格为关税计税价格加上关税和消费税。"
              "国务院另有规定的，从其规定。</p><p>第十五条</p><p>自2026年1月1日起施行。</p>")
        report={"description":"Ceramic mug","economicInputs":{"quantity":1},
                "investmentContext":{"goal":"profit","destination":"China"},"answer":"Existing order."}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],None)), \
             patch("reference_checks.public",return_value=(url,html)):
            checks.add_cost_checks(report,{"query":"Ceramic mug"})
        rate=next(row for section in report["sections"] for row in section["items"] if row["label"]=="China standard goods VAT rate")
        self.assertEqual((rate["value"],rate["effectiveDate"],rate["recordUrl"]),("13%","2026-01-01",url))
        self.assertFalse(rate["useForCost"])
        self.assertEqual(report["economicInputs"],{"quantity":1})

    def test_selected_bottle_uses_the_live_full_excise_formula_but_keeps_other_costs_separate(self):
        rate="DISTILLED SPIRITS – General Tax Rate on Domestic Removals or Imports All Proof Gallons (Rate per Proof Gallon) $13.50"
        conversion="Distilled spirits conversion factor: 1 proof liter = 0.264172 proof gallon"
        brand="SMIRNOFF No. 21 Vodka. Distilled From Grain. 40% Alc/Vol. 750ML"
        report={"description":"Smirnoff Vodka 750 mL","economicInputs":{"quantity":3},
                "investmentContext":{"goal":"profit","destination":"USA"},"answer":"Existing order."}
        def publisher(*urls):
            return [brand] if urls==(checks.us_excise.SMIRNOFF,) else [rate,conversion]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}),patch.object(checks,"lookup",return_value=([],None)), \
             patch.object(checks.us_excise,"official_text",side_effect=publisher):
            checks.add_cost_checks(report,{"query":"Smirnoff Vodka 750 mL"})
        row=report["sections"][0]["items"][0]
        self.assertEqual((row["priceRole"],row["value"]),("us-distilled-spirits-excise","USD 6.42"))
        self.assertEqual(row["recordUrl"],checks.us_excise.RATES)
        self.assertEqual(len(row["calculationInputs"]),2)
        self.assertIn("Customs duty",row["conditions"])
        self.assertFalse(row["useForCost"])
        self.assertEqual(report["economicInputs"],{"quantity":3})
        for name in ("Smirnoff Vodka 1.75 L", "Smirnoff Spicy Tamarind 750 mL", "Smirnoff No. 57 Vodka 750 mL"):
            self.assertFalse(checks.us_excise.eligible({**report,"description":name}))

    def test_county_beer_pack_calculates_only_the_standard_excise_component(self):
        item = {":id":"row-4dqa-jbgk~ztn2", ":updated_at":"2026-12-08T13:00:37.194Z", "code":"10112",
                "description":"ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)", "category":"DOMESTIC BOTTLE BEER",
                "size":"6pk", "totalinventory":"4944", "price":"12.99"}
        stamp = "2026-12-08T15:00:00Z"
        url = county_sales.INVENTORY + "?%24where=code+%3D+%2710112%27"
        catalog = county_sales.catalog_price(item, url, stamp, date(2026, 12, 8))
        report = {**self.market_report(catalog), "description":"Allagash White 6-Pack", "direction":"CN_US"}
        published = (
            "$16.00BEER – General Tax Rate on Domestic Removals or ImportsBeer removed by:Standard U.S. importerAll Barrels(Rate per Barrel)$18.00WINE",
            "One barrel equals 31 U.S. gallons.",
            "3.785 liters = 1 gallon1 gallon = 128 fluid ounces1 pound",
        )
        with (patch.dict(os.environ, {"AISSISTLY_OFFLINE":"0"}), patch.object(checks,"lookup", return_value=([], None)),
              patch.object(checks.us_excise, "official_text", return_value=published) as official):
            checks.add_cost_checks(report, {"query":report["description"]})
        official.assert_called_once_with(checks.us_excise.RATES, checks.us_excise.BEER_BARREL, checks.us_excise.LIQUID_GALLON)
        row = report["sections"][0]["items"][0]
        self.assertEqual((row["priceRole"], row["value"]), ("us-beer-excise", "USD 0.33"))
        self.assertIn("6 × 12 U.S. fl oz", row["formula"])
        self.assertEqual(row["calculationInputs"][0]["recordUrl"], url)
        self.assertTrue(row["displayOnly"])
        self.assertFalse(row["useForCost"])
        self.assertEqual(report["economicInputs"], {"quantity":1})

        for invalid in (
            {**catalog, "variant":"ALLAGASH WHITE 6/4 NR - 12.0Z (6-Pack)"},
            {**catalog, "variant":"ALLAGASH WHITE 4/6 NR (6-Pack)"},
            {**catalog, "countyCategory":"NON ALCOHOLIC BEER"},
            {**catalog, "observationDate":"2026-10-01"},
            {**catalog, "recordUrl":"https://example.org/catalog"},
        ):
            self.assertFalse(checks.us_excise.eligible({**report, "productEvidence":{"facts":[invalid]}}))
        conflict = {**catalog, "variant":"ALLAGASH WHITE 4/6 NR - 16 FL OZ (6-Pack)"}
        self.assertFalse(checks.us_excise.eligible({**report, "productEvidence":{"facts":[catalog, conflict]}}))
        self.assertFalse(checks.us_excise.eligible({**report, "direction":"US_CN"}))
        self.assertFalse(checks.us_excise.eligible({**report, "investmentContext":{
            "destination":"USA", "fields":{"quantity":{"text":"Quantity: one case"}},
        }}))

    def test_different_county_beer_uses_its_own_pack_size(self):
        item = {":id":"row-2abc-1234~ab98", ":updated_at":"2026-12-08T13:00:00Z", "code":"12345",
                "description":"EXAMPLE BEER 6/4 CAN - 16 FL OZ (4-Pack)", "category":"IMPORTED CAN BEER",
                "size":"4pk", "totalinventory":"100", "price":"14.99"}
        url = county_sales.INVENTORY + "?%24where=code+%3D+%2712345%27"
        catalog = county_sales.catalog_price(item, url, "2026-12-08T16:00:00Z", date(2026, 12, 8))
        report = {**self.market_report(catalog, quantity=3), "description":"Example Beer 4-Pack", "direction":"CN_US"}
        published = ("Beer – General Tax Rate on Domestic Removals or Imports All Barrels (Rate per Barrel) $18.00",
                     "One barrel equals 31 U.S. gallons.", "1 gallon = 128 fluid ounces")
        with patch.object(checks.us_excise, "official_text", return_value=published):
            self.assertEqual(checks.us_excise.amount(report)["value"], "USD 0.87")

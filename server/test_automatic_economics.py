import unittest

from automatic_economics import (
    DELIVERED_MINIMUM, EXCISE, FREIGHT_SHORTFALL, GOODS_TARGET_MINIMUM, MINIMUM, PARTIAL, POSTAGE, TARGET_MINIMUM,
    add_freight_screen, add_published_costs,
)


CHECKED = "2026-12-08T08:00:00+00:00"


def record(label, amount, status="sourced", **extra):
    return {"label": label, "value": "USD " + amount, "amount": amount,
            "recordUrl": "https://example.test/records/sku1", "recordLocator": label,
            "variant": "Fixture product", "unit": "listed unit", "currency": "USD",
            "checkedAt": CHECKED, "observationDate": CHECKED[:10], "status": status, **extra}


def report(direction, *rows, quantity=1, **fields):
    return {"direction": direction, "checkedAt": CHECKED, "description": "Fixture product",
            "economicInputs": {"quantity": quantity}, "investmentContext": {"fields": fields},
            "sections": [{"title": "Opened records", "items": list(rows)}]}


def goods_offer():
    url = "https://example.test/products/b-171/"
    return record("Published merchandise ask", "19.00", priceRole="merchant-retail-ask", offerBasis="exact-sku",
                  purchaseVariantVerified=True, crossBorderOffer=True, country="CN", shipsFromCountry="CN",
                  destinationCountry="US", destinationEligibility="address-not-verified", quantity=1, packQuantity=1,
                  minimumOrderQuantity=1, sku="B-171-WHT", availabilityStatus="reported-available",
                  conditions="In stock at the one-piece price. Freight and import charges are additional.",
                  offerRecordUrl=url, recordUrl=url, variant="B-171-WHT, white")


class AutomaticEconomicsTests(unittest.TestCase):
    def test_delivered_purchase_adds_a_resale_threshold_without_filling_profit(self):
        goods = record("Retail offer", "140.80")
        delivery = record("Delivery", "7.95")
        cost = record("Seller delivered price", "148.75", "calculated", priceRole="merchant-delivered-landed-cost",
                      route="CN_US", conditions="Import charges included.", calculationInputs=[goods, delivery])
        case = add_published_costs(report("CN_US", cost))
        threshold, = case["sections"][-1]["items"]
        self.assertEqual((threshold["label"], threshold["value"]), (DELIVERED_MINIMUM, "USD 148.75"))
        self.assertEqual(threshold["calculationInputs"], [goods, delivery])
        self.assertIn("before selling fees", threshold["conditions"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})
        before_import = {**cost, "priceRole": "merchant-price-and-international-delivery"}
        partial, = add_published_costs(report("CN_US", before_import))["sections"][-1]["items"]
        self.assertEqual(partial["label"], MINIMUM)
        self.assertIn("any buyer-paid import charges", partial["conditions"])
        for other in (report("US_CN", cost), report("CN_US", cost, quantity=2)):
            self.assertEqual(len(add_published_costs(other)["sections"]), 1)

    def test_delivered_purchase_uses_requested_margin_and_rounds_floor_up(self):
        target = {"amount": "30", "currency": "%"}
        for route, currency, landed, expected in (
            ("CN_US", "USD", "148.75", "212.50"), ("US_CN", "CNY", "29.60", "42.29"),
        ):
            with self.subTest(route=route):
                price = {**record("Exact product", landed), "currency": currency, "value": f"{currency} {landed}"}
                cost = {**price, "priceRole": "merchant-delivered-landed-cost", "status": "calculated",
                        "route": route, "conditions": "One unit delivered, import charges included.",
                        "calculationInputs": [price]}
                case = add_published_costs(report(route, cost, target=target))
                break_even, floor = case["sections"][-1]["items"]
                self.assertEqual(break_even["label"], DELIVERED_MINIMUM)
                self.assertEqual((floor["label"], floor["value"], floor["amount"]), (TARGET_MINIMUM, f"{currency} {expected}", expected))
                self.assertEqual(floor["calculationInputs"][0], price)
                self.assertEqual(floor["calculationInputs"][1]["value"], "30%")
                self.assertIn("before selling fees", floor["conditions"])
                self.assertIn("completed sales", floor["conditions"])
                self.assertFalse(floor["useForCost"])
                self.assertEqual(case["economicInputs"], {"quantity": 1})

    def test_margin_floor_requires_complete_current_delivery_and_positive_achievable_target(self):
        cost = record("Seller delivered price", "70.00", "calculated", priceRole="merchant-delivered-landed-cost",
                      route="CN_US", conditions="Import charges included.", calculationInputs=[record("Offer", "70.00")])
        valid = {"amount": "20", "currency": "%"}
        cases = [
            (cost, {"amount": "100", "currency": "%"}, 1),
            (cost, {"amount": "0", "currency": "%"}, 1),
            (cost, {"amount": "20", "currency": "USD"}, 1),
            (cost, valid, 2),
            ({**cost, "priceRole": "merchant-price-and-international-delivery"}, valid, 1),
            ({**cost, "calculationInputs": []}, valid, 1),
            ({**cost, "priceValidUntil": "2026-12-06"}, valid, 1),
        ]
        for delivery, target, quantity in cases:
            result = add_published_costs(report("CN_US", delivery, target=target, quantity=quantity))
            labels = {row["label"] for section in result["sections"] for row in section["items"]}
            self.assertNotIn(TARGET_MINIMUM, labels)

    def test_exact_one_piece_goods_support_a_distinct_target_floor_without_delivery(self):
        price = goods_offer()
        target = {"amount": "30", "currency": "%"}
        case = add_published_costs(report("CN_US", price, target=target))
        subtotal, break_even, floor = case["sections"][-1]["items"]
        self.assertEqual((subtotal["label"], subtotal["value"]), (PARTIAL, "USD 19.00"))
        self.assertEqual((break_even["label"], break_even["value"]), (MINIMUM, "USD 19.00"))
        self.assertEqual((floor["label"], floor["value"]), (GOODS_TARGET_MINIMUM, "USD 27.15"))
        self.assertEqual(floor["priceRole"], "published-cost-resale-floor")
        self.assertEqual(floor["status"], "calculated")
        self.assertTrue(floor["displayOnly"])
        self.assertFalse(floor["useForCost"])
        self.assertIn("excludes international freight, duties, taxes, clearance, fulfillment and selling fees", floor["conditions"])
        self.assertIn("needs an address check", floor["conditions"])
        self.assertEqual(floor["calculationInputs"][0]["recordUrl"], price["recordUrl"])
        self.assertEqual(floor["calculationInputs"][0]["value"], price["value"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})

    def test_goods_floor_rejects_listing_scope_stale_and_nonmatching_offers(self):
        price = goods_offer()
        target = {"amount": "30", "currency": "%"}
        for changes in (
            {"crossBorderOffer": False}, {"destinationCountry": "CN"}, {"shipsFromCountry": "TW"},
            {"offerBasis": "listing-model", "purchaseVariantVerified": False, "sku": None},
            {"observationDate": "2026-12-07"}, {"checkedAt": "2026-12-06T08:00:00Z"},
            {"minimumOrderQuantity": 5}, {"packQuantity": 2}, {"availabilityStatus": "out-of-stock"},
            {"priceRole": "shortlist-seller-ask"}, {"offerRecordUrl": "https://example.test/other"},
        ):
            with self.subTest(changes=changes):
                case = add_published_costs(report("CN_US", {**price, **changes}, target=target))
                self.assertEqual(len(case["sections"]), 1)
        for case in (
            report("US_CN", price, target=target), report("CN_US", price, quantity=2, target=target),
            report("CN_US", price, {**price, "amount": "23.00"}, target=target),
        ):
            self.assertEqual(len(add_published_costs(case)["sections"]), 1)

    def test_exact_goods_price_without_delivery_appears_in_cost_estimates(self):
        price = goods_offer()
        case = report("CN_US", price)
        case["investmentContext"]["goal"] = "landed-cost"
        add_published_costs(case)
        subtotal, = case["sections"][-1]["items"]
        self.assertEqual((subtotal["label"], subtotal["value"]), (PARTIAL, "USD 19.00"))
        self.assertEqual(subtotal["calculationInputs"][0]["recordUrl"], price["recordUrl"])
        self.assertIn("duty, tax and entry fees remain separate", subtotal["conditions"])
        self.assertFalse(subtotal["useForCost"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})

    def test_published_parcel_is_conditional_and_keeps_both_exact_sources(self):
        price = record("US retail asking price", "15.95", priceRole="us-source-retail-ask", country="US")
        freight = record(POSTAGE, "22.40", quantity="1 parcel")
        case = report("US_CN", price, freight)
        add_published_costs(case)
        subtotal, minimum = case["sections"][-1]["items"]
        self.assertEqual((subtotal["label"], subtotal["value"]), (PARTIAL, "USD 38.35"))
        self.assertEqual((minimum["label"], minimum["value"]), (MINIMUM, "USD 38.35"))
        self.assertEqual([r["recordLocator"] for r in subtotal["calculationInputs"]], [price["label"], freight["label"]])
        self.assertTrue(subtotal["conditional"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})
        for unsuitable in (report("US_CN", price, freight, quantity=6),
                           report("US_CN", price, freight, freight={"amount": "6"}),
                           report("US_CN", freight)):
            add_published_costs(unsuitable)
            self.assertEqual(len(unsuitable["sections"]), 1)
        expired = {**freight, "expiresAt": "2026-12-01"}
        partial = add_published_costs(report("US_CN", price, expired))["sections"][-1]["items"][0]
        self.assertEqual(partial["value"], "USD 15.95")

    def test_standard_excise_is_one_cost_component_for_the_same_quantity(self):
        price = record("Retail goods at reference FX", "8.25", "calculated", priceRole="china-goods-scenario")
        excise = record("Standard federal excise component", "2.14", "calculated", priceRole=EXCISE, quantity="1")
        case = add_published_costs(report("CN_US", price, excise))
        subtotal, minimum = case["sections"][-1]["items"]
        self.assertEqual((subtotal["value"], minimum["value"]), ("USD 10.39", "USD 10.39"))
        self.assertIn("remaining duty", subtotal["conditions"])
        mismatch = add_published_costs(report("CN_US", price, {**excise, "quantity": "6"}))
        self.assertEqual([row["label"] for row in mismatch["sections"][-1]["items"]], [MINIMUM])

    def test_freight_shortfall_uses_the_current_carrier_base_and_destination_price(self):
        price = record("US retail asking price", "13.99", priceRole="merchant-retail-ask", country="US")
        freight = {**record("DHL parcel base", "505.00"), "currency": "CNY", "value": "CNY 505.00", "country": "US",
                   "shippingRole": "carrier-base-tariff", "shippingTerms": "DHL Express; China to USA; qualifying 0.5 kg parcel"}
        subtotal = {**freight, "shippingRole": "carrier-shipping-benchmark", "amount": "736.04"}
        fx = {**record("Federal Reserve H.10 rate", "6.6701"), "rawRate": "6.6701", "value": "6.6701 CNY per USD"}
        case = report("CN_US", subtotal, freight, fx)
        case["productEvidence"] = {"observations": [price]}
        add_freight_screen(case)
        figure, = case["sections"][-1]["items"]
        self.assertEqual((figure["label"], figure["value"]), (FREIGHT_SHORTFALL, "USD 61.72 shortfall"))
        self.assertEqual([r["label"] for r in figure["calculationInputs"]], [freight["label"], price["label"], fx["label"]])
        self.assertIn("would increase the loss", figure["conditions"])
        self.assertEqual(case["economicInputs"], {"quantity": 1})
        for alternative, exchange, q in (({**price, "priceRole":"merchant-comparable-ask"},fx,1),
                                         ({**price,"observationDate":"2026-12-05"},fx,1),
                                         (price,{**fx,"observationDate":"2026-11-01"},1),(price,fx,2)):
            other = report("CN_US", freight, exchange, quantity=q)
            other["productEvidence"] = {"observations": [alternative]}
            add_freight_screen(other)
            self.assertEqual(len(other["sections"]), 1)

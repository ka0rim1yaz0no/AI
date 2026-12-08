import unittest

from automatic_economics import add_freight_screen, add_published_costs, DELIVERED_MINIMUM, EXCISE, FREIGHT_SHORTFALL, MINIMUM, PARTIAL, POSTAGE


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
                                         (price,{**fx,"observationDate":"2026-11-01"},1),(price,fx,2)):
            other = report("CN_US", freight, exchange, quantity=q)
            other["productEvidence"] = {"observations": [alternative]}
            add_freight_screen(other)
            self.assertEqual(len(other["sections"]), 1)

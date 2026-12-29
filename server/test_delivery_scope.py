import unittest
from unittest.mock import patch

import product_investment
from delivery_scope import allows_portland, requested_delivery, named_delivery_prompt
from domestic_delivery_lookup import supported_name
from resale_economics import add_public_resale_scenario


class DeliveryScopeTests(unittest.TestCase):
    def test_delivery_cap_is_kept_out_of_zip_and_product(self):
        from product_prices import initial_search
        for text in ("packing cubes under $10.50 delivered to Portland 97201",
                     "packing cubes to Portland 97201 under $10.50 delivered",
                     "Find a cheaper China manufacturer for packing cubes under $10.50 delivered to Portland 97201. AliExpress first."):
            with self.subTest(text=text):
                self.assertEqual(named_delivery_prompt(text,"CN_US")[1],"Portland 97201")
                self.assertEqual(initial_search({"query":text,"direction":"CN_US"}),
                                 {"query":"packing cubes","supplierOnly":False,"deliveryDestination":"Portland 97201",
                                  "deliveredLimit":10.5})

    def test_default_and_exact_portland_are_allowed(self):
        for query in ("OXO Good Grips Swivel Peeler", "Import this to USA", "Ship to the United States for resale",
                      "Deliver to Portland, Oregon", "Shipping to 97201", "ZIP code: 97201",
                      "Ship from ZIP 10001 to Portland, OR 97201"):
            with self.subTest(query=query):
                self.assertTrue(allows_portland(query))

    def test_named_destinations_do_not_use_portland(self):
        for query in ("How much is OXO Good Grips Swivel Peeler delivered to California?", "Send one to Los Angeles, CA",
                      "Import OXO into Denver", "Deliver to Portland, ME", "Destination: California ZIP 97201",
                      "Ship to a P.O. Box", "运到加州多少钱？", "Quote for ZIP 97201 and ZIP 90210"):
            with self.subTest(query=query):
                self.assertTrue(requested_delivery(query))
                self.assertFalse(allows_portland(query))
        name = "OXO Good Grips Swivel Peeler"
        self.assertEqual(supported_name(name, "CN_US", 1, "How much delivered to California?"), "")
        self.assertEqual(supported_name(name, "CN_US", 1, "How much delivered to Portland, OR?"), name)

    def test_non_portland_scope_rechecks_prior_quotes_and_survives_follow_ups(self):
        name = "OXO Good Grips Swivel Peeler"
        stamp = "2026-12-08T20:00:00+00:00"
        basic = {"label":"Same model list price", "value":"USD 14.99", "status":"sourced", "priceRole":"merchant-retail-ask"}
        portland = {"label":"Portland quote", "value":"USD 3.00", "status":"sourced", "priceRole":"merchant-buyer-shipping", "postalCode":"97201"}
        state = {"fields":{}, "destination":"USA", "goal":"landed-cost"}
        subject = {"name":name, "kind":"user-named"}

        def observe(*_args, **_kwargs):
            return {"observations":[basic], "facts":[portland], "attempts":[], "summary":[], "checkedAt":stamp}

        def estimate(query, state, previous=None, **options):
            return product_investment.estimate({"query":query, "direction":"CN_US", **options}, state, subject, previous, stamp, False)

        with patch("evidence_prices.product_evidence", side_effect=observe) as recheck, \
             patch("domestic_checkout_records.checkout_evidence", return_value={"observations":[], "facts":[], "attempts":[]}), \
             patch("sf_rates.lookup_sf_benchmark", return_value={}), patch("dhl_rates.lookup_dhl_benchmark", return_value={}), \
             patch("duty_paid_merchants.lookup_buycn_freight", return_value={}):
            default = estimate(name, state)
            self.assertIn(portland, default["productEvidence"]["facts"])
            changed = estimate("How much delivered to California?", dict(state), default)
            self.assertNotIn(portland, changed["productEvidence"]["facts"])
            self.assertIn(basic, changed["productEvidence"]["observations"])
            self.assertEqual(changed["investmentContext"]["deliveryDestination"], "California")
            repeat = estimate("What would it cost?", dict(changed["investmentContext"]), changed, _freshSources=True)
            self.assertNotIn(portland, repeat["productEvidence"]["facts"])
            self.assertEqual(repeat["investmentContext"]["deliveryDestination"], "California")
            self.assertIn("Destination: California", recheck.call_args.kwargs["order_text"])

    def test_modeled_oregon_resale_requires_compatible_destination(self):
        report = {"direction":"CN_US", "checkedAt":"2026-12-08T20:00:00+00:00", "economicInputs":{"quantity":1},
                  "investmentContext":{"fields":{}, "goal":"profit", "deliveryDestination":"California"}, "sections":[]}
        with patch("resale_economics.public_resale_basis") as public:
            self.assertIs(add_public_resale_scenario(report), report)
            public.assert_not_called()

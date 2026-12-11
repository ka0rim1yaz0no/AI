import unittest
from unittest.mock import patch

from marketplace_fee_sources import observations
from resale_economics import (
    ALTERNATE_PROCEEDS, BENCHMARK_CEILING, BENCHMARK_FEE, BENCHMARK_NET, BENCHMARK_POSTAGE, BENCHMARK_RESALE_FLOOR,
    COMPLETED_SPREAD, DOCUMENTED_SALES, PRICE_PARITY_NET, PROJECTED_NET,
    TRANSACTION_FEE, add_completed_resale, add_public_resale_scenario, documented_sale_counts,
)
from site_products import boundary


STAMP = "2026-12-08T15:00:00+00:00"


def record(role, amount, **extra):
    return {"priceRole": role, "amount": amount, "value": "USD " + amount, "currency": "USD", "country": "US",
            "recordUrl": "https://sell.example/records/" + role, "recordLocator": "Item and charge " + role,
            "checkedAt": STAMP, "observationDate": STAMP[:10], "quantity": 1, "status": "sourced", "label": role,
            **extra}


def cost():
    return record("merchant-delivered-landed-cost", "50.00", status="calculated", route="CN_US",
                  condition="New", brand="Example", mpn="TEST12", packQuantity=1, seller="Export retail",
                  orderCostId="cart-1", calculationInputs=[record("landed-source", "50.00")])


def sale(**overrides):
    values = {"condition": "new", "brand": "Example", "mpn": "TEST12", "packQuantity": 1, "marketplace": "ebay-us",
              "transactionId": "sale-1", "saleMarketType": "consumer-resale", "saleState": "completed", "priceBasis": "item-only",
              "sellerPlan": "no-store", "categoryId": "36025", "standardFeeScopeConfirmed": True, "otherFeeBaseChargesExcluded": True}
    return record("marketplace-completed-sale", "100.00", **{**values, **overrides})


def charge(role, amount, **overrides):
    keys = {"marketplace": "ebay-us", "transactionId": "sale-1"}
    return record(role, amount, **{**keys, **overrides})


def figures(*records):
    report = {"direction": "CN_US", "checkedAt": STAMP, "economicInputs": {"quantity": 1},
              "investmentContext": {"goal": "profit"}, "sections": [{"items": list(records)}]}
    add_completed_resale(report)
    return report["sections"][1]["items"] if len(report["sections"]) > 1 else []


class ResaleEconomics(unittest.TestCase):
    def test_documented_sale_counts_deduplicate_and_stay_within_variant_scope(self):
        first = sale(variant="Example T12, US 6.5", observationDate="2026-12-01")
        second = sale(variant=first["variant"], transactionId="sale-2", recordLocator="Sale record 2")
        conflict = sale(variant=first["variant"], transactionId="sale-3")
        lost = {**conflict, "amount":"90.00"}
        other_variant = sale(variant="Example T12, US 7.5", transactionId="sale-4", recordLocator="Sale record 4")
        outdated = sale(variant=first["variant"], transactionId="sale-5", observationDate="2026-08-01")
        comparable = {**sale(variant=first["variant"], transactionId="sale-6"), "priceRole":"marketplace-comparable-sale"}
        first_group, second_group = documented_sale_counts(
            [first, first, second, conflict, lost, other_variant, outdated, comparable], boundary(STAMP)
        )
        self.assertEqual(first_group["priceRole"], DOCUMENTED_SALES)
        self.assertEqual(first_group["value"], "2 documented sales")
        self.assertEqual((first_group["periodStart"], first_group["periodEnd"]), ("2026-12-01", "2026-12-08"))
        self.assertEqual(len(first_group["calculationInputs"]), 2)
        self.assertTrue(first_group["displayOnly"])
        self.assertFalse(first_group["useForCost"])
        self.assertEqual((second_group["variant"], second_group["value"]), (other_variant["variant"], "1 documented sale"))

    def test_documented_sale_counts_keep_publisher_scope_even_without_order_ids(self):
        source = sale(variant="Exact printing", marketplace="mana-pool-us", evidenceMode="publisher-api",
                      transactionId=None, country=None, marketplaceVariantId="printing-1", soldAt="2026-12-08T10:00:00+00:00")
        earlier = {**source, "soldAt":"2026-12-08T09:00:00-01:00"}
        later = {**source, "soldAt":"2026-12-08T11:00:00+00:00"}
        conflicted = {**source, "amount":"102.00"}
        future = {**source, "soldAt":"2026-12-08T16:00:00+00:00"}
        count, = documented_sale_counts([source, earlier, later, conflicted, future], boundary(STAMP))
        self.assertEqual((count["value"], count["marketplaceVariantId"]), ("1 documented sale", "printing-1"))
        self.assertNotIn("country", count)
        self.assertEqual(count["calculationInputs"][0]["soldAt"], later["soldAt"])

    def setUp(self):
        self.buyer_shipping = charge("marketplace-sale-buyer-shipping", "10.00")
        self.buyer_tax = charge("marketplace-sale-buyer-tax", "8.00")
        self.fulfillment = charge("marketplace-sale-fulfillment", "7.50")
        self.local_tax = record("merchant-purchase-local-tax", "0.00", seller="Export retail", orderCostId="cart-1")
        self.schedule = next(row for row in observations(STAMP) if row.get("categoryId") == "36025" and row.get("plan") == "no-store")

    def test_fee_schedule_uses_buyer_tax_in_the_fee_base_only(self):
        spread, net, fee = figures(cost(), sale(), self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax, self.schedule)
        self.assertEqual((spread["priceRole"], spread["value"]), (COMPLETED_SPREAD, "USD 50.00"))
        self.assertEqual((net["priceRole"], net["value"]), (PROJECTED_NET, "USD 36.05"))
        self.assertIn("USD 16.45 selling fees", net["formula"])
        self.assertIn(self.schedule["recordUrl"], {row["recordUrl"] for row in net["calculationInputs"]})
        self.assertEqual((fee["priceRole"], fee["amount"], fee["transactionId"]), (BENCHMARK_FEE, "16.45", "sale-1"))
        self.assertEqual(fee["saleRecordUrl"], sale()["recordUrl"])

    def test_actual_fee_has_priority_and_explicit_zero_is_retained(self):
        actual = charge(TRANSACTION_FEE, "11.00")
        _, net = figures(cost(), sale(), self.buyer_shipping, self.fulfillment, self.local_tax, self.schedule, actual)
        self.assertEqual(net["value"], "USD 41.50")
        self.assertIn("USD 0.00 purchase tax", net["formula"])

    def test_missing_scope_and_components_leave_only_the_item_price_spread(self):
        for records in ((self.buyer_shipping, self.fulfillment, self.schedule),
                        (self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax, {**self.schedule, "plan": "basic"}),
                        (self.buyer_tax, self.fulfillment, self.local_tax, self.schedule)):
            self.assertEqual([row["priceRole"] for row in figures(cost(), sale(), *records)], [COMPLETED_SPREAD])
        wrong_tax = {**self.local_tax, "orderCostId": "another cart"}
        self.assertEqual([row["priceRole"] for row in figures(cost(), sale(), self.buyer_shipping, self.buyer_tax,
                         self.fulfillment, wrong_tax, self.schedule)], [COMPLETED_SPREAD, BENCHMARK_FEE])
        self.assertEqual(len(figures(cost(), sale(otherFeeBaseChargesExcluded=False), self.buyer_shipping, self.buyer_tax,
                                     self.fulfillment, self.local_tax, self.schedule)), 1)

    def test_incompatible_and_conflicting_completed_sales_do_not_enter_the_comparison(self):
        for mismatch in (sale(condition="used"), sale(priceBasis="hammer"), sale(saleMarketType="wholesale"),
                         sale(packQuantity=2), sale(observationDate="2026-08-15"), sale(mpn="OTHER"),
                         sale(priceRole="auction-archive-hammer"), sale(saleState="unpaid")):
            self.assertEqual(figures(cost(), mismatch), [])
        self.assertEqual(figures(cost(), sale(), {**sale(), "amount": "95.00"}), [])

    def test_historical_transaction_date_is_preserved_but_a_future_timestamp_is_rejected(self):
        completed = sale(observationDate="2026-11-29")
        spread, = figures(cost(), completed)
        self.assertEqual((spread["observationDate"], spread["checkedAt"]), ("2026-11-29", STAMP))
        self.assertEqual(figures(cost(), sale(observationDate="2026-12-08T18:00:00Z")), [])
        self.assertEqual(figures({**cost(), "observationDate": "2026-11-29"}, completed), [])

    def test_profit_uses_latest_fully_documented_sale_when_newer_sale_is_missing_charges(self):
        older = sale(observationDate="2026-12-01")
        newer = {**sale(transactionId="newer", recordUrl="https://sell.example/records/newer"), "amount": "110.00"}
        _, net, fee = figures(cost(), older, newer, self.buyer_shipping, self.buyer_tax, self.fulfillment,
                         self.local_tax, self.schedule)
        self.assertEqual((net["transactionId"], net["value"]), ("sale-1", "USD 36.05"))
        self.assertEqual(fee["transactionId"], net["transactionId"])

    def test_shared_style_code_cannot_bind_another_size_or_ship_from_another_country(self):
        delivered = {**cost(), "size":"US Men's 6.5", "shipsFromCountry":"CN"}
        same = sale(variant="Example, US M 6.5")
        self.assertEqual(len(figures(delivered, same)), 1)
        for other in (sale(), sale(variant="Example, US 6.5W"), sale(variant="Example, UK M 6.5"),
                      sale(variant="Example, US M 7.5"), sale(variant="Example, US M 6.5", width="wide")):
            self.assertEqual(figures(delivered, other), [])
        self.assertEqual(figures({**delivered, "shipsFromCountry":"HK"}, same), [])

    def test_expired_fee_schedule_only_supports_spread(self):
        amounts = figures(cost(), sale(), self.buyer_shipping, self.buyer_tax, self.fulfillment, self.local_tax,
                          {**self.schedule, "expiresAt": "2026-12-01"})
        self.assertEqual([row["priceRole"] for row in amounts], [COMPLETED_SPREAD])

    def benchmark(self, *rows, photo=None, target=None, postage="10.05"):
        fee = next(row for row in observations(STAMP) if row.get("generalReference") and row.get("rateTiers"))
        report = {"direction":"CN_US", "checkedAt":STAMP, "economicInputs":{"quantity":1},
                  "investmentContext":{"goal":"profit", "photoIdentification":photo,
                                       "fields":{"target":target} if target else {}},
                  "sections":[{"items":[*rows, fee]}]}
        quote = record("postage", postage, conditions="One-pound Zone 1 parcel") if postage else None
        with patch("postal_rates.us_domestic_postage", return_value=quote):
            add_public_resale_scenario(report)
        if quote and any(row["priceRole"] == BENCHMARK_POSTAGE for group in report["sections"][1:] for row in group["items"]):
            self.assertIn(quote["recordUrl"], {source["url"] for source in report["sources"]})
        self.assertEqual(report["economicInputs"], {"quantity":1})
        return {row["priceRole"]:row for group in report["sections"] for row in group["items"]}

    def test_duty_paid_offer_without_sale_still_shows_after_fee_price_floor(self):
        landed = {**cost(), "postalCode":"97201", "variant":"Example kit"}
        findings = self.benchmark(landed)
        self.assertEqual(findings[BENCHMARK_RESALE_FLOOR]["value"], "USD 58.33")
        self.assertEqual(findings[BENCHMARK_FEE]["value"], "USD 8.33")
        self.assertIn("before US postage", findings[BENCHMARK_RESALE_FLOOR]["label"])
        self.assertNotIn(BENCHMARK_NET, findings)
        self.assertNotIn(BENCHMARK_RESALE_FLOOR, self.benchmark({**landed, "postalCode":"90210"}))
        self.assertEqual(self.benchmark({**landed, "amount":"8.34"})[BENCHMARK_RESALE_FLOOR]["value"], "USD 10.00")

    def test_different_bundle_shows_postage_in_break_even_and_cannot_produce_net(self):
        landed = {**cost(), "postalCode":"97201", "amount":"57.79", "variant":"Example kit", "bundleKey":"single-tip",
                  "postageScenarioWeightLb":"1", "postageScenarioEvidence":[record("weight", "0.52")]}
        other = {**sale(variant="Example kit", bundleKey="six-tip"), "amount":"65.00", "priceRole":"marketplace-comparable-sale"}
        fee = next(row for row in observations(STAMP) if row.get("generalReference") and row.get("rateTiers"))
        report = {"direction":"CN_US", "checkedAt":STAMP, "economicInputs":{"quantity":1},
                  "investmentContext":{"goal":"profit", "fields":{}}, "sections":[{"items":[landed, other, fee]}]}
        with patch("postal_rates.us_domestic_postage", side_effect=lambda weight, zone:
                   record("postage", {1:"10.05", 8:"13.65"}[zone], conditions="One-pound parcel")):
            add_public_resale_scenario(report)
        rows = report["sections"][-1]["items"]
        floors = {row["postageZone"]:row for row in rows if row["priceRole"] == BENCHMARK_RESALE_FLOOR}
        self.assertEqual({zone:row["value"] for zone,row in floors.items()}, {1:"USD 78.98", 8:"USD 83.15"})
        self.assertIn("USD 11.14 eBay fee", floors[1]["formula"])
        self.assertIn("comparabl", floors[8]["conditions"])
        self.assertEqual(len([row for row in rows if row["priceRole"] == BENCHMARK_POSTAGE]), 2)
        parity = next(row for row in rows if row["priceRole"] == PRICE_PARITY_NET)
        self.assertEqual(parity["value"], "USD -18.31")
        self.assertIn("USD 8.26 eBay fee", parity["formula"])
        self.assertNotIn("65.00", parity["formula"])
        self.assertFalse(any(row["priceRole"] == BENCHMARK_NET for row in rows))
        self.assertNotIn(BENCHMARK_NET, self.benchmark(landed, {**other, "priceRole":"marketplace-completed-sale"}))

    def test_exact_local_asking_price_can_support_a_conditional_net_after_fees(self):
        offer = {**cost(), "postalCode":"97201", "variant":"Example kit"}
        ask = record("merchant-retail-ask", "100.00", variant="Example kit", unit="one kit", condition="new",
                     availabilityStatus="reported-available", brand="Example", mpn="TEST12", packQuantity=1, packagedWeightLb="0.8")
        net = self.benchmark(offer, ask)[BENCHMARK_NET]
        self.assertEqual(net["value"], "USD 25.95")
        self.assertEqual(net["marketBasis"], "matching U.S. asking price")
        for different in ({"country":"CA"}, {"packQuantity":2}, {"condition":"used"}, {"mpn":"OTHER"}):
            self.assertNotIn(BENCHMARK_NET, self.benchmark(offer, {**ask, **different}))

    def test_photo_asking_price_yields_landed_cost_limit_but_no_profit(self):
        ask = record("merchant-photo-candidate-ask", "45.00", variant="Black cap", unit="listed offer")
        figures = self.benchmark(ask, cost(), sale(variant="Example"), photo={"name":"Black cap"})
        self.assertEqual(figures[BENCHMARK_FEE]["amount"], "6.52")
        self.assertEqual(figures[BENCHMARK_POSTAGE]["amount"], "10.05")
        self.assertEqual(figures[BENCHMARK_CEILING]["amount"], "28.43")
        self.assertIn("photo match", figures[BENCHMARK_CEILING]["marketBasis"])
        self.assertNotIn(BENCHMARK_NET, figures)
        target = self.benchmark(ask, target={"currency":"%", "amount":"15"})
        self.assertEqual(target[BENCHMARK_CEILING]["amount"], "21.68")

    def test_recent_sale_and_matched_duty_paid_offer_can_model_net(self):
        recent_sale = sale(variant="Example soldering iron", packagedWeightLb="0.8")
        landed = {**cost(), "postalCode":"97201"}
        figures = self.benchmark(recent_sale, landed)
        self.assertEqual(figures[BENCHMARK_NET]["amount"], "25.95")
        self.assertNotIn(BENCHMARK_NET, self.benchmark(recent_sale, {**landed, "postalCode":"90210"}))
        self.assertNotIn(BENCHMARK_NET, self.benchmark(recent_sale, {**landed, "mpn":"DIFFERENT"}))
        self.assertNotIn(BENCHMARK_NET, self.benchmark(sale(variant="Example soldering iron"), landed))

    def test_exact_completed_sale_without_package_weight_shows_ceiling_before_postage(self):
        recent_sale = sale(variant="Example shoes", categoryId="15709")
        shoes = next(row for row in observations(STAMP) if row.get("categoryId") == "15709")
        findings = self.benchmark(recent_sale, shoes)
        self.assertEqual(findings[BENCHMARK_CEILING]["value"], "USD 86.00")
        self.assertIn("Athletic Shoes", findings[BENCHMARK_FEE]["conditions"])
        self.assertNotIn(BENCHMARK_POSTAGE, findings)
        self.assertNotIn(BENCHMARK_NET, findings)

    def test_exact_sale_with_acquisition_package_record_models_net(self):
        recent_sale = sale(variant="Example kit", bundleKey="single-tip")
        published_weight = {"label":"Merchant package weight", "value":"325 g", "unit":"g", "recordUrl":"https://shop.example/product"}
        landed = {**cost(), "postalCode":"97201", "bundleKey":"single-tip", "packagedWeightLb":"0.72",
                  "packagedWeightRecord":published_weight}
        profit = self.benchmark(recent_sale, landed)[BENCHMARK_NET]
        self.assertEqual(profit["value"], "USD 25.95")
        self.assertIn(published_weight, profit["calculationInputs"])

    def test_missing_postage_uses_only_the_fee_adjusted_remainder(self):
        recent_sale = sale(variant="Example lens")
        figures = self.benchmark(recent_sale, {**cost(), "postalCode":"97201"}, postage=None)
        self.assertEqual(figures[BENCHMARK_CEILING]["amount"], "86.00")
        self.assertNotIn(BENCHMARK_NET, figures)
        self.assertIn("Domestic shipping", figures[BENCHMARK_CEILING]["conditions"])

    def test_unscoped_usd_asking_price_is_an_example_and_keeps_its_currency(self):
        ask = record("merchant-retail-ask", "16.95", country=None, variant="Example display", unit="one unit")
        figures = self.benchmark(ask)
        self.assertEqual(figures[BENCHMARK_CEILING]["amount"], "4.19")
        self.assertIn("buyer market unspecified", figures[BENCHMARK_CEILING]["marketBasis"])
        self.assertEqual(figures[BENCHMARK_FEE]["recordUrl"], "https://www.ebay.com/help/selling/fees/fees-sellers?id=4822")
        self.assertNotIn(BENCHMARK_CEILING, self.benchmark({**ask, "country":"CN"}))

    def alternate(self, *rows, channel=None):
        check = "2026-12-08T17:00:00+00:00"
        fee = next(row for row in observations(check) if row.get("generalReference") and row.get("rateTiers"))
        report = {"direction":"CN_US", "checkedAt":check, "economicInputs":{"quantity":1},
                  "investmentContext":{"goal":"profit", "channel":channel}, "sections":[{"items":[*rows, fee]}]}
        letter = record("letter", "1.31", conditions="One-ounce untracked USPS letter with surcharge")
        with patch("postal_rates.us_domestic_nonmachinable_letter", return_value=letter), \
             patch("postal_rates.us_domestic_postage", return_value=None):
            add_public_resale_scenario(report)
        return {row["priceRole"]:row for section in report["sections"][1:] for row in section["items"]}

    def test_mana_pool_fallback_uses_its_own_fees_and_shipping_to_model_full_net(self):
        sold = {**sale(marketplace="mana-pool-us", variant="Example card", bundleKey="mtg-CS-NF"), "amount":"36.00"}
        landed = {**cost(), "postalCode":"97201", "amount":"39.99", "variant":"Example card", "bundleKey":"mtg-CS-NF"}
        figures = self.alternate(sold, landed, channel="eBay")
        self.assertEqual(figures[BENCHMARK_FEE]["value"], "USD 3.18")
        self.assertEqual(figures[BENCHMARK_POSTAGE]["value"], "USD 1.31")
        self.assertEqual(figures[BENCHMARK_NET]["value"], "USD -7.13")
        self.assertEqual(figures[BENCHMARK_NET]["marketplaceName"], "Mana Pool")
        self.assertIn("USD 1.35 buyer shipping credited", figures[BENCHMARK_NET]["formula"])
        self.assertNotIn(BENCHMARK_NET, self.alternate(sold, {**landed, "bundleKey":"mtg-EN-NF"}))

    def test_pango_requires_verified_edition_and_keeps_missing_acquisition_out_of_net(self):
        sold = {**sale(marketplace="pangobooks-us", variant="Example book", gtin="9780593135228", standardCopyConfirmed=True),
                "amount":"7.75"}
        landed = {**cost(), "postalCode":"97201", "amount":"4.00", "variant":"Example book", "gtin":"9780593135228"}
        figures = self.alternate(sold, landed)
        self.assertEqual(figures[BENCHMARK_FEE]["value"], "USD 1.55")
        self.assertEqual(figures[BENCHMARK_POSTAGE]["value"], "USD 0.00")
        self.assertEqual(figures[BENCHMARK_NET]["value"], "USD 2.20")
        self.assertNotIn(BENCHMARK_NET, self.alternate({**sold, "standardCopyConfirmed": False}, landed))
        unresolved = self.alternate(sold, {**landed, "gtin":"9780593135204"})
        self.assertNotIn(BENCHMARK_NET, unresolved)
        self.assertEqual(unresolved[ALTERNATE_PROCEEDS]["value"], "USD 6.20")

    def test_ebay_sale_retains_precedence_over_the_alternate_source(self):
        ebay = sale(variant="Example book", packagedWeightLb="1")
        pango = sale(marketplace="pangobooks-us", standardCopyConfirmed=True, variant="Example book")
        landed = {**cost(), "postalCode":"97201"}
        self.assertEqual(self.alternate(ebay, pango, landed)[BENCHMARK_FEE]["label"], "Modeled eBay selling fee")

    def test_single_verified_auction_drives_only_an_explicit_ebay_scenario(self):
        from tool_resale_records import TEKTRONIX_MODEL, reviewed_tool_records

        check = "2026-12-08T17:30:00+00:00"
        records = reviewed_tool_records(TEKTRONIX_MODEL, "CN_US", as_of=check)["rows"]
        auction = next(row for row in records if row["priceRole"] == "auction-archive-hammer")
        delivered = next(row for row in records if row["priceRole"] == "merchant-delivered-landed-cost")
        fee = next(row for row in observations(check) if row.get("generalReference") and row.get("rateTiers"))
        report = {"direction":"CN_US", "checkedAt":check, "economicInputs":{"quantity":1},
                  "investmentContext":{"goal":"profit", "fields":{}}, "sections":[{"items":[auction, delivered, fee]}]}
        postage = record("postage", "25.00", conditions="Eligible 15-pound Zone 1 parcel")
        with patch("postal_rates.us_domestic_postage", return_value=postage):
            add_public_resale_scenario(report)
        actual = {row["priceRole"]:row for section in report["sections"][1:] for row in section["items"]}
        net = actual[BENCHMARK_NET]
        self.assertEqual(net["value"], "USD -483.44")
        self.assertIn("GovDeals hammer price", net["label"])
        self.assertIn("Buyer premium", net["conditions"])
        self.assertEqual(net["recordUrl"], auction["recordUrl"])
        self.assertNotIn(PROJECTED_NET, actual)
        reference = {**auction,"priceRole":"auction-archive-price-reference"}
        from resale_economics import auction_benchmark_pair
        from site_products import boundary
        for source in (reference, {**auction, "quantity": 2}, {**auction, "condition":"new"}):
            self.assertIsNone(auction_benchmark_pair([source, delivered], boundary(check)))

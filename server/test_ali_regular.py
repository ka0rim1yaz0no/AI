"""Seller comparison fixtures with no external network, checkout or saved data."""
from concurrent.futures import Future
import time
import unittest
from unittest.mock import patch

import ali_regular as regular


NOW = "2026-09-18T12:00:00+00:00"
QUERY = "Acme AX-35A kit"
TITLE = "Acme AX-35A Smart Electric Soldering Iron Kit"
VARIANT = "AX-35A-B / US plug"


def offer(n, price=26, **overrides):
    return {
        "title": TITLE, "store": f"Precision Tools {n} Store",
        "url": f"https://www.aliexpress.us/item/32568012345678{n:02d}.html",
        "globalUrl": f"https://www.aliexpress.com/item/10050012345678{n:02d}.html",
        "sku": f"120000000000000{n:02d}", "currency": "USD", "price": price,
        "variant": VARIANT, "pieces": 1, "shipsFrom": "China", "priceBasis": "regular",
        "city": "Portland, OR", "sourceMethod": "AliExpress",
        "checkedAt": "2026-09-18T11:50:00+00:00", "expiresAt": "2026-09-18T12:50:00+00:00",
        **overrides,
    }


def promo(n=1, **overrides):
    return offer(n, 9.95, newShopper=True, onePerShopper=True, priceBasis="promotion", **overrides)


def delivered(n, price=26, shipping=4, tax=0, duty=2, **overrides):
    # Normalized output of affiliate_export.store_pages after receipt validation.
    receipt = dict(postalCode="97201", tax=tax, duty=duty, total=round(price+shipping+tax+duty, 2))
    return offer(n, price, shipping=shipping, checkout=receipt, **overrides)


class RegularSellerComparison(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(regular, "now", return_value=NOW))

    def compare(self, *rows, term=QUERY, postal="97201", quantity=1, cards=(), **extra):
        source = {"storefrontOffers": list(rows), **extra}
        regular.compare(source, term, postal, quantity, cards=cards)
        self.assertNotIn("_sellerSearch", source)
        return source.get("alternativeSellers", {})

    def offers(self, *rows, **options):
        return self.compare(*rows, **options)["groups"][0]["offers"]

    def test_rank_delivered_cost_not_unit_price_or_lowest_promo(self):
        costly = delivered(2, 18, shipping=12, duty=6)
        best = delivered(3, 25, shipping=0, duty=2.30)
        duplicate = offer(4, 12, store="PRECISION-TOOLS 3 STORE")
        rows = self.offers(promo(), costly, promo(5), duplicate, offer(6, 14), best)
        self.assertEqual([r["store"] for r in rows[:2]], [best["store"], costly["store"]])
        self.assertEqual([r["total"] for r in rows[:2]], [27.30, 36])
        self.assertEqual((rows[0]["shipping"], rows[0]["tax"], rows[0]["duty"]), (0, 0, 2.30))
        self.assertEqual(sum(r["state"] == "delivered" for r in rows), 2)
        self.assertEqual(sum(r["store"] in (best["store"], duplicate["store"]) for r in rows), 1)
        self.assertTrue(all("total" not in row for row in rows[2:]))

    def test_wrong_plug_bundle_pack_and_alias_do_not_win(self):
        first = promo()
        rows = self.offers(first, delivered(2, variant="AX-35A-B / EU plug"),
                           delivered(3, variant="AX-35A-C / US plug"), delivered(4, pieces=2),
                           delivered(5, globalUrl=first["globalUrl"]), delivered(6, sku=first["sku"]),
                           delivered(7, url=first["globalUrl"]+"?sku_id=12345678912345"),
                           delivered(8, store="Precision-Tools 1 Store"), delivered(9))
        self.assertEqual([r["sku"] for r in rows], [offer(9)["sku"]])

    def test_fresh_same_option_values_normalize_but_wrong_selection_does_not(self):
        fields = {"Plug Type": "US", "Color": "AX-35A-B", "Ships From": "China"}
        row = offer(2, variant="Plug Type: US / Color: AX-35A-B", sourceMethod="Melovo",
                    optionValues=fields, expiresAt=None, priceDate="2026-09-18", priceBasis="published")
        other = {**row, **offer(3), "optionValues": {**fields, "Plug Type": "UK"}}
        result = self.offers(promo(), optionRecords=[row, other])
        self.assertEqual([r["sku"] for r in result], [row["sku"]])
        self.assertNotIn("total", result[0])

    def test_unavailable_old_future_and_dead_links_are_excluded(self):
        denied = delivered(8)
        rows = self.offers(promo(), delivered(2, checkedAt="2026-09-18T11:00:00+00:00"),
                           delivered(3, checkedAt="2026-09-18T12:02:00+00:00"),
                           delivered(4, expiresAt=NOW), delivered(5, expiresAt="invalid"),
                           offer(6, expiresAt=None, priceDate="2026-09-15"),
                           offer(7, expiresAt=None, priceDate="2026-09-19"), denied,
                           delivered(9, available=False), delivered(10, stock=0),
                           linkChecks={denied["url"]: {"linkStatus": "dead"}})
        self.assertFalse(rows)

    def test_variant_label_alone_cannot_make_a_valid_comparison(self):
        rows = self.offers(promo(), delivered(2, title="Other AX-35A Travel Adapter Kit"),
                           delivered(3, currency="CNY"), delivered(4, -1), delivered(5, price=0))
        self.assertFalse(rows)

    def test_no_checkout_for_conditional_price_or_unconfirmed_origin(self):
        for flags in ({"onePerShopper": True}, {"newShopper": True}, {"couponCode": "SALE"},
                      {"conditionalPrice": True}, {"promotion": True}, {"conflict": True},
                      {"shipsFrom": "USA"}, {"priceBasis": "list"}):
            with self.subTest(flags=flags):
                rows = self.offers(promo(), delivered(2, **flags))
                for row in rows:
                    self.assertNotIn(row["state"], ("regular", "delivered"))
                    self.assertNotIn("total", row)

    def test_portland_shipping_for_one_does_not_transfer_to_other_orders(self):
        card = offer(3, comparisonOnly=True, listedShipping=3)
        for postal, quantity in (("97201", 2), ("10001", 1)):
            with self.subTest(postal=postal, quantity=quantity):
                for row in self.offers(promo(), delivered(2), postal=postal, quantity=quantity, cards=[card]):
                    self.assertFalse({"total", "shipping", "listedShipping", "tax", "duty"} & row.keys())
        result = self.offers(promo(), delivered(2), quantity=None, cards=[card])
        self.assertEqual(result[0]["total"], 32)
        self.assertTrue(all("total" not in row for row in result[1:]))

    def test_partial_mismatched_or_unreconciled_receipt_never_yields_total(self):
        for changes in ({"tax": None}, {"duty": None}, {"total": 31.99}, {"total": True},
                        {"postalCode": "97202"}, {"sku": offer(3)["sku"]}):
            with self.subTest(changes=changes):
                row = delivered(2)
                row["checkout"].update(changes)
                for result in self.offers(promo(), row):
                    self.assertNotEqual(result["state"], "delivered")
                    self.assertFalse({"total", "tax", "duty"} & result.keys())
        for row in self.offers(promo(), delivered(2, sku=None), delivered(3, comparisonOnly=True)):
            self.assertNotIn("total", row)
        usable = delivered(4)
        usable["checkout"].update({"sku": usable["sku"], "internalNote": "do not publish"})
        winner, = self.offers(promo(), usable)
        self.assertEqual(winner["total"], 32)
        self.assertNotIn("internalNote", winner)

    def test_checkout_fields_cannot_disagree_even_if_the_grand_total_reconciles(self):
        second=delivered(2,shippingMethod="Standard")
        receipt={**second["checkout"],"currency":"USD","variant":VARIANT,"seller":second["store"],
                 "quantity":1,"sku":second["sku"],"shippingMethod":"Standard","shipping":4,"price":26}
        row={**second,"checkout":receipt}
        self.assertEqual(self.offers(promo(),row)[0]["total"],32)
        for change in ({"shipping":0},{"shipping":True},{"quantity":2},{"quantity":True},{"currency":"CNY"},
                       {"variant":"AX-35A-B / EU plug"},{"price":24},{"seller":"Wrong seller"},
                       {"shippingMethod":"Express"},{"additionalFee":2}):
            with self.subTest(change=change):
                claim={**row,"checkout":{**receipt,**change}}
                self.assertNotIn("total",self.offers(promo(),claim)[0])
        for change in ({"dutyIncluded":True},{"dutyConflict":True},{"salesTax":1.2},{"taxConflict":True},
                       {"quantity":2},{"shippingPostalCode":"97202"},{"partialCheckout":{}}):
            with self.subTest(change=change):
                self.assertNotIn("total",self.offers(promo(),{**row,**change})[0])
        self.assertEqual(self.offers(promo(),delivered(2,duty=0,dutyIncluded=True))[0]["total"],30)

    def test_different_category_and_expired_promo_still_find_new_offer(self):
        product = {"title": "Compression Packing Cubes for Travel", "variant": "Blue / Medium"}
        expired = promo(**product, checkedAt="2026-09-18T08:10:00+00:00", expiresAt="2026-09-18T09:10:00+00:00")
        fresh = delivered(2, price=8, shipping=1, duty=.60, **product)
        rows = self.offers(fresh, delivered(3, title=product["title"], variant="Blue / Large"),
                           term="packing cubes", lastObservedOffers=[expired])
        self.assertEqual([r["total"] for r in rows], [9.60])

    def test_raw_search_leads_never_publish_prices_or_claim_a_checkout(self):
        unbound = delivered(4, 1, sourceMethod="ChartBuy", comparisonOnly=True,
                            affiliateUrl="https://example.invalid/go")
        batch = {"provider": "ChartBuy", "leads": [unbound, unbound, offer(2)]}
        result = self.compare(promo(), delivered(2), _sellerSearch=[batch])
        additional, = result["additional"]
        self.assertEqual(additional["store"], unbound["store"])
        self.assertFalse({"sku", "variant", "affiliateUrl", "price", "shipping", "total", "checkout"}
                         & additional.keys())
        self.assertEqual(len(result["groups"][0]["offers"]), 1)
        self.assertFalse(self.compare(offer(2), _sellerSearch=[batch]))


class RegularSellerLookup(unittest.TestCase):
    def setUp(self):
        self.chart = self.enterContext(patch("ali_chart_catalog.alternative_sellers", return_value=[]))
        self.public = self.enterContext(patch("ali_seller_search.search_alternatives", return_value=[]))
        self.options = self.enterContext(patch("ali_variant_tables.lookup", return_value=[]))

    def lookup(self, provider, anchors, tables, seconds=2):
        return regular.alternatives(provider, QUERY, anchors, tables, time.monotonic()+seconds, True)

    def test_no_eligible_offer_or_deadline_does_not_search(self):
        completed = Future()
        completed.set_result({"options": [offer(3), promo(4, variant="")]})
        self.assertFalse(self.lookup("ChartBuy", [offer(2)], completed))
        self.assertFalse(self.lookup("OneFindMe", [], Future(), seconds=.001))
        self.assertFalse(self.lookup("ChartBuy", [promo()], Future(), seconds=-1))
        cancelled, failed = Future(), Future()
        cancelled.cancel()
        failed.set_exception(OSError("Optional seller search interrupted"))
        self.assertFalse(self.lookup("OneFindMe", [], cancelled))
        self.assertFalse(self.lookup("ChartBuy", [], failed))
        self.chart.assert_not_called()
        self.public.assert_not_called()
        self.options.assert_not_called()

    def test_direct_promo_skips_wait_and_uses_independent_sellers(self):
        first = promo()
        candidate = offer(2)
        self.chart.return_value = [candidate, offer(3, globalUrl=first["globalUrl"]),
                                   offer(4, title=TITLE+" Replacement Adapter")]
        waiting = Future()
        waiting.cancel()
        response = self.lookup("ChartBuy", [first], waiting)
        self.assertEqual(response["sellerSearch"]["leads"], [candidate])
        self.assertEqual(self.chart.call_args.args[:2], (QUERY, [first]))
        self.assertTrue(self.chart.call_args.args[-1])
        self.public.assert_not_called()

    def test_completed_future_triggers_search_but_other_models_are_filtered(self):
        completed = Future()
        completed.set_result({"options": [promo()]})
        valid = offer(2, listingId="3256801234567802")
        self.public.return_value = [valid, offer(3, title="Acme AX-42 Smart Electric Soldering Iron Kit",
                                               listingId="3256801234567803")]
        self.options.return_value = [offer(2)]
        response = self.lookup("OneFindMe", [], completed)
        self.assertEqual(response["sellerSearch"]["leads"], [valid])
        self.assertEqual(response["options"], [offer(2)])
        self.options.assert_called_once()
        self.assertEqual(self.options.call_args.kwargs["preferred"], (valid["listingId"],))
        self.assertTrue(self.options.call_args.kwargs["only_preferred"])
        self.public.assert_called_once()
        self.assertIn("AX-35A-B", self.public.call_args.args[0])
        self.assertIn("US plug", self.public.call_args.args[0])
        self.chart.assert_not_called()

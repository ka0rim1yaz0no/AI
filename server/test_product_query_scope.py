import os
import unittest
from unittest.mock import patch

from conversation import product_record_request, respond
from product_investment import dossier_is_current
from product_query_scope import completed_sale_window, filter_completed_sales, focus_product_report
from resale_economics import DOCUMENTED_SALES
from site_products import boundary


STAMP = "2026-12-08T16:05:00+00:00"


def row(role, host="merchant.test", country="US", **kwargs):
    return {"label": "Published figure", "priceRole": role, "status": "sourced", "sourceName": host,
            "recordUrl": f"https://{host}/record/123", "recordLocator": "Published product record",
            "checkedAt": STAMP, "country": country, "value": "13 units", **kwargs}


def report(rows, *, direction="CN_US", destination="USA"):
    return {"kind": "trade", "checkedAt": STAMP, "direction": direction,
            "investmentContext": {"destination": destination}, "sections": [{"items": rows}]}


class ProductQueryScopeTests(unittest.TestCase):
    def test_today_uses_china_calendar_and_exact_measurement_window(self):
        old = row("merchant-reported-sold-units", "jd.com", "CN", periodStart="2026-12-08", periodEnd="2026-12-08")
        current = row("merchant-reported-sold-units", "jd.com", "CN", periodStart="2026-12-09", periodEnd="2026-12-09")
        monthly = row("merchant-reported-sold-units", "jd.com", "CN", periodStart="2026-12-01", periodEnd="2026-12-09")
        other_market = row("merchant-reported-sold-units", "jd.com", "US", periodStart="2026-12-09", periodEnd="2026-12-09")
        focus = focus_product_report(report([old, current, monthly, other_market], direction="US_CN", destination="China"),
                                     "How many sold today on JD?", "sales")["productQueryScope"]
        self.assertEqual(focus["window"], "2026-12-09")
        self.assertEqual(focus["items"], [current])

    def test_sales_window_and_marketplace_cannot_be_substituted(self):
        older = row("county-reported-sold-units", periodStart="2026-11-01", periodEnd="2026-11-30")
        exact = row("merchant-reported-sold-units", "ebay.com", periodStart="2026-11-01", periodEnd="2026-11-30")
        other = row("merchant-reported-sold-units", "ebay-example.test", periodStart="2026-11-01", periodEnd="2026-11-30")
        for query, items in (("How many sold today on eBay?", []), ("How many sold last month on eBay?", [exact])):
            scope = focus_product_report(report([older, exact, other]), query, "sales")["productQueryScope"]
            self.assertEqual(scope["items"], items)

    def test_latest_sales_keep_only_recent_most_recent_publisher_window(self):
        old = row("merchant-reported-sold-units", periodStart="2026-10-01", periodEnd="2026-10-31")
        newer = row("merchant-reported-sold-units", periodStart="2026-11-01", periodEnd="2026-11-30")
        latest = row("merchant-reported-sold-units", periodStart="2026-12-01", periodEnd="2026-12-07")
        result = focus_product_report(report([old, newer, latest]), "Latest sold count", "sales")["productQueryScope"]
        self.assertEqual(result["items"], [latest])

    def test_documented_sample_is_partial_and_respects_market_and_period(self):
        sample = row(DOCUMENTED_SALES, host="ebay.com", status="calculated", marketplace="ebay-us",
                     periodStart="2026-11-02", periodEnd="2026-11-08")
        focused = focus_product_report(report([sample]), "How many sold last month on eBay?", "sales")["productQueryScope"]
        self.assertEqual(focused["items"], [sample])
        self.assertIn("Total sales", focused["summary"])
        for query in ("How many sold today on eBay?", "How many sold last month on Mercari?"):
            self.assertFalse(focus_product_report(report([sample]), query, "sales")["productQueryScope"]["items"])

    def test_current_price_rejects_reopened_old_offer_and_out_of_scope_sales_amount(self):
        old = row("merchant-retail-ask", host="ebay.com", observationDate="2026-12-07")
        new = row("merchant-retail-ask", host="ebay.com", observationDate="2026-12-08")
        sale = row("marketplace-completed-sale", host="ebay.com", observationDate="2026-12-08")
        elsewhere = row("merchant-retail-ask", host="shop.test", observationDate="2026-12-08")
        focus = focus_product_report(report([old, new, sale, elsewhere]), "Current price on eBay?", "price")["productQueryScope"]
        self.assertEqual(focus["items"], [new])

    def test_completed_window_binds_only_to_the_sales_request(self):
        clock = boundary(STAMP)
        examples = (
            ("Completed sales in the last 30 days and landed cost", ("2026-11-09", "2026-12-08")),
            ("Last 30 days of completed sales and landed cost", ("2026-11-09", "2026-12-08")),
            ("Completed sales on eBay between 2026-11-01 and 2026-12-03 plus landed cost", ("2026-11-01", "2026-12-03")),
            ("Sold prices since 2026-12-01 and landed cost", ("2026-12-01", "2026-12-08")),
            ("Completed sales and landed cost today", ()),
            ("Today’s shipping estimate and completed sales", ()),
            ("Current landed cost and fees", ()),
        )
        for query, expected in examples:
            with self.subTest(query=query):
                window = completed_sale_window(query, "CN_US", "eBay", clock)
                self.assertEqual(tuple(day.isoformat() for day in window or ()), expected)

    def test_completed_window_uses_sale_day_and_removes_linked_old_charges(self):
        window = completed_sale_window("Completed sales today plus landed cost", "CN_US", "eBay", boundary(STAMP))
        old = row("marketplace-completed-sale", "ebay.com", soldAt="2026-12-08T07:59:59Z", observationDate="2026-12-08",
                  marketplace="ebay-us", transactionId="old")
        current = row("marketplace-completed-sale", "ebay.com", soldAt="2026-12-08T08:00:00Z", observationDate="2026-12-08",
                      marketplace="ebay-us", transactionId="current")
        fee = row("marketplace-completed-sale-fee", "ebay.com", transactionId="old", marketplace="ebay-us")
        auction = row("auction-archive-hammer", observationDate="2026-12-07")
        asking = row("merchant-retail-ask", observationDate="2026-12-08")
        self.assertEqual(filter_completed_sales([old, fee, current, auction, asking], window), [current, asking])

    def test_explicit_price_and_sales_followups_use_the_selected_product_and_force_refresh(self):
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}):
            prior = respond({"query": "Adafruit 4313 display", "direction": "CN_US"})
        for query, metric in (("What's the current price?", "price"), ("How many units did it sell today?", "sales")):
            with self.subTest(query=query), patch("conversation.product_investment.estimate", return_value=report([])) as estimate:
                focused = product_record_request({"query": query, "direction": "CN_US"}, prior)
                self.assertEqual(focused["productQueryScope"]["metric"], metric)
                self.assertTrue(estimate.call_args.args[0]["_freshSources"])
                self.assertEqual(estimate.call_args.args[2]["name"], "Adafruit 4313 display")
                self.assertEqual(focused["productQueryScope"]["items"], [])

    def test_dossier_requires_same_scope_day_and_bounded_age(self):
        scope = {"direction": "US_CN", "marketplace": None, "quantity": "1", "subject": "part"}
        prior = {"scope": scope, "checkedAt": "2026-12-08T16:00:00+00:00"}
        self.assertTrue(dossier_is_current(prior, scope, STAMP))
        self.assertFalse(dossier_is_current(prior, {**scope, "quantity": "3"}, STAMP))
        self.assertFalse(dossier_is_current(prior, scope, "2026-12-08T16:16:00+00:00"))
        self.assertFalse(dossier_is_current({**prior, "checkedAt": "2026-12-08T15:55:00+00:00"}, scope, STAMP))

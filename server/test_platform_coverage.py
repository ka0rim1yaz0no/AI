import unittest
from unittest.mock import patch

from conversation import respond
from marketplace_directory import platform_reference_request
from research import generate


class PlatformCoverageTests(unittest.TestCase):
    def test_access_queries_use_exact_references_on_both_entry_points(self):
        payload={"query":"What sources are available for Etsy?","direction":"CN_US"}
        for run in (respond,generate):
            report=run(payload)
            entry=report["platformCoverage"][0]
            self.assertEqual(entry["platform"],"Etsy")
            self.assertTrue(all(r["url"].startswith("https://") and r["limitations"] for r in entry["references"]))
            self.assertFalse(report["economicInputs"])

    def test_1688_directory_cannot_establish_the_cheapest_product(self):
        payload={"query":"Find affordable products from 1688","direction":"CN_US"}
        self.assertEqual(respond(payload)["platformCoverage"][0]["platform"],"1688 (阿里巴巴)")

    def test_named_product_uses_real_product_path_and_chart_requests_keep_their_route(self):
        with patch("conversation.product_look",return_value={"kind":"trade"}) as live:
            reply=platform_reference_request({"query":"Compare Bose QC45 across Etsy and Amazon","direction":"CN_US"})
            self.assertEqual(reply,{"kind":"trade"})
            self.assertEqual(live.call_args.args[2]["name"],"Bose QC45")
        self.assertIsNone(platform_reference_request({"query":"Find the trending products on eBay","direction":"CN_US"}))

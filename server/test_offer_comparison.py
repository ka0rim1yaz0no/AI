import csv
import io
import os
import unittest
from datetime import datetime
from unittest.mock import patch

from conversation import respond
from evidence import annotate_report
from offer_comparison import from_message, gtin


class OfferComparisonTests(unittest.TestCase):
    now = "2026-12-08T06:00:00+00:00"
    source = {"platform":"Made-in-China","seller_or_manufacturer":"Fixture Factory","marketplace_country":"CN",
              "variant":"Fixture cable X2 blue", "permission_scope":"own quote","pack_quantity":"6","pricing_currency":"USD",
              "price_basis":"supplier quote","wholesale_price":"12.50","moq":"10","bulk_tier":"10-30",
              "source_locator":"Q-101","capture_time":"2026-12-07","effective_end":"2026-12-31","incoterm":"FOB",
              "named_place":"Ningbo","condition":"new","tax_inclusion":"excluded","coupon_and_membership":"none","buyer_shipping":"excluded"}

    def table(self, *rows, direction="CN_US"):
        full = [{**self.source,**row} for row in rows]
        stream = io.StringIO()
        writer = csv.DictWriter(stream, sorted(set().union(*(row.keys() for row in full))))
        writer.writeheader()
        writer.writerows(full)
        payload = {"query":"Compare these offers\n\nquotes.csv\n"+stream.getvalue(),"direction":direction}
        return respond(payload)

    def setUp(self):
        patcher = patch("offer_comparison.now",return_value=self.now)
        patcher.start()
        self.addCleanup(patcher.stop)
        env = patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1"})
        env.start()
        self.addCleanup(env.stop)

    def test_three_suppliers_remain_attributable_and_quantity_tier_is_checked(self):
        report = self.table({}, {"seller_or_manufacturer":"Fixture B","wholesale_price":"10","source_locator":"B"},
                            {"seller_or_manufacturer":"Fixture C","bulk_tier":"18+","source_locator":"C"})
        a,b,c = report["offerComparison"]["records"]
        self.assertEqual((a["unitPrice"],a["goodsAtMoq"],a["moqOrderUnits"]),("2.08","25.00",12))
        self.assertEqual(b["goodsAtMoq"],"20.00")
        self.assertNotIn("goodsAtMoq",c)
        model = annotate_report(respond({"query":"Use supplier offer 1 for 24 units","direction":"CN_US"},report),
                                as_of=datetime.fromisoformat(self.now))
        self.assertIn("USD 50.00 in quoted goods",model["answer"])
        self.assertEqual(model["inputSources"]["unitPrice"]["recordLocator"],"Q-101")
        for count in (6,13,36):
            blocked=respond({"query":f"Use supplier offer 1 for {count} units","direction":"CN_US"},report)
            self.assertNotIn("unitPrice",blocked["economicInputs"])

    def test_changed_route_expiration_and_permission(self):
        report = self.table({"effective_end":"2026-12-05"}, {"permission_scope":"any public internet"})
        self.assertEqual(len(report["offerComparison"]["records"]),1)
        self.assertIn("permission_scope",report["offerComparison"]["issues"][0])
        blocked=respond({"query":"Use supplier offer 1 for 12 units","direction":"CN_US"},report)
        self.assertNotIn("unitPrice",blocked["economicInputs"])
        from offer_comparison import select_quote
        self.assertIsNone(select_quote({"query":"Use supplier offer 1 for 12 units","direction":"US_CN"},report))

    def test_retail_groups_and_exact_decimal_median(self):
        def retail(seller, amount, **fields):
            return dict({"platform":"Fixture shop","price_basis":"asking price","marketplace_country":"USA","asking_price":amount,
                         "seller_or_manufacturer":seller,"source_locator":seller,"pack_quantity":"3"}, **fields)
        report = self.table(retail("First","10"),retail("Second","11"),retail("Third","12"),
                            retail("Sale","420",price_basis="completed sale",completed_sale_price="9.99",sale_date="2026-12-06"),
                            retail("Other pack","100",pack_quantity="1"), retail("Older","99",capture_time="2026-11-01"),
                            retail("No basis","99",tax_inclusion="unknown"), retail("China","20",marketplace_country="CN"))
        groups=report["offerComparison"]["groups"]
        self.assertEqual([(x["basis"],x["count"],x["median"]) for x in groups],
                         [("Asking price",3,"3.67"),("Completed sale",1,"3.33"),("Asking price",1,"100.00")])
        self.assertEqual(groups[0]["locators"],["First","Second","Third"])
        self.assertEqual(groups[1]["start"],"2026-12-06")

    def test_conflicting_prices_cannot_make_an_average(self):
        row={"price_basis":"asking price","marketplace_country":"CN","asking_price":"12","exact_listing_url":"https://merchant.example/product/11"}
        comparison=self.table(row,row,{**row,"asking_price":"16","source_locator":"other price on same listing"},direction="US_CN")["offerComparison"]
        self.assertEqual(len(comparison["records"]),2)
        self.assertTrue(all(x["disputed"] for x in comparison["records"]))
        self.assertFalse(comparison["groups"])

    def test_invalid_rows_do_not_erase_valid_records(self):
        self.assertEqual(gtin("036000291452"),"00036000291452")
        report=self.table({"exact_listing_url":"https://merchant.example/"},{"gtin_or_mpn":"036000291453"},
                          {"capture_time":"2027-01-01"},{})
        self.assertEqual(len(report["offerComparison"]["records"]),1)
        self.assertEqual(len(report["offerComparison"]["issues"]),3)
        self.assertIsNone(from_message({"query":"What does the term price_basis mean?"}))

    def test_identifiers_use_the_current_product_scope(self):
        previous=self.table({"gtin_or_mpn":"AX-002"},{"product_id":"AX-002","variant":"Different fixture"})
        reply=respond({"query":"MPN AX-002","direction":"CN_US"},previous)
        self.assertEqual([row["variant"] for row in reply["offerComparison"]["records"]],["Fixture cable X2 blue"])
        self.assertNotIn("offerComparison",respond({"query":"MPN AX-002","direction":"US_CN"},previous))
        self.assertIn("check-digit",respond({"query":"UPC 036000291453","direction":"CN_US"})["answer"])
        self.assertEqual(respond({"query":"ASIN B08TEST123","direction":"CN_US"})["sources"][0]["evidenceRole"],"guidance")

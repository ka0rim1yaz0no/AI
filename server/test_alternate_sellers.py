import unittest
from unittest.mock import patch

import alternate_sellers as sellers
from sources import SourceHTTPError


class AlternateSellerRecords(unittest.TestCase):
    name="OXO Good Grips Swivel Peeler"
    stamp="2026-12-08T12:22:00+00:00"

    def setUp(self):
        self.kt_product={"sku":"608421-01","name":"Potato peeler, Black stainless steel",
            "fields":[{"field":"gtin","value":sellers.GTIN},{"field":"brand","value":"Oxo Good Grips"}],
            "offers":[{"type":"Offer","availability":"https://schema.org/BackOrder","recordLocator":"Product.offers[0]"},
                      {"type":"PriceSpecification","price":"9.99","currency":"GBP"}]}
        self.kt_policy="<p>Albania, Australia, Austria, Belgium, China, Hong Kong, United States.</p>"
        self.nl_policy=("<p>Updated on 16/11/2026</p><table><tr><td>United States<br>Log in to see prices including import duties.</td>"
                        "<td>€ 35</td><td>from € 250</td></tr><tr><td>Chile · China · Japan<br>Knives and sharpening products only.</td>"
                        "<td>€ 50</td><td>from € 500</td></tr></table>")
        self.pages={sellers.KT_ITEM:{"products":[self.kt_product],"passages":["Gross weight (kg) 0.088"]},
                    sellers.KT_SHIPPING:{"passages":["See the exact shipping cost at checkout",
                                                      "These are not included in your payment at checkout and are the buyer’s responsibility"]},
                    sellers.NL_ITEM:{"headings":["Oxo Thin Peeler"],"tables":[{"rows":[["Product Details"],["EAN",sellers.GTIN]]}]},
                    sellers.NL_SHIPPING:{}}
        def read(url,inspect=None):
            page=self.pages[url]
            if isinstance(page,Exception):
                raise page
            if inspect:
                inspect(url,self.kt_policy if url==sellers.KT_SHIPPING else self.nl_policy)
            return {"url":url,"checkedAt":self.stamp,**page}
        self.enterContext(patch.object(sellers,"read",side_effect=read))

    def test_backorder_weighs_only_one_sellers_variant_and_keeps_checkout_open(self):
        rows,checks=sellers.kitchen_time(self.name,"US_CN")
        self.assertFalse(checks)
        self.assertEqual([r["value"] for r in rows],["Backorder","0.088 kg","China listed; shipping calculated at checkout"])
        self.assertTrue(all(r["status"]=="sourced" and not r["useForCost"] and r["recordLocator"] for r in rows))
        self.assertEqual(rows[-1]["recordUrl"],sellers.KT_SHIPPING)
        self.assertFalse(any("amount" in r or "shippingWeight" in r or "freight" in r for r in rows))
        self.kt_policy=self.kt_policy.replace("China, ","")
        rows,_=sellers.kitchen_time(self.name,"US_CN")
        self.assertEqual(len(rows),2)

    def test_dutch_schedule_scoped_to_destination_and_date(self):
        for route,expected in (("US_CN","China schedule excludes this peeler"),("CN_US","US delivery EUR 35 below EUR 250")):
            rows,_=sellers.meesterslijpers(self.name,route)
            self.assertEqual((rows[-1]["value"],rows[-1]["policyObservationDate"],rows[-1]["recordUrl"]),
                             (expected,"2026-11-16",sellers.NL_SHIPPING))
            self.assertFalse(rows[-1]["useForCost"] or rows[-1]["actionablePrice"])
        self.nl_policy=self.nl_policy.replace("/2026","/2023")
        rows,_=sellers.meesterslijpers(self.name,"CN_US")
        self.assertEqual(len(rows),1)

    def test_exact_identity_and_blocked_policy(self):
        self.pages[sellers.KT_SHIPPING]=SourceHTTPError(403)
        rows,checks=sellers.kitchen_time(self.name,"CN_US")
        self.assertEqual([r["priceRole"] for r in rows],["alternate-seller-availability","alternate-listing-gross-weight"])
        self.assertEqual(checks[0]["httpStatus"],403)
        self.kt_product["fields"][0]["value"]="000000000000"
        self.assertEqual(sellers.kitchen_time(self.name,"US_CN"),([],[]))
        self.pages[sellers.NL_ITEM]["tables"][0]["rows"][1][1]="000000000000"
        self.assertEqual(sellers.meesterslijpers(self.name,"CN_US"),([],[]))

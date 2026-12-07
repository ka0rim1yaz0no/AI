import copy
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

import china_trends
from evidence import annotate_report
from source_quality import instant


AS_OF = datetime(2026,9,8,12,30,tzinfo=timezone.utc)
STAMP = AS_OF.isoformat()
URL = "https://merchant.example/item/42"


def fixture(row=None, doc=None, key=None, query="", extras=None):
    record = {"label":"Listed asking price","value":"USD 18","status":"sourced","source":URL,"recordLocator":"Offer B",
              "checkedAt":STAMP,"siteField":True,**(row or {})}
    document = {"title":"Example supplier","url":URL,"checkedAt":STAMP,"websiteRecord":True,**(doc or {})}
    report={"direction":"CN_US","kind":"trade","query":query,"title":"Item","checkedAt":STAMP,
            "answer":"The goods total is USD 180.","sections":[{"title":"Records","items":[record]}],"warnings":[],
            "economicInputs":{key:18} if key else {},"inputSources":{key:dict(record)} if key else {},
            "sources":[document],"decision":{},**(extras or {})}
    return annotate_report(report,as_of=AS_OF)


def quality(report):
    row = report["sections"][0]["items"][0]
    assert row["quality"]==row["evidence"]["quality"]
    return row["quality"]


class SourceQuality(unittest.TestCase):
    def test_expired_and_future_inputs_survive_as_records_with_money_withheld(self):
        for facts,status in [({"validUntil":"2026-09-07"},"expired"),({"effectiveDate":"2026-09-09"},"future"),
                             ({"conditions":"Merchant listing · priceValidUntil: 2026-08-10"},"expired"),
                             ({"expiresAt":"2026-09-08T12:10:00+00:00"},"expired"),({"validFrom":"2026-09-12"},"future"),
                             ({"publicationDate":"2026-10-10"},"future"),({"validityStatus":"conflicting-or-invalid"},"date-unknown")]:
            with self.subTest(facts=facts):
                report=fixture(facts,key="sellingPrice")
                self.assertEqual(quality(report)["status"],status)
                self.assertNotIn("sellingPrice",report["economicInputs"])
                self.assertNotIn("USD 180",report["answer"])
                self.assertEqual(report["sourceQuality"]["excludedInputs"][0]["field"],"sellingPrice")
                self.assertEqual(annotate_report(report,as_of=AS_OF)["sourceQuality"]["excludedInputs"][0]["field"],"sellingPrice")
        self.assertEqual(quality(fixture({"expiresAt":"2026-09-08"}))["status"],"observed")
        self.assertEqual(instant("2026-09-08T21:00:00+09:00").hour,12)

    def test_live_merchant_snapshot_and_own_publisher_dates_without_proxying_modified_date(self):
        report=fixture({"observationDate":"2026-09-08"},{"publicationDate":"2021-01-12","pageModifiedDate":"2025-10-03"},key="sellingPrice")
        fact=quality(report)
        self.assertEqual((fact["status"],fact["checkedAt"],fact["observationDate"],fact["publicationDate"],fact["pageModifiedDate"]),
                         ("observed",STAMP,"2026-09-08","2021-01-12","2025-10-03"))
        self.assertTrue(report["inputSources"]["sellingPrice"]["quality"]["useForCurrentCost"])
        self.assertEqual(fact["publisher"],"merchant.example")
        conflict={"publicationDate":["2020-01-01","2023-12-01"]}
        record=quality(fixture(doc={"dateDisagreements":conflict}))
        self.assertEqual(record["status"],"observed")
        self.assertIsNone(record["publicationDate"])
        self.assertEqual(record["dateDisagreements"],conflict)
        report=fixture({"checkedAt":"2026-07-02"},key="sellingPrice")
        self.assertEqual(quality(report)["status"],"stale")
        self.assertNotIn("sellingPrice",report["economicInputs"])
        report=fixture({"availabilityStatus":"reported-unavailable"},key="sellingPrice")
        self.assertNotIn("sellingPrice",report["economicInputs"])
        report=fixture({"actionablePrice":False},key="sellingPrice")
        self.assertNotIn("sellingPrice",report["economicInputs"])

    def test_own_validity_cannot_be_borrowed_from_a_sibling_product_or_ambiguously_matched(self):
        offers=[{"name":"Original","currency":"USD","price":"18","validUntil":"2026-09-30"},
                {"name":"Other","currency":"USD","price":"18","validUntil":"2021-01-01"}]
        report=fixture({"variant":"Original","currency":"USD"},{"offers":offers},key="sellingPrice")
        self.assertEqual(quality(report)["validUntil"],"2026-09-30")
        self.assertTrue(report["inputSources"]["sellingPrice"]["quality"]["useForCurrentCost"])

    def test_user_evidence_scenario_can_be_used_until_original_expiry(self):
        row={"label":"Supplier unit price","source":"My signed quote","status":"user-provided"}
        query="Supplier unit price: USD 18\nQuote date: 2026-09-03\nValid until: 2026-09-10\nQuote number: Q47"
        report=fixture(row,key="unitPrice",query=query)
        self.assertEqual(quality(report)["publisher"],"User-supplied record")
        self.assertEqual(report["inputSources"]["unitPrice"]["quality"]["status"],"user-provided")
        expired=fixture(row,key="unitPrice",query=query.replace("2026-09-10","2026-09-07"))
        self.assertEqual(quality(expired)["status"],"expired")
        self.assertNotIn("unitPrice",expired["economicInputs"])

    def test_an_expired_previous_offer_does_not_dispute_a_new_current_quote(self):
        query=("Unit price: USD 12\nQuote number: old\nValid until: 2025-01-01\n\n"
               "Unit price: USD 18\nQuote number: replacement\nValid until: 2026-12-31")
        report=fixture({"label":"Unit price","source":"Supplied quote","status":"user-provided"},key="unitPrice",query=query)
        self.assertEqual(report["economicInputs"]["unitPrice"],18)
        self.assertEqual(report["inputSources"]["unitPrice"]["evidence"]["recordLocator"],"replacement")
        self.assertEqual(report["evidenceConflicts"],[])

    def test_historical_series_cached_rank_and_versioned_taxonomy_keep_their_scope(self):
        census="https://www.census.gov/foreign-trade/balance/c5700.html"
        report=fixture({"source":census,"label":"Trade in goods with China","effectiveDate":"2023-11","unit":"monthly USD"},
                       {"url":census,"websiteRecord":False})
        self.assertEqual(quality(report)["status"],"historical")
        self.assertEqual(quality(report)["period"],"2023-11")
        self.assertEqual(quality(report)["publisher"],"U.S. Census Bureau")
        taxonomy="https://github.com/Shopify/product-taxonomy/blob/v2025/a.txt#L100"
        report=fixture({"source":taxonomy,"siteField":False,"label":"Retail category"},{"url":taxonomy,"title":"Shopify Product Taxonomy","websiteRecord":False})
        self.assertEqual(quality(report)["status"],"reference")
        zurl=china_trends.chart_url("smartphone","rising")
        rank={"chartUrl":zurl,"checkedAt":STAMP,"cached":True,"rank":1}
        r=fixture({"source":zurl,"label":"Chart rank No. 1"},{"url":zurl},extras={"chinaTrend":rank})
        self.assertEqual((quality(r)["status"],quality(r)["checkedAt"]),("cached",STAMP))
        with patch.object(china_trends,"first_record",return_value=None) as fetch:
            china_trends.analyze({"query":"number 1 trending smartphone in China","direction":"CN_US","_freshSources":True})
        self.assertTrue(fetch.call_args.kwargs["force"])

    def test_undated_source_directory_assumptions_and_calculations_stay_distinct(self):
        r=fixture({"source":"https://example.org/catalog","siteField":False,"label":"Base duty rate"},
                  {"url":"https://example.org/catalog","websiteRecord":False,"pageModifiedDate":"2026-09-08"},key="dutyRate")
        self.assertEqual(quality(r)["status"],"date-unknown")
        self.assertNotIn("dutyRate",r["economicInputs"])
        r=fixture({"source":"https://example.org/","siteField":False,"label":"Base duty rate"},
                  {"url":"https://example.org/","evidenceRole":"guidance"},key="dutyRate")
        self.assertEqual(quality(r)["status"],"directory")
        r=fixture({"source":"Supplied amounts","status":"calculated","label":"Quoted order total"})
        self.assertEqual(quality(r)["status"],"calculated")

    def test_independent_highlight_records_and_annual_statistics_period(self):
        row={"label":"Price","value":"USD 20","status":"sourced","source":URL,"checkedAt":STAMP,"recordLocator":"offer.0","siteField":True,
             "expiresAt":"2025-01-10"}
        r=fixture(row,extras={"websiteScan":{"highlights":[copy.deepcopy(row)]}})
        self.assertEqual(r["websiteScan"]["highlights"][0]["quality"],quality(r))
        wb="https://api.worldbank.org/v2/country/USA/indicator/test"
        r=fixture({"source":wb,"label":"Consumption growth","effectiveDate":2024,"unit":"annual percent change"},{"url":wb})
        self.assertEqual(quality(r)["period"],"2024")
        self.assertFalse(quality(r)["useForCurrentCost"])


if __name__=="__main__":
    unittest.main()

import os
import unittest
from datetime import date
from unittest.mock import patch

import conversation
import evidence
import research
import sources
import reference_checks as refs


class ReferenceTests(unittest.TestCase):
    def test_logo_question_prioritizes_the_mark_and_legal_question_keeps_the_product(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            payload={"query":"Could using a supplier’s unconfirmed logo on my bag create a trademark issue in China?", "direction":"US_CN"}
            report=conversation.respond(payload)
            self.assertEqual(report["referenceTopics"],["ip"])
            self.assertIn("CNIPA",report["answer"])
            self.assertNotIn("Thomasnet",report["answer"])
            report=conversation.respond({**payload,"query":"Can I legally import and sell an electric kettle in China?"})
            self.assertEqual(report["title"],"electric kettle")
            self.assertIn("compliance",report["referenceTopics"])

    def test_route_aware_matrix_questions(self):
        scenarios=[
            ("What duty will I pay on this product?", ("us-duty", "us_trade_orders"), ("cn-duty","cn_vat")),
            ("What will buyers actually pay?", ("selling-price","us_sold"), ("selling-price","cn_asking")),
            ("Is there real demand for this?", ("demand", "us_google"), ("demand","cn_baidu")),
            ("Can you verify the supplier?", ("supplier","cn_customs_firm"), ("supplier","us_entity")),
            ("What will shipping and marketplace fees cost?", ("shipping-fees","fee_ebay"), ("shipping-fees","freight_air_sea")),
            ("Can I legally ship or sell this product?", ("compliance","us_safety"), ("compliance","us_export")),
            ("Could the product or brand raise an IP issue?", ("ip","ip_us_patent"), ("ip","ip_cn")),
        ]
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            for question,us,cn in scenarios:
                for direction,(topic,id_),other in (("CN_US",us,cn),("US_CN",cn,us)):
                    with self.subTest(question=question,route=direction):
                        previous={"direction":direction,"kind":"trade","title":"steel bottle","query":"Product: steel bottle"}
                        report=conversation.respond({"direction":direction,"query":question},previous)
                        self.assertEqual(report["kind"],"trade")
                        self.assertEqual(report["referenceTopics"],[topic])
                        ids={r["id"] for r in report["referenceChecks"]}
                        self.assertIn(id_,ids)
                        if other[1]!=id_ and other[1]!="freight_air_sea":
                            self.assertNotIn(other[1],ids)
                        self.assertIn("pending verification",report["answer"])
                        self.assertEqual(report["decision"]["verdict"],"Pending verification")
            for direction,id_ in (("CN_US","us_sold"),("US_CN","cn_asking")):
                answer=conversation.respond({"direction":direction,"query":"What will buyers actually pay?"})["answer"]
                self.assertIn("accepted Best Offers" if direction=="CN_US" else "coupon eligibility",answer)

    def test_exact_law_art_and_guidance_have_distinct_scope(self):
        url="https://shanghai.chinatax.gov.cn/example/vat.html"
        law="<p>第十四条 进口货物，组成计税价格，为关税计税价格加上关税和消费税；国务院另有规定的，从其规定。</p>第十五条 第三十八条 本法自2026年1月1日起施行。"
        with patch("reference_checks.public",return_value=(url,law)):
            record=refs.vat_provision(url)
        self.assertEqual(record["items"][0]["effectiveDate"],"2026-01-01")
        plan=refs.reference_plan("US_CN",["cn-duty"],"governing notice + VAT")
        report={"referenceChecks":plan,"sections":[],"sources":[],"referenceTopics":["cn-duty"],"direction":"US_CN"}
        refs.attach_reference(report,"cn_vat",record,None)
        refs.attach_reference(report,"cn_schedule",{"url":"https://gss.mof.gov.cn/a","checkedAt":"2026-01-02","text":"Schedule","title":"Official starting point"},None)
        self.assertIn("Article 14",refs.topic_answer(report))
        self.assertEqual(next(c for c in plan if c["id"]=="cn_schedule")["status"],"Reference opened")
        self.assertEqual(report["sources"][1]["evidenceRole"],"guidance")
        self.assertNotIn("taxRate",report)
        with patch("reference_checks.public",return_value=(url,"<p>VAT reference</p>")),self.assertRaises(sources.SourceError):
            refs.vat_provision(url)

    def test_census_flow_and_period(self):
        url="https://www.census.gov/example"
        html=("Trade in goods with China (in millions of U.S. dollars)"
              "<tr><th>Month</th><th>Exports</th><th>Imports</th></tr>"
              "<tr><td>March 2026</td><td>12.2</td><td>75.0</td></tr>"
              "<tr><td>TOTAL</td><td>100</td><td>300</td></tr>")
        with patch("reference_checks.public",return_value=(url,html)):
            for route,amount in (("CN_US","75.0"),("US_CN","12.2")):
                value=refs.census_observation(url,route)["items"][0]
                self.assertEqual(value["value"],f"USD {amount} million")
                self.assertEqual(value["effectiveDate"],"2026-03")
                self.assertIn("March 2026",value["recordLocator"])

    def test_user_record_is_attributable_and_contact_is_manual(self):
        query=("What will buyers actually pay?\nProduct: test item\nSource ID: us_sold\nEvidence reference: Seller export A page 2 row 3"
               "\nObservation date: 2026-06-01\nEvidence finding: Accepted offer USD 21\nVariant: silver 15 cm\nConditions: shipping billed separately")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            report=conversation.respond({"direction":"CN_US","query":query})
        check=report["referenceChecks"][0]
        self.assertEqual(check["status"],"User-provided")
        self.assertIn("Seller export A page 2 row 3",report["answer"])
        self.assertNotIn("sellingPrice",report["economicInputs"])
        self.assertNotIn("Record found",str(check))

    def test_hypothetical_is_new_scenario_while_quotes_keep_conflicts(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            original=conversation.respond({"direction":"CN_US","query":"Can I afford 250 units of mugs at $10 each with a $2,000 budget?"})
            changed=evidence.annotate_report(conversation.respond({"direction":"CN_US","query":"What if I order 200 instead?"},original))
            self.assertEqual(changed["economicInputs"]["quantity"],200)
            self.assertFalse(any(c["field"]=="quantity" for c in changed["evidenceConflicts"]))
            self.assertIn("Quantity: 250",original["query"])
            competing=conversation.trade_input("What about another supplier quote?\nUnit price: USD 13",original)
            self.assertIn("Unit price: USD 10",competing)
            self.assertIn("Unit price: USD 13",competing)

    def test_launch_excludes_wrong_market_and_uses_actual_article(self):
        import manufacturer_releases as releases
        question="What is the latest iPhone in China?"
        scope=releases.scope_for("China",question)
        day=scope["to"]
        url="https://www.apple.com.cn/newsroom/2026/01/iphone-example/"
        def page(statement):
            return f'<html><meta property="article:published_time" content="{day}"><h1>Apple introduces iPhone 20</h1><p>{statement}</p></html>'
        for claim in ("iPhone 20 launched today in the UK.","iPhone 20 will be available for customers in mainland China."):
            self.assertEqual(releases.event_rows(page(claim),url,"Apple",scope),[])
        record=releases.event_rows(page("iPhone 20 went on sale in mainland China on "+day+"."),url,"Apple",scope)
        self.assertEqual(record[0]["variant"],"iPhone 20")
        self.assertEqual(record[0]["country"],"China")
        self.assertEqual(record[0]["recordUrl"],url)
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            r=conversation.respond({"query":question,"direction":"CN_US"})
        self.assertEqual(r["marketFocus"],"suppliers")
        self.assertIn("offline",r["answer"])
        self.assertNotIn("I searched",r["answer"])

    def test_hts_candidate_requires_matching_exact_record(self):
        api="https://hts.usitc.gov/reststop/exportList?from=1234.56.00&to=1234.56.00"
        with patch("sources.public",return_value=(api,'[{"htsno":"1234.56.00","description":"Fixture","general":"Free"}]')):
            line=sources.exact_tariff_line("1234.56.00")
        self.assertIn("1234.56.00",line["row"]["recordLocator"])
        with patch("sources.public",return_value=(api,'[{"htsno":"9876.00.00","description":"Other"}]')),self.assertRaises(sources.SourceError):
            sources.exact_tariff_line("1234.56.00")

    def test_quote_fields_and_homepage_do_not_create_false_evidence(self):
        self.assertEqual(conversation.casual_fields("Supplier unit price: CNY 10\nUnit: per item"),{})
        query=("What will buyers actually pay?\nSource id: us_sold\nEvidence reference: https://www.ebay.com/\n"
               "Observation date: 2026-12-01\nEvidence finding: Sold for USD 24\n")
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            result=conversation.respond({"direction":"CN_US","query":query})
        self.assertEqual(result["referenceChecks"][0]["status"],"Manual check")
        self.assertNotIn("Sold for USD 24",result["answer"])

    def test_federal_dated_archive_must_reproduce_the_observation(self):
        current="https://www.federalreserve.gov/releases/h10/current/"
        archived="https://www.federalreserve.gov/releases/h10/20260615/"
        def release(amount):
            return ("Release Date: June 15, 2026. Currency units per U.S. dollar."
                    "<tr><th>Country</th><th>Currency</th><th>JUNE 12</th></tr>"
                    f"<tr><td>CHINA</td><td>YUAN</td><td>{amount}</td></tr>")
        for archive_value,expected in ((7.0,archived),(8.0,current)):
            with patch("reference_checks.public",side_effect=[(current,release(7.0)),(archived,release(archive_value))]):
                fx=refs.federal_exchange()
            self.assertEqual(fx["url"],expected)
            self.assertEqual(fx["effectiveDate"],"2026-06-12")
            self.assertEqual(fx["rate"],1/7)

    def test_nbs_period_and_units_cannot_float_between_figures(self):
        index="https://www.stats.gov.cn/english/PressRelease/"
        doc=index+"example.html"
        links='<a href="example.html">Total Retail Sales of Consumer Goods in October 2026</a>'
        article=("<p>From January to October 2026, the total retail sales of consumer goods reached 111.1 billion yuan, "
                 "up by 3 percent. In October, the total retail sales of consumer goods reached 10.5 billion yuan.</p>")
        with patch("reference_checks.public",side_effect=[(index,links),(doc,article)]):
            row=refs.nbs_observation(index)["items"][0]
        self.assertIn("111.1 billion yuan",row["value"])
        self.assertNotIn("10.5",row["value"])
        self.assertEqual(row["effectiveDate"],"January to October 2026")

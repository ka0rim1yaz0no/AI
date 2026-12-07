import unittest
from unittest.mock import patch

import conversation
import reference_checks
import sources


class PublisherRecordTests(unittest.TestCase):
    def test_page_dates_are_publisher_claims_and_disagreements_are_preserved(self):
        page=sources.Page()
        page.feed('<meta property="article:published_time" content="2026-02-01">'
                  '<meta itemprop="datePublished" content="2026-03-02">'
                  '<meta property="article:modified_time" content="2026-05-04T18:00:00Z">'
                  '<meta property="article:modified_time" content="2026-13-30">')
        dates=sources.publisher_dates(page.dates)
        self.assertNotIn("publicationDate",dates)
        self.assertEqual(dates["dateDisagreements"]["publicationDate"],["2026-02-01","2026-03-02"])
        self.assertEqual(dates["pageModifiedDate"],"2026-05-04")
        self.assertNotIn("observationDate",dates)

    def test_fx_requires_one_published_pair_for_the_same_completed_date(self):
        source="<root><Cube time='2025-01-08'><Cube currency='USD' rate='1.2'/><Cube currency='CNY' rate='7.2'/></Cube>"
        with patch("sources.public",return_value=(sources.ECB,source+"<Cube time='2999-10-10'><Cube currency='CNY' rate='3'/></Cube></root>")):
            self.assertEqual(sources.exchange()["effectiveDate"],"2025-01-08")
        with patch("sources.public",return_value=(sources.ECB,source+"<Cube time='2025-01-09'><Cube currency='CNY' rate='7'/></Cube></root>")),self.assertRaises(sources.SourceError):
            sources.exchange()
        with patch("sources.public",return_value=("https://unrelated.example/retail",source+"</root>")),self.assertRaises(sources.SourceError):
            sources.exchange()

    def test_bilateral_data_requires_a_completed_month_on_the_original_publisher(self):
        url="https://www.census.gov/foreign-trade/balance/c5700.html"
        table=("Trade in goods with China in millions of U.S. dollars<tr><th>Month</th><th>Exports</th><th>Imports</th></tr>"
               "<tr><td>March 2025</td><td>33</td><td>52</td></tr><tr><td>May 2025</td><td>77</td><td>94</td></tr>")
        with patch("reference_checks.now",return_value="2025-05-22T12:00:00+00:00"),patch("reference_checks.public",return_value=(url,table)):
            self.assertEqual(reference_checks.census_observation(url,"CN_US")["items"][0]["value"],"USD 52 million")
        with patch("reference_checks.public",return_value=("https://invalid.example/copied",table)),self.assertRaises(sources.SourceError):
            reference_checks.census_observation(url,"CN_US")

    def test_recheck_reopens_the_original_chart_in_the_same_route(self):
        previous={"kind":"trade","title":"Test chart","query":"Which smartphone is trending in China?","chinaTrend":{"rank":1},"direction":"CN_US"}
        with patch("conversation.china_trends.analyze",return_value={"answer":"new check"}) as analyze:
            result=conversation.respond({"direction":"CN_US","query":"Recheck sources"},previous)
        self.assertEqual(result["answer"],"new check")
        self.assertTrue(analyze.call_args.args[0]["_freshSources"])
        self.assertEqual(analyze.call_args.args[0]["query"],previous["query"])


if __name__=="__main__":
    unittest.main()

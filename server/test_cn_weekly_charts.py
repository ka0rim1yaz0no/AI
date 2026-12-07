import json
import unittest
from datetime import datetime,timezone
from unittest.mock import patch

import cn_weekly_charts as weekly


START="2026-10-06"; END="2026-10-13"; STAMP="2026-10-13T17:00:00Z"
FINAL=weekly.BASE+START


def example(*,country="CN",title="Weekly Top Sellers - For Tue, October 6, 2026 - Tue, October 13, 2026",ranks=None,
            route="/charts/topsellers/:country?/:week?",key="app_419",item_id=419,epoch_day=START,path="app/419/Fixture_Valley",metric="Top 100 products by revenue"):
    rows=[{"nRank":1,"itemKey":{"appid":419},"nRankLastWeek":4},{"nRank":2,"itemKey":{"appid":812}}] if ranks is None else ranks
    record={"weekly":{"strCountryCode":country,"rtWeekStart":int(datetime.fromisoformat(epoch_day).replace(tzinfo=timezone.utc).timestamp()),"rgRanks":rows}}
    item={"id":item_id,"appid":item_id,"item_type":0,"type":0,"success":1,"name":"Fixture Valley","store_url_path":path}
    query={"queryKey":["StoreItem",key,"default_info"],"state":{"data":item}}
    # Viewer country and navigation are deliberately different from the ranked dataset.
    doc={"route":route,"UserConfig":{"country_code":"US"},"loaderData":[json.dumps({"rgSections":[{"label":"Global charts"}]}),json.dumps(record)],
         "renderContext":{"queryData":json.dumps({"queries":[query]})}}
    return '<title>'+title+'</title><meta name="description" content="'+metric+'"><script id="valve-ssr-data" type="application/json">'+json.dumps(doc)+'</script>'


class WeeklyChartTests(unittest.TestCase):
    def test_both_english_date_orders_resolve_to_the_same_immutable_cn_week(self):
        titles=("Weekly Top Sellers - For Tue, November 24, 2026 - Tue, December 1, 2026",
                "Weekly Top Sellers - For Tue, 24 November 2026 - Tue, 1 December 2026")
        link=weekly.BASE+"2026-11-24"
        for title in titles:
            body=example(epoch_day="2026-11-24",title=title)
            with self.subTest(title=title):
                row=weekly.parse(body,link,"2026-12-07T16:00:00Z")
                self.assertEqual((row["periodStart"],row["periodEnd"],row["chartTitle"]),("2026-11-24","2026-12-01",title))
                with self.assertRaises(ValueError):weekly.parse(body,weekly.BASE+"2026-12-01","2026-12-07T16:00:00Z")
                wrong_market=example(country="US",epoch_day="2026-11-24",title=title)
                with self.assertRaises(ValueError):weekly.parse(wrong_market,link,"2026-12-07T16:00:00Z")
        with self.assertRaises(ValueError):weekly.chart_week(titles[1].replace("Tue, 24","Wed, 24"))

    def test_first_rank_matches_country_week_and_store_item(self):
        r=weekly.parse(example(),FINAL,STAMP)
        self.assertEqual((r["product"],r["productUrl"],r["rank"]),("Fixture Valley","https://store.steampowered.com/app/419/Fixture_Valley",1))
        self.assertEqual((r["periodStart"],r["periodEnd"],r["chartUrl"],r["checkedAt"]),(START,END,FINAL,STAMP))
        self.assertIn("appid=419",r["recordLocator"]);self.assertIn("revenue",r["metric"])
        self.assertIn("in-game",r["detail"]);self.assertEqual(r["previousRank"],4)
        self.assertNotIn("numberSold",r);self.assertNotIn("observationDate",r)

    def test_global_week_wrong_record_route_or_different_measure_rejected(self):
        for body in (example(country="US"),example(country=""),example(route="/charts/topselling/:country?"),
                     example(epoch_day="2026-09-29"),example(metric="Most players online"),
                     example(title="Weekly Top Sellers - For Tue, October 6, 2026 - Thu, October 15, 2026")):
            with self.subTest(body=body),self.assertRaises(ValueError):weekly.parse(body,FINAL,STAMP)
        for url in (weekly.LATEST,FINAL.replace("/CN/","/global/"),FINAL.replace(START,"2026-09-29")):
            with self.subTest(url=url),self.assertRaises(ValueError):weekly.parse(example(),url,STAMP)
        with self.assertRaises(ValueError):weekly.parse(example(),FINAL,"2026-10-12T12:00:00Z")

    def test_software_identity_ambiguous_first_rank_or_unresolved_bundle_cannot_substitute(self):
        for body in (example(ranks=[]),example(ranks=[{"nRank":1,"itemKey":{"packageid":10}}]),example(key="app_941"),
                     example(item_id=141),example(path="app/987/Missing"),example(path="//unrelated.example/app/419/"),
                     example(ranks=[{"nRank":1,"itemKey":{"appid":419}},{"nRank":1,"itemKey":{"appid":419}}])):
            with self.subTest(body=body),self.assertRaises(ValueError):weekly.parse(body,FINAL,STAMP)

    def test_each_refresh_resolves_current_week_while_preserving_earlier_permalink(self):
        second=example(epoch_day="2026-10-13",title="Weekly Top Sellers - For Tue, October 13, 2026 - Tue, October 20, 2026")
        spec=weekly.CHARTS[0]
        with patch.object(weekly,"read_public",side_effect=[(FINAL,example()),(weekly.BASE+END,second)]) as opened,patch.object(weekly,"now",return_value="2026-10-20T10:00:00Z"):
            before=weekly.fetch_chart(spec);after=weekly.fetch_chart(spec)
        self.assertEqual([call.args[0] for call in opened.call_args_list],[weekly.LATEST,weekly.LATEST])
        self.assertEqual(before["chartUrl"],FINAL);self.assertEqual(after["chartUrl"],weekly.BASE+END)
        self.assertRegex(before["chartUrl"],spec["recordUrlPattern"])
        with self.assertRaises(weekly.SourceError):opened.call_args.kwargs["guard"]("https://store.steampowered.com/charts/topsellers/global/"+END)


if __name__=="__main__":
    unittest.main()

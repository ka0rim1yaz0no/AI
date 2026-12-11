import unittest
from unittest.mock import patch

import cn_huawei_launches as huawei


RECORD = "https://consumer.huawei.com/cn/support/content/zh-cn12345678/"
STAMP = "2026-12-08T23:40:00+00:00"
SCOPE = {
    "targetMarket": "China", "manufacturers": ["Huawei"], "from": "2026-11-26", "to": "2026-12-09",
}
ARTICLE = """<h1 id="knowledgeTitle">HUAWEI MateBook 77 购买指引</h1>
<div id="jd-content"><table>
<thead><tr><th rowspan="2">产品传播名</th><th rowspan="2">产品对外名称</th>
<th colspan="4">首销期</th><th rowspan="2">首发价格（元）</th></tr>
<tr><th>预约时间</th><th>发布时间</th><th>预售时间</th><th>正式开售时间</th></tr></thead>
<tbody><tr><td rowspan="2">HUAWEI MateBook 77</td><td>MateBook 77 256 GB</td>
<td>2026年11月9日</td><td>2026/11/24 14:30</td><td>2026年11月24日</td><td>2026年12月5日10:08</td><td>99</td></tr>
<tr><td>MateBook 77 512 GB</td><td>2026年11月9日</td><td>2026/11/24</td>
<td>2026年11月24日</td><td>2026年12月19日10:08</td><td>199</td></tr></tbody>
</table><p>首销渠道：</p><ul><li>线上渠道：京东旗舰店、天猫旗舰店。</li></ul></div>"""


class HuaweiLaunchTests(unittest.TestCase):
    def test_reads_first_sale_column_and_keeps_announcement_and_channels_distinct(self):
        row, = huawei.support_rows(ARTICLE, RECORD, SCOPE, STAMP)
        self.assertEqual((row["value"], row["variant"], row["category"]),
                         ("HUAWEI MateBook 77", "MateBook 77 256 GB", "laptops"))
        self.assertEqual((row["releaseDate"], row["announcementDate"]), ("2026-12-05", "2026-11-24"))
        self.assertEqual(row["recordUrl"], RECORD)
        self.assertEqual(row["marketplaceChannels"], ["JD", "Tmall"])
        self.assertNotIn("512 GB", row["excerpt"])

    def test_rejects_preorder_missing_dates_unrelated_models_and_future_times(self):
        self.assertEqual(huawei.support_rows(ARTICLE.replace("正式开售时间", "上架日期"), RECORD, SCOPE, STAMP), [])
        self.assertEqual(huawei.support_rows(ARTICLE, RECORD, {**SCOPE, "categories": ["phones"]}, STAMP), [])
        self.assertEqual(huawei.support_rows(ARTICLE, RECORD, {**SCOPE, "exactModels": ["HUAWEI MateBook 771"]}, STAMP), [])
        for release in ("2026年12月9日10:08", "2026年11月25日10:08", "2026年11月31日10:08"):
            with self.subTest(release=release):
                self.assertEqual(huawei.support_rows(ARTICLE.replace("2026年12月5日10:08", release), RECORD, SCOPE, STAMP), [])

    def test_search_finds_guides_then_reads_the_original_and_rejects_lookalikes(self):
        with patch.object(huawei, "discover", return_value=[
            "https://not-huawei.example/cn/support/content/zh-cn12345678/", RECORD + "?from=tracking",
        ]), patch.object(huawei, "read_public", return_value=(RECORD, ARTICLE)) as fetch, patch.object(huawei, "now", return_value=STAMP):
            rows, checks = huawei.lookup(SCOPE)
        fetch.assert_called_once()
        self.assertEqual(fetch.call_args.args[0], RECORD)
        self.assertEqual([row["releaseDate"] for row in rows], ["2026-12-05"])
        self.assertEqual(checks[-1]["url"], RECORD)

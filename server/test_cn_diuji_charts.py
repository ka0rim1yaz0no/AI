import concurrent.futures
import json
import threading
import unittest
from collections import Counter
from unittest.mock import patch

import cn_diuji_charts as diuji
from sources import SourceError


CHECK="2026-10-10T16:20:00Z"
UPDATED="2026-10-11 00:05:15"
OLD="2026-09-24 01:00:00"
TAO=diuji.BY_ID["diuji-taobao-beauty-2h"]
TMALL=diuji.BY_ID["diuji-tmall-beauty-2h"]
HTML="""<title>淘宝天猫热推榜</title><button data-tab="beauty" onclick="pickTab(this)">美妆</button>淘宝联盟
<script>const startRank=1; const rk=(i+startRank); const badge=x.deal_id?'唯品会':(x.tmall?'天猫':'淘宝');
const v=fmtSales(x.s2h); header=d.items[0].ut; const u='/api/hot-rank?type=2h';</script>"""


def item(index=1,merchant=0,title="小山护手霜 50ml",**changes):
    return {"k":f"{index:032x}","n":title,"sn":"","cat1":"美容护肤/美体/精油","tmall":merchant,
            "s2h":32,"dsales":800,"tsales":99999,"ut":UPDATED,"click":"https://referral.example/private-code",**changes}


def body(*items,**changes):
    return json.dumps({"ok":True,"page":1,"size":20,"total":77,"items":items,**changes},ensure_ascii=False)


class DiuJiChartTests(unittest.TestCase):
    def test_tied_counts_keep_original_page_ranks_regions_and_field_locators(self):
        source=body(item(1,0),item(2,1,"湖水身体乳"))
        first=diuji.extract(TAO,source,CHECK);second=diuji.extract(TMALL,source,CHECK)
        self.assertEqual((first["rank"],second["rank"],second["sourcePosition"]),(1,2,2))
        self.assertEqual((second["retailer"],second["signalValue"],second["observationDate"]),("Tmall",32,"2026-10-11"))
        self.assertEqual((first["retailer"],first["period"],first["rollingHours"]),("Taobao","last 2 hours",2))
        self.assertIn("items[1]",second["recordLocator"]);self.assertIn(".tmall = 1",second["retailerLocator"])
        self.assertIn(".s2h = 32",second["signalLocator"]);self.assertIn("items[0].ut",second["dateLocator"])
        self.assertEqual(second["chartUrl"],TMALL["url"]);self.assertEqual(second["chartPageUrl"],diuji.SURFACE)
        self.assertNotIn("periodEnd",second);self.assertNotIn("private-code",json.dumps(second))
        self.assertIsNone(second["productUrl"])

    def test_explicit_integer_merchants_vip_virtual_and_wrong_category_are_excluded(self):
        missing=item(1);missing.pop("tmall")
        rows=[missing,item(2,False),item(3,"0"),item(4,0,deal_id=900),
              item(5,0,"口红电子兑换券"),item(6,0,"纯黑巧克力"),item(7,0,"好评热销新品 250ml"),
              item(8,0,"香水",cat1="网游装备"),item(9,0,"口红",s2h="32"),item(10,0,"口红",s2h=0)]
        with self.assertRaises(SourceError):diuji.extract(TAO,body(*rows),CHECK)
        resolved=diuji.extract(TAO,body(*rows,item(11,0,"实体口红")),CHECK)
        self.assertEqual(resolved["sourceRank"],11)
        self.assertEqual(resolved["matchedRows"],1)

    def test_old_missing_future_and_mixed_updates_cannot_generate_current_cutoff(self):
        for header,entry,expected in [(OLD,UPDATED,"2026-09-24"),(UPDATED,OLD,"2026-09-24"),(OLD,None,"2026-09-24"),
                                     (None,OLD,"2026-09-24"),(None,None,None)]:
            with self.subTest(header=header,entry=entry):
                row=diuji.extract(TMALL,body(item(1,0,ut=header),item(2,1,ut=entry)),CHECK)
                self.assertEqual(row.get("observationDate"),expected)
                self.assertNotIn("periodEnd",row)
        for stamp in ("2099-01-31 11:15:00","yesterday"):
            with self.assertRaises(SourceError):diuji.extract(TAO,body(item(ut=stamp)),CHECK)

    def test_bounded_literal_product_filter_and_accessory_guard(self):
        terms=diuji.catalog_for_terms(["fishing reels"],[(s,diuji.fetch_chart) for s in diuji.CHARTS])
        self.assertTrue(0<len(terms)<=6)
        requested=next(s for s,_ in terms if s["merchantOnly"]=="Taobao" and s["boardTab"]=="all")
        fixture=body(item(1,0,"纺车轮专用保护套",cat1="户外/登山/野营/旅行用品"),
                     item(2,0,"专业钓鱼纺车轮",cat1="户外/登山/野营/旅行用品"),item(3,0,"旅游券"))
        row=diuji.extract(requested,fixture,CHECK)
        self.assertEqual(row["sourcePosition"],2)
        self.assertTrue(requested["skipPersistentCache"])
        with self.assertRaises(SourceError):diuji.fetch_chart({**requested,"matchTerms":["smartphones"]})

    def test_mismatched_page_duplicate_key_and_changed_publisher_method(self):
        for content in (body(item(),page=2),body(item(),ok=False),body(item(),size=500),body(item(),item())):
            with self.assertRaises(SourceError):diuji.extract(TAO,content,CHECK)
        self.assertEqual(diuji.surface_tabs(HTML)["beauty"],"美妆")
        with self.assertRaises(SourceError):diuji.surface_tabs(HTML.replace("x.s2h","x.tsales"))

    def test_same_batch_reads_surface_and_raw_page_only_once_new_batch_rechecks(self):
        calls=Counter();lock=threading.Lock()
        def read(url,**kwargs):
            with lock:calls[url]+=1
            kwargs["guard"](url)
            self.assertEqual(kwargs["json_data"],url!=diuji.SURFACE)
            return url,HTML if url==diuji.SURFACE else body(item(1,0),item(2,1))
        with patch.object(diuji,"read_public",side_effect=read),patch("cn_retail_charts.now",return_value=CHECK):
            for batch in ("diuji-unit-batch-A","diuji-unit-batch-B"):
                with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                    rows=list(pool.map(diuji.fetch_chart,[{**s,"_readBatch":batch} for s in (TAO,TMALL)]))
                self.assertEqual([r["rank"] for r in rows],[1,2])
        self.assertEqual(calls,{diuji.SURFACE:2,TAO["url"]:2})


if __name__=="__main__":
    unittest.main()

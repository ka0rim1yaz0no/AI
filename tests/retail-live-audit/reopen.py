"""Reopen public publisher records independently of the application's adapters."""
import concurrent.futures
import html
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse


ROOT=Path(__file__).resolve().parent
phase=sys.argv[1]
if phase not in ("before","final"):
    raise SystemExit("Choose before or final")
observed=json.loads((ROOT/(phase+".json")).read_text(encoding="utf-8"))
chosen={}
for answer in observed["answers"]:
    for r in (answer.get("trends") or {}).get("records",[]):
        key=(r["marketplace"],r["chartUrl"])
        if key in chosen or sum(market==key[0] for market,url in chosen)>=2:
            continue
        chosen[key]=r
urls={r["chartUrl"] for r in chosen.values()}
if any("diuji.com" in url for url in urls):urls.add("https://www.diuji.com/hot.html")


def read(url):
    try:
        with urllib.request.urlopen(url,timeout=14) as response:
            body=response.read(1_500_001)
            if len(body)>1_500_000:raise ValueError("record exceeded limit")
            return body.decode("utf-8"),datetime.now(timezone.utc).isoformat()
    except Exception as exc:
        return None,type(exc).__name__+": "+str(exc)[:170]


def visible_html(raw):
    return html.unescape(re.sub(r"<[^>]+>","",raw)).strip()


def jd_fields(body,rank,product):
    table=re.search(r"<tbody\b[^>]*>(.*?)</tbody>",body,re.S)
    trs=re.findall(r"<tr\b[^>]*>(.*?)</tr>",table[1],re.S)
    for tr in trs:
        cells=re.findall(r"<td\b[^>]*>(.*?)</td>",tr,re.S)
        link=re.search(r'<a\b[^>]*href="(https://jingfen\.jd\.com/detail/([^"/]+)\.html)"[^>]+title="([^"]+)"',tr)
        if not link or not cells:continue
        position=visible_html(cells[0]).lstrip("#").strip()
        if not position.isdigit() or int(position)!=rank:continue
        # The public React serialization escapes quotation marks in embedded JSON.
        data=body.replace(r'\"','"')
        pattern=r'"itemKey":"'+re.escape(link[2])+r'","capturedAt":"([^"]+)"'
        captured=re.search(pattern,data)
        status=re.search(r'<span[^>]*class="status-pill"[^>]*>快照\s*([^<]+)</span>',body)
        if not captured or not status:raise ValueError("Missing visible or embedded snapshot marker")
        t=datetime.fromisoformat(captured[1].replace("Z","+00:00"))
        china=t.astimezone(timezone(timedelta(hours=8)))
        return {"name":html.unescape(link[3]),"market":"JD","rank":int(position),"chartTime":t.isoformat(),
                "visibleSnapshot":status[1],"timesAgree":status[1].strip()==china.strftime("%m/%d %H:%M"),
                "category":html.unescape(visible_html(re.search(r"<h3[^>]*>(京东.*?)</h3>",body,re.S)[1])),
                "originalUrl":link[1],"count":None}
    raise ValueError("Published rank position is absent")


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    opened=dict(zip(sorted(urls),pool.map(read,sorted(urls))))
results=[]
for (market,url),r in chosen.items():
    body,stamp=opened[url]
    sample={"expected":{k:r.get(k) for k in ("product","marketplace","platform","rank","signal","signalValue","observationDate","chartUpdatedAt","checkedAt","chartUrl","recordLocator")},"reopened":stamp}
    try:
        if not body:raise ValueError(stamp)
        host=urlparse(url).hostname
        if host=="www.diuji.com":
            guide=opened["https://www.diuji.com/hot.html"][0] or ""
            labels="x.tmall?'天猫':'淘宝'" in guide
            metric="fmtSales(x.s2h)" in guide
            rows=json.loads(body)["items"]
            item=rows[r["rank"]-1]
            live={"name":item["n"],"market":("Tmall" if item["tmall"] else "Taobao") if labels and not item.get("deal_id") else "unverified",
                  "rank":r["rank"],"count":item["s2h"] if metric else None,"boardUpdate":rows[0]["ut"],"listingUpdate":item["ut"],
                  "category":item["cat1"],"originalItemKey":item["k"],"badgeAndCountDefinitionsChecked":labels and metric}
            source_day=min(item["ut"][:10],rows[0]["ut"][:10])
            clock_same=r["chartUpdatedAt"][:19].replace("T"," ")==rows[0]["ut"]
            checks={"count":live["count"]==r["signalValue"],"originalKeyAtPosition":item["k"] in r["recordLocator"] or item["k"] in r["dateProof"]["locator"]}
        elif host=="solotoken.cn":
            live=jd_fields(body,r["rank"],r["product"])
            t=datetime.fromisoformat(live["chartTime"])
            source_day=t.astimezone(timezone(timedelta(hours=8))).date().isoformat()
            clock_same=datetime.fromisoformat(r["chartUpdatedAt"].replace("Z","+00:00"))==t
            checks={"visibleAndEmbeddedDateAgree":live["timesAgree"],"noInventedSalesCount":r.get("signalValue") is None}
        else:raise ValueError("Manual review required for this publisher")
        checks.update(name=live["name"]==r["product"],market=live["market"]==market,
                      position=live["rank"]==r["rank"],publishedDay=source_day==r["dateProof"]["day"],samePublisherUpdate=clock_same)
        sample.update(original=live,checks=checks,status=("matched" if all(checks.values()) else "publisher updated since chat" if not clock_same else "difference requiring review"))
    except Exception as e:sample.update(status="unable to verify on reopen",reason=str(e)[:230])
    results.append(sample)
    print(market,r["platform"],r["rank"],sample["status"],sample.get("checks",sample.get("reason")))
(ROOT/(phase+"-publishers.json")).write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")

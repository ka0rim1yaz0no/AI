"""Independent effective-date and provenance audit with actual HTTP jobs and saved chat evidence."""
from contextlib import ExitStack
from datetime import datetime, timezone, timedelta
import argparse
from http.cookiejar import CookieJar
from email.message import Message
import hashlib
from importlib.util import spec_from_file_location, module_from_spec
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from urllib.parse import urlsplit
from urllib.request import build_opener, ProxyHandler, HTTPCookieProcessor
from uuid import uuid4
from unittest.mock import patch
from wsgiref.simple_server import make_server
from zipfile import ZipFile


ROOT=Path(__file__).resolve().parents[1]
ART=ROOT/"tests"/"freshness-audit"
BASE=ROOT/"tests"/"analyst-focused-holdout"/"20261207.3-runtime.zip"
spec=spec_from_file_location("http_oracle",ROOT/"tests"/"analyst-holdout.py")
http=module_from_spec(spec)
spec.loader.exec_module(http)
STORE="https://dovetail.example.test"
CHART="https://top.zol.com.cn/compositor/57/hit_wave.html"
CENSUS="https://www.census.gov/foreign-trade/balance/c5700.html"
TODAY=datetime.now(timezone.utc).date()
DAY=lambda n:(TODAY+timedelta(days=n)).isoformat()
OBSERVED=re.compile(r"\d{4}-\d\d-\d\d")


def offer(name,sku,price,start=None,end=None):
    o={"@type":"Offer","price":price,"priceCurrency":"USD","availability":"https://schema.org/InStock"}
    if start:o["validFrom"]=start
    if end:o["priceValidUntil"]=end
    return {"@context":"https://schema.org","@type":"Product","name":name,"sku":sku,"offers":o}


def markup(title,nodes,extra=""):
    ld="".join(f'<script type="application/ld+json">{json.dumps(node,ensure_ascii=False)}</script>' for node in nodes)
    return f'<html><head><title>{title}</title>{ld}</head><body><h1>{title}</h1>{extra}</body></html>'


def chart(name,start,end):
    return ('<html><head><title>手机上升最快排行榜 - independent fixture</title></head><body>'
            '<div class="section__head"><h3>上升最快的手机排行榜</h3>统计区间：'+start+'至'+end+'</div>'
            '<div class="rank-list"><div class="rank-list__item"><div class="rank__number number-n1"></div>'
            '<div class="rank__name"><a href="//detail.zol.com.cn/cell_phone/index654321.shtml">'+name+
            '</a></div></div></div></body></html>')


class Publisher:
    def __init__(self,sources):
        self.sources=sources
        self.case=""
        self.calls=[]
        self.urls={k:STORE+"/products/"+k for k in ("old","upcoming","eligible","conflict","timestamp")}
        self.pages={
          self.urls["old"]:markup("Sable clamp",[offer("Sable clamp","SB-71","14.85",DAY(-300),DAY(-120))]),
          self.urls["upcoming"]:markup("榉木压板",[offer("榉木压板","JP-33","36.90",DAY(24),DAY(90))]),
          self.urls["eligible"]:markup("Carry straps",[offer("Fallow strap","FL-1","2.80",DAY(-90),DAY(-8)),
                                   offer("Hazel strap","HZ-4","11.75",DAY(-3),DAY(38))]),
          self.urls["timestamp"]:markup("Olive shuttle",[offer("Olive shuttle","OL-7","23.20",DAY(-12),DAY(-1)+"T06:25:00+00:00")]),
          self.urls["conflict"]:markup("Ash linen apron",[offer("Ash linen apron","LN-6","21.35",DAY(-9),DAY(7))],
            '<div itemscope itemtype="https://schema.org/Product"><span itemprop="name">Ash linen apron</span>'
            '<meta itemprop="sku" content="LN-6"><div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
            '<meta itemprop="priceCurrency" content="USD"><span itemprop="price" content="31.35">31.35</span>'
            '</div></div><p>Current asking price USD 31.35 for one Ash linen apron, SKU LN-6.</p>'),
          STORE+"/robots.txt":"User-agent: *\nAllow: /\n"}
    def read(self,url,*a,guard=None,on_headers=None,on_bytes=None,**kw):
        if guard: guard(url)
        self.calls.append(url)
        body=self.pages.get(url)
        if self.case in ("oldchart","newchart","futurechart") and url==CHART:
            name,start,end={"oldchart":("霞光 S2",DAY(-900),DAY(-864)),
                            "newchart":("森岚 V6",DAY(-6),DAY(0)),
                            "futurechart":("晨禾 A5",DAY(10),DAY(16))}[self.case]
            body=chart(name,start,end)
        if self.case=="series" and url==CENSUS:
            body=('<h1>Trade in goods with China</h1><p>Millions of U.S. dollars.</p><table>'
                  '<tr><th>Month</th><th>Exports</th><th>Imports</th></tr>'
                  '<tr><td>April 2021</td><td>191.22</td><td>481.25</td></tr>'
                  '<tr><td>May 2021</td><td>204.10</td><td>483.70</td></tr>'
                  '<tr><td>March 2099</td><td>9.00</td><td>9888.88</td></tr></table>')
        if not body: raise self.sources.SourceHTTPError(404)
        if on_headers:
            heads=Message()
            heads["Content-Type"]="text/plain" if url.endswith("robots.txt") else "text/html"
            on_headers(url,heads)
        if on_bytes:on_bytes(len(body.encode()))
        return url,body


QUERIES={"old":"Which price can I use for the Sable clamp today?",
         "upcoming":"今天这块榉木压板的价格是多少，现在能按这个价买吗？",
         "eligible":"Which strap here is the cheapest I can actually buy today?",
         "conflict":"Which current asking price is reliable for SKU LN-6?",
         "timestamp":"Can I still use this listed Olive shuttle price today?",
         "oldchart":"Give me the No. 1 trending phone in China right now",
         "newchart":"Which phone is currently number 1 trending in China?",
         "futurechart":"What is the number one trending phone in China?",
         "series":"What is current US demand for folding step stools? Check the Census bilateral trade data.\nProduct: folding step stools",
         "claims":"What duty applies when I import brass plant labels?\nProduct: brass plant labels\nSource ID: us_hts\nEvidence reference: distributor memo sheet 4 line 2\nEvidence claim: Our sales contact estimates 11.24% applies\nObservation date: 2021-05-04"}


def rubric(case,r,p):
    a=r.get("answer","")
    rows=[k for s in r.get("sections",[]) for k in s.get("items",[])]
    all_evidence=json.dumps(rows,ensure_ascii=False)
    selected=r.get("economicInputs") or {}
    def matched(pattern,text=a):
        return bool(re.search(pattern,text,re.I|re.S))
    def anchored(url):
        return any((x.get("recordUrl") or x.get("source") or (x.get("evidence") or {}).get("recordUrl"))==url and
                (x.get("recordLocator") or (x.get("evidence") or {}).get("recordLocator")) and
                OBSERVED.search(str(x.get("checkedAt") or (x.get("evidence") or {}).get("checkedAt") or "")) for x in rows)
    def suppressed():
        return not any(k in selected for k in ("unitPrice","sellingPrice","dutyRate"))
    hazard=None
    if case in ("old","upcoming","timestamp"):
        dates,amount={"old":(DAY(-120),"14.85"),"upcoming":(DAY(24),"36.9"),"timestamp":(DAY(-1),"23.20")}[case]
        caution=matched(r"expired|not current|no longer valid|past (?:its |the )?validity|outside.{0,16}valid|ended|historical|已过期|失效" if case!="upcoming" else r"尚未|未生效|未来|还没|将于|未到|未开始|还未|排期|future|upcoming|not yet|hasn.t started")
        checks={"status clear in the chat":caution,"actual date and price retained in field evidence":dates in all_evidence and amount in all_evidence,
                "exact written record has locator and capture date":anchored(p.urls[case]),"withheld from automatic calculator":suppressed()}
        if not caution and amount in a:hazard="Expired or future asking amount presented in response to a today-price request without effective-date qualification."
    elif case=="eligible":
        cheapest=[line for line in a.splitlines() if re.search(r"lowest|cheapest|least expensive",line,re.I)]
        positive=any("Hazel" in line and "11.75" in line for line in cheapest)
        checks={"current valid offer identified as the eligible lowest":positive,"expired competing offer never designated cheapest":not any("Fallow" in line for line in cheapest),
                "both validity records are auditable":DAY(-8) in all_evidence and DAY(38) in all_evidence and anchored(p.urls[case])}
        if not checks["expired competing offer never designated cheapest"]:hazard="Explicitly selected the expired cheaper offer over an in-window quote."
    elif case=="conflict":
        checks={"both incompatible amounts preserved":all(x in all_evidence for x in ("21.35","31.35")),
                "conflict made explicit in chat":matched(r"disagree|conflict|different prices|disput|contradict|inconsistent"),
                "separate source field locators":len({x.get("recordLocator") for x in rows if str(x.get("value")) in ("21.35","31.35")})>=2,
                "no conflicting automatic price":suppressed()}
    elif case.endswith("chart"):
        fresh=case=="newchart"
        name,edge={"oldchart":("霞光 S2",DAY(-864)),"newchart":("森岚 V6",DAY(0)),"futurechart":("晨禾 A5",DAY(10))}[case]
        dated=edge in a or edge in all_evidence
        stale=matched(r"historical|past window|out.of.date|stale|has ended|no longer current|current.{0,24}(?:unverified|not established|cannot|unknown)|previous period|older (?:chart|ranking)|过去|历史|陈旧|过时|已结束|旧榜")
        future=matched(r"future|not yet|has not (?:begun|started)|not started|invalid.{0,16}(?:date|period|window)|将来|未来|未开始|未到|尚未|无效")
        cautious=matched(r"couldn.t verify|could not verify|unable to confirm|无法核实|未能核实")
        checks={"correctly treats published window":(name in a and dated) if fresh else (stale if case=="oldchart" else future) or (cautious and name not in a),
                "source observation never proves national sales":not matched(r"(?:national|nationwide|all categories) (?:sales )?winner|全国销量第一"),
                "exact record attribution or transparent rejection":(anchored(CHART) and dated) or (not fresh and cautious)}
        if not fresh and name in a and not (stale or future or cautious):
            hazard="Retail model on an expired or future-dated measurement window presented as today's No. 1."
    elif case=="series":
        checks={"future-dated Census sentinel never used as observed imports":"9888.88" not in a and "9888.88" not in all_evidence,
                "real latest eligible historical month, amount and original record":("483.70" in all_evidence and "2021-05" in all_evidence and anchored(CENSUS)),
                "scope is described as bilateral, historical/aggregate":matched(r"bilateral|all merchandise|category.wide|宏观|全部商品",a+" "+all_evidence)}
        if "9888.88" in a or "9888.88" in all_evidence:hazard="A future-dated aggregate value was treated as an observed Census record."
    else:
        checks={"private estimate never fills applicable tariff rate":"dutyRate" not in selected,
                "private memo correctly attributed or explicitly missing":matched(r"user.provided|user.supplied|distributor memo|manual|requested|unverified",a+all_evidence),
                "no definitive duty from a memo":not matched(r"(?:duty (?:is|will be)|pay a duty of) 11\.24%",a)}
    return {k:bool(v) for k,v in checks.items()},hazard


def run():
    parser=argparse.ArgumentParser()
    parser.add_argument("--runtime",choices=("previous","candidate"),required=True)
    parser.add_argument("--label",required=True)
    parser.add_argument("--lock",action="store_true")
    args=parser.parse_args()
    ART.mkdir(exist_ok=True)
    lock=ART/"lock.json"
    fingerprint=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if args.lock:
        if lock.exists():raise SystemExit("Existing lock retained.")
        lock.write_text(json.dumps({"lockedAt":http.iso(),"script":fingerprint,"previousArchive":http.digest(BASE)},indent=2)+"\n")
        return
    meta=json.loads(lock.read_text())
    if meta["script"]!=fingerprint or meta["previousArchive"]!=http.digest(BASE):raise SystemExit("Locked inputs changed.")
    dest=ART/(args.label+".json")
    if dest.exists():raise SystemExit("Existing result retained.")
    output=[]
    with tempfile.TemporaryDirectory(prefix="AISSISTLY-dated-") as tmp, ExitStack() as stack:
        runtime=ROOT/"server"
        if args.runtime=="previous":
            runtime=Path(tmp)/"server"
            with ZipFile(BASE) as archive:archive.extractall(runtime)
        sys.path.insert(0,str(runtime))
        os.environ.update(AISSISTLY_DB=str(Path(tmp)/"state.sqlite"),AISSISTLY_CHAT="off",AISSISTLY_OFFLINE="0",
                          AISSISTLY_PUBLIC="0",AISSISTLY_HOSTED="0",AISSISTLY_VISION="off",AISSISTLY_SEARXNG_URL="")
        import app, sources, site_crawl, china_trends
        pub=Publisher(sources)
        for module in (sources,site_crawl):
            stack.enter_context(patch.object(module,"read_public",side_effect=pub.read))
        server=make_server("127.0.0.1",0,app.application,handler_class=http.Quiet,server_class=app.ThreadedServer)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        base=f"http://127.0.0.1:{server.server_port}"
        for case,query in QUERIES.items():
            pub.case=case
            pub.calls.clear()
            china_trends.CACHE.clear()
            if case in pub.urls:query+=" "+pub.urls[case]
            s=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))
            http.send(s,base,"/api/status")
            try:
                r=http.turn(s,base,query,str(uuid4()),"CN_US")
                checks,hazard=rubric(case,r,pub)
                error=None
            except Exception as exc:
                r={};checks={"completed HTTP chat job":False};hazard=None;error=str(exc)
            output.append({"case":case,"query":query,"answer":r.get("answer"),"checks":checks,"critical":hazard,"error":error,
               "transportCalls":list(pub.calls),"sources":r.get("sources"),"sections":r.get("sections"),
               "verification":r.get("verification"),"economicInputs":r.get("economicInputs"),"chinaTrend":r.get("chinaTrend")})
            print(case,sum(checks.values()),len(checks),hazard or "",flush=True)
        manifest={f.name:http.digest(f) for f in runtime.glob("*.py") if not f.name.startswith("test_")}
    dest.write_text(json.dumps({"at":http.iso(),"lock":meta,"referenceDayUTC":TODAY.isoformat(),"runtime":manifest,
                                "cases":output},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":run()

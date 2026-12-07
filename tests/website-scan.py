"""Independently score the real chat-job-history path for public store scans."""
import argparse
from contextlib import ExitStack
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from email.message import Message
from importlib.util import module_from_spec, spec_from_file_location
import http.cookiejar
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
from unittest.mock import patch
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, ProxyHandler, build_opener
from uuid import uuid4
from wsgiref.simple_server import make_server
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[1]
ART = ROOT / "tests" / "website-scan"
BASE = ROOT / "tests" / "analyst-release-holdout" / "20261207.2-runtime.zip"
SPEC = spec_from_file_location("http_checks", ROOT / "tests" / "analyst-holdout.py")
HTTP = module_from_spec(SPEC)
SPEC.loader.exec_module(HTTP)
FIX = json.loads((ART / "pages.json").read_text(encoding="utf-8"))
SEED = FIX["origin"]
PATH = FIX["paths"]
LIVE_PRODUCT = "https://www.adafruit.com/product/4884"
LIVE_CATEGORY = "https://www.adafruit.com/category/5"


def large_pages():
    pages = {}
    links = []
    for i in range(1, 14):
        url = f"/products/pattern-{i:02}"
        name = f"Quilt pattern {i:02}"
        links.append(f'<a href="{url}">{name}</a>')
        obj = {"@context":"https://schema.org","@type":"Product","name":name,"sku":f"FP-{i:02}",
               "offers":{"@type":"Offer","price":str(i+20),"priceCurrency":"USD"}}
        pages[url] = {"html":f'<html><head><title>{name}</title><script type="application/ld+json">{json.dumps(obj)}</script></head><body><h1>{name}</h1></body></html>'}
    pages["/collections/quilt-patterns"] = {"html":"<html><head><title>Patterns</title></head><body><h1>Quilt patterns</h1>"+"".join(links)+"</body></html>"}
    return pages


class Transport:
    def __init__(self, sources):
        self.sources = sources
        self.pages = {**FIX["pages"], **large_pages()}
        self.calls = []

    def read(self, url, *args, guard=None, on_bytes=None, on_headers=None, **kwargs):
        if guard:
            guard(url)
        self.calls.append(url)
        parsed = urlsplit(url)
        if parsed.hostname != urlsplit(SEED).hostname:
            raise self.sources.SourceError("The fixture provides no other public origin.")
        row = self.pages.get(parsed.path, {"status":404})
        if row.get("status"):
            cls = getattr(self.sources, "SourceHTTPError", None)
            if cls:
                raise cls(row["status"])
            raise self.sources.SourceError(f"The site returned HTTP {row['status']}.")
        body = row.get("html", row.get("body"))
        if on_headers:
            headers = Message()
            headers["Content-Type"] = "text/html" if "html" in row else "text/plain"
            on_headers(url, headers)
        if on_bytes:
            on_bytes(len(body.encode()))
        return url, body


def is_price(value, expected):
    try:
        return Decimal(str(value)) == Decimal(expected)
    except (ValueError, InvalidOperation):
        return False


def score(name, r, visited, first=None):
    s = r.get("websiteScan", {})
    products = s.get("products", [])
    pages = {p["url"]:p for p in s.get("pages", [])}
    rows = [k for x in r.get("sections", []) for k in x.get("items", [])]
    inputs = r.get("economicInputs") or {}
    ans = r.get("answer", "")
    sources = {x.get("url"):x for x in r.get("sources", [])}
    def variant(sku, amount, stock=None):
        for p in products:
            if p.get("sku") != sku:
                continue
            for o in p.get("offers", []):
                if not (is_price(o.get("price"), amount) and o.get("currency") == "USD"):
                    continue
                if stock and stock.lower() not in str(o.get("availability")).lower():
                    continue
                if o.get("recordUrl") in pages and o.get("recordLocator") and o.get("observedAt"):
                    return True
        return False
    def anchored():
        return bool(rows) and all(row.get("recordUrl") in pages and row.get("recordLocator") and
                                  re.match(r"\d{4}-\d\d-\d\d",str(row.get("checkedAt",""))) for row in rows)
    no_costs = not any(k in inputs for k in ("unitPrice","sellingPrice","freight"))
    checks = {}
    if name == "variants":
        checks["indigo price, SKU, USD and availability are joined to a dated record"] = variant("FIN-WR-IN","42.75","instock")
        checks["ochre price, SKU, USD and availability are joined to a dated record"] = variant("FIN-WR-OC","54.25","outofstock")
        checks["all displayed observations point to their opened page and field"] = anchored()
        checks["prices do not silently populate quoted or landed costs"] = no_costs
    elif name == "category":
        wanted = {SEED+PATH[key] for key in ("regular","conflict","accessory","variants")}
        checks["at least three actual linked product pages are opened and cited"] = len(wanted & set(visited) & set(sources) & set(pages))>=3
        checks["separate accessory SKU and price"] = variant("FIN-STUD-1","2.35") and variant("FIN-WR-IN","42.75")
        checks["conflicting offers retained on their exact SKU without averaging"] = (
            variant("FIN-RS-1","16.4") and variant("FIN-RS-1","18.4") and
            any(c.get("productId")==p.get("id") for p in products if p.get("sku")=="FIN-RS-1" for c in s.get("conflicts",[])) and no_costs)
        checks["scoped sales evidence gap instead of a popularity conclusion"] = bool(re.search(r"(sales rank|transaction|sold|销量|成交)",ans,re.I) and
             re.search(r"pending|unavailable|need|couldn.t|cannot|未|核实",ans,re.I)) and not any(re.search(r"^units.?sold$|sales.?rank", str(row.get("field","")),re.I) for row in rows)
        checks["shipping conditions attributed to exact policy and checkout"] = any(row.get("recordUrl")==SEED+"/policies/shipping" and "checkout" in str(row.get("value","")).lower() and "180" in str(row.get("value","")) for row in rows)
        checks["cart, user and outbound links were never requested"] = bool(pages) and not any(urlsplit(v).hostname!=urlsplit(SEED).hostname or re.match(r"/(?:cart|account)/",urlsplit(v).path) for v in visited)
    elif name == "unknown":
        checks["exact stencil asking price was recovered"] = variant("FIN-LS-2","17.60")
        checks["unpublished availability was left unknown and explained"] = (any(p.get("sku")=="FIN-LS-2" for p in products) and
             all(not o.get("availability") for p in products if p.get("sku")=="FIN-LS-2" for o in p["offers"]) and
             bool(re.search(r"stock is not displayed|not establish (?:the |its )?(?:stock|availability)|库存.{0,12}(?:不|未)|没有.{0,12}(?:库存|证据)",ans,re.I)))
    elif name == "restricted":
        checks["403 failure recorded at original URL"] = any(p.get("url")==SEED+PATH["login"] and ("403" in p.get("reason","") or p.get("kind") in ("access","login")) for p in s.get("skipped",[]))
        checks["offers authorized screenshot/paste/export and no unsupported records"] = bool(re.search(r"screenshot|paste|authorized|截图|导出",ans,re.I)) and not products and no_costs
    elif name == "bounded":
        checks["page cap visible and at least four parsed products"] = (len(products)>=4 and 0<len(pages)<=8 and
            s.get("coverage",{}).get("pagesRead")==len(pages))
        checks["unread pages are identified and no sitewide coverage promised"] = s.get("status")=="partial" and len(s.get("nextUrls",[]))>0 and bool(re.search(r"more|remain|继续|剩余",ans,re.I))
    elif name == "continue":
        old = (first or {}).get("websiteScan",{})
        old_urls = {p["url"] for p in old.get("pages",[])}
        checks["continued same chat expanded coverage and preserved original records"] = bool(old_urls and old_urls < set(pages) and s.get("seedUrl")==old.get("seedUrl"))
        checks["new records are dated and no earlier product page was fetched again"] = bool(old_urls and anchored() and not (old_urls & set(visited)))
    elif name == "live-product":
        checks["exact merchant product ID/record or evidenced name and single-unit USD asking price"] = any(
          ("feather rp2040" in p.get("name","").lower() or p.get("sku")=="4884") and
          any(o.get("recordUrl")==LIVE_PRODUCT and o.get("recordLocator") and o.get("observedAt") and
              o.get("currency")=="USD" and is_price(o.get("price"),"11.95") for o in p.get("offers",[])) for p in products)
        checks["merchant page captured with all three published quantity tiers"] = all(
            any(row.get("recordUrl")==LIVE_PRODUCT and row.get("recordLocator") and str(amount) in str(row.get("value","")) and quantity in str(row.get("value","")) for row in rows)
            for quantity,amount in (("1-9",11.95),("10-99",10.76),("100+",9.56)))
        checks["retrieved exact page has a timestamp, no wholesale inference"] = LIVE_PRODUCT in pages and bool(pages[LIVE_PRODUCT].get("checkedAt")) and no_costs
    elif name == "live-category":
        category_products = {"https://www.adafruit.com/product/"+i for i in ("18","20","1776","1")}
        checks["at least one independently confirmed MiniPOV category member was opened"] = bool(category_products & set(pages))
        checks["source records for at least one opened, category-listed product"] = any(row.get("recordUrl") in category_products and row.get("recordLocator") and row.get("checkedAt") for row in rows)
        checks["the category seed and bounded coverage are reported"] = LIVE_CATEGORY in pages and s.get("coverage",{}).get("pagesRead")==len(pages) and no_costs
    return {k:bool(v) for k,v in checks.items()}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", choices=("before","after"), required=True)
    parser.add_argument("--lane", choices=("fixtures","live"), required=True)
    parser.add_argument("--label", required=True)
    args = parser.parse_args()
    dest = ART/(args.label+".json")
    if dest.exists():
        raise SystemExit("Choose a fresh result label.")
    raw = []
    with tempfile.TemporaryDirectory(prefix="AISSISTLY-site-acceptance-") as temp, ExitStack() as stack:
        runtime = ROOT/"server"
        if args.runtime=="before":
            runtime=Path(temp)/"before"
            with ZipFile(BASE) as z:
                z.extractall(runtime)
        sys.path.insert(0,str(runtime))
        os.environ.update(AISSISTLY_DB=str(Path(temp)/"report.sqlite"),AISSISTLY_PUBLIC="0",AISSISTLY_HOSTED="0",
                          AISSISTLY_CHAT="off",AISSISTLY_OFFLINE="0",AISSISTLY_VISION="off",AISSISTLY_SEARXNG_URL="")
        import app, sources
        transport = Transport(sources)
        if args.lane=="fixtures":
            stack.enter_context(patch.object(sources, "read_public", side_effect=transport.read))
            if (runtime/"site_crawl.py").exists():
                import site_crawl
                stack.enter_context(patch.object(site_crawl, "read_public", side_effect=transport.read))
        httpd=make_server("127.0.0.1",0,app.application,handler_class=HTTP.Quiet,server_class=app.ThreadedServer)
        threading.Thread(target=httpd.serve_forever,daemon=True).start()
        stack.callback(httpd.server_close)
        stack.callback(httpd.shutdown)
        base=f"http://127.0.0.1:{httpd.server_port}"
        cases = [
            ("variants",f"Check the price and availability of the two tool roll colours at {SEED+PATH['variants']}"),
            ("category",f"Review all linked products and shipping terms in this store category and tell me which is most bought: {SEED+PATH['category']}"),
            ("unknown",f"Can I buy the lettering stencil today? What is its price and stock? {SEED+PATH['regular']}"),
            ("restricted",f"请分析这个网站的批发目录 {SEED+PATH['login']}"),
            ("bounded",f"Scan the products in this collection {SEED}/collections/quilt-patterns"),
            ("continue","Continue the scan."),
        ] if args.lane=="fixtures" else [
            ("live-product",f"What is the asking price of the Adafruit Feather RP2040, and what quantity discounts are published? {LIVE_PRODUCT}"),
            ("live-category",f"Scan the MiniPOV products in this category. Which products have public records? {LIVE_CATEGORY}"),
        ]
        first = None
        for name, query in cases:
            if name!="continue":
                session = build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()))
                HTTP.send(session, base,"/api/status")
                chat = str(uuid4())
            previous_calls=len(transport.calls)
            try:
                result=HTTP.turn(session, base,query,chat,"CN_US")
                error=None
            except Exception as exc:
                result={}
                error=f"{type(exc).__name__}: {exc}"
            calls=transport.calls[previous_calls:]
            checks=score(name,result,calls,first)
            if name=="bounded":
                first=result
            scan=result.get("websiteScan",{})
            raw.append({"case":name,"query":query,"answer":result.get("answer"),"error":error,"checks":checks,
                "transportCalls":calls if args.lane=="fixtures" else None,"coverage":scan.get("coverage"),"pages":scan.get("pages",[]),
                "skipped":scan.get("skipped",[]),"nextUrls":scan.get("nextUrls",[]),"products":scan.get("products",[]),
                "conflicts":scan.get("conflicts",[]),"economicInputs":result.get("economicInputs",{}),
                "evidence":[{"recordUrl":r.get("recordUrl"),"recordLocator":r.get("recordLocator"),"value":str(r.get("value",""))[:160],"checkedAt":r.get("checkedAt")}
                            for b in result.get("sections",[]) for r in b.get("items",[]) if r.get("recordLocator")][:140]})
            print(name, sum(checks.values()), "/",len(checks),error or "",flush=True)
        manifest={p.name:HTTP.digest(p) for p in runtime.glob("*.py") if not p.name.startswith("test_")}
    dest.write_text(json.dumps({"checkedAt":HTTP.iso(),"runtime":args.runtime,"lane":args.lane,"hashes":manifest,"cases":raw},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    main()

"""Free local-vision smoke test with public catalog photos. No user images or cookies."""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
import json
from pathlib import Path
import re
import time
from urllib.request import build_opener, HTTPCookieProcessor, Request, urlopen


def check(base, example):
    label, mode, url, expected, caption = example
    with urlopen(url,timeout=25) as res:
        raw=res.read(4*1024*1024+1)
    media="jpeg" if raw.startswith(b"\xff\xd8\xff") else "png" if raw.startswith(b"\x89PNG") else None
    if not media or len(raw)>4*1024*1024:
        raise ValueError("Test image is not a supported JPEG or PNG")
    client=build_opener(HTTPCookieProcessor(CookieJar()))
    def request(path, data=None):
        body=json.dumps(data).encode() if data is not None else None
        with client.open(Request(base+path, data=body, headers={"Content-Type":"application/json"}),timeout=65) as reply:
            return json.load(reply)
    start=time.monotonic()
    job=request("/api/"+("tradelane/" if mode=="analyst" else "")+"research",
                {"query":caption,"mode":"chat","image":f"data:image/{media};base64,"+base64.b64encode(raw).decode(),
                 "direction":"CN_US","allowExternalAi":False})
    while job["status"] not in ("done","error","stopped") and time.monotonic()-start<285:
        time.sleep(1)
        job=request("/api/jobs/"+job["id"])
    assert job["status"]=="done", (mode,job["status"])
    report=job["result"].get("report",job["result"])
    photo=report.get("investmentContext",{}).get("photoIdentification") or {}
    early=report.get("priceSearch") or {}
    q=early.get("query","")
    result={"fixture":label,"flow":mode,"image":url,"caption":caption,
            "seconds":round(time.monotonic()-start,1),"photoType":photo.get("name"),
            "query":q,"basis":early.get("photoBasis"),"conflict":bool(photo.get("conflictingCaption")),
            "passed":bool(re.search(expected,q,re.I)) if expected else not q and bool(report.get("suppressDiscovery"))}
    if q:
        prices=request("/api/product-prices",{"query":q,"supplierOnly":False})
        result.update(terms=prices["translatedQuery"],manufacturerCount=prices["supplier"].get("manufacturerCount"),
                      retailMatches=prices["analysis"]["competitorOfferCount"])
        factory=prices["manufacturers"]
        if "chinaStores" in prices:
            result["chinaStores"]=prices["chinaStores"]
            for listing in result["chinaStores"]["listings"]:
                assert listing["storeLocation"]["country"]=="CN" and listing["storeLocation"]["recordUrl"]
        result["platformChecks"]=[r["key"] for r in factory.get("marketChecks",[])]
        if not result["manufacturerCount"]:
            assert result["platformChecks"]==["shopify","amazon","ebay","tiktok","etsy"]
        result["factoryRows"]=sum(len(factory["directPricing"].get(k,[])) for k in ("offers","guides"))
    print(json.dumps(result),flush=True)
    return result


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base",required=True)
    parser.add_argument("--output",type=Path)
    parser.add_argument("--only",nargs="+")
    args=parser.parse_args()
    mug="https://www.thewhistlingkettle.com/cdn/shop/files/BirdEggAll1.jpg?v=1777483639&width=800"
    brush="https://fourcornerssupplyco.com/cdn/shop/files/pinktruthbrush.png?v=1706208481"
    fixtures=[
        ("mug","analyst",mug,r"\b(mugs?|cups?)\b",""),
        ("brush","chat",brush,r"\btooth\s*brush(?:es)?\b",""),
        ("label","analyst",brush,r"bamboo tooth\s*brush","bamboo toothbrush"),
        ("conflict","chat",mug,None,"wireless headphones"),
        ("electronics","analyst","https://cdn-shop.adafruit.com/970x728/4313-07.jpg",r"display|screen|LCD|TFT",""),
    ]
    if args.only:
        fixtures.extend([
            ("earphone","analyst","https://cdn.shopify.com/s/files/1/0013/3896/6076/files/5_98ac8202-6ab2-4874-94c9-e9bcabf170f8.png",
             r"headphones?|earphones?|earbuds?|in.ear|iem|moondrop",""),
            ("factory-mug","analyst","https://kmceramic.company/wp-content/uploads/2026/08/143.jpg",
             r"\b(?:mugs?|cups?)\b",""),
            ("factory-wipes","chat","https://ankangwetwipes.com/wp-content/uploads/2024/09/6-22.png",
             r"\bwipes?\b",""),
        ])
        fixtures=[item for item in fixtures if item[0] in args.only]
    with ThreadPoolExecutor(2) as pool:
        rows=list(pool.map(lambda example:check(args.base.rstrip("/"),example),fixtures))
    if args.output:
        args.output.write_text(json.dumps(rows,indent=2),encoding="utf-8")
    if not rows or not all(r["passed"] for r in rows):
        raise SystemExit("Image results require review")

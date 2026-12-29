"""Live end-to-end smoke test for names, links, quote scope and arithmetic. No secrets required."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from http.cookiejar import CookieJar
from pathlib import Path
from statistics import median
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.error import HTTPError
from urllib.parse import urlsplit
import argparse
import json
import time


def check(base, name, mode):
    browser = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(9):
            try:
                with browser.open(Request(base+path, data=data, headers={"Content-Type":"application/json"}), timeout=60) as res:
                    return json.load(res)
            except HTTPError as err:
                delay=int(err.headers.get("Retry-After") or 0)
                if path!="/api/product-prices" or err.code!=429 or not 0<delay<=5 or attempt==8:
                    raise
                time.sleep(delay)

    details = {"query":name}
    if mode != "prices":
        path = "/api/tradelane/research" if mode=="analyst" else "/api/research"
        job = request(path,dict(query=name, direction="CN_US", mode="chat",allowExternalAi=False))
        details = job.get("priceSearch")
        assert details and details["query"], (name,"no early price lookup")
    response = request("/api/product-prices",dict(details,refresh=True))
    supplier = response["supplier"]
    assert supplier["name"]=="AliExpress"
    sample=supplier["listings"]
    pages=supplier.get("storefrontOffers",[])
    tracked=supplier.get("priceReferences",[])
    for group in (pages,[r for r in tracked if not r.get("conflict")]):
        assert [row["price"] for row in group]==sorted(row["price"] for row in group)
        for row in group:
            assert row["price"]>0 and row["checkedAt"]
            assert urlsplit(row["url"]).hostname in ("www.aliexpress.com","www.aliexpress.us")
            assert supplier["linkChecks"].get(row["url"],{}).get("linkStatus") not in ("dead","invalid")
    for row in tracked:
        assert row.get("pageDate") or row.get("priceDate")
        assert row["listingId"] in row["referenceUrl"]
        assert not {"shippingEstimate","deliveredTotal","profit","tax"}.intersection(row)
    for row in pages:
        assert row["shipping"]>=0 and row["store"] and row["variant"]
        if row["newShopper"]:
            assert not any(r["url"] in (row["url"],row.get("globalUrl")) for r in sample)
    assert supplier.get("manufacturerSearch") is True
    manufacturer_offers=supplier["manufacturerListings"]
    assert [r["price"] for r in manufacturer_offers]==sorted(r["price"] for r in manufacturer_offers)
    for row in manufacturer_offers:
        record=row["manufacturerEvidence"]
        assert record["countryOfOrigin"]==record["manufacturerAddressCountry"]=="CN"
        assert record["sellerDeclared"] or row["shopId"] in record["shopIds"]
        assert supplier["linkChecks"][row["url"]]["linkStatus"]=="responded"
    for row in sample+supplier.get("links",[]):
        assert supplier["linkChecks"].get(row["url"],{}).get("linkStatus") not in ("dead","invalid")
    assert len(sample)<=5 and len({r["url"] for r in sample})==len(sample)
    assert [r["price"] for r in sample]==sorted(r["price"] for r in sample)
    for row in sample:
        u=urlsplit(row["url"])
        assert u.scheme=="https" and u.hostname in ("www.aliexpress.com","www.aliexpress.us")
        assert row["price"]>0 and row["checkedAt"]
    quotes=[]
    for market in response["competitors"]:
        offers=market["listings"]
        assert len(offers)==market["count"]
        if not offers:
            continue
        amounts=[r["price"] for r in offers]
        assert amounts==sorted(amounts) and amounts[0]==market["lowest"]
        assert abs(median(amounts)-market["median"])<.005001
        for r in offers:
            assert r["url"].startswith("https://") and r["checkedAt"]
            if r.get("retailLinkStatus"):
                assert r["retailLinkStatus"] in ("responded","blocked","unconfirmed") and r["linkCheckedAt"]
            if "priceWithShipping" in r:
                assert Decimal(str(r["priceWithShipping"]))==Decimal(str(r["price"]))+Decimal(str(r["shippingEstimate"]))
                assert r["shippingPostalCode"]==response["analysis"]["postalCode"] and r.get("shippingLocator")
                quotes.append(r["priceWithShipping"])
    analysis=response.get("analysis") or {}
    factories=response.get("manufacturers") or {}
    if not manufacturer_offers and not details.get("supplierOnly") and details.get("direction")!="US_CN":
        checks=factories["marketChecks"]
        assert [check["key"] for check in checks]==["shopify","amazon","ebay","tiktok","etsy"]
        for check in checks:
            assert check["checkedAt"] and check["searchUrl"].startswith("https://")
            assert all(link["url"].startswith("https://") and link.get("title") and "price" not in link for link in check["links"])
    pricing=factories.get("directPricing") or {}
    for kind in ("offers","guides"):
        for row in pricing.get(kind,[]):
            assert row["manufacturerStatus"] in ("manufacturer-declared","factory-owner-declared")
            if kind=="offers":
                assert row["manufacturerStatus"]=="manufacturer-declared" and row["manufacturerUrl"]
                if row.get("marketKey"):
                    assert row["manufacturerAddressCountry"]==row["countryOfOrigin"]=="CN"
            if row.get("minOrderQuantity"):
                assert row["minOrderQuantity"]<=row["quantity"]
            assert row["url"].startswith("https://") and row["recordLocator"] and row["checkedAt"]
            assert row["quantity"]>0 and row["currency"]
            for end in ("Low","High"):
                assert Decimal(row["price"+end])*row["quantity"]==Decimal(row["goods"+end])
    if quotes:
        assert min(quotes)==analysis["lowestWithShipping"]["priceWithShipping"]
    if mode!="prices":
        deadline=time.monotonic()+145
        while time.monotonic()<deadline:
            job=request("/api/jobs/"+job["id"])
            if job["status"] in ("done","error","stopped"):
                break
            time.sleep(1)
        assert job["status"]=="done",(name,job["status"])
        report=job["result"].get("report",job["result"])
        assert (report.get("priceSearch") or {}).get("query")==details["query"],(name,report.get("priceSearch"))
    china=response.get("chinaStores")
    if china is not None:
        totals=[]
        for row in china["listings"]:
            assert row["storeLocation"]["country"]=="CN" and row["storeLocation"]["recordUrl"]
            assert row["seller"]==row["storeLocation"]["seller"]
            if "priceWithTax" in row:
                assert row["shippingPostalCode"]==china["postalCode"] and row["taxEvidence"]["recordUrl"]
                assert sum(Decimal(str(row[k])) for k in ("price","shippingEstimate","salesTax"))==Decimal(str(row["priceWithTax"]))
                if "deliveredEstimate" in row:
                    assert row["dutyTreatment"]=="included" and row["dutyEvidence"]["recordUrl"]
                    assert row["deliveredEstimate"]==row["priceWithTax"]
                totals.append(("deliveredEstimate" not in row,row["priceWithTax"]))
        assert totals==sorted(totals)
    web=response.get("webOffers", [])
    for row in web:
        assert row["price"]>0 and row["url"].startswith("https://") and row["checkedAt"] and row["recordLocator"]
    result={"prompt":name,"terms":response["translatedQuery"],"lookup":mode,"chinaStores":china,"webOffers":web,
            "supplier":supplier,"analysis":analysis,"checkedAt":response["checkedAt"],"manufacturers":factories,
            "storeChecks":[{field:row.get(field) for field in ("url","title","retailLinkStatus","linkCheckedAt")}
                           for market in response["competitors"] for row in market["listings"] if row.get("retailLinkStatus")],
            "markets":[{k:market.get(k) for k in ("name","status","count","sellerCount","lowest","median","priceGap")}
                       for market in response["competitors"]]}
    print(json.dumps([name,result["terms"],supplier.get("feed",supplier["status"]),len(sample),
                      (sample or [{}])[0].get("price"),analysis.get("competitorOfferCount"),
                      (analysis.get("lowestItem") or {}).get("price"),min(quotes) if quotes else None]),flush=True)
    return result


if __name__ == "__main__":
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument("--base",required=True)
    arg.add_argument("--mode",choices=["chat","analyst","prices"],default="prices")
    arg.add_argument("--output",type=Path)
    arg.add_argument("--workers",type=int,choices=[1,2],default=2,help="Use one worker to test sequential searches.")
    arg.add_argument("names",nargs="+")
    options=arg.parse_args()
    with ThreadPoolExecutor(max_workers=options.workers) as pool:
        output=list(pool.map(lambda name:check(options.base.rstrip("/"), name, options.mode),options.names))
    if options.output:
        options.output.write_text(json.dumps(output,indent=2),encoding="utf-8")

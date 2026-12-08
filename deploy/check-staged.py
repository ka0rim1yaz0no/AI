"""Exercise the release against an empty private database before activation."""
import importlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory


def main(archive, online=False):
    with TemporaryDirectory(prefix="aissistly-preflight-") as directory:
        root = Path(directory)
        runtime = root / "server"
        runtime.mkdir()
        with tarfile.open(archive, "r:gz") as package:
            for member in package:
                name = Path(member.name)
                if member.isfile() and name.parent.as_posix() == "server" and name.suffix in (".json", ".py"):
                    with package.extractfile(member) as stream:
                        (runtime / name.name).write_bytes(stream.read())
        os.environ.update(AISSISTLY_DB=str(root / "preflight.sqlite3"), AISSISTLY_OFFLINE="1",
                          AISSISTLY_CHAT="off", AISSISTLY_VISION="off", AISSISTLY_HOSTED="0")
        sys.path.insert(0, str(runtime))
        app = importlib.import_module("app")
        app.initialize()
        lane = app.api("GET", "/api/tradelane/config", "private-lane", {})[1]
        assert lane["openaiAvailable"] is False and len(lane["sourceCounts"]) == 5 and lane["sourceAudit"]["checkedAt"]
        assert app.api("GET", "/api/tradelane/sources", "private-lane", {"QUERY_STRING":"q=China+import+duty&direction=US_CN"})[1]["sources"]
        sample = {"query":"Product: Blue mug\nQuantity: 2\nUnit price: USD 5\nFreight: USD 7\n"
                  "Insurance: USD 1\nDuty: USD 2\nOther import fees: USD 1\nSelling price: USD 25", "direction":"CN_US"}
        job = app.submit("private-lane", sample, tradelane=True)
        app.PENDING.join()
        answer = app.api("GET", "/api/jobs/"+job["id"], "private-lane", {})[1]["result"]
        assert answer["modelProvider"] == "free-sources" and answer["calculatorInputs"]["sellingPrice"] == 25
        assert "USD 21.00" in answer["sections"][3]["text"] and "landedTotal" not in answer["calculatorInputs"]
        print("Staged Product Analyst preserved the supplied USD 21.00 subtotal and kept missing final charges separate.")
        for module in ("china_trends","trend_roundup","cn_market_charts","cn_retail_charts","cn_weekly_charts","cn_taoke_charts","cn_affiliate_boards","cn_diuji_charts","retail_scope","manufacturer_releases","ebay_listings","ebay_auto","postal_rates","openai_provider","site_analysis","site_products","site_crawl","open_prices","municipal_sales","pololu_shipping","county_sales","county_sales_cache","offer_language","source_quality"):
            importlib.import_module(module)
        county = importlib.import_module("county_sales")
        importlib.import_module("china_retail")
        catalog = county.catalog_price({":id":"row-stage.case.price", ":updated_at":"2026-11-27T13:00:40.886Z",
                                        "code":"12345", "description":"Staged example", "size":"750ML",
                                        "price":"12.99", "totalinventory":"0"},
                                       county.INVENTORY, "2026-12-07T22:00:00+00:00", date(2026,12,7))
        assert catalog and catalog["priceRole"] == "county-catalog-price" and catalog["value"] == "USD 12.99"
        cases = [
            ("workspace-a", "100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?", "$3.45"),
            ("workspace-b", "50 bottles at $4 each plus $15 shipping: what is the goods and shipping cost per bottle?", "$4.30"),
        ]
        def submit(case):
            owner, message, _ = case
            req = {"mode":"chat", "chatId":"same-key", "turnId":"first", "query":message, "direction":"CN_US"}
            return app.submit(owner, req)
        with ThreadPoolExecutor(2) as pool:
            jobs = list(pool.map(submit, cases))
        app.PENDING.join()
        for case, queued in zip(cases, jobs):
            owner, _, expected = case
            job = app.api("GET", "/api/jobs/" + queued["id"], owner, {})[1]
            assert job["status"] == "done" and expected in job["result"]["answer"], (owner,job["status"])
            chat = app.api("GET", "/api/chats/same-key", owner, {})[1]
            assert chat["turnCount"] == 1 and chat["turns"][0]["jobId"] == queued["id"]
            assert submit(case)["id"] == queued["id"]
            print(f"Staged private conversation: {owner}, {expected} per unit, replay verified.")
        try:
            app.api("GET", "/api/jobs/" + jobs[0]["id"], cases[1][0], {})
        except app.Problem as exc:
            assert exc.code == 404
        else:
            raise AssertionError("Workspace access isolation failed")
        advice = app.submit("private-advice", {"mode":"chat", "chatId":"private-check", "turnId":"first",
                           "query":"What's the difference between markup and profit margin?", "direction":"CN_US"})
        app.PENDING.join()
        result = app.api("GET", "/api/jobs/" + advice["id"], "private-advice", {})[1]["result"]
        method = result.get("analysisMethod") or {}
        expected_version = json.loads((runtime / "AISSISTLY_Analyst_Model.json").read_text(encoding="utf-8"))["version"]
        assert expected_version and method.get("name") == "margin" and method.get("selectorVersion") == expected_version, (method, expected_version)
        assert "revenue" in result["answer"].lower() or "selling price" in result["answer"].lower(), result["answer"]
        print("Staged trained analyst:", method["name"], method["selectorVersion"], "margin denominator verified.")
        product = app.submit("private-advice", {"mode":"chat", "chatId":"product-check", "turnId":"first",
                            "query":"Product: Test cable organizer", "direction":"CN_US"})
        app.PENDING.join()
        product_result = app.api("GET", "/api/jobs/" + product["id"], "private-advice", {})[1]["result"]
        assert product_result["kind"] == "trade" and "analysisMethod" not in product_result
        assert product_result["title"] == "Test cable organizer", product_result["title"]
        print("Staged structured product field retained its product-specific report.")
        guided = []
        for index, text in enumerate((
            "are u ready to give me the cost and profit of the product that i will discuss with you?",
            "Test storage hooks",
            "Quantity: 12\nSupplier unit price: USD 2.50\nFreight: USD 5",
        ), 1):
            job = app.submit("private-advice", {"mode":"chat","chatId":"estimate-intake","turnId":str(index),"query":text,"direction":"CN_US"})
            app.PENDING.join()
            completed = app.api("GET", "/api/jobs/" + job["id"], "private-advice", {})[1]
            assert completed["status"]=="done", completed["status"]
            guided.append(completed["result"])
        assert guided[0]["kind"]=="general" and guided[0]["investmentContext"]["awaitingProduct"]
        assert "Test storage hooks" in guided[1]["title"] and "USD 35.00" in guided[2]["answer"]
        print("Staged readiness question, product name and quote produced a private USD 35.00 subtotal.")
        quote = ("Quantity: 10. Supplier unit price: USD 12. Freight: USD 18 total. Total import charges: USD 7. "
                 "All 10 units sell at USD 27 per unit. Selling fee rate: 10%. Fulfillment cost USD 1 per sale. "
                 "All other costs are zero. What is the profit on this order?")
        for index, query in enumerate(("Adafruit 4313 display", quote, "What about tax and shipping?"), 1):
            job = app.submit("private-cost", {"mode":"chat", "chatId":"named-cost", "turnId":str(index),
                             "query":query, "direction":"CN_US"})
            app.PENDING.join()
            complete = app.api("GET", "/api/jobs/"+job["id"], "private-cost", {})[1]
            assert complete["status"]=="done" and "Adafruit 4313 display" in complete["result"]["title"]
            if index==2:
                assert complete["result"]["economicInputs"]["sellingFee"]==10
                assert "USD 145.00" in complete["result"]["answer"] and "USD 88.00" in complete["result"]["answer"]
            if index==3:
                assert "international freight USD 18.00" in complete["result"]["answer"]
        print("Staged exact named-product calculation produced USD 145.00 landed cost and USD 88.00 contribution.")
        from evidence import annotate_report
        expired = {"label":"Supplier unit price","status":"user-provided","value":"USD 18",
                   "source":"Staging fixture","validUntil":"2000-01-02","recordLocator":"Staged quote"}
        report = annotate_report({"kind":"trade","query":"","title":"Staging fixture","direction":"CN_US","sources":[],
                                  "sections":[{"items":[expired]}],"economicInputs":{"unitPrice":18},
                                  "inputSources":{"unitPrice":dict(expired)}})
        assert report["sourceQuality"]["counts"] == {"expired":1} and "unitPrice" not in report["economicInputs"]
        print("Expired staged quote retained as evidence and withheld from current costs.")
        if online:
            os.environ["AISSISTLY_OFFLINE"] = "0"
            import trend_roundup
            import site_crawl
            import openai_provider as provider
            from unittest.mock import patch
            assert provider.LOCAL_LOCK.is_file(), "Hostinger local-only deployment lock missing"
            challenge={"AISSISTLY_COST_POLICY":"allow-metered-api","AISSISTLY_AI_PROVIDER":"openai",
                       "OPENAI_API_KEY":"staging-fixture-only","AISSISTLY_OPENAI_IMAGES":"1","AISSISTLY_CHAT":"on"}
            with patch.dict(os.environ,challenge), provider.request_scope({"query":"synthetic check","allowExternalAi":True}), \
                    patch.object(provider.POOL,"submit",side_effect=AssertionError("External job enqueued")), \
                    patch.object(provider.http.client,"HTTPSConnection",side_effect=AssertionError("External connection attempted")):
                assert provider.availability()=={"costPolicy":"local-only","externalAIAvailable":False,"externalImagesAvailable":False}
                assert provider.complete(lambda *args,**kw:"local","unused",{},2)=="local"
            print("Hard local-only policy verified with simulated key, provider and explicit visitor opt-in.")
            for rank_one,query in ((False,"What is trending in China?"),(True,"Give me the number 1 trending product in China")):
                report=annotate_report(trend_roundup.analyze({"query":query,"direction":"CN_US","_freshSources":not rank_one}))
                roundup=report["trendRoundup"]
                assert roundup["scope"]["retailScope"] and set(roundup["scope"]["platforms"])=={"jd","taobao","tmall"}
                assert roundup["policyVersion"]=="publisher-today-v1"
                if rank_one: assert roundup["scope"].get("firstOnly")
                observed=roundup["records"]
                if not rank_one:
                    assert len({row["category"] for row in observed})>=2
                    assert len({row["product"] for row in observed})>=2
                for name in ("JD","Taobao","Tmall"):
                    if not any(row["marketplace"]==name for row in observed):
                        assert name.lower() in roundup.get("coverageNote","").lower(), "Missing coverage for "+name
                for record,section in zip(observed,report["sections"]):
                    ev=section["items"][0]["evidence"]
                    assert ev["kind"]=="record" and ev["recordUrl"]==record["chartUrl"] and ev["checkedAt"]==record["checkedAt"]
                    assert record["marketplace"] in ("JD","Taobao","Tmall")
                    assert record["rank"]==1 or record.get("sourcePosition")==record["rank"]
                    if rank_one: assert record["rank"]==1 and (record.get("sourcePosition") or record.get("sourceRank"))==1
                    on=trend_roundup.cn_date(record.get("periodEnd") or record.get("observationDate"))
                    assert record["timing"]=="today" and on and on.isoformat()==roundup["date"]
                    assert trend_roundup.cn_date(record["checkedAt"]).isoformat()==roundup["date"] and not record.get("liveUnavailable")
                    proof=record["dateProof"]
                    assert proof["day"]==roundup["date"] and proof["basis"] and proof["locator"]
                    assert any(r.get("recordLocator")==proof["locator"] and r.get("recordUrl")==record["chartUrl"] for r in section["items"])
                    print("Verified today:",record["marketplace"],record["platform"],record["category"],record["rank"],record["product"],on,proof["locator"])
            scan = site_crawl.scan_site("https://www.adafruit.com/category/5", "MiniPOV", max_pages=4)
            urls = [page["url"] for page in scan["pages"]]
            assert any("/product/" in url for url in urls), ("Unable to verify a linked category item", scan["status"], urls)
            print("Staged store category:", scan["status"], urls, "continuation URLs", len(scan["nextUrls"]))


if __name__ == "__main__":
    main(sys.argv[1], "--online" in sys.argv[2:])

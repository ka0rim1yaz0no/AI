"""Deterministic UI test server. All external evidence and vision responses are test fixtures."""
import os
import json
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from wsgiref.simple_server import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
import app
import affiliate_price_search
import competitor_price_search
import conversation
import china_trends
import county_sales
import county_sales_cache
import trend_roundup
import ebay_auto
import ebay_bestsellers
import evidence_prices
import duty_paid_merchants
import investment_checks
import product_prices
import research
import site_crawl
from test_site_crawl import Publisher
from test_china_trends import chart
from sources import SourceError


def unavailable(*_args, **_kwargs):
    raise SourceError("Test provider unavailable.")


def fixture_marketplace(*_args, **_kwargs):
    return {"status": "no match", "reason": "No fixture listing matched.", "rows": []}


affiliate_price_search.search_aliexpress = fixture_marketplace
competitor_price_search.search_competitor = fixture_marketplace
product_prices.fallback_links = lambda *_args: []
product_prices.local_json = unavailable


def listing(_url, _subject):
    raise SourceError("Test listing returned HTTP 403.")


def delayed_lookup(*_args, **_kwargs):
    time.sleep(0.7)
    raise SourceError("Test search provider is unavailable.")


def ambiguous_photo(image):
    research.image_payload(image)
    return ["metal stand", "folding bracket"], "Can you confirm the dimensions and label?"


def photo_fixture(image, *, question=""):
    candidates, question = ambiguous_photo(image)
    return {"name": "", "mark": "", "candidates": candidates, "question": question}


def model_fixture(query, messages, image=None):
    """Prove that current input, earlier user/assistant turns, and image bytes arrive together."""
    if "silver river" in query.lower():
        time.sleep(4)
        return "Silver light travels along the river."
    if image:
        research.image_payload(image)
        if "caption" in query.lower():
            return "Model fixture received the image and your request for a caption."
    if "playful" in query.lower():
        prior_user = any(x.get("role") == "user" and "rainy garden" in x.get("content", "").lower() for x in messages)
        prior_assistant = any(x.get("role") == "assistant" and "raindrops" in x.get("content", "").lower() for x in messages)
        if prior_user and prior_assistant:
            return "A playful follow-up to the rainy garden caption: the raindrops are dancing."
    if "rainy garden" in query.lower():
        return "Raindrops rest on the garden leaves."
    if "summarize" in query.lower() and "garden-notes.txt" in query and "The greenhouse opens at sunrise." in query:
        return "The supplied notes say the greenhouse opens at sunrise."
    raise SourceError("Test chat model is unavailable for this prompt.")


def name_fixture(name):
    if name == "Ada Lovelace":
        return "general", "Ada Lovelace was a nineteenth-century mathematician."
    if name == "Folding laptop stand":
        return "product", "This is a folding support for a laptop."
    return "ambiguous", "Can you share what this name refers to?"


research.discover = delayed_lookup
evidence_prices.discover = delayed_lookup
duty_paid_merchants.lookup_buycn_freight = lambda *_args, **_kwargs: {"rows":[], "attempts":[]}
research.open_source = listing
research.exchange = unavailable
research.federal_exchange = unavailable
research.reference_calls = lambda *_args, **_kwargs: []
research.tariff_candidates = unavailable
research.trade_observations = unavailable
research.consumption = unavailable
research.merchant_candidates = unavailable
research.supplier_news = unavailable
research.identify_image = ambiguous_photo
research.inspect_product_image = photo_fixture
conversation.local_reply = model_fixture
conversation.interpret_name = name_fixture
shop = "https://catalog.example.test"
pages = {shop+"/robots.txt":"User-agent: *\nAllow: /",shop+"/blocked":403}
pages[shop+"/collections/notebooks"] = "<title>Test notebooks</title><main><h1>Test notebooks</h1>"+"".join(
    f'<a href="/products/book-{i}">Test notebook {i}</a>' for i in range(10))+"</main>"
for index in range(10):
    product={"@type":"Product","name":f"Test notebook {index}","sku":f"NOTE-{index}",
             "offers":{"@type":"Offer","priceCurrency":"USD","price":str(10+index)}}
    pages[shop+f"/products/book-{index}"]=f"<title>Test notebook {index}</title><h1>Test notebook {index}</h1>"+'<script type="application/ld+json">'+json.dumps(product)+'</script>'
site_crawl.read_public = Publisher(pages)
site_crawl.pace = lambda *args, **kwargs: None
china_trends.public = lambda url: (url, chart())
def ranked_chart(spec):
    stamp=trend_roundup.now()
    return {"product":"测试台灯 A" if spec["category"]=="lighting" else "Notebook fixture B",
            "metric":"category sales rank","rank":1,"chartTitle":spec["platform"]+" sales chart",
            "recordLocator":"#1 product, chart row 1","dateLocator":"published daily date on fixture chart","chartUrl":spec["url"],"checkedAt":stamp,
            "period":"daily","observationDate":trend_roundup.cn_date(stamp).isoformat()}
trend_roundup.catalog=lambda:[({"id":key,"platform":platform,"category":category,"url":url,"metricType":"sales"},ranked_chart)
    for key,platform,category,url in [("first","Taobao","lighting","https://fixture.example/taobao/lighting"),
                                      ("second","JD","stationery","https://fixture.example/jd/stationery")]]

def fixture_ebay_category(spec, deadline, mode, rank=1):
    category,path=spec
    samples={
        "Sewing Machines & Sergers":("Test household sewing machine","9100000001","publisher-rank"),
        "Espresso & Cappuccino Machines":("Test countertop espresso machine","9100000002","module-order"),
    }
    if category not in samples:return [],[]
    name,product_id,kind=samples[category]
    chart=ebay_bestsellers.ORIGIN+("/t/" if kind=="publisher-rank" else "/b/")+path
    locator=category+(" > Rank 1" if kind=="publisher-rank" else " > Best selling > first card")
    row=ebay_bestsellers.product_record(category,name,ebay_bestsellers.ORIGIN+"/p/"+product_id,chart,locator,kind,1,1)
    return [row],[ebay_bestsellers.checked(category,chart,"opened","Synthetic publisher fixture.")]

ebay_bestsellers.read_category=fixture_ebay_category


def fixture_browse_http(url, headers, deadline, data=None):
    item_id="v1|910000000003|0"
    title="Test cordless drill ACME 4100"
    if "item_summary/search?" in url and "category_ids=184655" in url:
        return {"itemSummaries":[{"itemId":item_id,"title":title}]}
    if "/item/v1%7C910000000003%7C0?" in url:
        return {"itemId":item_id,"title":title,"itemWebUrl":"https://www.ebay.com/itm/910000000003",
                "categoryId":"184655","conditionId":"1000","buyingOptions":["FIXED_PRICE"],
                "price":{"currency":"USD","value":"84.95"},"estimatedAvailabilities":[{"estimatedSoldQuantity":17}]}
    return {"itemSummaries":[]}


os.environ["AISSISTLY_EBAY_BROWSE_TOKEN"]="fixture-browse-token"
ebay_auto.http_json=fixture_browse_http

county_attempts = 0


def fixture_county_records(url, **_kwargs):
    global county_attempts
    if url == county_sales.HOST + "/robots.txt":
        county_attempts += 1
        if county_attempts == 2:
            raise county_sales.CountyTransportError("The county portal connection timed out or was interrupted.")
        return url, "User-agent: *\nAllow: /resource"
    if url.startswith(county_sales.INVENTORY + "?"):
        rows = [{":id": "row-test.inventory01", ":updated_at": county_sales.now(), "code": "10112",
                 "description": "ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)", "category": "BEER",
                 "size": "6pk", "totalinventory": "5", "price": "13.49"}]
    elif url.startswith((county_sales.SALES + "?", county_sales.BEER_SALES + "?")):
        if county_attempts == 1 and url.startswith(county_sales.SALES + "?"):
            raise TimeoutError("Simulated primary sales timeout")
        last_month = date.fromisoformat(county_sales.now()[:10]).replace(day=1) - timedelta(days=1)
        rows = [{":id": "row-test.county-sales", "calendar_year": str(last_month.year), "cal_month_num": str(last_month.month),
                 "item_code": "10112", "item_description": "ALLAGASH WHITE 4/6 NR - 12.0Z (6-Pack)", "item_type": "BEER",
                 "rtl_sales": "44.75", "whs_sales": "97"}]
    else:
        raise AssertionError(f"Unexpected test county resource: {url}")
    return url, json.dumps(rows)


county_sales.read_public = fixture_county_records
county_sales.pace = lambda *args, **kwargs: None
county_sales_cache.enable_public_cache(app.DB)


def fixture_fx():
    stamp = investment_checks.now()
    return {"url": investment_checks.H10, "provider": "Federal Reserve H.10", "checkedAt": stamp,
            "effectiveDate": stamp[:10], "publishedDate": stamp[:10], "text": "1 USD = 6.6701 CNY"}


investment_checks.federal_exchange = fixture_fx
app.initialize()
with make_server("127.0.0.1", int(sys.argv[1]), app.application, server_class=app.ThreadedServer) as server:
    server.serve_forever()

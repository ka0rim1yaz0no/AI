"""Sample eBay US active listings through authorized Browse API access."""
import base64
from decimal import Decimal
import http.client
import json
import os
import re
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

import ebay_bestsellers
import ebay_listings
from sources import SourceError, SourceHTTPError, clipped, in_parallel, now


HOST = "https://api.ebay.com"
OAUTH = HOST + "/identity/v1/oauth2/token"
API = ebay_listings.API
POSTAL_CODE = "10001"
ITEM_ID = re.compile(r"v1\|(\d{9,15})\|0")
PATH = re.compile(r"item_summary/search\?[^\s#]{1,1000}|item/v1%7C\d{9,15}%7C\d{1,18}(?:\?quantity_for_shipping_estimate=1)?")
TOKEN = re.compile(r"[!-~]{1,6500}")
TOKEN_LOCK = threading.Lock()
_token_cache = None


def configured():
    return bool(os.getenv("AISSISTLY_EBAY_BROWSE_TOKEN", "").strip() or
                (os.getenv("EBAY_CLIENT_ID", "").strip() and os.getenv("EBAY_CLIENT_SECRET", "").strip()))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http_json(url, headers, deadline, data=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SourceError("The eBay lookup reached its time limit.")
    try:
        request = Request(url, data=data, headers={"Accept":"application/json", **headers})
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=min(4, remaining)) as response:
            raw = response.read(500001)
        if len(raw) > 500000:
            raise SourceError("The eBay record exceeds the lookup limit.")
        body = json.loads(raw)
        if not isinstance(body, dict):
            raise SourceError("The eBay endpoint returned an unreadable record.")
        return body
    except HTTPError as exc:
        exc.close()
        raise SourceHTTPError(exc.code) from None
    except (ValueError, OSError, http.client.HTTPException, RecursionError) as exc:
        raise SourceError("The official eBay response was unavailable.") from exc


def access_token(deadline):
    global _token_cache
    supplied = os.getenv("AISSISTLY_EBAY_BROWSE_TOKEN", "").strip()
    if supplied:
        if not TOKEN.fullmatch(supplied):
            raise SourceError("The configured eBay token has an invalid format.")
        return supplied

    client = os.getenv("EBAY_CLIENT_ID", "").strip()
    secret = os.getenv("EBAY_CLIENT_SECRET", "").strip()
    if not client or not secret:
        raise SourceError("Authorized eBay Browse access is unavailable.")
    key = (client, secret)
    if not TOKEN_LOCK.acquire(timeout=max(0, deadline - time.monotonic())):
        raise SourceError("The eBay authorization check timed out.")
    try:
        if _token_cache and _token_cache[0] == key and _token_cache[2] > time.monotonic():
            if not _token_cache[1]:
                raise SourceError("eBay authorization is temporarily unavailable.")
            return _token_cache[1]
        basic = base64.b64encode(f"{client}:{secret}".encode()).decode("ascii")
        form = urlencode({"grant_type":"client_credentials", "scope":HOST+"/oauth/api_scope"}).encode()
        try:
            body = http_json(OAUTH, {"Authorization":"Basic "+basic, "Content-Type":"application/x-www-form-urlencoded"}, deadline, form)
            token = body.get("access_token")
            lifetime = body.get("expires_in")
            if not isinstance(token, str) or not TOKEN.fullmatch(token) or type(lifetime) is not int or not 0 < lifetime <= 86400:
                raise SourceError("eBay did not return a usable application token.")
        except SourceError:
            _token_cache = (key, None, time.monotonic()+15)
            raise
        _token_cache = (key, token, time.monotonic()+lifetime-min(60, lifetime/4))
        return token
    finally:
        TOKEN_LOCK.release()


def browse_record(path, *, deadline=None, shipping=False, postal_code=POSTAL_CODE):
    if not PATH.fullmatch(path):
        raise SourceError("The eBay lookup did not identify a supported Browse record.")
    if shipping and not re.fullmatch(r"\d{5}", str(postal_code)):
        raise SourceError("The eBay lookup needs a five-digit US ZIP code.")
    deadline = deadline if deadline is not None else time.monotonic()+6
    headers = {"Authorization":"Bearer "+access_token(deadline), "X-EBAY-C-MARKETPLACE-ID":"EBAY_US"}
    if shipping:
        headers["X-EBAY-C-ENDUSERCTX"] = "contextualLocation="+quote(f"country=US,zip={postal_code}", safe="")
    url = API + path
    return url, http_json(url, headers, deadline)


def usd(value):
    if not isinstance(value, dict) or value.get("currency") != "USD":
        return None
    amount = value.get("value")
    if isinstance(amount, str) and re.fullmatch(r"\d{1,10}(?:\.\d{1,2})?", amount):
        return f"{Decimal(amount):.2f}"
    return None


def array(value):
    return value if isinstance(value, list) else []


def estimated_sales(item):
    counts = {}
    for i, row in enumerate(array(item.get("estimatedAvailabilities"))):
        count = row.get("estimatedSoldQuantity") if isinstance(row, dict) else None
        if type(count) is int and 0 <= count <= 2147483647:
            counts.setdefault(count, []).append(f"estimatedAvailabilities[{i}].estimatedSoldQuantity")
    if len(counts) == 1:
        count, locators = next(iter(counts.items()))
        return {"count":count, "locator":", ".join(locators)}
    if counts:
        return {"conflicts":[{"count":count, "locator":", ".join(locators)} for count, locators in counts.items()]}
    return {}


def shipping_estimate(item):
    options = []
    for i, option in enumerate(array(item.get("shippingOptions"))):
        if not isinstance(option, dict):
            continue
        destination = option.get("shipToLocationUsedForEstimate")
        price = usd(option.get("shippingCost"))
        quantity = option.get("quantityUsedForEstimate")
        if (price is not None and isinstance(destination, dict) and destination.get("country") == "US" and
            destination.get("postalCode") == POSTAL_CODE and type(quantity) is int and quantity == 1):
            options.append({"amount":price, "locator":f"shippingOptions[{i}].shippingCost",
                            "service":clipped(option.get("shippingServiceCode"),100)})
    return min(options, key=lambda option:Decimal(option["amount"]), default=None)


def listing(item_id, title, item, source, scope, stamp):
    category, label, keyword = scope
    ident = ITEM_ID.fullmatch(item_id)
    link = ebay_listings.item_link(item.get("itemWebUrl"))
    if (not ident or item.get("itemId") != item_id or not link or link[0] != ident[1] or clipped(item.get("title"),200) != title):
        raise SourceError("The item detail did not match the search result’s title and listing ID.")
    if item.get("primaryItemGroup") or item.get("conditionId") != "1000" or "FIXED_PRICE" not in array(item.get("buyingOptions")):
        raise SourceError("The record is outside the new, fixed-price, single-variant sample.")
    end = ebay_listings.instant(item.get("itemEndDate"))
    if item.get("itemEndDate") and (end is None or end <= ebay_listings.instant(stamp)):
        raise SourceError("The listing has ended or its end time could not be validated.")
    category_ids = str(item.get("categoryIdPath") or "").split("|") + [item.get("categoryId")]
    if (category and category not in category_ids or keyword and not ebay_listings.belongs_to_search(item, ("",label,keyword))):
        raise SourceError("The listing did not establish the requested product or category.")
    ebay_bestsellers.check_machine(label, title)
    sales = estimated_sales(item)
    ask = usd(item.get("price"))
    if ask is None and not sales:
        raise SourceError("The listing did not supply a USD asking price or estimated sales.")
    lot = item.get("lotSize")
    return {"itemId":item_id, "product":title, "productUrl":link[1], "recordUrl":source, "category":label,
            "checkedAt":stamp, "price":ask, "shipping":shipping_estimate(item), "sales":sales,
            "lotSize":lot if type(lot) is int and lot > 1 else None}


def collect(scopes):
    deadline = time.monotonic()+8
    limit = min(10, max(2, 10//len(scopes)))
    attempts = []
    searches = []
    filters = f"buyingOptions:{{FIXED_PRICE}},conditions:{{NEW}},deliveryCountry:US,deliveryPostalCode:{POSTAL_CODE}"
    for category,label,term in scopes:
        params = {"filter":filters, "limit":str(limit)}
        if category:
            params["category_ids"] = category
        if term:
            params["q"] = term
        searches.append(("item_summary/search?"+urlencode(params),(category,label,term)))

    def fetch(path, shipping=False):
        return browse_record(path, deadline=deadline, shipping=shipping)

    scope_by_path = dict(searches)
    items = {}
    for path, response, error in in_parallel([(path,fetch,(path,)) for path,_ in searches], workers=4):
        scope = scope_by_path[path]
        attempts.append(ebay_listings.attempt(API+path,"unavailable" if error else "opened", error or "Browse search sample for "+scope[1]+"."))
        if error:
            continue
        for row in array(response[1].get("itemSummaries"))[:limit]:
            if not isinstance(row, dict) or row.get("priorityListing") is True:
                continue
            item_id, title = row.get("itemId"), row.get("title")
            if (isinstance(item_id, str) and ITEM_ID.fullmatch(item_id) and isinstance(title, str) and
                len(title) <= 200 and len(title.strip()) >= 3 and "\ufffd" not in title):
                items.setdefault(item_id, (clipped(title,200),scope))

    def verify(item_id, title, scope):
        url, item = fetch("item/"+quote(item_id, safe="")+"?quantity_for_shipping_estimate=1", True)
        return listing(item_id,title,item,url,scope,now())

    records = []
    calls = [(item_id,verify,(item_id,title,scope)) for item_id,(title,scope) in items.items()]
    for item_id, row, error in in_parallel(calls, workers=4):
        endpoint = API+"item/"+quote(item_id, safe="")+"?quantity_for_shipping_estimate=1"
        attempts.append(ebay_listings.attempt(endpoint,"unavailable" if error else "opened",error or "Verified the exact eBay item detail."))
        if row:
            records.append(row)
    return {"records":records, "attempts":attempts, "searched":[label for _,label,_ in scopes], "checkedCount":len(calls)}


def evidence_rows(record, zh):
    variant = record["product"]
    date_checked = ebay_listings.market_day(record["checkedAt"])
    dimensions = {"source":"eBay Browse API", "recordType":"eBay Browse getItem", "recordUrl":record["recordUrl"],
                  "listingUrl":record["productUrl"],
                  "checkedAt":record["checkedAt"], "observationDate":date_checked, "variant":variant,
                  "country":"USA", "condition":"New", "packSize":record.get("lotSize")}

    def row(label, value, locator, conditions, **metadata):
        return {**dimensions, "status":"sourced", "label":label, "value":value, "conditions":conditions,
                "recordLocator":f"{record['itemId']} · {locator}", **metadata}

    rows = []
    if record["price"] is not None:
        rows.append(row("刊登标价" if zh else "Asking price", "USD "+record["price"], "price",
                        "New fixed-price offer. Transaction price and checkout tax are undisclosed.",
                        currency="USD", unit="listing unit", quantity=1))
    if shipping := record.get("shipping"):
        rows.append(row("配送至 "+POSTAL_CODE if zh else "Buyer shipping to ZIP "+POSTAL_CODE,
                        "USD "+shipping["amount"], shipping["locator"], "Lowest displayed delivery option for one listing unit to this ZIP.",
                        currency="USD", unit="listing unit", quantity=1, shippingTerms=shipping["service"]))
    sales = record["sales"]
    if "count" in sales:
        rows.append(row("预估销量" if zh else "Estimated sold", f"{sales['count']:,}", sales["locator"],
                        "Seller listing estimate. eBay does not publish the measurement window or transaction prices in this record.",
                        unit="listing units", quantity=sales["count"]))
    for conflict in sales.get("conflicts",[]):
        rows.append(row("预估销量冲突" if zh else "Conflicting sold estimate", f"{conflict['count']:,}", conflict["locator"],
                        "The listing returned different sales estimates. The count remains unresolved.",
                        status="conflicting", unit="listing units", quantity=conflict["count"]))
    return rows

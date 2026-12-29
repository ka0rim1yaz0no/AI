"""AliExpress Affiliate product search for USD item prices deliverable to the US.

Business gateway and signature: AliExpress Affiliate developer docs 1388 and 1386.
Method: https://openservice.aliexpress.com/doc/api.htm#/api?path=aliexpress.affiliate.product.query&methodType=GET/POST
"""

import hashlib
import hmac
import http.client
import json
import os
import re
import time
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlencode, urlsplit

from aliexpress_offers import ITEM_PATH, item_url, search_url
from sources import now


METHOD = "aliexpress.affiliate.product.query"
DETAIL = "aliexpress.affiliate.productdetail.get"
HOT = "aliexpress.affiliate.hotproduct.query"
KEYS = ("ALIEXPRESS_APP_KEY", "ALIEXPRESS_APP_SECRET", "ALIEXPRESS_TRACKING_ID")
HOST = "api-sg.aliexpress.com"
PAGE_SIZE = 50
MAX_PAGES = 3
MAX_BYTES = 1_500_000
FIELDS = (
    "product_id,sku_id,shop_name,shop_id,shop_url,product_title,product_detail_url,product_main_image_url,"
    "target_sale_price,target_sale_price_currency,sale_price,sale_price_currency,"
    "evaluate_rate,lastest_volume"
)
RESTRICTED_PRICE = re.compile(
    r"\b(?:first[- ]order (?:only|deal|price|discount)|welcome (?:deal|price|offer|bonus)|"
    r"new (?:customers?|users?|buyers?|shoppers?) (?:only|deal|price|discount|bonus|offer)|"
    r"app[- ](?:only|exclusive)|(?:coupon|promo code) required|deposit only|"
    r"(?:price|discount) (?:with|after) (?:a )?(?:coupon|promo code))\b", re.I)


class AffiliateError(Exception):
    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def _signed(params, secret):
    # Business methods take part in ASCII key ordering, with no path prefix.
    payload = "".join(key + params[key] for key in sorted(params))
    return hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest().upper()


def _request(params, secret, timeout):
    signed = {**params, "sign": _signed(params, secret)}
    method = signed.pop("method")
    connection = http.client.HTTPSConnection(HOST, timeout=timeout)
    try:
        connection.request("POST", "/sync?" + urlencode({"method": method}),
                           body=urlencode(signed).encode("ascii"),
                           headers={"Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
                                    "Accept": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            status = "blocked" if response.status in (401, 403, 429) else "error"
            raise AffiliateError(status, f"AliExpress returned HTTP {response.status}.")
        body = response.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES:
            raise AffiliateError("error", "AliExpress exceeded the response size limit.")
        return json.loads(body)
    finally:
        connection.close()


def _error(code, message):
    # The service occasionally echoes request data. Never expose its raw message.
    code = str(code or "")
    detail = f"{code} {message}".casefold()
    if re.search(r"\bno (?:matching |such )?(?:products?|results?)\b", detail):
        return AffiliateError("no match", "AliExpress reported no matching products.")
    if re.search(r"accessdenied|access denied|forbidden|permission|unauthori[sz]ed|"
                 r"limitaccess|ratelimit|rate limit|throttl|invalidappkey|invalid-appkey|"
                 r"invalidsignature|incompletesignature|invalid-signature|\b(?:401|403|429)\b", detail):
        return AffiliateError("blocked", "AliExpress refused the signed request or limited this app's access.")
    return AffiliateError("error", "AliExpress returned an API error for the product query.")


def _integer(value):
    digits = str(value)
    return int(digits) if re.fullmatch(r"[0-9]{1,13}", digits) else None


def _page(data, expected_page, method=METHOD):
    if not isinstance(data, dict):
        raise AffiliateError("error", "AliExpress returned an unreadable response.")
    if isinstance(data.get("error_response"), dict):
        problem = data["error_response"]
        raise _error(problem.get("code"), str(problem.get("sub_code", "")) + " " + str(problem.get("msg", "")))
    if "code" in data and str(data["code"]) != "0":
        raise _error(data["code"], data.get("message") or data.get("msg", ""))
    # IOP publishes both a wrapped and a simplified product-query response.
    envelope = data.get(method.replace(".", "_") + "_response", data)
    response = envelope.get("resp_result") if isinstance(envelope, dict) else None
    if not isinstance(response, dict) or "resp_code" not in response:
        raise AffiliateError("error", "AliExpress omitted the product query response.")
    if str(response["resp_code"]) != "200":
        raise _error(response["resp_code"], response.get("resp_msg", ""))
    result = response.get("result")
    if not isinstance(result, dict):
        raise AffiliateError("error", "AliExpress omitted the search result.")
    page_no = result.get("current_page_no")
    if page_no is not None and _integer(page_no) != expected_page:
        raise AffiliateError("error", "AliExpress returned a different results page than requested.")
    products = result.get("products")
    if isinstance(products, dict):
        products = products.get("product")
    if products is None and (result.get("current_record_count") in (0, "0") or result.get("total_record_count") in (0, "0")):
        products = []
    if not isinstance(products, list):
        raise AffiliateError("error", "AliExpress omitted the listing records.")
    pages = _integer(result.get("total_page_no"))
    count = _integer(result.get("total_record_count"))
    if pages is None and count is not None:
        pages = (count + PAGE_SIZE - 1) // PAGE_SIZE
    more = expected_page < pages if pages is not None else len(products) >= PAGE_SIZE
    return products, more


def _price(product):
    for field in ("target_sale_price", "sale_price"):
        if product.get(field + "_currency") != "USD":
            continue
        try:
            price = Decimal(str(product.get(field)))
            if price.is_finite() and Decimal(".01") <= price < 1_000_000_000:
                return float(price)
        except InvalidOperation:
            continue
    return None


def _image(value):
    if not isinstance(value, str) or len(value) > 2400 or any(ord(c) < 33 for c in value):
        return None
    try:
        uri = urlsplit(value)
        if (uri.scheme == "https" and not uri.username and not uri.password and uri.port in (443, None)
                and uri.hostname and uri.hostname.endswith((".alicdn.com", ".aliexpress-media.com", ".aliexpress.com"))):
            return value
    except ValueError:
        pass
    return None


def _shop_id(product):
    """Only a publisher ID can join the offer to another supplier record."""
    identifier = str(product.get("shop_id") or "")
    if not re.fullmatch(r"[1-9][0-9]{0,20}", identifier):
        return None
    supplied = product.get("shop_url")
    if not supplied:
        return identifier
    if not isinstance(supplied, str) or len(supplied) > 1800 or any(ord(ch)<33 for ch in supplied):
        return None
    try:
        uri = urlsplit(supplied)
    except ValueError:
        return None
    if (uri.scheme == "https" and uri.netloc.lower() in
            {"www.aliexpress.com", "www.aliexpress.us", "aliexpress.com", "aliexpress.us"}
            and uri.path.rstrip("/") == "/store/" + identifier):
        return identifier
    return None


def _offer(product, checked, method=METHOD):
    if not isinstance(product, dict):
        return None
    title = product.get("product_title")
    url = item_url(product.get("product_detail_url"))
    price = _price(product)
    if (not url or price is None or not isinstance(title, str) or not title.strip()
            or RESTRICTED_PRICE.search(title)):
        return None
    # US URLs sometimes carry a regional ID. Never re-create the link from an ID,
    # or let contradictory global IDs attach the price to a different item.
    uri = urlsplit(url)
    listing_id = ITEM_PATH.fullmatch(uri.path)[1]
    declared = str(product.get("product_id") or "")
    if declared and (not re.fullmatch(r"[1-9]\d{7,21}", declared)
                     or uri.hostname == "www.aliexpress.com" and declared != listing_id):
        return None
    # Keep a publisher-provided SKU selector on the direct item link while
    # stripping tokens and tracking. Don't fabricate a selection from the ID.
    sku = str(product.get("sku_id") or "")
    if sku and not re.fullmatch(r"[1-9]\d{0,20}", sku):
        return None
    options = parse_qs(urlsplit(product["product_detail_url"]).query, keep_blank_values=True)
    selectors = [(key, value) for key,value in options.items() if key.lower() in ("sku_id","skuid")]
    if selectors:
        if len(selectors) != 1:
            return None
        key, selected = selectors[0]
        if (len(selected) != 1 or not re.fullmatch(r"[1-9]\d{0,20}", selected[0])
                or sku and sku != selected[0]):
            return None
        sku = selected[0]
        url += "?" + key + "=" + sku
    # Respect an explicit country in the result even if the request specified US.
    route = re.search(r"\bship(?:s|ping)?\s+to\s+([a-z]{2})\b", str(product.get("ship_to_days", "")), re.I)
    if route and route[1].upper() != "US":
        return None
    offer = {"title": " ".join(title.split())[:600], "url": url, "price": price, "currency": "USD",
             "checkedAt": checked, "sourceMethod": method, "listingId": declared or listing_id}
    if picture := _image(product.get("product_main_image_url")):
        offer["image"] = picture
    rating = str(product.get("evaluate_rate", "")).strip()
    if re.fullmatch(r"(?:100(?:\.0+)?|\d{1,2}(?:\.\d+)?)%", rating):
        offer["rating"] = rating + " positive feedback"
    sold = _integer(product.get("lastest_volume"))
    if sold is not None:
        offer["recentSales"] = sold
        offer["recentSalesPeriod"] = "Last 30 days"
    if isinstance(product.get("shop_name"), str) and product["shop_name"].strip():
        offer["seller"] = product["shop_name"].strip()[:150]
    if shop_id := _shop_id(product):
        offer["shopId"] = shop_id
    if re.fullmatch(r"[1-9]\d{0,20}", sku):
        offer["sku"] = sku
    return offer


def _read(credentials, deadline, method, *, query="", page=1, product_ids=()):
    # Official Open Platform schemas 704 and 700 use ship_to_country.
    # Schema 703 uses country and accepts a comma-separated list of product IDs.
    params = {"method": method, "app_key": credentials["ALIEXPRESS_APP_KEY"],
              "tracking_id": credentials["ALIEXPRESS_TRACKING_ID"], "timestamp": str(time.time_ns() // 1_000_000),
              "sign_method": "sha256", "format": "json", "fields": FIELDS, "target_currency": "USD",
              "target_language": "EN"}
    if method == DETAIL:
        params.update(country="US", product_ids=",".join(product_ids))
    else:
        params.update(fields=FIELDS + ",ship_to_days", keywords=query, sort="SALE_PRICE_ASC",
                      ship_to_country="US", page_no=str(page), page_size=str(PAGE_SIZE))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise AffiliateError("error", "The AliExpress price search timed out.")
    try:
        payload = _request(params, credentials["ALIEXPRESS_APP_SECRET"], remaining)
        return _page(payload, page, method)
    except TimeoutError as exc:
        raise AffiliateError("error", "The AliExpress price search timed out.") from exc
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise AffiliateError("error", "AliExpress could not be reached or returned unreadable data.") from exc


def _matches(query, row):
    from product_prices import matches
    return matches(query, row["title"], row)


def _retry_ids(products, query):
    """Only recheck API IDs for relevant products with an incomplete offer."""
    from product_prices import matches
    ids = []
    for product in products:
        if not isinstance(product, dict):
            continue
        title = product.get("product_title")
        product_id = str(product.get("product_id", ""))
        if (not re.fullmatch(r"[1-9]\d{7,21}", product_id) or not isinstance(title, str)
                or not matches(query, title[:600])):
            continue
        if not item_url(product.get("product_detail_url")) or _price(product) is None:
            ids.append(product_id)
    return ids


def search_aliexpress(query, *, timeout=10):
    """Search the main feed first. All fallback calls share its original time budget."""
    search = search_url({"name": query, "kind": "user-named"}, "CN_US")
    outcome = {"status": "no match", "reason": "", "rows": [], "searchUrl": search, "checkedAt": now()}
    credentials = {key: os.environ.get(key, "").strip() for key in KEYS}
    missing = [key for key in KEYS if not credentials[key]]
    if missing:
        return {**outcome, "status": "key missing", "reason": "Missing server settings: " + ", ".join(missing) + "."}
    if not query or not isinstance(query, str) or len(query) > 180:
        return {**outcome, "reason": "An identifiable product name is required."}
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return {**outcome, "status": "error", "reason": "Live AliExpress requests are disabled in offline mode."}
    deadline = time.monotonic() + max(0, timeout - .12)
    retry_ids = []
    for page in range(1, MAX_PAGES + 1):
        try:
            products, more = _read(credentials, deadline, METHOD, query=query, page=page)
        except AffiliateError as exc:
            valid = [row for row in outcome["rows"] if _matches(query, row)]
            if valid:
                return {**outcome, "rows": valid, "status": "results", "partial": True,
                        "reason": f"Partial search. Prices cover {page - 1} completed page(s). {exc}"}
            return {**outcome, "rows": [], "status": exc.status, "reason": str(exc), "checkedAt": now()}
        checked = now()
        outcome["checkedAt"] = checked
        outcome["rows"].extend(offer for product in products if (offer := _offer(product, checked)))
        retry_ids.extend(_retry_ids(products, query))
        if not more:
            break
    seen = {row["listingId"] for row in outcome["rows"]}
    ids = tuple(dict.fromkeys(i for i in retry_ids if i not in seen))[:10]
    if ids and time.monotonic() < deadline:
        try:
            details, _ = _read(credentials, deadline, DETAIL, product_ids=ids)
        except AffiliateError as exc:
            if any(_matches(query, row) for row in outcome["rows"]):
                return {**outcome, "status": "results", "partial": True,
                        "reason": f"Partial search. Some item details could not be rechecked. {exc}"}
            return {**outcome, "rows": [], "status": exc.status, "reason": str(exc), "checkedAt": now()}
        checked = now()
        for product in details:
            offer = _offer(product, checked, DETAIL)
            if offer and offer["listingId"] in ids and _matches(query, offer):
                outcome["rows"].append(offer)
                outcome["checkedAt"] = checked
    if any(_matches(query, row) for row in outcome["rows"]):
        outcome.update(status="results", reason=f"AliExpress returned USD item prices from {page} results page(s).")
        return outcome
    # The optional hot-product feed has the same US eligibility filter. It is
    # only consulted after a successful search yielded no usable match.
    outcome.update(rows=[], reason="AliExpress returned no matching listings with a published USD item price.")
    if time.monotonic() < deadline:
        try:
            alternatives, _ = _read(credentials, deadline, HOT, query=query)
        except AffiliateError as exc:
            outcome["reason"] += f" The alternate catalog could not supply a price. {exc}"
            return outcome
        checked = now()
        outcome["checkedAt"] = checked
        outcome["rows"] = [offer for product in alternatives
                           if (offer := _offer(product, checked, HOT)) and _matches(query, offer)]
        if outcome["rows"]:
            outcome.update(status="results", reason="AliExpress returned matching U.S. prices in its hot-product catalog.")
    return outcome

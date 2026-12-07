"""Read published, single-variant product records on operator-authorized WooCommerce stores."""
import html
import json
import os
import re
import threading
import time
from decimal import Decimal
from urllib.parse import urlencode, urlsplit

from sources import SourceError, SourceHTTPError, now, read_public


API = "/wp-json/wc/store/v1/products"
LOCK = threading.Lock()
PAUSE = {}
IN_FLIGHT = set()


def stores():
    """A fixed merchant origin and its stated buyer market, explicitly enabled by the operator."""
    try:
        config = json.loads(os.getenv("AISSISTLY_WOO_STORES", "{}"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(config, dict):
        return {}
    result = {}
    for value, market in list(config.items())[:8]:
        if not isinstance(value, str) or market not in ("US", "CN"):
            continue
        if re.fullmatch(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}/?", value):
            result[value.rstrip("/")] = market
    return result


def read_record(url, deadline):
    final, raw = read_public(url, redirects=0, json_data=True, limit=300_000, until=deadline)
    if final != url:
        raise SourceError("The WooCommerce record changed origin or endpoint.")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise SourceError("The WooCommerce record was unreadable.") from exc


def product_row(data, product, ident, origin, market, url):
    from evidence_prices import acceptable_model
    from site_crawl import normalize, origin_of

    if not isinstance(data,dict) or type(data.get("id")) is not int or data["id"] != ident:
        return None
    name = html.unescape(str(data.get("name") or "")).strip()
    link = normalize(data.get("permalink"))
    sku = str(data.get("sku") or "")
    if (not name or not link or not urlsplit(link).path.strip("/") or origin_of(link) != origin or
            data.get("type") != "simple" or data.get("is_purchasable") is not True or data.get("is_in_stock") is not True or
            data.get("is_password_protected") or data.get("has_options") or data.get("variations") or data.get("is_on_backorder") or
            data.get("extensions") or not (acceptable_model(product, name) or sku and product.casefold() == sku.casefold())):
        return None
    prices = data.get("prices")
    if not isinstance(prices,dict):
        return None
    minor, raw, currency = prices.get("currency_minor_unit"), prices.get("price"), prices.get("currency_code")
    if (type(minor) is not int or not 0 <= minor <= 4 or not isinstance(raw,str) or
            not re.fullmatch(r"\d{1,14}",raw) or int(raw) <= 0 or not isinstance(currency,str) or
            not re.fullmatch(r"[A-Z]{3}",currency) or prices.get("price_range")):
        return None
    amount = format(Decimal(raw).scaleb(-minor), f".{minor}f")
    stamp = now()
    return {"label":"WooCommerce merchant asking price","value":currency+" "+amount,
            "amount":amount,"currency":currency,"country":market,"countryBasis":"Operator-configured storefront market",
            "variant":name,"sku":sku,"productUrl":link,"recordUrl":url,"source":url,"checkedAt":stamp,"observationDate":stamp[:10],
            "recordLocator":f"Store API product {ident}, prices.price, currency_code and currency_minor_unit",
            "seller":urlsplit(origin).hostname,"quantity":1,"unit":"listed offer","status":"sourced",
            "priceRole":"merchant-retail-ask","useForCost":False,"displayOnly":True,
            "conditions":"In-stock public storefront asking price at retrieval. Compare its pack and tax treatment. Buyer delivery, completed sales and wholesale terms require separate records."}


def observations(origin, product, market, *, query=None):
    if stores().get(origin) != market:
        return []
    with LOCK:
        if PAUSE.get(origin,0) > time.monotonic() or origin in IN_FLIGHT:
            raise SourceError("A lookup for this store is in progress or in a rate-limit cooldown.")
        IN_FLIGHT.add(origin)
    try:
        deadline = time.monotonic()+6
        endpoint = origin+API
        results = read_record(endpoint+"?"+urlencode({"search":query or product,"per_page":3}), deadline)
        if not isinstance(results, list):
            raise SourceError("The merchant did not return a published product collection.")
        for result in results[:3]:
            ident = result.get("id") if isinstance(result,dict) else None
            if type(ident) is not int or not 0 < ident < 2**63:
                continue
            url = f"{endpoint}/{ident}"
            if not product_row(result, product, ident, origin, market, url):
                continue
            record = read_record(url, deadline)
            row = product_row(record, product, ident, origin, market, url)
            return [row] if row else []
        return []
    except SourceHTTPError as exc:
        if exc.status in (401,403,429):
            with LOCK:
                PAUSE[origin] = time.monotonic()+60
        raise
    finally:
        with LOCK:
            IN_FLIGHT.discard(origin)

"""Read current US asking prices through official marketplace APIs."""
import base64
from decimal import Decimal, InvalidOperation
import hashlib
from html import unescape
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urlencode, urljoin, urlsplit

import ebay_auto
import ebay_listings
from catalog_scope import (bind_storefront_variant, deal_listing, restricted_catalog_price,
                           storefront_product_path, uncertain_new_condition)
from delivery_scope import PORTLAND_ZIP
from domestic_ucp import AGENT_PROFILE
from sources import SOCKET_DEADLINES, SourceError, SourceHTTPError, now, public_addresses


SEARCH_PAGES = {
    "shopify": "https://shop.app/search?q=",
    "amazon": "https://www.amazon.com/s?k=",
    "ebay": "https://www.ebay.com/sch/i.html?_nkw=",
    "tiktok": "https://shop.tiktok.com/us/s?q=",
    "walmart": "https://www.walmart.com/search?q=",
    "etsy": "https://www.etsy.com/search?q=",
}
REQUIRED_KEYS = {
    "amazon": ("AMAZON_CREATORS_CLIENT_ID", "AMAZON_CREATORS_CLIENT_SECRET", "AMAZON_PARTNER_TAG"),
    "walmart": ("WALMART_CONSUMER_ID", "WALMART_KEY_VERSION", "WALMART_PRIVATE_KEY_PATH"),
    "etsy": ("ETSY_KEYSTRING", "ETSY_SHARED_SECRET"),
}
ANALYTICS_TERMS = {
    "amazon": "https://affiliate-program.amazon.com/help/operating/policies",
    "etsy": "https://www.etsy.com/legal/api/",
    "walmart": "https://walmart.io/termsandcondition",
}
SHOP_PROTOCOL = "2026-07-28"
HTTP_HOSTS = {
    "mcp.shop.com", "catalog.shopify.com", "api.shopify.com", "openapi.etsy.com",
    "developer.api.walmart.com", "api.amazon.com", "creatorsapi.amazon",
}
_token_locks = {provider: threading.Lock() for provider in ("amazon", "shopify")}
_tokens = {}


def competitor_search_url(source, query):
    return SEARCH_PAGES[source] + quote(query.strip(), safe="")


def request_json(url, deadline, *, headers=None, body=None):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in HTTP_HOSTS:
        raise SourceError("Unexpected API endpoint.")
    addresses = public_addresses(parts.netloc, 443, deadline)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise SourceError("The marketplace API did not resolve to a public address.")
    address = next((a for a in addresses if a[0] == socket.AF_INET), addresses[0])
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    connection = http.client.HTTPConnection(parts.netloc, 443, timeout=min(remaining, 6))
    sock = socket.socket(address[0], socket.SOCK_STREAM)
    try:
        sock.settimeout(min(remaining, 6))
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=parts.netloc)
        SOCKET_DEADLINES.register(sock, deadline)
        sock.connect(address[4])
        connection.sock = sock
        params = ("?" + parts.query) if parts.query else ""
        request_headers = {"Accept": "application/json", "User-Agent": "AISSISTLY/1.0", **(headers or {})}
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json"
        connection.request("POST" if payload else "GET", parts.path + params, payload, request_headers)
        response = connection.getresponse()
        if response.status != 200:
            raise SourceHTTPError(response.status)
        raw = response.read(2_000_001)
        if len(raw) > 2_000_000:
            raise SourceError("The marketplace response exceeded the size limit.")
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise SourceError("The marketplace returned an unexpected document.")
        return document
    finally:
        SOCKET_DEADLINES.discard(sock)
        connection.close()
        sock.close()


def oauth_token(provider, endpoint, client, secret, deadline, scope=None):
    lock = _token_locks[provider]
    if not lock.acquire(timeout=max(0, deadline - time.monotonic())):
        raise TimeoutError
    try:
        identity = hashlib.sha256((client + "\0" + secret).encode()).digest()
        entry = _tokens.get(provider)
        if entry and entry[0] == identity and entry[1] > time.monotonic():
            return entry[2]
        params = {"client_id": client, "client_secret": secret, "grant_type": "client_credentials"}
        if scope:
            params["scope"] = scope
        data = request_json(endpoint, deadline, body=params)
        token = data.get("access_token")
        if not isinstance(token, str) or not re.fullmatch(r"[!-~]{1,8000}", token):
            raise SourceError("The marketplace did not issue a usable token.")
        ttl = data.get("expires_in", 3600)
        if type(ttl) is int and ttl > 60:
            _tokens[provider] = (identity, time.monotonic() + min(ttl - 60, 3540), token)
        return token
    finally:
        lock.release()


def https_url(url):
    if not isinstance(url, str) or len(url) > 3500 or re.search(r"[\s\\\x00-\x1f]", url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return url if parts.scheme == "https" and re.fullmatch(r"(?:[a-z0-9-]{1,63}\.)+[a-z]{2,63}", host) and not (
            host.endswith((".localhost", ".local", ".internal", ".invalid"))
            or parts.username is not None or parts.password is not None or parts.port not in (None, 443)) else None
    except ValueError:
        return None


def _direct_listing(url):
    """Keep the publisher's attribution, rejecting unusable and transactional links."""
    if not https_url(url):
        return None
    path = unquote(urlsplit(url).path)
    if (not path.strip("/") or re.search(r"[\x00-\x1f\\]|(?:^|/)\.{1,2}(?:/|$)", path)
            or re.match(r"^/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:checkout[s]?|buy|cart|account|redirect|search|password)(?:/|$)", path, re.I)
            or path.rstrip("/").lower().endswith(("/products", "/collections"))):
        return None
    return url


def _shop_item_url(product, variant, seller, identity):
    """A returned product URL is usable only if it identifies the exact variant."""
    url = variant.get("url")
    origin = seller.get("url") if isinstance(seller, dict) else None
    if isinstance(url, str) and url.startswith("/") and not url.startswith("//") and https_url(origin):
        url = urljoin(origin, url)
    if not url and identity and _direct_listing(product.get("url")) and https_url(origin):
        candidate = product["url"]
        if parse_qs(urlsplit(candidate).query).get("variant") == [identity[1]]:
            url = candidate
    if not _direct_listing(url):
        return None
    host = urlsplit(url).hostname
    # Development storefronts publish test SKUs, including placeholder
    # prices whose links point to an entirely different product.
    if host.partition(".")[0] in {"beta","staging","sandbox","demo","test"}:
        return None
    if https_url(origin):
        seller_host = urlsplit(origin).hostname.removeprefix("www.")
        if host.removeprefix("www.") != seller_host and host != seller.get("domain"):
            return None
        # A seller can publish a product-level URL and an exact variant GID.
        # Preserve attribution while binding the option to the publisher's ID.
        if identity and storefront_product_path(urlsplit(url).path):
            return bind_storefront_variant(url, identity[1])
    return url


def offer(title, amount, url, currency, *, divisor=1, **metadata):
    url = _direct_listing(url)
    if currency != "USD" or not url or not isinstance(title, str) or not title.strip():
        return None
    try:
        value = Decimal(str(amount)) / Decimal(str(divisor))
        if not value.is_finite() or value <= 0 or value > Decimal("1000000000"):
            return None
    except (InvalidOperation, ArithmeticError, ValueError):
        return None
    return {"title": unescape(title.strip())[:500], "price": float(value), "currency": currency, "url": url,
            **{k: v for k, v in metadata.items() if isinstance(v, str) and v.strip()}}


def records(document, field, *, empty=False):
    rows = document.get(field)
    if rows is None and empty:
        return []
    if not isinstance(rows, list):
        raise SourceError("The marketplace did not return its listing collection.")
    return [row for row in rows if isinstance(row, dict)]


def _objects(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _shop_delivery(variant, item_cents, postal_code, *, service_filter=None, method_name="search_catalog"):
    """One retail variant to the requested ZIP. Pickup and free-shipping targets aren't rates."""
    fulfillment = variant.get("fulfillment")
    if not postal_code or not isinstance(fulfillment, dict):
        return {}
    prices = []
    methods = fulfillment.get("methods")
    if not isinstance(methods, list):
        return {}
    for index, method in enumerate(methods):
        if not isinstance(method, dict) or method.get("type") != "shipping":
            continue
        availability = method.get("availability")
        if (not isinstance(availability, dict) or availability.get("available") is not True
                or not isinstance(method.get("options"), list)):
            continue
        for position, option in enumerate(method["options"]):
            if not isinstance(option, dict) or option.get("available", True) is not True:
                continue
            total = option.get("total")
            if (not isinstance(total, dict) or total.get("currency") != "USD"
                    or type(total.get("amount")) is not int or not 0 <= total["amount"] <= 10**11):
                continue
            if total["amount"] == 0 and "free_threshold" in option:
                threshold = option["free_threshold"]
                if (not isinstance(threshold, dict) or threshold.get("currency") != "USD"
                        or type(threshold.get("amount")) is not int or not 0 <= threshold["amount"] <= item_cents):
                    continue
            name = option.get("title")
            # Never truncate a restriction off the end of a service name.
            label = name.strip() if isinstance(name, str) and len(name) <= 240 else ""
            if not service_filter or service_filter(label):
                prices.append((total["amount"], label, index, position))
    if not prices:
        return {}
    cents, service, index, position = min(prices)
    variant_id = re.fullmatch(r"gid://shopify/ProductVariant/([1-9]\d{0,19})", str(variant.get("id")))
    identity = f"variant {variant_id[1]}" if variant_id else "linked variant"
    locator = f"Shopify {method_name} · {identity} · fulfillment.methods[{index}].options[{position}].total"
    return {"shippingEstimate": cents / 100, "shippingService": service, "shippingPostalCode": postal_code,
            "priceWithShipping": (item_cents + cents) / 100, "shippingLocator": locator}


def _description_units(query, variant):
    """Use explicit counts of the requested item, never inventory, ratings or usage claims."""
    description = variant.get("description")
    text = description.get("plain") if isinstance(description, dict) else None
    if not isinstance(text, str) or len(text) > 14000:
        return None
    # Only plural product nouns qualify. "12 hours", "5 colors" and "10 uses" are not piece counts.
    words = re.findall(r"\b[a-z]{3,}s\b", query.lower())
    if not words or words[-1] in {"packs", "units", "pieces", "counts", "pcs", "sets"}:
        return None
    text = " ".join(unescape(re.sub(r"<[^>]{0,500}>", " ", text)).split())
    noun = re.escape(words[-1])
    unit = r"(?:full[- ]si[sz]ed? |individually wrapped )?" + noun
    if re.search(r"\b\d+\s*(?:x|×|/|-|–|to|or)\s*\d+\s*" + unit + r"\b"
                 r"|\b\d+[- ]?(?:packs?|boxes|sets?|cartons?)\b", text, re.I):
        return None
    explicit = re.findall(r"\b(?:includes?|contains?|comes with|pack of|box of|set of)\s+([1-9]\d{0,4})\s+"
                          + unit + r"\b|\b([1-9]\d{0,4})\s+" + unit
                          + r"\s+(?:per|in each|in every) (?:pack|box|set)\b", text, re.I)
    counts = set(re.findall(r"\b([1-9]\d{0,4})\s+" + unit + r"\b", text, re.I))
    return int(counts.pop()) if explicit and len(counts) == 1 else None


_OUNCES = re.compile(r"\b(\d+(?:\.\d+)?)\s*(?:fl\.?\s*)?oz\b", re.I)


def _shop_rows(query, products, postal_code, *, category_check=False, recheck=False):
    for product in products:
        for variant in _objects(product.get("variants")):
            price = variant.get("price")
            availability = variant.get("availability", {})
            if (not isinstance(price, dict) or type(price.get("amount")) is not int
                    or not isinstance(availability, dict) or availability.get("available", True) is not True
                    or variant.get("condition", ["new"]) not in (["new"], "new")):
                continue
            base = product.get("title", "")
            detail = variant.get("title", "")
            if not isinstance(base, str) or not isinstance(detail, str):
                continue
            title = base if not detail or detail == "Default Title" or detail == base else (
                detail if base.casefold() in detail.casefold() else base + " · " + detail)
            options = _objects(variant.get("options"))
            labels = [opt["label"] for opt in options
                      if isinstance(opt.get("label"), str) and 0 < len(opt["label"]) <= 150 and opt["label"] != "Default Title"]
            variant_text = ", ".join(labels)
            extra = [label for label in labels if not re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", title, re.I)]
            if extra:
                title += " · " + ", ".join(extra)
            seller = variant.get("seller")
            description = variant.get("description")
            if restricted_catalog_price(title, description):
                continue
            if uncertain_new_condition(title,seller.get("name") if isinstance(seller,dict) else "",
                                       description.get("plain") if isinstance(description,dict) else description):
                continue
            identity = re.fullmatch(r"gid://shopify/ProductVariant/([1-9]\d{0,19})", str(variant.get("id")))
            link = _shop_item_url(product, variant, seller, identity)
            brand = variant.get("brand") or product.get("brand")
            row = offer(title, price["amount"], link, price.get("currency"), divisor=100,
                        gtin=variant.get("gtin"), brand=brand.get("name") if isinstance(brand, dict) else brand,
                        mpn=variant.get("mpn"), sku=variant.get("sku"),
                        condition="new" if variant.get("condition") in (["new"], "new") else None,
                        variant=variant_text or detail, seller=seller.get("name") if isinstance(seller, dict) else None)
            if not row:
                continue
            url = urlsplit(row["url"])
            if deal_listing(url.hostname):
                row["priceBasis"] = "deal-reference"
            variant_ids = parse_qs(url.query, keep_blank_values=True).get("variant", [])
            if variant_ids and (len(variant_ids) != 1 or not re.fullmatch(r"[1-9]\d{0,19}", variant_ids[0])
                                or identity and variant_ids[0] != identity[1]):
                continue
            selected = variant_text or detail
            if identity and variant_ids and selected and selected not in (base, "Default Title"):
                # This option is bound to the same variant as the direct link.
                row["selectedOption"] = selected.strip()[:300]
                # A size mentioned among several in the family title still needs
                # to appear beside the selected color in the displayed offer.
                sizes = set(_OUNCES.findall(base))
                chosen = set(_OUNCES.findall(row["selectedOption"]))
                if len(sizes) > 1 and len(chosen) == 1 and chosen <= sizes:
                    suffix = row["title"].partition(" · ")[2]
                    if not _OUNCES.search(suffix):
                        row["title"] += (", " if suffix else " · ") + chosen.pop() + "oz"
            row["listingId"] = "shopify:" + url.hostname + ":" + (
                identity[1] if identity else variant_ids[0] if variant_ids else url.path.rstrip("/"))
            if category_check:
                from store_location import category_evidence
                description = variant.get("description")
                if isinstance(description,dict) and isinstance(description.get("plain"),str):
                    visible = " ".join(unescape(re.sub(r"<[^>]{0,500}>"," ",description["plain"][:14000])).split())
                    alias = category_evidence(row,base,visible)
                    if alias:
                        row["categoryEvidence"] = alias
            counts = set()
            for opt in options:
                if str(opt.get("name","")).casefold() not in {"pack size","piece count","unit count","pack quantity"}:
                    continue
                label = str(opt.get("label","")).strip()
                if label.casefold() == "single":
                    counts.add(1)
                elif match := re.fullmatch(r"([1-9]\d{0,4})(?:\s*[- ]?\s*(?:count|pcs?|pieces?|units?|pack))?",label,re.I):
                    counts.add(int(match[1]))
            if len(counts) > 1:
                continue
            if len(counts) == 1:
                row["quantity"] = counts.pop()
            elif not counts and (units := _description_units(query, variant)):
                row["quantity"] = units
            if recheck:
                if not identity or availability.get("available") is not True or row.get("condition") != "new":
                    continue
                from china_stores import _duty_service
                row["variantId"] = identity[1]
                row.update(_shop_delivery(variant, price["amount"], postal_code, method_name="lookup_catalog"))
                paid = _shop_delivery(variant, price["amount"], postal_code, service_filter=_duty_service,
                                      method_name="lookup_catalog")
                if paid:
                    row["dutyOption"] = paid
            elif availability.get("available") is True:
                row.update(_shop_delivery(variant, price["amount"], postal_code))
            yield row


def _price_confirmation(message, limit):
    if not limit or not isinstance(message,dict) or message.get("type")!="info" or message.get("code")!="price_filter_applied":
        return False
    data = message.get("data") or {}
    return (isinstance(data,dict) and data.get("request_currency")=="USD"
            and data.get("conversion")=={"max":"native_usd"}
            and data.get("applied_usd")=={"max":limit/100})


def _catalog_request(method_name, catalog, deadline):
    params = {"name": method_name, "arguments": {"catalog": catalog}}
    client = os.getenv("SHOPIFY_CATALOG_CLIENT_ID", "").strip()
    secret = os.getenv("SHOPIFY_CATALOG_CLIENT_SECRET", "").strip()
    if client and secret:
        token = oauth_token("shopify", "https://api.shopify.com/auth/access_token", client, secret, deadline)
        url = "https://catalog.shopify.com/api/ucp/mcp"
        headers = {"Authorization": "Bearer " + token}
        params["arguments"]["meta"] = {"ucp-agent": {"profile": AGENT_PROFILE}}
    else:
        # Shop MCP searches the same global catalog and supplies its own UCP profile.
        url = "https://mcp.shop.com/"
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": SHOP_PROTOCOL,
                   "Mcp-Method": "tools/call", "Mcp-Name": method_name}
        params["_meta"] = {"io.modelcontextprotocol/protocolVersion": SHOP_PROTOCOL,
                           "io.modelcontextprotocol/clientInfo": {"name": "AI/SSISTLY", "version": "1.0"},
                           "io.modelcontextprotocol/clientCapabilities": {}}
    return url, headers, params


def lookup_cn_variants(ids, postal_code, deadline):
    """Check the exact catalog variants again for a China-origin option to the same ZIP."""
    if (not re.fullmatch(r"[0-9]{5}", str(postal_code)) or not ids or time.monotonic() >= deadline
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}):
        return []
    gids = ["gid://shopify/ProductVariant/" + v for v in dict.fromkeys(ids)
            if isinstance(v,str) and re.fullmatch("[1-9][0-9]{0,19}", v)][:24]
    if not gids:
        return []
    catalog = {"ids":gids, "context":{"address_country":"US", "postal_code":postal_code, "currency":"USD"},
               "filters":{"available":True, "condition":["new"], "ships_from":[{"country":"CN"}],
                          "ships_to":{"country":"US","postal_code":postal_code}}}
    url, headers, params = _catalog_request("lookup_catalog", catalog, deadline)
    doc = request_json(url, deadline, headers=headers,
                       body={"jsonrpc":"2.0","id":1,"method":"tools/call","params":params})
    result = doc.get("result") or {}
    report = result.get("structuredContent") or {}
    if doc.get("error") or result.get("isError") or (report.get("ucp") or {}).get("status") == "error":
        return []
    # A per-ID no-match is expected when the seller does not publish a China
    # route. A filter warning makes the entire origin claim unsuitable.
    remaining = set(gids)
    for message in report.get("messages") or []:
        if (not isinstance(message,dict) or message.get("type")!="info" or message.get("code")!="not_found"
                or message.get("content") not in remaining):
            return []
        remaining.remove(message["content"])
    checked = now()
    return [dict(row, checkedAt=checked) for row in _shop_rows("",records(report,"products"),postal_code,recheck=True)
            if "gid://shopify/ProductVariant/" + row["variantId"] in remaining and row.get("shippingLocator")]


def _page_cap(message):
    # A smaller page still honors price, destination and origin. Never
    # suppress a notice concerning one of those filters.
    return (isinstance(message, dict) and message.get("type") == "info" and
            message.get("code") == "pagination_limit_clamped" and message.get("path") == "$.pagination.limit")


def shopify(query, deadline, *, postal_code=PORTLAND_ZIP, pages=2, shops=(), dispatch_cn=False, max_cents=None):
    authorized = all(os.getenv(key, "").strip() for key in ("SHOPIFY_CATALOG_CLIENT_ID","SHOPIFY_CATALOG_CLIENT_SECRET"))
    catalog = {"query": query, "context": {"address_country": "US", "currency": "USD"},
               "filters": {"condition": ["new"], "available": True}, "pagination": {"limit": 24 if authorized else 10}}
    if shops:
        catalog["filters"]["shops"] = list(shops)
    if dispatch_cn:
        catalog["filters"]["ships_from"] = [{"country": "CN"}]
    if max_cents is not None:
        catalog["filters"]["price"] = {"max":max_cents}
    if postal_code and re.fullmatch(r"[0-9]{5}", str(postal_code)):
        catalog["filters"]["ships_to"] = {"country": "US", "postal_code": str(postal_code)}
    else:
        postal_code = None
    url, headers, params = _catalog_request("search_catalog", catalog, deadline)
    # Global Catalog returns ranked samples. Follow one opaque cursor within the same lookup deadline.
    for page in range(1, pages + 1):
        doc = request_json(url, deadline, headers=headers,
                           body={"jsonrpc": "2.0", "id": page, "method": "tools/call", "params": params})
        result = doc.get("result") or {}
        report = result.get("structuredContent") or {}
        if doc.get("error") or result.get("isError") or (report.get("ucp") or {}).get("status") == "error":
            raise SourceError("Shopify did not complete the catalog search.")
        warnings = [message for message in report.get("messages") or []
                    if not _page_cap(message) and not _price_confirmation(message,max_cents)]
        if (shops or dispatch_cn or max_cents is not None) and warnings:
            # A warning can mean the catalog ignored a constraint.
            return
        hosts = {domain.removeprefix("www.") for domain in shops}
        for row in _shop_rows(query, records(report, "products"), postal_code if not warnings else None,
                              category_check=bool(shops)):
            if max_cents is not None and round(row["price"]*100)>max_cents:
                continue
            if not hosts or (urlsplit(row["url"]).hostname or "").removeprefix("www.") in hosts:
                yield row
        paging = report.get("pagination")
        cursor = paging.get("cursor") if isinstance(paging, dict) else None
        if (not isinstance(cursor, str) or not 1 <= len(cursor) <= 4096 or paging.get("has_next_page") is not True
                or time.monotonic() + 1 >= deadline):
            break
        params = {**params, "arguments": {**params["arguments"], "catalog": {
            **catalog, "pagination": {**catalog["pagination"], "cursor": cursor}}}}


def amazon(query, deadline):
    client, secret, tag = (os.environ[key].strip() for key in REQUIRED_KEYS["amazon"])
    token = oauth_token("amazon", "https://api.amazon.com/auth/o2/token", client, secret, deadline, "creatorsapi::default")
    doc = request_json("https://creatorsapi.amazon/catalog/v1/searchItems", deadline,
                       headers={"Authorization": "Bearer " + token, "x-marketplace": "www.amazon.com"},
                       body={"keywords": query, "partnerTag": tag, "marketplace": "www.amazon.com",
                             "currencyOfPreference": "USD", "condition": "Any", "resources": [
                                 "itemInfo.title", "itemInfo.byLineInfo", "itemInfo.externalIds",
                                 "offersV2.listings.price", "offersV2.listings.availability", "offersV2.listings.condition",
                                 "offersV2.listings.dealDetails", "offersV2.listings.merchantInfo"]})
    if not doc.get("searchResult") and doc.get("errors") and all(
            isinstance(error, dict) and error.get("code") == "NoResults" for error in doc["errors"]):
        return
    collection = doc.get("searchResult") or {}
    for item in records(collection, "items", empty=collection.get("totalResultCount") == 0):
        link = _direct_listing(item.get("detailPageURL"))
        if not link or urlsplit(link).hostname not in {"amazon.com", "www.amazon.com"}:
            continue
        identifier = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})(?:/|$)", urlsplit(link).path)
        if not identifier or item.get("asin", identifier[1]) != identifier[1]:
            continue
        info = item.get("itemInfo") or {}
        title = (info.get("title") or {}).get("displayValue")
        brand = ((info.get("byLineInfo") or {}).get("brand") or {}).get("displayValue")
        upcs = ((info.get("externalIds") or {}).get("upcs") or {}).get("displayValues") or []
        featured = {}
        for listing in records(item.get("offersV2") or {}, "listings", empty=True):
            condition = str((listing.get("condition") or {}).get("value", "")).lower()
            if (listing.get("violatesMAP") or (listing.get("availability") or {}).get("type") == "OUT_OF_STOCK"
                    or condition not in {"new", "used"}
                    or (listing.get("dealDetails") or {}).get("accessType") in {"PRIME_EXCLUSIVE", "PRIME_EARLY_ACCESS"}):
                continue
            money = (listing.get("price") or {}).get("money") or {}
            row = offer(title, money.get("amount"), link, money.get("currency"), listingId=identifier[1],
                        seller=(listing.get("merchantInfo") or {}).get("name"), brand=brand, variant=item.get("asin"),
                        gtin=upcs[0] if len(upcs) == 1 else None)
            if row and (condition not in featured or row["price"] < featured[condition]["price"]):
                featured[condition] = row
        if "new" in featured:
            row = featured["new"]
            if "used" in featured:
                row["usedPrice"] = featured["used"]["price"]
            yield row


def ebay(query, deadline):
    params = {"q": query, "limit": 50,
              "filter": "buyingOptions:{FIXED_PRICE},conditions:{NEW},deliveryCountry:US"}
    _, doc = ebay_auto.browse_record("item_summary/search?" + urlencode(params), deadline=deadline)
    stamp = ebay_listings.instant(now())
    for item in records(doc, "itemSummaries", empty=doc.get("total") == 0):
        options = ebay_auto.array(item.get("buyingOptions"))
        end = ebay_listings.instant(item.get("itemEndDate"))
        url = ebay_listings.capture_url(str(item.get("itemWebUrl")))
        if (not url or item.get("itemGroupType") or "AUCTION" in options or "FIXED_PRICE" not in options
                or item.get("conditionId", "1000") != "1000" or item.get("itemEndDate") and (not end or end <= stamp)):
            continue
        money = item.get("price") or {}
        yield offer(item.get("title"), money.get("value"), url[1], money.get("currency"),
                    seller=(item.get("seller") or {}).get("username"))


def walmart(query, deadline):
    consumer, version, pem_path = (os.environ[key].strip() for key in REQUIRED_KEYS["walmart"])
    stamp = str(time.time_ns() // 1_000_000)
    payload = (consumer + "\n" + stamp + "\n" + version + "\n").encode()
    try:
        # The key remains in its server-side PEM file, never an argument or response.
        signature = subprocess.run(["openssl", "dgst", "-sha256", "-sign", pem_path], input=payload,
                                   capture_output=True, check=True, timeout=max(.01, deadline-time.monotonic())).stdout
    except (OSError, subprocess.SubprocessError):
        raise SourceError("Walmart request signing failed. Check OpenSSL and the registered PEM key file.") from None
    headers = {"WM_CONSUMER.ID": consumer, "WM_SEC.KEY_VERSION": version, "WM_CONSUMER.INTIMESTAMP": stamp,
               "WM_SEC.AUTH_SIGNATURE": base64.b64encode(signature).decode("ascii")}
    params = {"query": query, "numItems": 25, "responseGroup": "full"}
    doc = request_json("https://developer.api.walmart.com/api-proxy/service/affil/product/v2/search?" +
                       urlencode(params), deadline, headers=headers)
    for item in records(doc, "items", empty=doc.get("totalResults") == 0):
        if str(item.get("stock", "")).strip().casefold() in {"not available", "out of stock", "unavailable", "sold out"}:
            continue
        # The US affiliate feed identifies offers by Walmart item ID; its productUrl can be a tracking redirect.
        item_id = str(item.get("itemId", ""))
        if re.fullmatch(r"[1-9]\d{1,18}", item_id):
            yield offer(item.get("name"), item.get("salePrice"), "https://www.walmart.com/ip/" + item_id,
                        item.get("currency", "USD"), gtin=item.get("upc"), brand=item.get("brandName"),
                        mpn=item.get("modelNumber"), seller=item.get("sellerName"))


def etsy(query, deadline):
    key, secret = (os.environ[key].strip() for key in REQUIRED_KEYS["etsy"])
    params = {"keywords": query, "limit": 50, "buyer_country": "US", "currency": "USD", "sort_on": "score"}
    doc = request_json("https://openapi.etsy.com/v3/application/listings/active?" + urlencode(params),
                       deadline, headers={"x-api-key": key + ":" + secret})
    for item in records(doc, "results"):
        if (item.get("state") != "active" or item.get("listing_type") in {"download", "both"}
                or item.get("has_variations") or item.get("quantity") == 0):
            continue  # A listing's minimum variation price does not identify the variant it buys.
        link = _direct_listing(item.get("url"))
        if not link or urlsplit(link).hostname not in {"etsy.com", "www.etsy.com"}:
            continue
        identifier = re.search(r"/listing/([1-9]\d{0,19})(?:/|$)", urlsplit(link).path)
        if not identifier or str(item.get("listing_id", identifier[1])) != identifier[1]:
            continue
        money = item.get("converted_price") or item.get("price") or {}
        if type(money.get("divisor")) is int and money["divisor"] > 0:
            yield offer(item.get("title"), money.get("amount"), link, money.get("currency_code"),
                        divisor=money["divisor"], listingId=identifier[1])


ADAPTERS = {"shopify": shopify, "amazon": amazon, "ebay": ebay, "walmart": walmart, "etsy": etsy}


def _collect(source, offers):
    """Retain the valid prefix on a transient API failure, without retrying blocked pages."""
    listings = {}
    conflicts = set()
    try:
        for row in offers:
            if not row:
                continue
            identity = row.get("listingId") or row["url"]
            existing = listings.get(identity)
            if source == "shopify" and existing and existing["price"] != row["price"]:
                conflicts.add(identity)
                del listings[identity]
            if identity not in conflicts and (existing is None or row["price"] < existing["price"]):
                listings[identity] = row
    except (SourceError, OSError, http.client.HTTPException, KeyError, TypeError, ValueError, AttributeError, RecursionError):
        if not listings:
            raise
        return list(listings.values()), conflicts, True
    return list(listings.values()), conflicts, False


def lower_catalog_prices(raw, query, postal_code, deadline):
    """A relevance-ranked page is not a minimum. Ask for cheaper exact
    matches using the original query, destination, condition and deadline."""
    from itertools import chain
    from product_prices import matches
    if (raw.get("source") != "shopify" or raw.get("status") != "results" or raw.get("partial")
            or raw.get("reason","").startswith(("Partial sample","Conflicting prices"))):
        return raw
    if raw.get("catalogScope") == "US-market":
        postal_code = None
    rows = raw["rows"]
    matched = [r for r in rows if matches(query, r["title"], r)]
    for _ in range(2):
        if not matched or time.monotonic()+1.25 >= deadline:
            break
        ceiling = min(round(r["price"]*100) for r in matched)-1
        if ceiling < 1:
            break
        # Preserve the original pages if the optional lookup times out or
        # the store denies access. A repeated variant with different amounts
        # is a conflict, never a second seller or a bargain.
        extra = shopify(query, deadline, postal_code=postal_code, pages=1, max_cents=ceiling)
        combined, conflicts, partial = _collect("shopify", chain(rows, extra))
        if conflicts or partial:
            return {**raw, "rows":combined, "status":"results" if combined else "no match", "partial":True,
                    "reason":("Conflicting prices for the same variant were excluded from this sample." if conflicts
                              else "Partial sample. The lower-price search was interrupted.")}
        cheaper = [r for r in combined if round(r["price"]*100)<=ceiling and matches(query,r["title"],r)]
        if not cheaper:
            break
        rows = [*rows, *cheaper]
        matched = cheaper
        raw = {**raw, "rows":rows, "checkedAt":now()}
    return raw


def search_competitor(source, query, *, timeout=8.0, postal_code=PORTLAND_ZIP):
    """Return an isolated outcome. Unknown or unpublished prices never become zero."""
    def result(status, reason, rows=None):
        return {"source": source, "status": status, "reason": reason, "rows": rows or [],
                "searchUrl": competitor_search_url(source, query), "checkedAt": now()}

    if source == "tiktok":
        return result("blocked", "TikTok Shop opens its own search and may redirect to your local storefront.")
    connected = (ebay_auto.configured() if source == "ebay" else
                 all(os.getenv(key, "").strip() for key in REQUIRED_KEYS.get(source, ())))
    if not connected:
        return result("key missing", "Live pricing requires a marketplace connection. You can open the product search directly.")
    if source in ANALYTICS_TERMS and os.getenv(source.upper() + "_ANALYTICS_APPROVED", "").lower() != "true":
        scope = "analyzing and comparing featured offers" if source == "amazon" else "price analytics"
        return result("blocked", "This provider requires written approval for " + scope + ": " + ANALYTICS_TERMS[source])
    deadline = time.monotonic() + timeout
    try:
        kwargs = {"postal_code": postal_code} if source == "shopify" else {}
        rows, conflicts, partial = _collect(source, ADAPTERS[source](query, deadline, **kwargs))
        if partial:
            return result("results", "Partial sample. The source stopped responding or returned incomplete data.", rows)
        if conflicts:
            return result("results" if rows else "no match",
                          "Conflicting prices for the same variant were excluded from this sample.", rows)
        if source == "shopify" and postal_code and re.fullmatch(r"[0-9]{5}", str(postal_code)):
            from product_prices import matches

            # A destination filter can hide otherwise relevant merchant prices. Keep the
            # original product query and condition, relax only shipping, never a site block.
            if not any(matches(query, row["title"], row) for row in rows) and time.monotonic() + 1 < deadline:
                us_rows, conflicts, partial = _collect(source, shopify(query, deadline, postal_code=None, pages=1))
                rows = [row for row in us_rows if matches(query, row["title"], row)]
                if rows:
                    return {**result("results", "US catalog asking prices. Delivery to the requested ZIP was not established.", rows),
                            "catalogScope": "US-market", "partial": partial or bool(conflicts)}
                return result("no match", "No matching product and pack in either the ZIP or US catalog sample.")
        if rows:
            return result("results", "Current US-market USD asking prices in the returned sample.", rows)
        return result("no match", "The API returned no eligible USD listing with an identifiable price.")
    except (SourceError, OSError, http.client.HTTPException, KeyError, TypeError, ValueError, AttributeError, RecursionError) as error:
        if isinstance(error, SourceHTTPError):
            status = "blocked" if error.status in (401, 403, 429, 451) else "error"
            return result(status, f"The official API returned HTTP {error.status}.")
        if isinstance(error, (OSError, http.client.HTTPException)):
            return result("error", "The official API could not be reached within the lookup deadline.")
        return result("error", str(error) if isinstance(error, SourceError) else "The API returned an unreadable listing record.")

"""Public index discovery only. No marketplace page reads or financial records."""
from collections import OrderedDict
from concurrent.futures import Future, TimeoutError as FutureTimeout
from html import unescape
import http.client
import os
import re
import threading
import time
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

from sources import SourceError, discover, now


SITES = {
    # Domain plus path keyword for the precise pass, direct path for the
    # broader retry. Some providers ignore a leading site:path expression.
    "amazon": ("amazon.com", "dp", "www.amazon.com/dp/"),
    "ebay": ("ebay.com", "itm", "ebay.com/itm/"),
    "tiktok": ("tiktok.com", "pdp", "shop.tiktok.com/us/pdp/"),
    "etsy": ("etsy.com", "listing", "etsy.com/listing/"),
    "shopify": ("shop.app", "products", "shop.app/products/"),
}
_FIELDS = {
    "amazon": {"m", "smid", "seller", "offeringID.1", "offerListingID", "condition", "th", "psc"},
    "ebay": {"var", "seller"},
    "tiktok": {"sku_id", "skuId", "shop_id", "shopId", "seller_id", "sellerId"},
    "etsy": {"variation0", "variation1", "seller"},
    "shopify": {"variant", "variantId"},
}
_CACHE = OrderedDict()
_ACTIVE = {}
_LOCK = threading.Lock()
_SLOTS = threading.BoundedSemaphore(15)
_PRECISE = threading.BoundedSemaphore(2)


def listing_url(key, url):
    """Keep exact public product links with their selected option and seller IDs."""
    if (key not in SITES or not isinstance(url, str) or len(url) > 2300
            or not url.startswith("https://") or re.search(r"[\s\\\x00-\x1f\x7f]", url)):
        return ""
    try:
        parsed = urlsplit(url)
        host, path = parsed.netloc.lower(), parsed.path.rstrip("/")
        args = parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=80)
    except ValueError:
        return ""
    if (not re.fullmatch(r"[a-z0-9.-]+", host) or
            re.search(r"[\x00-\x1f\\?#]|(?:^|/)\.{1,2}(?:/|$)", unquote(path)) or
            re.search(r"%2f", path, re.I)):
        return ""
    if key == "amazon":
        item = re.fullmatch(r"/(?:[^/]+/)?(?:dp|gp/product|gp/aw/d)/([a-zA-Z0-9]{10})(?:/ref=[^/]+)?", path)
        if host not in {"amazon.com", "www.amazon.com"} or not item:
            return ""
        page = "https://www.amazon.com/dp/" + item[1].upper()
    elif key == "ebay":
        item = re.fullmatch(r"/itm/(?:[^/]+/)?([1-9][0-9]{8,14})", path)
        if host not in {"ebay.com", "www.ebay.com"} or not item:
            return ""
        page = "https://www.ebay.com/itm/" + item[1]
    elif key == "etsy":
        item = re.fullmatch(r"/listing/([1-9][0-9]{4,16})(?:/[^/]+)?", path)
        if host not in {"etsy.com", "www.etsy.com"} or not item:
            return ""
        page = "https://www.etsy.com/listing/" + item[1]
    elif key == "tiktok":
        prefix = {"shop.tiktok.com":"/us/pdp/", "www.tiktok.com":"/shop/pdp/",
                  "tiktok.com":"/shop/pdp/"}.get(host)
        if not prefix or not re.fullmatch(prefix + r"(?:[\w%.-]+/)?[1-9][0-9]{12,21}", path):
            return ""
        page = "https://" + host + path
    else:
        if host == "shop.app":
            if not re.fullmatch(r"/products/[1-9][0-9]{4,19}(?:/[\w%.-]+)?", path):
                return ""
        elif (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,61}[a-z0-9]\.myshopify\.com", host)
              or not re.fullmatch(r"/products/[\w%.-]+", path)):
            return ""
        page = "https://" + host + path
    selected = {}
    for field, value in args:
        if field not in _FIELDS[key]:
            continue
        if field in selected:
            return ""
        if field in {"offeringID.1", "offerListingID"}:
            valid = re.fullmatch(r"[a-zA-Z0-9+/=._~-]{1,512}", value)
        elif field in {"m", "smid", "seller", "condition"}:
            valid = re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}", value)
        elif field in {"th", "psc"}:
            valid = value in {"0", "1"}
        else:
            valid = re.fullmatch(r"[1-9][0-9]{0,21}", value)
        if not valid:
            return ""
        selected[field] = value
    for aliases in (("smid","seller","m"), ("shopId","shop_id"), ("sellerId","seller_id"),
                    ("skuId","sku_id"), ("variant","variantId"), ("offeringID.1","offerListingID")):
        if len({selected[f] for f in aliases if f in selected}) > 1:
            return ""
    return page + ("?" + urlencode(sorted(selected.items())) if selected else "")


def _title(value):
    if not isinstance(value, str):
        return ""
    title = re.sub(r"<[^>]*>", " ", unescape(value[:500]))
    title = re.sub(r"^(?:amazon\.com|ebay|etsy|tiktok shop|shop)\s*:\s*", "", title, flags=re.I)
    title = re.sub(r"\s*[-–—|]\s*(?:amazon|ebay|etsy|tiktok|shop\.app|shop)\b.*$", "", title, flags=re.I)
    # A search result is a navigation aid. Discard any index text that might
    # otherwise look like a sale, a price or a manufacturer endorsement.
    title = re.split(r"(?:\b(?:USD|CNY|EUR|GBP|PHP|RMB|MOQ|US\s*\$)|[$€£¥₱]|"
                     r"\b\d[\d,.]*\s*(?:[km]?\+?\s+sold|%\s*off)|\bfree shipping\b|"
                     r"\b(?:verified|factory direct|manufacturer direct)\b)", title, maxsplit=1, flags=re.I)[0]
    return " ".join(title.split()).strip(" -–—|·")[:230]


def _result(status, reason, links=()):
    return {"status":status, "reason":reason, "checkedAt":now(), "links":list(links)}


def _fetch(key, name, deadline):
    from product_prices import matches

    language = "zh-CN" if re.search(r"[\u3400-\u9fff]", name) else "en-US"
    pages = {}
    completed = False
    interrupted = False
    site, segment, path = SITES[key]
    for precise,query in ((True,f'site:{site} "{name}" inurl:{segment}'), (False,f"{name} site:{path}")):
        if pages or time.monotonic() >= deadline:
            break
        if precise and not _PRECISE.acquire(timeout=max(0, deadline-time.monotonic()-.8)):
            interrupted = True
            continue
        try:
            records = discover(query, language, limit=15, include_titles=True,
                               marketplace_index="yandex" if precise else "bing,yahoo",
                               accept=lambda url: listing_url(key, url),
                               until=min(deadline, time.monotonic()+2.8))
        except (SourceError, OSError, ValueError, http.client.HTTPException):
            interrupted = True
            continue
        finally:
            if precise:
                _PRECISE.release()
        completed = completed or time.monotonic() < deadline
        for record in records:
            if not isinstance(record, dict) or not (url := listing_url(key, record.get("url"))):
                continue
            title = _title(record.get("title"))
            # A seller explicitly ruling out Chinese origin cannot be a lead
            # for this route. Silence about origin is never proof of origin.
            if re.search(r"\b(?:not\s+(?:made|manufactured)\s+in\s+china|non[- ]chinese\s+origin)\b",title,re.I):
                continue
            if re.search(r"\b(?:for parts only|empty packaging|opened dried|empty box only)\b",title,re.I):
                continue
            if title and not title.startswith("https://") and matches(name, title):
                pages.setdefault(url, {"url":url, "title":title})
            if len(pages) == 3:
                break
    if pages:
        return _result("links", "Public index matches only. Seller, factory, price and MOQ are unconfirmed.", pages.values())
    if completed and not interrupted:
        return _result("no match", "No matching product link appeared in the public index sample.")
    if time.monotonic() >= deadline:
        return _result("timeout", "The public link search ran out of time.")
    return _result("error", "The public link index did not respond.")


def discover_market(key, name, deadline, refresh=False):
    """Find navigable links within an absolute monotonic deadline. No API keys required."""
    from evidence_prices import catalog_phrase

    if os.getenv("AISSISTLY_OFFLINE","").lower() in {"true","1","yes"}:
        return _result("offline", "Live link discovery is disabled.")
    if (key not in SITES or not isinstance(name,str) or not catalog_phrase(name,max_chars=125,max_words=16)
            or re.search(r"\b(?:auth|token|passcode|phone number|tracking number|invoice|login|zip code)\b",name,re.I)):
        return _result("skipped", "Link search requires a public product name.")
    cache_key = (key, name.casefold())
    with _LOCK:
        if not refresh and (hit := _CACHE.get(cache_key)) and time.monotonic() < hit[0]:
            return hit[1]
        pending = _ACTIVE.get(cache_key)
        if not pending:
            if deadline <= time.monotonic() or not _SLOTS.acquire(timeout=0):
                return _result("timeout", "No time or capacity remained for this public index search.")
            _ACTIVE[cache_key] = request = Future()
    if pending:
        try:
            return pending.result(timeout=max(0,deadline-time.monotonic()))
        except FutureTimeout:
            return _result("timeout", "The shared public link search is still running.")
    try:
        result = _fetch(key, name, deadline)
    except Exception:
        result = _result("error", "The public link search could not complete.")
    finally:
        _SLOTS.release()
    request.set_result(result)
    with _LOCK:
        _ACTIVE.pop(cache_key, None)
        if result["status"] in ("links", "no match"):
            _CACHE[cache_key] = (time.monotonic() + (300 if result["links"] else 30), result)
            _CACHE.move_to_end(cache_key)
            while len(_CACHE)>256:
                _CACHE.popitem(last=False)
    return result

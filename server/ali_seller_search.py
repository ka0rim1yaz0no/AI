"""One on-demand AliExpress comparison search per shopper request.

Uses the assistant REST interface at https://onefindme.com/openapi.json.
Never crawl results, follow affiliate links, or infer SKU or checkout terms.
"""
from collections import deque
from copy import deepcopy
from concurrent.futures import Future, TimeoutError as FutureTimeout
from hashlib import sha256
import http.client
import json
import math
import os
import re
import threading
import time
from urllib.parse import quote

from affiliate_price_search import RESTRICTED_PRICE
from ali_dip_catalog import _PRIVATE
from ali_public_catalog import _delay
from evidence_prices import catalog_phrase
from marketplace_directory import record_restriction
from sources import SourceError, SourceHTTPError, now, read_public


_API = "https://onefindme.com/api/search"
_LOCK = threading.Lock()
_PENDING = {}
_WINDOW = deque()
_PAUSE = 0.
_UNSAFE = re.compile(
    r"(?<!\d)\.|\.(?!\d)|[_#/]|(?<!\w)\d{5,}(?!\w)|"
    r"\b(?:what|when|can|would|does|do|it|how|who|why|where|is|are|will|should|you|"
    r"want|give|need|search|check|tell|send|buy|cheap|lowest|best|deal|offer|tax|"
    r"shipping|delivery|to|from|near|at|usd|cny|apt|suite|po box|street|road|lane|"
    r"blvd|avenue|unit|contact|recipient|name|tel|mail|key|pin|passcode)\b|"
    r"邮箱|电话|邮编|寄到|帮我|运费|多少钱|收件人", re.I)
_REFERRAL = re.compile(r"https://s\.click\.aliexpress\.com/e/[A-Za-z0-9_-]{4,80}")


def _text(value, limit):
    if isinstance(value,str):
        value=value.strip().strip("\ufeff").strip()
    if (isinstance(value, str) and 2 <= len(value) <= limit and value.isprintable()
            and not re.search(r"[<>@]|https?:|www\.|\ufffd", value, re.I)):
        return " ".join(value.split())
    return ""


def _candidates(data, label, checked=None):
    if isinstance(data, (str,bytes)):
        data = json.loads(data)
    if (not isinstance(data, dict) or data.get("country") != "US" or data.get("currency") != "USD"
            or data.get("query") != label or not isinstance(data.get("results"), list)
            or len(data["results"]) > 20):
        return []
    checked = checked or now()
    by_id = {}
    for row in data["results"]:
        if not isinstance(row, dict) or row.get("currency") != "USD":
            continue
        key, price = row.get("product_id"), row.get("price")
        title, store = _text(row.get("title"), 400), _text(row.get("store"), 100)
        if (not isinstance(key, str) or not re.fullmatch(r"3256[0-9]{12}", key)
                or type(price) not in (int, float) or not 0 < price < 10_000_000
                or round(price, 2) != price or not title or not store or RESTRICTED_PRICE.search(title)):
            continue
        # A second, conflicting card is not a reason to choose the lower one.
        if key in by_id:
            prev = by_id[key]
            if prev and (prev["price"], prev["title"], prev["store"]) != (price, title, store):
                by_id[key] = None
            continue
        item = {"listingId": key, "url": f"https://www.aliexpress.us/item/{key}.html",
                "store": store, "title": title, "price": price, "currency": "USD",
                "sourceMethod": "OneFindMe", "checkedAt": checked, "comparisonOnly": True}
        orders=row.get("orders")
        rating=row.get("rating")
        if type(orders) is int and 0<orders<=10**9:
            item["reportedOrders"]=orders
        if type(rating) in (int,float) and 0<rating<=5:
            item["reportedRating"]=rating
        referral = row.get("url")
        if isinstance(referral, str) and _REFERRAL.fullmatch(referral):
            item["referralUrl"] = referral
        by_id[key] = item
    return [item for item in by_id.values() if item]


def search_alternatives(term, deadline, refresh=False):
    return [ {k:v for k,v in r.items() if k not in ("reportedOrders","reportedRating")}
             for r in search_market(term,deadline).get("items",[]) ]


def safe_catalog_label(label):
    from product_prices import public_product_labels
    if label.casefold() in public_product_labels():
        return True
    if not catalog_phrase(label) or _PRIVATE.search(label):
        return False
    # A connector specification is not a shipping instruction. Check both
    # connector names before removing the separator for privacy checks.
    connector = r"(?:usb(?:[ -]?[abc])?|type[ -]?[abc]|hdmi|displayport|vga|dvi|ethernet|rj45|lightning|thunderbolt|dp|aux)"
    if re.fullmatch(connector+r" to "+connector+r" (?:cable|converter|adapter)s?",label,re.I):
        label = re.sub(r"\bto\b"," ",label,flags=re.I)
    return not _UNSAFE.search(label)


def search_market(term,deadline,*,ali_only=False):
    """Search a catalog label only. Refresh shares in-flight reads and obeys backoff."""
    global _PAUSE
    if (os.getenv("AISSISTLY_OFFLINE", "").strip().lower() in {"1", "yes", "true"}
            or not isinstance(term, str) or not 2<=len(term)<=125
            or type(deadline) not in (int, float) or not math.isfinite(deadline)):
        return {}
    label = " ".join(term.split())
    if not safe_catalog_label(label) or record_restriction(_API):
        return {}
    key = (sha256(label.casefold().encode()).digest(),ali_only)
    with _LOCK:
        start = time.monotonic()
        if start >= deadline or start < _PAUSE:
            return {}
        end = min(deadline, start + 9)
        pending = _PENDING.get(key)
        if not pending:
            while _WINDOW and _WINDOW[0] <= start - 60:
                _WINDOW.popleft()
            if len(_PENDING) >= 3 or len(_WINDOW) >= 12:
                return {}
            _WINDOW.append(start)
            _PENDING[key] = job = Future()
    if pending:
        try:
            return deepcopy(pending.result(timeout=max(0, end - time.monotonic())))
        except FutureTimeout:
            return {}
    rows = {}
    try:
        url = _API + "?query=" + quote(label, safe="") + "&country=US&language=en&max_results=20"
        final, body = read_public(url, redirects=0, json_data=True, until=end,
                                  limit=200_000, socket_timeout=9)
        if final == url and time.monotonic() < end:
            data=json.loads(body)
            if (isinstance(data,dict) and data.get("country")=="US" and data.get("currency")=="USD"
                    and data.get("query")==label):
                checked=now()
                rows["items"]=_candidates(data,label,checked)
                if not ali_only and data.get("ebay_results") and not record_restriction("https://www.ebay.com/"):
                    from retail_competitors import ebay_rows, ebay_family_rows
                    rows["ebay"]=ebay_rows(label,data,checked)
                    if not rows["ebay"]:
                        rows["similar"]=ebay_family_rows(label,data,checked)
    except SourceHTTPError as exc:
        if exc.status in {401, 403, 429, 451, 503}:
            with _LOCK:
                _PAUSE = max(_PAUSE, time.monotonic() + max(60, _delay(exc.retry_after)))
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, RecursionError):
        pass
    finally:
        with _LOCK:
            _PENDING.pop(key)
            job.set_result(rows)
    return deepcopy(rows)

"""AliExpress Annex 6 is a route directory, never a seller's duty receipt."""
from concurrent.futures import ThreadPoolExecutor
from html import unescape
import re
import threading
import time

from site_crawl import Robots, pace
from sources import SourceHTTPError, now, read_public


# Fixed public logistics contract only. No marketplace listings, cookies,
# customer input, addresses, API keys or redirects go to this reader.
ORIGIN = "https://cdn.contract.alibaba.com"
CONTRACT = ORIGIN + "/terms/b_platform_service_agreement/20240710161002714/20240710161002714.html"
CODE = re.compile(r"[A-Z][A-Z0-9]{1,30}(?:_[A-Z0-9]{1,30}){0,8}")
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ali-logistics")
_CACHE = None


def _words(fragment):
    return "".join(unescape(re.sub(r"<[^>]*>", "", fragment)).replace("\ufeff", "").split())


def us_routes(page):
    """Isolate the US duty cell from nearby country and example-rate tables."""
    page = re.sub(r"(?is)<!--.*?-->|<(script|style)\b[^>]*>.*?</\1>", "", page)
    headings = _words(page)
    if ("速卖通供应链综合服务协议" not in headings or
            "目的国税费代缴服务" not in headings or "附件六：《DDP服务说明》" not in headings):
        return frozenset()
    found = []
    for table in re.findall(r"(?is)<table\b[^>]*>(.*?)</table>", page):
        if "适用的项目线路" not in _words(table):
            continue
        rows = re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>", table)
        for row in rows:
            cols = [_words(cell) for cell in re.findall(r"(?is)<t[hd]\b[^>]*>(.*?)</t[hd]>", row)]
            if not cols or cols[0] != "美国":
                continue
            if len(cols) != 3 or cols[2] != "关税：目的国进口税金":
                return frozenset()
            # Fail closed on a changed layout, incomplete codes or a qualification.
            parts = re.findall(r"[：:]([A-Z0-9_]+)", cols[1])
            if (not parts or len(parts) != len(set(parts)) or len(parts) > 80
                    or not all(CODE.fullmatch(p) for p in parts)
                    or re.sub(r"[\u4e00-\u9fff\-－：:A-Z0-9_]", "", cols[1])
                    or len(parts) != len(re.findall(r"[：:]", cols[1]))
                    or not cols[1].endswith(parts[-1])):
                return frozenset()
            found.append(frozenset(parts))
    return found[0] if len(found) == 1 else frozenset()


def _fetch():
    deadline = time.monotonic() + 6
    try:
        _, body = read_public(ORIGIN + "/robots.txt", redirects=0, until=deadline, limit=128000)
        if not re.search(r"(?im)^\s*user-agent\s*:", body) or re.search(r"<html\b", body, re.I):
            return None
    except SourceHTTPError as exc:
        if exc.status not in (404, 410):
            raise
        body = ""
    rules = Robots(body)
    if not rules.allows(CONTRACT):
        return None
    pace(ORIGIN, rules.delay, deadline)
    final, page = read_public(CONTRACT, redirects=0, until=deadline, limit=1_500_000)
    codes = us_routes(page) if final == CONTRACT else None
    return (codes, now()) if codes else None


def start():
    """One concurrent lookup for every product, shared across customers."""
    global _CACHE
    with _LOCK:
        if _CACHE:
            started, task = _CACHE
            if not task.done():
                return task
            success = not task.cancelled() and not task.exception() and task.result()
            if time.monotonic() - started < (10800 if success else 900):
                return task
        task = _POOL.submit(_fetch)
        _CACHE = time.monotonic(), task
        return task


def current_codes():
    """Use the in-flight public policy read for prioritization without blocking."""
    with _LOCK:
        if not _CACHE or time.monotonic()-_CACHE[0] >= 10800:
            return frozenset()
        task = _CACHE[1]
    if not task.done() or task.cancelled() or task.exception():
        return frozenset()
    return (task.result() or (frozenset(),))[0]


def search_priority(row, codes):
    """Allocate evidence reads. Never use this order as a delivered-price ranking."""
    if row.get("dutyExcluded") or row.get("dutyConflict"):
        return 3
    if row.get("_postedRates") or (row.get("dutyIncluded") and row.get("dutyBasis")):
        return 0
    if row.get("shippingCode") in codes and row.get("shippingCountry") == "US":
        return 1
    return 2


def attach(supplier, task):
    if not task:
        return
    try:
        policy = task.result(timeout=.15)
    except Exception:
        # This optional reference must never interrupt a product comparison.
        return
    if not policy:
        return
    codes, checked = policy
    for row in supplier.get("liveOptions", ()):
        review = row.get("dutyReview")
        code = row.get("shippingCode")
        if (not review or not code or not CODE.fullmatch(code) or row.get("shippingCountry") != "US"
                or row.get("shipsFrom") != "China" or row.get("newShopper") is not False
                or row.get("sourceMethod") != "Omkar" or review.get("sku") != row.get("sku")
                or not review.get("service") or review["service"] != row.get("shippingMethod")
                or review.get("price") != row.get("price") or review.get("status") != "unknown"):
            continue
        review["routePolicy"] = {"code": code, "listed": code in codes, "checkedAt": checked,
                                 "recordUrl": CONTRACT}

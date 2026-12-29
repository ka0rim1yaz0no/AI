"""Discover public AliExpress IDs through DipScout's English search form.

The search page is noindex,follow. Follow the product links only, never
publish snippets or use card prices as evidence. The caller must open each
API record, validate the product again and attribute its pageUrl.
"""
from collections import OrderedDict, deque
from concurrent.futures import Future, TimeoutError as FutureTimeout
from hashlib import sha256
import http.client
import math
import os
import re
import threading
import time
from urllib.parse import quote

from affiliate_price_search import RESTRICTED_PRICE
from ali_public_catalog import _delay
from evidence_prices import catalog_phrase
from marketplace_directory import record_restriction
from site_crawl import Robots, ShopPage, WALL, pace
from sources import SourceError, SourceHTTPError, read_public


BASE = "https://dipscout.com"
POLICY = BASE + "/robots.txt"
ITEM = re.compile(r"/product/[a-z0-9-]{1,300}-i([1-9]\d{7,21})", re.ASCII)
_LOCK = threading.Lock()
_WINDOW = deque()
_PAUSE = 0.
_CACHE = OrderedDict()
_PENDING = {}
_PRIVATE = re.compile(
    r"\b(?:address|zip(?![ -]?(?:ties?|locks?|bags?|pouches?|fasteners?|tops?|folders?|hoodies?|up)\b)"
    r"|postal|invoice|payment|password|token|tracking|budget|client|phone number|"
    r"find|show|cheapest|compare|please|i|we|ours|their|me|this|that|margin|delivered|destination)\b"
    r"|\b\d{1,6}\s+[\w -]{1,40}\s+(?:street|road|drive|avenue|st|rd|ave|dr)\b"
    r"|\bhttps?[:/]|www\.|\.(?:com|net|org)\b", re.I)
_OPTIONS = re.compile(r"\b\d+(?:\s*[/~]\s*\d+)+\s*(?:pcs?|pieces?|sets?|packs?|ct|counts?)\b", re.I)


class _Cards(ShopPage):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.field = self.card = None

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if self.hidden:
            return
        classes = set((dict(attrs).get("class") or "").split())
        if tag == "a":
            self.field = self.card = None
            if ({"card", "ali"} <= classes and self.link and len(self.rows) < 80
                    and (item := ITEM.fullmatch(self.link["url"]))):
                self.card = {"id":item[1], "path":item[0], "title":"", "price":""}
        elif self.card and tag=="p" and "title" in classes:
            self.field = "title"
        elif self.card and tag=="span" and "price" in classes:
            self.field = "price"

    def handle_data(self, data):
        super().handle_data(data)
        if not self.hidden and self.card and self.field:
            self.card[self.field] = (self.card[self.field] + data)[:512]

    def handle_endtag(self, tag):
        if not self.hidden:
            if tag == "a" and self.card:
                self.rows.append(self.card)
                self.card = self.field = None
            elif tag in ("p", "span"):
                self.field = None
        super().handle_endtag(tag)


def _ids(query, body, rules):
    from product_prices import catalog_index, matches, product_tokens
    page = _Cards()
    page.feed(body)
    page.close()
    if page.password or WALL.search(page.title) or page.robots & {"none", "nofollow"}:
        return ()
    hints = {}
    wanted = product_tokens(query)
    categories = catalog_index()
    for row in page.rows:
        title = " ".join(row["title"].split())
        if (not title or len(title)>400 or RESTRICTED_PRICE.search(title) or _OPTIONS.search(title)
                or not matches(query, title) or not rules.allows(BASE + row["path"])
                or not rules.allows(BASE+"/api/v1/products/"+row["id"])):
            continue
        # A long list of competing product nouns before the requested product
        # is a poor substitute for a matching catalog title.
        words = title.lower().split()
        first = next((i for i,word in enumerate(words) if product_tokens(word) & wanted), 0)
        if first >= 7 and any(word in categories and len(word)>4 for word in words[:first]):
            continue
        hint = re.fullmatch(r"\$([0-9]{1,8}(?:\.\d{1,2})?)", row["price"].strip())
        hints.setdefault(row["id"], float(hint[1]) if hint else math.inf)
    return tuple(sorted(hints, key=hints.get)[:5])


def _read(url, deadline, rules=None):
    global _PAUSE
    if (record_restriction(url) or url != POLICY and (not rules or not rules.allows(url))):
        return None
    pace(BASE, rules.delay if rules else .2, deadline)
    # Reserve at most 15 requests in addition to the 30/min API limit in
    # ali_reference_prices. DipScout permits 60/min total per IP.
    with _LOCK:
        now = time.monotonic()
        while _WINDOW and _WINDOW[0] <= now-60:
            _WINDOW.popleft()
        if now >= deadline or now < _PAUSE or len(_WINDOW) >= 15:
            return None
        _WINDOW.append(now)
    try:
        final, body = read_public(url, redirects=0, until=deadline,
                                  limit=64_000 if url==POLICY else 800_000, socket_timeout=3)
    except SourceHTTPError as exc:
        if exc.status in {401,403,429,451,503}:
            with _LOCK:
                _PAUSE = max(_PAUSE, time.monotonic() + max(60, _delay(exc.retry_after)))
        return None
    if final != url or WALL.search(body[:2000]):
        return None
    if url == POLICY:
        if not re.search(r"(?im)^\s*user-agent\s*:",body) or "<html" in body.lower():
            return None
        return Robots(body)
    return body


def _cached(key, load, deadline, refresh=False):
    with _LOCK:
        if not refresh and (saved := _CACHE.get(key)) and saved[0] > time.monotonic():
            return saved[1]
        pending = _PENDING.get(key)
        if not pending:
            _PENDING[key] = job = Future()
    if pending:
        try:
            return pending.result(timeout=max(0, deadline-time.monotonic()))
        except FutureTimeout:
            return None
    value = None
    try:
        value = load()
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, RecursionError):
        pass
    finally:
        with _LOCK:
            ttl = 900 if key == POLICY and value else 300 if value else 20
            _CACHE[key] = time.monotonic()+ttl, value
            _CACHE.move_to_end(key)
            while len(_CACHE)>128:
                _CACHE.popitem(last=False)
            _PENDING.pop(key)
            job.set_result(value)
    return value


def search_catalog(term, deadline, refresh=False):
    """Return up to five IDs; no prices or user prompts are cached."""
    if (not isinstance(term, str) or not catalog_phrase(term) or _PRIVATE.search(term)
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"yes","true","1"}
            or not math.isfinite(deadline) or time.monotonic() >= deadline):
        return []
    from product_prices import MODEL_CODE, PACK
    end = min(time.monotonic()+4.5,deadline)
    rules = _cached(POLICY, lambda: _read(POLICY, end), end)
    if not rules:
        return []
    short = PACK.sub(" ",term).strip()
    if MODEL_CODE.search(short):
        short = re.sub(r"\s+(?:kit|bundle|set)$","",short,flags=re.I).strip()
    for label in dict.fromkeys([term,short]):
        if time.monotonic() >= end or not catalog_phrase(label):
            break
        url = BASE + "/search?q=" + quote(label,safe="")
        def find():
            body = _read(url,end,rules)
            return _ids(term,body,rules) if body else None
        key = sha256((term+"\n"+label).casefold().encode()).digest()
        ids = _cached(key, find, end, refresh)
        if ids is None or ids:
            return list(ids or ())
    return []

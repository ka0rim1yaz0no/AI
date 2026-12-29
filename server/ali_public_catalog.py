"""Supplemental AliExpress tracker references. Never a live seller or checkout quote."""
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import http.client
import os
import re
import threading
import time

from affiliate_price_search import RESTRICTED_PRICE
from marketplace_directory import record_restriction
from site_crawl import Robots, ShopPage, WALL, pace
from site_products import Markup
from sources import SourceError, SourceHTTPError, now, read_public


_HOME = "https://kubabu.com"
_ROBOTS = _HOME + "/robots.txt"
_MAP = _HOME + "/sitemap-item.xml"
_ITEM = re.compile(r"https://kubabu\.com/item/([1-9][0-9]{7,21})/([a-z0-9][a-z0-9-]{0,200})/")
_ENTRY = re.compile(r"<url>\s*<loc>([^<]{1,300})</loc>\s*<lastmod>([0-9-]{10})</lastmod>\s*</url>")
_PARTS = re.compile(r"\b(?:keycaps?|fidgets?|testers?|keychains?|replacement|spares?|addons?|"
                    r"accessories|barebones?|switches|decals?|stickers?|spare parts?)\b", re.I)
_ERRORS = (SourceError, OSError, ValueError, http.client.HTTPException, RecursionError, LookupError)
# Share the index and coalesce identical page reads. Distinct questions
# interleave at page boundaries, with one origin-wide pacing schedule.
_LOCK = threading.Lock()
_INDEX = None
_READERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="kubabu")
_PAGE_LOCK = threading.RLock()
_PENDING = {}
_PAGES = OrderedDict()
_RESUME = 0.0


def _delay(value):
    if re.fullmatch(r"\d{1,9}", str(value)):
        return int(value)
    if isinstance(value,str) and len(value)<100:
        try:
            return (parsedate_to_datetime(value)-datetime.now(timezone.utc)).total_seconds()
        except (ValueError,TypeError,OverflowError):
            pass
    return 900


def _read(url, deadline, limit, rules=None):
    global _RESUME
    if (url not in (_ROBOTS, _MAP) and not _ITEM.fullmatch(url) or record_restriction(url)
            or url != _ROBOTS and (not rules or not rules.allows(url))):
        raise SourceError("Disallowed public catalog path.")
    pace(_HOME, rules.delay if rules else .2, deadline)
    if time.monotonic() < _RESUME:
        raise SourceError("Tracker requested a pause.")
    try:
        final, body = read_public(url, redirects=0, limit=limit, until=deadline)
    except SourceHTTPError as exc:
        if exc.status in {401,403,429,451,503}:
            with _PAGE_LOCK:
                _RESUME = max(_RESUME, time.monotonic() + max(300, _delay(exc.retry_after)))
        raise
    if final != url or WALL.search(body[:2000]):
        _RESUME = time.monotonic() + 900
        raise SourceError("Tracker access could not be confirmed.")
    return body


def _index(deadline):
    global _INDEX
    if _INDEX and _INDEX[0] > time.monotonic():
        return _INDEX[1:]
    policy = _read(_ROBOTS, deadline, 128_000)
    if not re.search(r"^\s*user-agent\s*:",policy,re.I|re.M) or re.search(r"<html\b",policy,re.I):
        raise SourceError("Tracker crawling rules could not be verified.")
    rules = Robots(policy)
    if _MAP not in rules.sitemaps:
        raise SourceError("Tracker no longer publishes its item sitemap.")
    body = _read(_MAP, deadline, 8_000_000, rules)
    # Only the publisher's flat list of canonical, individually dated URLs.
    # Don't resolve XML entities, crawl nested maps, or follow affiliate redirects.
    if "<!" in body or "<urlset" not in body[:500] or not body.rstrip().endswith("</urlset>"):
        raise SourceError("Expected a complete public item sitemap.")
    items = {}
    for match in _ENTRY.finditer(body):
        url, stamp = match.groups()
        parts = _ITEM.fullmatch(url)
        if not parts:
            continue
        try:
            modified = date.fromisoformat(stamp)
        except ValueError:
            continue
        item = (parts[1],url,parts[2],modified)
        if items.setdefault(parts[1],item) != item:
            items[parts[1]] = None
        if len(items)>50_000:
            raise SourceError("Tracker sitemap exceeds its record budget.")
    _INDEX = (time.monotonic()+3600, rules, tuple(i for i in items.values() if i))
    return _INDEX[1:]


def _match(query, title):
    from product_prices import matches, words
    parts = words(" ".join(_PARTS.findall(title)))
    # The shared keyboard matcher distinguishes installed keys from spare parts.
    if "keyboard" in words(query):
        parts -= {"keycap", "switch"}
    if parts and not parts <= words(query):
        return False
    return matches(query,title)


def _candidates(query, items, today, deadline):
    from product_prices import PACK, product_tokens
    words = product_tokens(PACK.sub(" ", query))
    if not words:
        return []
    # Cheap prefilter before evaluating the shared full product matcher.
    needle = max(words - {"kit", "set"} or words, key=lambda word: (len(word), word))
    needle = (needle[:-1] if needle.endswith("y") else needle)[:5]
    codes = [re.compile(r"\b(" + m[1] + r") (" + m[2] + r")\b") for term in words
             if (m := re.fullmatch(r"([a-z]{1,10})([0-9]{2,}[a-z0-9]*)", term))]
    candidates = []
    for index,item in enumerate(items):
        if index % 256 == 0 and time.monotonic()>=deadline:
            break
        _,url,slug,modified = item
        if not 0 <= (today-modified).days <= 14 or needle not in slug.replace("-", ""):
            continue
        label = slug.replace("-", " ")
        # Restore only requested model codes. A dash before a measurement
        # in the slug is a word separator, not a model suffix.
        for code in codes:
            label = code.sub(r"\1-\2", label)
        if _match(query,label):
            candidates.append(item)
            if len(candidates) >= 40:
                break
    return sorted(candidates,key=lambda item:(-item[3].toordinal(),len(item[2]),item[1]))


class _ListingMarkup(Markup):
    """Isolate quick facts from other products in comparison tables."""
    def __init__(self):
        super().__init__()
        self.facts = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag=="table":
            self.current = len(self.specs)
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag=="table" and self.current is not None:
            section = self.specs[self.current:]
            if any(k=="sold on" and v=="AliExpress" for k,v,_ in section) and any(k=="price" for k,_,_ in section):
                self.facts = section
            self.current=None

    def activity(self):
        data={}
        counts=[v for k,v,_ in self.facts if k=="orders"]
        ratings=[v.removeprefix("★").strip() for k,v,_ in self.facts if k=="rating"]
        if len(counts)==1 and re.fullmatch(r"(?:0|[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2})",counts[0]):
            data["reportedOrders"]=int(counts[0].replace(",",""))
        if len(ratings)==1 and re.fullmatch(r"(?:[1-4](?:\.\d{1,2})?|5(?:\.0{1,2})?)",ratings[0]):
            data["reportedRating"]=float(ratings[0])
        return data


def _parse(body, url):
    page = _ListingMarkup()
    page.feed(body)
    page.close()
    products = [obj for obj,_ in page.roots if isinstance(obj,dict) and obj.get("@type")=="Product"]
    if len(products)!=1 or [href for href,_ in page.canonical]!=[url]:
        return None
    product = products[0]
    title, offer = product.get("name"), product.get("offers")
    if (not isinstance(title,str) or not 1<=len(title)<=300 or RESTRICTED_PRICE.search(title)
            or product.get("url")!=url or [h for h,_ in page.headings["h1"]]!=[title]
            or not isinstance(offer,dict) or offer.get("@type")!="Offer" or offer.get("priceCurrency")!="USD"
            or offer.get("availability")!="https://schema.org/InStock"
            or any(offer.get(field) for field in ("priceValidUntil","validFrom","validThrough","discountCode",
                                                  "validForMemberTier","eligibleQuantity","couponCode"))):
        return None
    # The primary offer and the visible Quick facts must describe the same price.
    # No amounts from comparison tiles, snippets or strike-through list prices.
    amount = str(offer.get("price"))
    if not re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?",amount) or Decimal(amount)<=0:
        return None
    prices = {s for key,s,_ in page.specs if key=="price"}
    if ([s for key,s,_ in page.specs if key=="sold on"]!=["AliExpress"] or not prices
            or any(not re.fullmatch(r"\$\d{1,8}(?:\.\d{1,2})?",s) or Decimal(s[1:])!=Decimal(amount)
                   for s in prices)):
        return None
    return title,float(amount),now(),page.activity()


def _read_listing(url, rules, deadline):
    """Use related-item prices for scheduling only. Every result needs its own page."""
    body = _read(url, min(deadline, time.monotonic()+3.5), 450_000, rules)
    page = ShopPage()
    page.feed(body)
    page.close()
    if page.password or page.robots & {"noindex", "none"}:
        return None, {}
    parsed = _parse(body, url)
    hints = {}
    if parsed and "nofollow" not in page.robots:
        for link in page.links:
            target = _HOME + link["url"]
            if not _ITEM.fullmatch(target):
                continue
            amounts = re.findall(r"\$([0-9]{1,8}(?:\.[0-9]{1,2})?)(?![\d.,])", link["text"])
            if len(amounts) == 1 and float(amounts[0]) > 0:
                hints[target] = float(amounts[0])
    return parsed, hints


def _complete(url, modified, job):
    with _PAGE_LOCK:
        _PENDING.pop(url, None)
        if job.cancelled() or job.exception():
            return
        observed = time.monotonic()
        parsed, hints = job.result()
        _PAGES[url] = (observed + (600 if parsed else 60), modified, parsed, hints, observed)
        _PAGES.move_to_end(url)
        while len(_PAGES)>256:
            _PAGES.popitem(last=False)


def _records(candidates, rules, deadline, refresh_after):
    remaining = {item[1]:item for item in candidates if rules.allows(item[1])}
    pending, hints = {}, {}
    opened = 0
    while remaining or pending:
        # Include all fresh hits, even when requests for other pages time out.
        ready = []
        with _PAGE_LOCK:
            for url, item in list(remaining.items()):
                cached = _PAGES.get(url)
                if cached and cached[0]>time.monotonic() and cached[1]==item[3] and cached[4]>refresh_after:
                    hints.update(cached[3])
                    ready.append((remaining.pop(url), cached[2]))
            opened += len(ready)
            while (remaining and len(pending)<2 and opened<12
                   and _RESUME <= time.monotonic() < deadline):
                url = min(remaining, key=lambda u: hints.get(u,float("inf")))
                job = _PENDING.get(url)
                if job is None:
                    if len(_PENDING) >= 8:
                        break
                    job = _READERS.submit(_read_listing, url, rules, deadline)
                    _PENDING[url] = job
                    job.add_done_callback(lambda f,u=url,m=remaining[url][3]: _complete(u,m,f))
                pending[job] = remaining.pop(url)
                opened += 1
        for item, parsed in ready:
            if parsed:
                yield item, parsed
        if not pending:
            break
        done, _ = wait(pending, timeout=max(0,deadline-time.monotonic()), return_when=FIRST_COMPLETED)
        if not done:
            break
        for job in done:
            item = pending.pop(job)
            if job.cancelled() or job.exception():
                continue
            parsed, prices = job.result()
            hints.update(prices)
            if parsed:
                yield item, parsed


def search_catalog(query, deadline, refresh=False):
    """Return up to five USD price references. pageDate is sitemap lastmod only.

    The AliExpress item URL is a numeric-ID lead. Only referenceUrl was opened.
    No shipping, availability, seller identity or duty can be inferred from it.
    """
    global _RESUME
    if (not isinstance(query,str) or not 1<=len(query.strip())<=180 or
            os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}):
        return []
    start = time.monotonic()
    # Leave time for the parent collector to merge completed records.
    deadline = min(deadline-.15,start+9)
    if not _LOCK.acquire(timeout=max(0,deadline-time.monotonic())):
        return []
    results = []
    try:
        if not _RESUME <= time.monotonic() < deadline:
            return []
        try:
            rules,items = _index(deadline)
        except _ERRORS:
            _RESUME = max(_RESUME,time.monotonic()+60)
            return []
    finally:
        _LOCK.release()
    today = datetime.now(timezone.utc).date()
    candidates = _candidates(query, items, today, deadline)
    for (identifier,url,_,modified),parsed in _records(candidates,rules,deadline,start if refresh else 0):
        title,price,checked,activity=parsed
        if not _match(query,title):
            continue
        results.append({"title":title,"listingId":identifier,"price":price,"currency":"USD",
                        "url":f"https://www.aliexpress.com/item/{identifier}.html",
                        "referenceUrl":url,"sourceMethod":"Kubabu","checkedAt":checked,
                        "pageDate":modified.isoformat(), **activity})
    return sorted(results,key=lambda row:(row["price"],row["listingId"]))[:5]

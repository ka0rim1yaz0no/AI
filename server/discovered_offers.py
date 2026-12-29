"""Find independent merchant pages. Index results supply leads, never prices."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from copy import deepcopy
import http.client
import os
import re
import threading
import time
from urllib.parse import unquote, urlsplit

from evidence_prices import catalog_phrase, merchant_url
from manufacturer_search import direct_product_url
from site_crawl import normalize, scan_site, viable
from site_products import amount_key, boundary
from sources import SourceError, discover, now


_READERS = ThreadPoolExecutor(max_workers=6, thread_name_prefix="public-merchant")
_SLOTS = threading.BoundedSemaphore(3)
_LOCK = threading.Lock()
_CACHE = OrderedDict()
_ACTIVE = {}
_BACKOFF = OrderedDict()
_ERRORS = (SourceError, OSError, ValueError, http.client.HTTPException, LookupError, TypeError, RecursionError)
_PRIVATE = re.compile(
    r"\b(?:i|me|we|you|ours|mine|password|address|e-?mail|phone number|payment|tracking|postcode|zip|"
    r"apartment|apt|receipt|invoice|account|login|private|token|credential|pin code|api key|serial number|"
    r"passcode|budget|margin|freight|shipping|ship to|what|where|when|who|how|please|find me|show me|"
    r"customer|delivery|recipient|send to|order number|credit card|social security|tax id|passport|client)\b|"
    r"\b\d{1,6}\s+.{1,35}\b(?:street|st|avenue|ave|road|rd|lane|ln|drive|dr|boulevard|blvd)\b|"
    r"\b\d{5}(?:-\d{4})?\b|(?:\d[ .()/-]*){7,}|(?:https?|www)\b|\w+\.[a-z]{2,}\b|"
    r"收货|电话|邮箱|密码|付款|用户|手机号码", re.I)
_NOT_STORE = re.compile(
    r"(?:^|\.)(?:google\.[a-z.]+|bing\.com|youtube\.com|facebook\.com|reddit\.com|pinterest\.[a-z.]+|"
    r"shop\.app|tiktok\.com|aliexpress\.[a-z.]+|alibaba\.[a-z.]+|pricearchive\.org|kubabu\.com)$", re.I)
_UNSAFE_PATH = re.compile(r"/(?:affiliates?|deals?|refer|redirect|go|out|coupon|compare|reviews?|"
                          r"forums?|search|article|compare-prices|rankings?|wishlist)(?:/|$)", re.I)


def _identity(query):
    from product_prices import safe_name
    name = safe_name(query)
    if (not name or not catalog_phrase(name) or _PRIVATE.search(name) or "_" in name
            or re.search(r"[A-Za-z0-9]{26,}", name)):
        return ""
    return name


def _url(value, query):
    # Independent public shop pages only. Do not open arbitrary query strings,
    # shared marketplace pages, tracking redirects, or restricted retailers.
    url = direct_product_url(value)
    if not url or not merchant_url(url, product_name=query):
        return ""
    parsed = urlsplit(url)
    if (_NOT_STORE.search(parsed.hostname) or _UNSAFE_PATH.search(unquote(parsed.path))
            or not viable(url,url,None) or parsed.query and not re.fullmatch(
                r"(?:variant|sku|pid|product_id)=[a-zA-Z0-9_-]{1,40}",parsed.query)):
        return ""
    return url


def _domain(url):
    return urlsplit(url).hostname.removeprefix("www.")


def _discover(query, deadline):
    from product_prices import matches
    language = "zh-CN" if re.search(r"[\u3400-\u9fff]",query) else "en-US"
    candidates = {}
    for suffix in ("inurl:products USD", "buy in stock USD"):
        if len(candidates)>=4 or time.monotonic()>=deadline:
            break
        try:
            found = discover(f"{query} {suffix}", language, limit=18, include_titles=True,
                             until=min(deadline,time.monotonic()+1.9), accept=lambda url:_url(url,query))
        except _ERRORS:
            continue
        for result in found:
            if not isinstance(result,dict) or not (url := _url(result.get("url"),query)):
                continue
            host = _domain(url)
            with _LOCK:
                if _BACKOFF.get(host,0)>time.monotonic():
                    continue
            title = result.get("title") or ""
            rank = (not matches(query,title),not matches(query,unquote(urlsplit(url).path).replace("-"," ")))
            if host not in candidates or rank<candidates[host][0]:
                candidates[host] = (rank,url)
    return [url for rank,url in sorted(candidates.values(),key=lambda pair:pair[0])[:4]]


def _same_product(url, original):
    """A declared variant may only refine the product page we actually opened."""
    target, page = urlsplit(normalize(url)),urlsplit(original)
    return (target.netloc==page.netloc and target.scheme=="https" and
            target.path.rstrip("/")==page.path.rstrip("/") and
            (not page.query or not target.query or page.query==target.query))


def _quote(query, page, parent, product, offer):
    from product_prices import matches
    url = page["url"]
    if (offer.get("type")!="Offer" or offer.get("recordUrl")!=url or offer.get("currency")!="USD"
            or offer.get("availabilityStatus")!="reported-available"
            or offer.get("validityStatus") not in ("unknown","within-window")
            or offer.get("conditionalPrice") is not False):
        return None
    price = amount_key(offer.get("price"))
    if not price or price>10**9 or price.normalize().as_tuple().exponent < -2:
        return None
    evidence = [r for r in offer["fields"] if r.get("field")=="price"]
    if (len(evidence)!=1 or not evidence[0].get("recordLocator") or evidence[0].get("status")!="sourced"
            or evidence[0].get("recordUrl")!=url or amount_key(evidence[0]["value"])!=price):
        return None
    target = offer.get("url") or product.get("url") or url
    target = _url(target,query)
    if not target or not _same_product(target,url):
        return None
    if product is not parent and not urlsplit(target).query:
        return None
    if product.get("url") and not _same_product(product["url"],target):
        return None
    sku = offer.get("sku") or product.get("sku")
    if sku and product.get("sku") and sku!=product["sku"]:
        return None
    title = product.get("name")
    if not title or title==sku or len(title)>400:
        return None
    brand = product.get("brand") or parent.get("brand")
    seller = offer.get("seller") or _domain(url)
    if not isinstance(seller,str) or len(seller)>150 or "://" in seller:
        return None
    row = {"title":title,"price":float(price),"currency":"USD","url":target,"seller":seller,
           "checkedAt":page["checkedAt"],"recordLocator":evidence[0]["recordLocator"],
           "sourceMethod":"Public product page","priceBasis":"Merchant asking price"}
    for key,value in (("brand",brand),("sku",sku),("quantity",offer.get("packQuantity"))):
        if value:
            row[key]=value
    for key in ("gtin","mpn"):
        values = {r["value"] for r in product["fields"] if r.get("field","").startswith(key)}
        if len(values)==1:
            row[key]=values.pop()
    if offer.get("expiresAt"):
        row["expiresAt"]=boundary(offer["expiresAt"],end=True).isoformat()
    if not matches(query,title,row):
        if not brand or brand.casefold() in title.casefold() or not matches(query,brand+" "+title,row):
            return None
        row["title"]=brand+" "+title
    return row


def _page_offer(query, page):
    url = page["url"]
    if (not _url(url,query) or not boundary(page.get("checkedAt")) or page.get("publicOfferPriceGated")
            or (page.get("storefrontMarket") or ["US"])[0]!="US"):
        return None
    primary = [p for p in page.get("products",[]) if p.get("evidenceKind")=="structured-product"
               and p.get("pageUrl")==url and all(not p.get(key) or _same_product(p[key],url)
                                                 for key in ("url","pageCanonicalUrl"))]
    if len(primary)!=1:
        return None
    parent = primary[0]
    rows = {}
    for product in parent["variants"] or [parent]:
        for offer in product["offers"]:
            row = _quote(query,page,parent,product,offer)
            if not row:
                continue
            previous = rows.setdefault(row["url"],row)
            if any(previous.get(key)!=row.get(key) for key in ("seller","price","sku","title")):
                return None
    return min(rows.values(),key=lambda row:(row["price"],row["url"]),default=None)


def _open(query,url,deadline,*,ali_references=None):
    remaining = deadline-time.monotonic()
    if remaining<.25:
        return None
    # The existing scanner enforces robots, origin, private-network and page
    # restrictions. One seed, no linked pages, no sitemap expansion.
    bodies = {}
    batch = scan_site(url, frontier=[url], max_pages=1, max_seconds=min(5,remaining), max_bytes=1_700_000,
                      on_page=lambda final, html: bodies.update({final:html}))
    if any(r.get("httpStatus") in (401,403,429,451) for r in batch.get("skipped",[])):
        with _LOCK:
            _BACKOFF[_domain(url)]=time.monotonic()+900
            if len(_BACKOFF)>512:
                _BACKOFF.popitem(last=False)
        return None
    pages = batch.get("pages",[])
    if len(pages)==1 and _same_product(pages[0]["url"],url):
        page = pages[0]
        body = bodies.get(page["url"])
        if (ali_references is not None and body and "aliexpress." in body.lower()
                and page.get("kind") == "product" and not page.get("publicOfferPriceGated")
                and _url(page["url"],query) and (page.get("storefrontMarket") or ["US"])[0] == "US"):
            # A product page may link another channel even when no direct
            # retail price is available. Use only that channel's own offer.
            from manufacturer_price_guides import INTERMEDIARY
            from manufacturer_public import _page_offers
            if not any(INTERMEDIARY.search(t) for t in page.get("passages",[])):
                refs = []
                try:
                    _page_offers(query,page["url"],body,page["checkedAt"],ali_references=refs)
                except (*_ERRORS, ArithmeticError):
                    pass
                else:
                    ali_references.extend(refs)
        return _page_offer(query,page)


def search_web(query, deadline, refresh=False, *, ali_references=None):
    """Read public USD offers and optionally collect independent AliExpress declarations."""
    if (os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes") or time.monotonic()>=deadline
            or not (name := _identity(query))):
        return []
    key = name.casefold()
    request = object()
    with _LOCK:
        cached = _CACHE.get(key)
        if not refresh and cached and cached[0]>time.monotonic():
            if ali_references is not None:
                ali_references.extend(deepcopy(cached[2]))
            return [dict(row) for row in cached[1] if not row.get("expiresAt") or
                    boundary(row["expiresAt"])>boundary(now())]
        if not _SLOTS.acquire(blocking=False):
            return []
        _CACHE.pop(key,None)
        _ACTIVE[key] = request
    try:
        deadline = min(deadline,time.monotonic()+8)
        urls = _discover(name,min(time.monotonic()+3,deadline-.4))
        jobs = {}
        for url in urls:
            refs = []
            jobs[_READERS.submit(_open,name,url,deadline,ali_references=refs)] = refs
        done,pending = wait(jobs,timeout=max(0,deadline-time.monotonic()))
        for job in pending:
            job.cancel()
        rows = [job.result() for job in done if not job.cancelled() and not job.exception() and job.result()]
        rows.sort(key=lambda row:(row["price"],row["url"]))
        # Never expose partially parsed records from an interrupted page.
        references = [ref for job, refs in jobs.items() if job in done and not job.cancelled()
                      and not job.exception() for ref in refs]
        with _LOCK:
            # A slower previous lookup must never revive a withdrawn price.
            if (rows or references) and _ACTIVE.get(key) is request:
                _CACHE[key]=(time.monotonic()+300,[dict(row) for row in rows],references)
                _CACHE.move_to_end(key)
                if len(_CACHE)>128:
                    _CACHE.popitem(last=False)
        if ali_references is not None:
            ali_references.extend(deepcopy(references))
        return rows
    finally:
        with _LOCK:
            if _ACTIVE.get(key) is request:
                _ACTIVE.pop(key)
        _SLOTS.release()

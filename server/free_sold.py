"""Public resale evidence. A category sample can never certify an individual sale."""
import http.client
import json
import os
import re
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
from urllib.parse import urlsplit

from cn_market_charts import ChartPage, only
from site_crawl import Robots, pace
from sources import SourceError, SourceHTTPError, discover, now, read_public
from ux_auction_export import US_STATES


DATASET = "https://nuvasupply.com/data/sold-price-medians.json"
METHODOLOGY = "https://nuvasupply.com/data/"
PUBLISHER = "Nuva Supply"
BENCHMARK = "category-sold-benchmark"
_lock = threading.Lock()
_cache = None
_retry_after = 0
_auctions = ThreadPoolExecutor(max_workers=2, thread_name_prefix="auction-evidence")
_specialists = ThreadPoolExecutor(max_workers=3, thread_name_prefix="specialist-sales")
_reader_lock = threading.Lock()
_readers = OrderedDict()
_lot_lock = threading.Lock()
_lots = OrderedDict()
_pause = 0
K_BID = "https://www.k-bid.com"
HIGH_BID = "auction-closed-high-bid"
# URLs are discovery leads only. Even known lots must be reopened and pass
# the same product, location, close, reserve, price and recency checks.
_leads = {
    "packing cubes": "/auction/67759/item/4000",
    "mechanical keyboard": "/auction/67673/item/2253",
    "ceramic mugs": "/auction/67545/item/159",
    "travel mug": "/auction/67448/item/4090",
    "soldering iron kit": "/auction/66958/item/242",
}
_errors = (ValueError, TypeError, ArithmeticError, RecursionError, OSError, http.client.HTTPException, SourceError)


def _dataset(deadline, refresh):
    """One CC BY dataset for all users. No search terms leave the app."""
    global _cache, _retry_after
    if not _lock.acquire(timeout=max(0, deadline - time.monotonic())):
        raise SourceError("The open sold-price dataset is still being checked.")
    try:
        clock = time.monotonic()
        if _cache and clock - _cache[0] < (60 if refresh else 10800):
            return _cache[1:]
        if clock < _retry_after:
            raise SourceError("The open sold-price dataset is temporarily offline.")
        _retry_after = clock + 120
        final, raw = read_public(DATASET, redirects=0, json_data=True, limit=1_500_000, until=deadline)
        data = json.loads(raw, parse_float=Decimal)
        if (final != DATASET or not isinstance(data, dict) or data.get("publisher") != PUBLISHER
                or data.get("name") != "eBay sold-price medians by product type"
                or data.get("license") != "CC BY 4.0" or data.get("url") != METHODOLOGY
                or not isinstance(data.get("rows"), list) or not data["rows"]):
            raise SourceError("The public sold-price dataset or reuse terms changed.")
        _cache = (clock, data["rows"], now())
        _retry_after = 0
        return _cache[1:]
    finally:
        _lock.release()


def _terms(text):
    def singular(word):
        if len(word) >= 5 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            return word[:-1]
        return word

    return tuple(singular(w) for w in re.findall(r"[^\W_]+", text.casefold()))


def _select(subject, rows):
    # No token overlap scores. A product type must be the complete request
    # or its multiword head noun, so "laptop stand" cannot price a "laptop".
    from product_prices import PACK
    terms = _terms(subject)
    candidates = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        fields = ("product_search", "label")
        if not all(isinstance(row.get(field), str) and 2 <= len(row[field]) <= 120 for field in fields):
            continue
        for field in fields:
            if PACK.fullmatch(row[field].strip()):
                continue  # A generic pack size by itself is never the product.
            key = _terms(row[field])
            if key and (terms == key or (len(key) >= 2 and terms[-len(key):] == key)):
                candidates.append(((terms == key, len(key), field == "product_search"), row))
    if not candidates:
        return None
    best = max(score for score, _ in candidates)
    matched = [row for score, row in candidates if score == best]
    if len(matched) != 1:
        raise SourceError("Multiple sold-result searches matched equally. Their prices were kept separate.")
    return matched[0]


def _unpacked_category(subject):
    """Only for display-only category medians. Never broaden listing or sale matching."""
    from product_prices import PACK, pack_size
    packs = list(PACK.finditer(subject))
    if len(packs) != 1 or not pack_size(subject, query=subject):
        return None
    pack = packs[0]
    before, after = subject[:pack.start()], subject[pack.end():].strip()
    if before.endswith("(") and after == ")":
        before = before[:-1]
    elif after:
        return None
    if not before.endswith((" ", ",")):
        return None
    category = before.rstrip(" ,")
    return category if len(_terms(category)) >= 2 else None


def _benchmark(subject, rows, checked, as_of):
    row = _select(subject, rows)
    broader = False
    if not row and (category := _unpacked_category(subject)):
        row = _select(category, rows)
        broader = True
    if not row:
        return None
    day = date.fromisoformat(row.get("read_date", ""))
    if not 0 <= (as_of - day).days < 90 or day > date.fromisoformat(checked[:10]):
        raise SourceError("The matching sold-price snapshot falls outside the last 90 days.")
    price = row.get("median_sold_price_usd")
    count = row.get("sold_listings")
    if (type(price) not in (int, Decimal) or not 0 < price <= 10000000
            or type(count) is not int or not 0 < count < 1_000_000_000):
        raise SourceError("The sold-price median or sold-listing count could not be confirmed.")
    price = Decimal(price)
    if price != price.quantize(Decimal("0.01")):
        raise SourceError("The sold-price median has unsupported precision.")
    search = row["product_search"]
    return {
        "label": ("eBay sold listings · broader category across pack sizes" if broader else
                  "eBay sold listings · product-type median"), "priceRole": BENCHMARK,
        **({"broaderCategory": True} if broader else {}),
        "comparisonOnly": True, "displayOnly": True, "useForCost": False, "status": "sourced",
        "sourceName": PUBLISHER, "source": DATASET, "recordUrl": DATASET,
        "recordLocator": f'rows · product_search = "{search}" · median_sold_price_usd and sold_listings',
        "methodologyUrl": METHODOLOGY, "variant": row["label"], "searchTerm": search,
        "market": "eBay · USD sold search", "marketplace": "ebay",
        "value": f"USD {price:,.2f}", "amount": f"{price:.2f}", "currency": "USD",
        "unit": "USD per listing, first-page median", "soldListings": count,
        "checkedAt": checked, "observationDate": day.isoformat(),
        "observationDateBasis": "Dataset read_date, not individual sale dates",
        "conditions": (("The broader category includes other pack sizes. " if broader else "") +
                       f'Nuva Supply read the first page of eBay sold results for “{search}” '
                       f'({count:,} listings across the whole search). Conditions and packs vary. '
                       "The count describes listings, not units. No individual transaction or buyer address is identified. "
                       "Couey, V. W., Nuva Supply, eBay sold-price medians by product type, CC BY 4.0."),
        "licenseUrl": "https://creativecommons.org/licenses/by/4.0/",
    }


def _lot_url(url):
    try:
        parts = urlsplit(url)
        path = parts.path.removeprefix("/index.php")
        if (parts.scheme == "https" and parts.netloc == "www.k-bid.com"
                and re.fullmatch(r"/auction/[1-9]\d{0,9}/item/[a-zA-Z0-9-]{1,20}", path)):
            return K_BID + path
    except (ValueError, TypeError):
        pass
    return None


def _closed_bid(body, url, name, day, checked):
    from product_prices import matches

    page = ChartPage(body).root
    auction, _, lot = url.rsplit("/", 3)[1:]
    links = [n.attrs.get("href") for n in page.elements("link") if n.attrs.get("rel") == "canonical"]
    if links != [url]:
        raise SourceError("The auction returned a different lot.")
    title, number = [n.text() for n in page.elements("span", "lot-title")]
    # A leading dollar value is the auctioneer's comparison price, never the high bid.
    title = re.sub(r"^\$[\d,.]+\s+", "", title)
    if (number != "Lot #" + lot or not 3 <= len(title) <= 300 or not matches(name, title)
            or re.search(r"\b(?:mixed lot|pallet|parts only|for parts|scrap|assorted|with other)\b", title, re.I)):
        raise SourceError("The listed lot or product does not match the request.")
    guid = only(page.elements("span", "lot-guid"), "item ID").text()
    item = re.fullmatch(r"Item: [a-z0-9]+-(\d+)", guid, re.I)
    if not item:
        raise SourceError("The auction item ID is missing.")
    key = "lot_k-bid_" + auction + "_" + item[1]
    nodes = {}
    for node in page.elements():
        if ident := node.attrs.get("id"):
            nodes.setdefault(ident, []).append(node)

    def field(ident):
        return only(nodes.get(ident, ()), ident).text()

    region = field("address-state")
    city = field("address-city")
    if region not in US_STATES or not city or len(city) > 80:
        raise SourceError("A U.S. auction location could not be confirmed.")
    if (field("lot_timer_" + key) != "Closed"
            or not re.fullmatch(r"High Bidder: #\d+", field("lot_current_high_bidder_detail_" + key))
            or field("lot_reserve_met_" + key).casefold() not in {"", "reserve has been met", "reserve met"}
            or re.search(r"seller approval|pending approval|cancelled|canceled|withdrawn|lot removed", page.text(), re.I)):
        raise SourceError("The auction did not confirm a closed lot with an eligible high bid.")
    local = re.sub(r" [ECMP][DS]T$", "", field("lot_scheduled_close"))
    closed = datetime.strptime(local, "%a, %b %d, %Y %I:%M%p").date()
    if not 0 <= (day - closed).days < 90 or closed > date.fromisoformat(checked[:10]):
        raise SourceError("The auction close is outside the last 90 days.")
    value = field("lot_current_bid_" + key).replace(",", "")
    if not re.fullmatch(r"\$\d{1,9}\.\d{2}", value) or Decimal(value[1:]) <= 0:
        raise SourceError("The closed lot has no positive USD high bid.")
    return {
        "label": "Closed U.S. auction · high bid", "priceRole": HIGH_BID, "sourceName": "K-BID",
        "comparisonOnly": True, "displayOnly": True, "useForCost": False, "status": "sourced",
        "recordUrl": url, "source": url, "recordLocator": f"Auction {auction}, lot {lot} · Closed, Current High Bid",
        "amount": value[1:], "value": "USD " + value[1:], "currency": "USD", "variant": title,
        "checkedAt": checked, "observationDate": closed.isoformat(), "observationDateBasis": "Local auction close date",
        "quantity": "1 auction lot", "unit": "USD per lot", "country": "US", "market": f"{city}, {region}",
        "conditions": (f"One lot in {city}, {region}. High bid excludes buyer premium, taxes and pickup or shipping. "
                       "Payment, condition and an exact retail variant match remain unconfirmed."),
    }


def _indexed_lots(name, prior, deadline):
    """Keep both index attempts within the original public search time budget."""
    until = min(deadline, time.monotonic() + 2.5)
    if os.getenv("AISSISTLY_SEARXNG_URL", "").strip():
        try:
            hits = discover(f'site:www.k-bid.com "{name}" inurl:auction', "en-US", limit=5,
                            accept=_lot_url, marketplace_index="yandex", until=min(until, time.monotonic()+1.4))
            fresh = list(dict.fromkeys(link for u in hits if (link := _lot_url(u)) and link not in prior))
            if fresh:
                return fresh[:2]
        except _errors:
            if time.monotonic() >= until:
                raise
    if time.monotonic() >= until:
        return []
    hits = discover(f'site:www.k-bid.com/auction/ "{name}"', "en-US", limit=5, accept=_lot_url, until=until)
    return list(dict.fromkeys(link for u in hits if (link := _lot_url(u)) and link not in prior))[:2]


def _find_lot(name, day, deadline, refresh):
    """Retrieve one comparable, keeping all bids separate from the sale ledger."""
    global _pause
    cache_key = (name.casefold(), day)
    with _lot_lock:
        cached = _lots.get(cache_key)
        if cached and not refresh and time.monotonic() < cached[0]:
            return deepcopy(cached[1])
        if time.monotonic() < _pause:
            return [], []
    attempts = []
    rows = []
    urls = [K_BID + path for label, path in _leads.items() if _terms(label) == _terms(name)]
    policy = None
    for stage in ("lead", "discovery"):
        if rows or time.monotonic() >= deadline:
            break
        if stage == "discovery":
            urls = _indexed_lots(name, urls, deadline)
        for url in urls:
            if time.monotonic() >= deadline:
                break
            checked = now()
            try:
                if not policy:
                    _, raw = read_public(K_BID + "/robots.txt", redirects=0, limit=100_000, until=deadline)
                    if not re.search(r"^\s*User-agent:\s*\*", raw, re.I | re.M):
                        raise SourceError("The auction publisher's access policy could not be confirmed.")
                    policy = Robots(raw)
                if not policy.allows(url):
                    raise SourceError("The auction publisher restricts access to this lot.")
                pace(K_BID, max(policy.delay, 0.3), deadline)
                final, body = read_public(url, redirects=0, until=deadline, limit=850_000)
                if final != url:
                    raise SourceError("The auction returned a different lot.")
                row = _closed_bid(body, url, name, day, checked)
                rows.append(row)
                attempts.append({"sourceName": "K-BID", "url": url, "checkedAt": checked, "status": "opened",
                                 "reason": "Confirmed one closed auction high bid. Retail payment is separate."})
                break
            except _errors as exc:
                attempts.append({"sourceName": "K-BID", "url": url, "checkedAt": checked, "status": "unavailable",
                                 "reason": str(exc) if isinstance(exc, SourceError) else "Could not verify the auction record."})
                if isinstance(exc, SourceHTTPError) and exc.status in {401, 403, 429}:
                    with _lot_lock:
                        _pause = time.monotonic() + 300
                    return rows, attempts
                if not policy:
                    return rows, attempts
    with _lot_lock:
        _lots[cache_key] = (time.monotonic() + (3600 if rows else 180), deepcopy((rows, attempts)))
        if len(_lots) > 128:
            _lots.popitem(last=False)
    return rows, attempts


def _specialist(name, direction):
    """Choose at most one approved reader. Generic products should not go to every publisher."""
    import auction_sale_sources as auctions
    import cameraworth_sales as cameras
    import mana_pool_sales as cards
    import pango_sales as books
    import ux_auction_export as equipment
    from tradelane_identity import merchandise_type, requests_book_bundle

    card = cards.subject_scope(name, direction)
    if card and (cards.CARD_PREFIX.match(name) or card["set_code"]):
        return cards.PUBLISHER, cards.lookup_mana_pool_sales
    book = books.subject_scope(name, direction)
    if book and (book["isbn"] or (re.search(r"\bby\s+\w+\s+\w+\s*$", name, re.I)
                                 and not merchandise_type(name) and not requests_book_bundle(name))):
        return books.PUBLISHER, books.lookup_pango_sales
    if cameras.eligible(name, direction) and (
            cameras.identity(name) in cameras.KNOWN
            or re.search(r"\b(?:camera|lens|dslr|mirrorless|eos|alpha|[0-9]+mm)\b", name, re.I)
            or re.match(r"(?:Canon|Leica|Nikon|Fujifilm|Olympus|Pentax|Ricoh)\s+\w*[- ]?\d", name, re.I)):
        return cameras.PUBLISHER, cameras.lookup_cameraworth_sales
    # Open individual public auction records. A last bid in the bulk
    # export is not enough to call a lot sold.
    if auctions.eligible_auction_subject(name, direction) or equipment.eligible(name, direction):
        return auctions.SOURCE, auctions.discover_auction_sales
    return None


def _specialist_task(name, direction, stamp, refresh):
    reader = _specialist(name, direction)
    if not reader:
        return None
    label, fetch = reader
    key = (label, name.casefold(), stamp[:10])
    # Shared work contains the public catalog identity alone. The readers
    # apply their own publisher pacing, status-code backoff and deadlines.
    with _reader_lock:
        start = time.monotonic()
        cached = _readers.get(key)
        if cached:
            started, task = cached
            if not task.done() or (not task.cancelled() and task.exception() is None and
                                   start - started < (30 if refresh else 300)):
                return label, task
        if sum(not future.done() for _, future in _readers.values()) >= 3:
            return label, None
        task = _specialists.submit(fetch, name, direction, as_of=stamp)
        _readers[key] = (start, task)
        _readers.move_to_end(key)
        if len(_readers) > 64:
            del _readers[next(k for k, (_, future) in _readers.items() if future.done())]
        return label, task


def _collect_specialist(result, specialist, stamp, deadline):
    if not specialist:
        return
    label, task = specialist
    try:
        if task is None:
            raise TimeoutError
        found = task.result(timeout=max(0, deadline - time.monotonic())) or {}
        result["rows"].extend(deepcopy(found.get("rows", [])))
        result["attempts"].extend(deepcopy(found.get("attempts", [])))
    except (*_errors, LookupError, AttributeError):
        result["attempts"].append({"sourceName":label, "status":"unavailable", "checkedAt":stamp,
                                   "reason":"The specialist sale lookup could not finish within its limits."})


def lookup_free_sales(subject, direction, *, as_of=None, refresh=False):
    """Read recent secondary evidence independent of marketplace credentials."""
    result = {"rows": [], "attempts": []}
    if isinstance(subject, dict) and (str(subject.get("kind", "")).startswith("photo") or
                                      subject.get("packQuantity") not in (None, 1, "1")):
        return result
    name = subject.get("name") if isinstance(subject, dict) else subject
    if (direction != "CN_US" or not isinstance(name, str) or not 2 <= len(name.strip()) <= 180
            or "://" in name or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}):
        return result
    stamp = as_of.isoformat() if isinstance(as_of, (date, datetime)) else as_of or now()
    from discovered_offers import _identity
    from pango_sales import isbn13
    # A checksum-valid ISBN belongs only at the publisher API. Never
    # relax the general product-search privacy filter for numeric terms.
    code = isbn13(re.sub(r"^ISBN(?:-13)?\s*:?\s*", "", name, flags=re.I))
    if not code and not (name := _identity(name)):
        return result
    try:
        day = date.fromisoformat(stamp[:10])
    except (ValueError, TypeError):
        return result
    deadline = time.monotonic() + 7.8
    specialist = _specialist_task(code or name, direction, stamp, refresh)
    if code:
        _collect_specialist(result, specialist, stamp, deadline)
        return result
    lot = _auctions.submit(_find_lot, name, day, deadline, refresh)
    attempt = {"sourceName": PUBLISHER, "url": DATASET, "status": "unavailable", "checkedAt": stamp}
    result["attempts"].append(attempt)
    try:
        rows, checked = _dataset(time.monotonic() + 5, refresh)
        attempt["checkedAt"] = checked
        row = _benchmark(name, rows, checked, day)
        if row:
            result["rows"].append(row)
            reason = ("Matched a broader eBay sold-search median across pack sizes." if row.get("broaderCategory") else
                      "Matched an eBay sold-search median for this product type.")
            attempt.update(status="confirmed", reason=reason,
                           observationDate=row["observationDate"], recordLocator=row["recordLocator"])
        else:
            attempt.update(status="opened-no-match", reason="No matching product type in the sold-price dataset.")
    except SourceError as exc:
        attempt["reason"] = str(exc)
    except (ValueError, TypeError, ArithmeticError, RecursionError, OSError, http.client.HTTPException):
        attempt["reason"] = "The public sold-price record did not return a usable dated result."
    try:
        bids, visits = lot.result(timeout=max(0, deadline - time.monotonic()))
        result["rows"].extend(bids)
        result["attempts"].extend(visits)
    except _errors:
        result["attempts"].append({"sourceName": "K-BID", "url": K_BID, "checkedAt": stamp,
                                   "status": "unavailable", "reason": "Could not finish checking auction records."})
    _collect_specialist(result, specialist, stamp, deadline)
    return result

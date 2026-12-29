"""Discover AliExpress item leads without copying storefront or archive product data."""

from collections import OrderedDict
from html import unescape
import http.client
import os
import re
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

from sources import SourceError, SourceHTTPError, discover, now, read_public


PLATFORM = "AliExpress"
TERMS = "https://terms.alicdn.com/legal-agreement/terms/suit_bu1_aliexpress/suit_bu1_aliexpress202204182115_66077.html"
HOMES = {"CN_US": "https://www.aliexpress.us", "US_CN": "https://www.aliexpress.com"}
HOSTS = {"www.aliexpress.com", "aliexpress.com", "www.aliexpress.us", "aliexpress.us", "m.aliexpress.com"}
REGIONAL_HOST = re.compile(r"(?:ar|de|es|fr|he|id|it|ja|ko|nl|pl|pt|ru|th|tr|vi)\.aliexpress\.com", re.I)
ITEM_PATH = re.compile(r"/(?:item|i)/([1-9][0-9]{7,21})\.html/?")
ARCHIVE_HOST = re.compile(r"(?:[a-z]{2,3}\.)?pricearchive\.org", re.I)
ARCHIVE_PATH = re.compile(r"/aliexpress\.com/item/(\d{8,22})/?")
WEB_URL = re.compile(r"https://[^\s<>\"']+", re.I)
MAX_CANDIDATES = 4
_SLOTS = threading.BoundedSemaphore(2)
_DIRECT_SLOTS = threading.BoundedSemaphore(2)
_LOCK = threading.Lock()
_CACHE = OrderedDict()
_DIRECT_BACKOFF = {}


def _public_url(value):
    if not isinstance(value, str) or len(value) > 2500 or any(ord(ch) < 33 for ch in value) or "\\" in value:
        return None
    try:
        uri = urlsplit(value)
    except ValueError:
        return None
    return uri if uri.scheme == "https" else None


def item_url(value):
    """Accept only exact HTTPS item links on the global or US storefront."""
    uri = _public_url(value)
    if not uri or uri.netloc.lower() not in HOSTS or not ITEM_PATH.fullmatch(uri.path):
        return None
    host = "www.aliexpress.us" if uri.netloc.lower().endswith("aliexpress.us") else "www.aliexpress.com"
    return f"https://{host}{uri.path.rstrip('/')}"


def _check_url(value):
    """Keep the publisher's storefront and optional SKU, dropping all other parameters."""
    url = item_url(value)
    if not url:
        return None
    query = parse_qs(urlsplit(value).query, keep_blank_values=True)
    selectors = [(key,value) for key,value in query.items() if key.lower() in ("sku_id","skuid")]
    if selectors:
        if len(selectors)!=1:
            return None
        key, selected = selectors[0]
        if len(selected) != 1 or not re.fullmatch(r"[1-9][0-9]{0,20}", selected[0]):
            return None
        url += "?" + key + "=" + selected[0]
    return url


def indexed_url(value):
    """Map known language mirrors of the same numeric item to its global link.

    A regional search result is a lead only, never a U.S. price or a claim
    about delivery. User checkout links and Affiliate responses stay strict.
    """
    if exact := item_url(value):
        return exact
    uri = _public_url(value)
    if uri and REGIONAL_HOST.fullmatch(uri.netloc) and ITEM_PATH.fullmatch(uri.path):
        return item_url("https://www.aliexpress.com" + uri.path)
    return None


def archive_url(value):
    """Return the exact indexed archive link, never a guessed AliExpress target."""
    uri = _public_url(value)
    if not uri or not ARCHIVE_HOST.fullmatch(uri.netloc) or not ARCHIVE_PATH.fullmatch(uri.path):
        return None
    return f"https://{uri.netloc.lower()}{uri.path.rstrip('/')}"


def photo_phrase(subject):
    """Use a locally observed product type and at most one short, safe model label."""
    from evidence_prices import MODEL_CODE, catalog_phrase, subject_name
    from product_investment import PHOTO_UNCLEAR_TYPE

    photo = subject.get("photoIdentification") if isinstance(subject,dict) else None
    if not isinstance(photo,dict):
        return None
    name = subject_name(subject).strip()
    if not catalog_phrase(name, max_chars=72, max_words=8) or PHOTO_UNCLEAR_TYPE.fullmatch(name):
        return "", ""
    label = str(photo.get("modelLabel") or "").strip()
    if (len(label)>24 or not MODEL_CODE.fullmatch(label) or re.search(r"serial|password|account|^sn[-\d]|token|^id[-\d]",label,re.I)):
        label = ""
    if label and MODEL_CODE.search(name):
        label = ""
    return name, label


def search_url(subject, direction, *, lowest_first=False):
    """Build a storefront link a person can open with their own country settings."""
    from evidence_prices import catalog_phrase, subject_name

    home = HOMES.get(direction, HOMES["CN_US"])
    photo = photo_phrase(subject)
    name = " ".join(part for part in photo if part) if photo is not None else subject_name(subject).strip()
    if not catalog_phrase(name) and not re.fullmatch(r"(?:GTIN|UPC|EAN)\s*[:#]?\s*\d{8,14}", name, re.I):
        return None if lowest_first else home + "/"
    keyword = "-".join(name.split())
    url = f"{home}/w/wholesale-{quote(keyword, safe='-')}.html"
    if lowest_first:
        url += "?" + urlencode({"g": "y", "SearchText": name, "sortType": "price_asc"})
    return url


def discovery_term(subject):
    """Limit external search input to a shareable catalog name or identifier."""
    from evidence_prices import sales_search_identity, subject_name

    if (photo := photo_phrase(subject)) is not None:
        name, label = photo
        return f'"{label}" {name}' if label else f'"{name}"' if name else ""
    if isinstance(subject, dict):
        return sales_search_identity(subject)
    return sales_search_identity({"name": subject_name(subject), "kind": "user-named"})


def _index(term, direction, refresh):
    from evidence_prices import MODEL_CODE

    language = "zh-CN" if re.search(r"[\u3400-\u9fff]", term) else "en-US"
    key = (discover, term.casefold(), direction, language)
    with _LOCK:
        if not refresh and (hit := _CACHE.get(key)) and time.monotonic() < hit[0]:
            return hit[1]
    if not _SLOTS.acquire(blocking=False):
        raise SourceError("The public link index is busy. The AliExpress search link is available.")
    try:
        keywords = term.replace('"', '')
        results = discover(f"site:aliexpress.com {keywords}", language, limit=12, accept=item_url)
        links = tuple(sorted(dict.fromkeys(link for raw in results if (link := item_url(raw) or archive_url(raw))),
                             key=lambda url: bool(archive_url(url))))
        # Long variant labels and kit terms can hide an indexed model page.
        # A shorter query may recover listing leads, with no claim about its options.
        core = re.sub(r"\s+(?:kit|bundle|set)$", "", keywords, flags=re.I)
        if not links and core != keywords and MODEL_CODE.search(core):
            results = discover(f"site:aliexpress.com {core}", language, limit=12, accept=item_url)
            links = tuple(dict.fromkeys(link for raw in results if (link := item_url(raw))))
        if not links:
            results = discover(f"site:pricearchive.org {keywords}", language, limit=10, accept=archive_url)
            links = tuple(dict.fromkeys(link for raw in results if (link := archive_url(raw))))
    finally:
        _SLOTS.release()
    checked = now()
    with _LOCK:
        _CACHE[key] = (time.monotonic() + (600 if links else 60), (links, checked))
        _CACHE.move_to_end(key)
        if len(_CACHE) > 128:
            _CACHE.popitem(last=False)
    return links, checked


def indexed_item_links(name, refresh=False):
    """Return previously indexed storefront item links without treating snippets as prices."""
    term = discovery_term({"name": name, "kind": "user-named"})
    if not term:
        return []
    links, _ = _index(term, "CN_US", refresh)
    return [item for link in links if (item := item_url(link))]


def _indexed_title(value):
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<[^>]*>", "", unescape(value[:500]))
    text = re.sub(r"\s*[-|–—]\s*AliExpress\b.*$", "", text, flags=re.I)
    # Search-index amounts and popularity text are not current offer evidence.
    text = re.sub(r"(?:\b(?:USD|US\s*\$|CNY|EUR|GBP|PHP)|[\$€£¥₱])\s*[\d,.]+|"
                  r"\b[\d,.]+\s*(?:USD|CNY|EUR|GBP|PHP)\b|"
                  r"\b\d[\d,.]*\s*[kKmM]?\+?\s+sold\b", "", text, flags=re.I)
    return " ".join(text.split()).strip(" -–—|·")[:250]


def indexed_item_leads(name, refresh=False):
    """Match link titles in public search indexes; do not open the marketplace or quote an index price."""
    from product_prices import matches

    term = discovery_term({"name": name, "kind": "user-named"})
    if not term or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return []
    language = "zh-CN" if re.search(r"[\u3400-\u9fff]", term) else "en-US"
    key = ("indexed item leads", discover, term.casefold(), language)
    with _LOCK:
        if not refresh and (hit := _CACHE.get(key)) and time.monotonic() < hit[0]:
            return list(hit[1])
    if not _SLOTS.acquire(blocking=False):
        return []
    leads = {}
    untitled = {}
    mismatched = set()
    deadline = time.monotonic() + 6.5
    try:
        # Site-wide searches are dominated by /w/ category pages. Aim at
        # item paths first, and reserve time for a separate U.S. index pass.
        keywords = re.sub(r"\bmake[ -]up\b", "makeup", term.replace('"', ""), flags=re.I)
        for host in ("aliexpress.com/item/", "aliexpress.us", "aliexpress.com"):
            if len(leads) >= 5 or time.monotonic() >= deadline:
                break
            if host == "aliexpress.com" and leads:
                break
            query = f"site:{host} {keywords}"
            try:
                indexed = discover(query, language, limit=24, accept=indexed_url, include_titles=True,
                                   until=min(deadline, time.monotonic() + 2.4))
            except (SourceError, OSError, ValueError, http.client.HTTPException):
                continue
            stamp = now()
            for result in indexed:
                if not isinstance(result, dict) or not (url := indexed_url(result.get("url"))):
                    continue
                listing_id = ITEM_PATH.fullmatch(urlsplit(url).path)[1]
                title = _indexed_title(result.get("title"))
                if (not title or title.casefold() in {"aliexpress", "aliexpress.com", "aliexpress.us"}
                        or indexed_url(title) == url or title == listing_id):
                    untitled.setdefault(listing_id, {"url": url, "title": f"AliExpress item {listing_id}", "unnamed": True,
                                                     "checkedAt": stamp, "sourceName": "Public search index"})
                    continue
                if not matches(name, title):
                    mismatched.add(listing_id)
                    continue
                leads.setdefault(listing_id, {"url": url, "title": title, "checkedAt": stamp,
                                              "sourceName": "Public search index"})
                if len(leads) == 5:
                    break
    finally:
        _SLOTS.release()
    # Indexed item URLs without a usable title remain navigable leads.
    # Prefer all named matches, including a later title for a formerly unnamed URL.
    for listing_id, row in untitled.items():
        if len(leads) == 5:
            break
        if listing_id not in mismatched:
            leads.setdefault(listing_id, row)
    rows = tuple(leads.values())
    with _LOCK:
        _CACHE[key] = (time.monotonic() + (600 if rows else 30), rows)
        _CACHE.move_to_end(key)
        if len(_CACHE) > 128:
            _CACHE.popitem(last=False)
    return list(rows)


def direct_checks(links, refresh=False, *, timeout=3.5, max_targets=2):
    """Check publisher access without downloading listing content or following redirects."""
    from site_crawl import BOT, Robots, pace

    targets = tuple(dict.fromkeys(url for link in links if (url := _check_url(link))))[:max_targets]
    deadline = time.monotonic() + min(3.5, timeout)
    if timeout <= 0:
        return []
    cached = []
    with _LOCK:
        for target in targets:
            key = ("item headers", read_public, target)
            if refresh:
                _CACHE.pop(key, None)
            elif (hit := _CACHE.get(key)) and time.monotonic() < hit[0]:
                cached.append(hit[1])
    if cached:
        known = {row["url"] for row in cached}
        targets = tuple(url for url in targets if url not in known)
        if not targets:
            return cached
    # Briefly queue behind another user's checks, inside this request's budget.
    if not _DIRECT_SLOTS.acquire(timeout=max(0, min(.85, deadline-time.monotonic()-.5))):
        return cached
    rows = []
    user_agent = f"Agent/{BOT.upper()}"

    def check(url, kind, status, reason, code=None):
        rows.append({"sourceName": "AliExpress · " + kind, "url": url, "checkedAt": now(), "status": status,
                     "reason": reason, **({"httpStatus":code} if code else {})})

    def response(url, status):
        if status in (404, 410):
            check(url, "Listing URL", "dead", f"The direct AliExpress item URL returned HTTP {status}.", status)
        elif status == 200:
            check(url, "Listing URL", "responded", "AliExpress responded to a headers-only listing request. The variant, price and checkout are unverified.", status)
        elif 300 <= status < 400:
            check(url, "Listing URL", "redirected", "AliExpress redirected the listing request. The destination was not opened.", status)
        elif status in (401, 403, 451):
            check(url, "Listing URL", "blocked", "AliExpress refused the listing reachability request.", status)
        elif status == 429:
            check(url, "Listing URL", "rate limited", "AliExpress requested a pause before further checks.", status)
        else:
            check(url, "Listing URL", "unavailable", "AliExpress did not return a successful listing response.", status)

    try:
        origins = tuple(dict.fromkeys("https://" + urlsplit(link).netloc for link in targets)) or (HOMES["US_CN"],)
        for origin in origins:
            if time.monotonic() >= deadline:
                break
            policy = origin + "/robots.txt"
            with _LOCK:
                backoff = time.monotonic() < _DIRECT_BACKOFF.get(origin, 0)
            if backoff:
                check(policy, "Crawl policy", "rate limited", "Waiting for the marketplace’s request limit to reset.")
                continue
            try:
                pace(origin, .4, deadline)
                _, text = read_public(policy, redirects=0, until=deadline, limit=200_000, user_agent=user_agent)
                if not re.search(r"^\s*User-agent\s*:", text, re.I | re.M):
                    raise SourceError("The storefront did not return a recognizable public crawl policy.")
                robots = Robots(text)
            except (SourceError, OSError, ValueError, http.client.HTTPException) as error:
                code = error.status if isinstance(error, SourceHTTPError) else None
                check(policy, "Crawl policy", "unavailable", "Could not read the storefront crawl policy. Item requests were skipped.", code)
                if code == 429:
                    with _LOCK:
                        _DIRECT_BACKOFF[origin] = time.monotonic() + 300
                continue
            check(policy, "Crawl policy", "policy checked", "Opened the official crawl policy. Listing availability is checked separately.")
            for url in (link for link in targets if urlsplit(link).netloc == urlsplit(origin).netloc):
                if time.monotonic() >= deadline:
                    break
                if not robots.allows(url):
                    check(url, "Listing URL", "blocked by crawl policy", "AliExpress disallows an automated request for this listing path.")
                    continue
                try:
                    pace(origin, max(.4, robots.delay), deadline)
                    _, status = read_public(url, redirects=0, until=deadline, user_agent=user_agent, head_only=True)
                except SourceHTTPError as error:
                    status = error.status
                except (SourceError, OSError, ValueError, http.client.HTTPException):
                    check(url, "Listing URL", "unavailable", "The marketplace did not answer the listing reachability check.")
                    continue
                response(url, status)
                if status in (401, 403, 429, 451):
                    if status == 429:
                        with _LOCK:
                            _DIRECT_BACKOFF[origin] = time.monotonic() + 300
                    break
    finally:
        _DIRECT_SLOTS.release()
    with _LOCK:
        for row in rows:
            if row["url"] in targets and row["status"] != "unavailable":
                key = ("item headers", read_public, row["url"])
                _CACHE[key] = (time.monotonic() + 180, row)
                _CACHE.move_to_end(key)
        while len(_CACHE) > 128:
            _CACHE.popitem(last=False)
    return [*cached, *rows]


def check_item_links(links, *, refresh=False, timeout=2.5):
    """Return a link observation per input. Even HTTP 200 can be a soft block.

    Never infer a regional item ID, follow a redirect, inspect a storefront
    body, or report a policy error as evidence of a missing item.
    """
    pairs = {link: _check_url(link) for link in links if isinstance(link, str)}
    targets = list(dict.fromkeys(url for url in pairs.values() if url))[:8]
    offline = os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1","true","yes"}
    checks = (direct_checks(targets, refresh, timeout=timeout, max_targets=8)
              if targets and timeout > 0 and not offline else [])
    observations = {row["url"]:row for row in checks}
    denied_origins = {urlsplit(row["url"]).netloc for row in checks
                      if row.get("httpStatus") in (401,403,429,451) or row["status"] == "rate limited"}
    output = {}
    for original, target in pairs.items():
        if not target:
            output[original] = {"linkStatus":"invalid", "linkReason":"No valid AliExpress item URL."}
            continue
        origin = urlsplit(target).netloc
        direct = observations.get(target)
        if not direct:
            if origin in denied_origins:
                output[original] = {"linkStatus":"blocked", "linkReason":"AliExpress restricted the link check."}
            else:
                policy = observations.get("https://"+origin+"/robots.txt")
                output[original] = {"linkStatus":"unconfirmed", "linkReason":"No direct item response confirmed.",
                                    "linkSkipped":not policy or policy["status"] == "policy checked"}
            continue
        state = direct["status"]
        status = ("blocked" if state in ("blocked", "blocked by crawl policy", "rate limited")
                  else state if state in ("responded", "dead") else "unconfirmed")
        output[original] = {"linkStatus":status, "linkReason":direct["reason"],
                            "linkCheckedAt":direct["checkedAt"],
                            **({"linkHttpStatus":direct["httpStatus"]} if direct.get("httpStatus") else {})}
    return output


def lookup(subject, direction, *, as_of=None, order_text="", refresh=False, storefront_only=False, prior_links=()):
    """Return item leads and evidence checks, leaving offer fields empty until authorized evidence exists."""
    from evidence_prices import subject_name

    search = search_url(subject, direction)
    stamp = now()
    outcome = {"marketplace":PLATFORM, "searchUrl":search, "candidates":[], "records":[], "attempts":[], "directChecks":[]}
    product_link = (subject.get("productUrl") or "") if isinstance(subject,dict) else ""
    supplied = [product_link, subject_name(subject).strip(), *WEB_URL.findall(str(order_text or ""))[:4]]
    discovered = []
    ids = set()

    def add_links(urls, checked, basis):
        for raw in urls:
            if len(discovered) == MAX_CANDIDATES:
                break
            exact = item_url(raw.rstrip(".,)"))
            link = exact or (archive_url(raw) if basis == "public-index-link" and not storefront_only else None)
            if not link:
                continue
            path_type = ITEM_PATH if exact else ARCHIVE_PATH
            identifier = path_type.fullmatch(urlsplit(link).path)[1]
            if identifier in ids:
                continue
            ids.add(identifier)
            discovered.append({"marketplace":PLATFORM,"recordUrl":link,"listingId":identifier,"checkedAt":checked,
                               "status":"unverified","basis":basis if exact else "public-pricearchive-index",
                               "sourceName":"AliExpress" if exact else "PriceArchive"})

    add_links(supplied,stamp,"user-provided-link")
    if storefront_only and not discovered:
        add_links(prior_links,stamp,"prior-listing-link")
    term = discovery_term(subject)
    offline = os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "yes", "true"}
    if as_of:
        from site_products import boundary
        effective, current = boundary(as_of), boundary(stamp)
        offline = offline or effective is None or abs((current - effective).total_seconds()) > 300
    if term and len(discovered)<MAX_CANDIDATES and not offline and not storefront_only:
        try:
            links,indexed_at = _index(term,direction,refresh)
            add_links(links,indexed_at,"public-index-link")
        except SourceHTTPError as error:
            outcome["attempts"].append({"publisher":PLATFORM,"url":search,"checkedAt":stamp,
                                        "status":"unavailable","httpStatus":error.status,
                                        "reason":"The public link index returned HTTP " + str(error.status) + "."})
        except (SourceError, OSError, ValueError, http.client.HTTPException):
            outcome["attempts"].append({"publisher":PLATFORM,"url":search,"checkedAt":stamp,"status":"unavailable",
                                        "reason":"The public link index did not respond."})
    outcome["candidates"] = discovered
    if not offline and (term or discovered):
        outcome["directChecks"] = direct_checks([row["recordUrl"] for row in discovered], refresh)
        outcome["attempts"].extend(outcome["directChecks"])
        dead = {check["url"] for check in outcome["directChecks"] if check["status"] == "dead"}
        if dead:
            discovered[:] = [row for row in discovered if row["recordUrl"] not in dead]
    if storefront_only:
        outcome["storefrontOnly"] = True
        if not discovered:
            outcome["attempts"].append({"publisher":PLATFORM,"url":search,"checkedAt":stamp,"status":"listing needed",
                                        "reason":"Open the official AliExpress search to choose a listing. A product name alone did not establish an item URL."})
        return outcome
    if discovered:
        status, reason = "discovery only", "The public search index found listing links. Confirm the exact seller, variant, quantity and destination in AliExpress checkout."
    elif offline:
        status, reason = "offline", "Current item link discovery was skipped. The AliExpress search link remains available."
    elif not term:
        status, reason = "identity needed", "An identifiable product name or exact model can narrow the AliExpress search."
    elif outcome["attempts"]:
        status, reason = None, None
    else:
        status, reason = "no public match", "The public index returned no exact AliExpress item link. Try the AliExpress search link for this product."
    if status:
        outcome["attempts"].append({"publisher":PLATFORM,"url":search,"checkedAt":stamp,"status":status,"reason":reason})
    outcome["attempts"].append({"publisher":PLATFORM,"url":TERMS,"checkedAt":stamp,"status":"permission required",
                                "reason":"Automated storefront price and checkout retrieval requires applicable access. An authorized checkout capture can supply the selected variant, item price, shipping, taxes, and any import charges."})
    return outcome

"""Read dated one-copy sales from the documented, free PangoBooks public API."""
from collections import deque
from datetime import timedelta
from decimal import Decimal
import http.client
import json
import os
import re
from threading import Lock
import time
from urllib.parse import urlencode, urlsplit

from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, now, read_public


ORIGIN = "https://pangobooks.com"
API = ORIGIN + "/api/public/v1"
DOCS = ORIGIN + "/public-api"
PUBLISHER = "PangoBooks"
MARKETPLACE = "pangobooks-us"
SALE_WINDOW = timedelta(days=30)
TITLE_PATH = re.compile(r"/titles/([a-z0-9][a-z0-9-]{0,140})")
TITLE_TEXT = re.compile(r"[\w][\w\s.,:!?'’()&+–-]{2,118}")
ITEM_ID = re.compile(r"[a-zA-Z0-9][\w-]{8,120}", re.ASCII)
PRIVATE = re.compile(r"\b(?:(?:my|our|your) (?:email|password|token|account|address|invoice)\b|(?:password|token)\s*:)", re.I)
COLLECTIBLE = re.compile(r"\b(?:signed|autograph(?:ed)?|first print(?:ing)?|(?:first|deluxe|special|exclusive|holiday|collector'?s) edition|misprint(?:ed)?|(?:sprayed|stenciled) edges?|spredges|bookish box|book box|boxed set|illumicrate|fairyloot|owlcrate)\b", re.I)
CONDITIONS = {"poor", "fair", "good", "excellent", "like new", "new"}
_requests = deque()
_limits = Lock()
_retry_at = 0.0


def key(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold())) if isinstance(value, str) else ""


def isbn13(value):
    if not isinstance(value, str):
        return None
    digits = re.sub(r"[\s-]", "", value.strip())
    if (re.fullmatch(r"97[89]\d{10}", digits, re.ASCII)
            and sum(int(n) * (3 if i % 2 else 1) for i, n in enumerate(digits)) % 10 == 0):
        return digits
    return None


def subject_scope(subject, direction):
    product = subject if isinstance(subject, dict) else {"name": subject}
    name = product.get("name")
    if (direction != "CN_US" or not isinstance(name, str) or product.get("kind") in {"photo candidate", "photo category"}
            or product.get("packQuantity") not in (None, 1, "1")):
        return None
    name = " ".join(name.split())
    tagged_isbn = re.sub(r"^ISBN(?:-13)?\s*:?\s*", "", name, flags=re.I)
    code = isbn13(tagged_isbn) or isbn13(product.get("isbn")) or isbn13(product.get("gtin"))
    if not code and (not TITLE_TEXT.fullmatch(name) or PRIVATE.search(name) or not re.search(r"[^\W\d_]", name)):
        return None
    condition = key(product.get("condition"))
    if condition and condition not in CONDITIONS | {"used"}:
        return None
    return {"isbn":code, "name":name, "condition":condition}


def eligible(subject, direction):
    return subject_scope(subject, direction) is not None


def get_data(url, deadline):
    global _retry_at
    with _limits:
        clock = time.monotonic()
        while _requests and _requests[0] <= clock - 60:
            _requests.popleft()
        if clock < _retry_at or len(_requests) >= 10:
            raise SourceError("The free PangoBooks rate allowance is temporarily full.")
        if clock >= deadline:
            raise SourceError("The PangoBooks lookup reached its time limit.")
        _requests.append(clock)
    try:
        final, body = read_public(url, redirects=0, json_data=True, until=deadline, socket_timeout=4)
    except SourceHTTPError as error:
        if error.status == 429:
            delay = error.retry_after
            seconds = max(1, int(delay)) if delay and re.fullmatch(r"\d{1,8}", delay) else 60
            with _limits:
                _retry_at = max(_retry_at, time.monotonic() + seconds)
        raise
    record = json.loads(body, parse_float=Decimal)
    if (final != url or not isinstance(record, dict) or record.get("success") is not True
            or not isinstance(record.get("data"), dict)):
        raise SourceError("PangoBooks did not return the expected public data envelope.")
    return record["data"]


def title_slug(link):
    parts = urlsplit(link) if isinstance(link, str) else None
    match = TITLE_PATH.fullmatch(parts.path) if parts and parts.scheme == "https" and parts.netloc == "pangobooks.com" else None
    return match[1] if match and not parts.query and not parts.fragment else None


def title_link(record):
    urls = record.get("urls") or {}
    return urls.get("title") or urls.get("detail") if isinstance(urls, dict) else None


def authors(record):
    names = record.get("authors")
    return tuple(sorted(set(key(author) for author in names if key(author)))) if isinstance(names, list) else ()


def exact_title(record, requested):
    title = key(record.get("title"))
    return bool(title and requested in {title, *(f"{title} by {author}" for author in authors(record))})


def find_title(data, requested):
    hits = data.get("hits")
    matches = [(record, slug) for record in (hits if isinstance(hits, list) else [])[:8]
               if isinstance(record, dict) and exact_title(record, requested) and (slug := title_slug(title_link(record)))]
    candidates = {slug for _,slug in matches}
    if len(candidates) == 1:
        return candidates.pop()
    # Repeated entries for the same author and title have independent suffixed slugs.
    # Prefer the publisher's canonical title grouping only when the author agrees.
    if len({(key(record.get("title")), authors(record)) for record, _ in matches}) == 1 and authors(matches[0][0]):
        slug = key(matches[0][0]["title"]).replace(" ", "-")
        if slug in candidates and all(other == slug or re.fullmatch(re.escape(slug) + r"-\d+", other) for other in candidates):
            return slug
    return None


def sale_rows(data, scope, url, stamp, clock):
    if data.get("currency") != "USD" or not (slug := title_slug(title_link(data))) or url != f"{API}/titles/{slug}":
        raise SourceError("The publisher did not confirm the requested title and USD market.")
    if not scope["isbn"] and not exact_title(data, key(scope["name"])):
        raise SourceError("The opened title did not match the requested book name.")
    editions = data.get("isbns")
    if not isinstance(editions, list) or not isinstance(data.get("title"), str):
        raise SourceError("The title record did not contain an ISBN list.")
    entries = []
    for edition in editions[:300]:
        if not isinstance(edition, dict) or not (code := isbn13(edition.get("isbn"))) or (scope["isbn"] and code != scope["isbn"]):
            continue
        records = edition.get("sold_listings")
        if not isinstance(records, list):
            continue
        binding = edition.get("format")
        binding = binding.strip()[:50] if isinstance(binding, str) else ""
        variant = f"{data['title']} · ISBN {code}" + (f" · {binding}" if binding else "")
        for record in records[:10]:
            if not isinstance(record, dict) or type(record.get("quantity")) is not int or record["quantity"] != 1:
                continue
            identifier, observed = record.get("listing_id"), record.get("sold_at")
            condition, amount = key(record.get("condition")), amount_key(record.get("price_usd"))
            tags = record.get("condition_tags")
            text = f"{record.get('condition_comments') or ''} {record.get('description') or ''}"
            requested = scope["condition"]
            if (condition not in CONDITIONS or (requested == "used" and condition == "new")
                    or (requested and requested != "used" and condition != requested) or tags or COLLECTIBLE.search(text)
                    or not isinstance(identifier, str) or not ITEM_ID.fullmatch(identifier)
                    or not isinstance(observed, str) or "T" not in observed or not (date := boundary(observed))
                    or not timedelta(0) <= clock - date < SALE_WINDOW or not amount or amount > 1_000_000
                    or amount != amount.quantize(Decimal(".01"))):
                continue
            entries.append((date, {"label":"PangoBooks · completed one-copy sale", "priceRole":"marketplace-completed-sale",
                                   "status":"sourced", "amount":f"{amount:.2f}", "value":f"USD {amount:,.2f}",
                                   "currency":"USD", "country":"US", "unit":"USD per copy", "quantity":1, "packQuantity":1,
                                   "variant":variant, "gtin":code, "isbn":code, "condition":condition, "category":"Books",
                                   "bookTitle":data["title"], "bookFormat":binding,
                                   "market":"PangoBooks · USD marketplace", "marketplace":MARKETPLACE, "transactionId":identifier,
                                   "saleState":"completed", "saleMarketType":"consumer-resale", "priceBasis":"item-only",
                                   "recordUrl":url, "source":url, "sourceName":PUBLISHER, "methodologyUrl":DOCS,
                                   "recordLocator":f"ISBN {code} · sold_listings · {identifier}",
                                   "listingUrl":f"{ORIGIN}/books/{identifier}", "checkedAt":stamp,
                                   "observationDate":date.isoformat(), "observationDateBasis":"Publisher’s completed-sale timestamp in UTC",
                                   "conditions":"Completed price and stated condition for one copy of this catalog ISBN. Individual copy details can reveal extra variants. Buyer country, taxes, shipping, seller fees and later refunds are unpublished.",
                                   "evidenceMode":"publisher-api", "displayOnly":True, "useForCost":False}))
    variants = {}
    for _, row in entries:
        variants.setdefault(row["transactionId"], set()).add((row["isbn"], row["condition"], row["amount"], row["observationDate"]))
    # A distinct edition and condition can have different resale economics.
    newest = sorted(entries, key=lambda item: item[0], reverse=True)
    identities = {}
    for _, row in newest:
        if len(variants[row["transactionId"]]) != 1:
            continue
        identity = row["transactionId"] if scope["isbn"] else (row["isbn"], row["condition"])
        identities.setdefault(identity, row)
    return list(identities.values())[:8]


def copy_matches(data, row):
    return (data.get("id") == row["transactionId"] and data.get("availability") == "sold"
            and data.get("item_type") == "book" and isbn13(data.get("isbn")) == row["isbn"]
            and key(data.get("title")) == key(row["bookTitle"]) and key(data.get("condition")) == row["condition"]
            and key(data.get("format")) == key(row["bookFormat"]) and not data.get("condition_tags")
            and not COLLECTIBLE.search(str(data.get("description") or "")))


READ_ERRORS = (SourceError, OSError, ValueError, TypeError, http.client.HTTPException)


def verify_newest_copy(rows, deadline, attempt):
    # Full listing checks use at most two of the free rate-limited calls per lookup.
    for row in rows[:2]:
        identifier = row["transactionId"]
        url = f"{API}/books/{identifier}"
        try:
            copy = get_data(url, deadline)
        except READ_ERRORS:
            attempt(url, "unavailable", "The individual sold listing could not be opened within the free lookup budget.")
            return
        if not copy_matches(copy, row):
            attempt(url, "opened-no-match", "The individual listing did not match a standard copy of this exact ISBN and condition.")
            rows.remove(row)
            continue
        row["standardCopyConfirmed"] = True
        row["calculationInputs"] = [{"label":"Exact individual sold listing", "value":row["variant"],
                                     "recordUrl":url, "recordLocator":f"Listing {identifier} · availability, title, ISBN, condition and format",
                                     "status":"sourced", "sourceName":PUBLISHER, "checkedAt":row["checkedAt"], "quantity":1}]
        attempt(url, "confirmed", "Opened the individual sold listing and matched ISBN, standard title, format and condition.")
        return


def lookup_pango_sales(subject, direction, *, as_of=None):
    result = {"rows":[], "attempts":[]}
    scope = subject_scope(subject, direction)
    stamp = as_of or now()
    clock = boundary(stamp)
    if not scope or not clock or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return result

    def attempt(url, status, reason):
        result["attempts"].append({"sourceName":PUBLISHER, "url":url, "checkedAt":stamp, "status":status, "reason":reason})

    deadline = time.monotonic() + 7
    code = scope["isbn"]
    url = (f"{API}/isbn/{code}/details" if code else
           f"{API}/search?" + urlencode({"q":scope["name"], "type":"titles", "limit":8}))
    try:
        data = get_data(url, deadline)
        if code:
            slug = title_slug(title_link(data)) if isbn13(data.get("isbn")) == code else None
        else:
            slug = find_title(data, key(scope["name"]))
        if not slug:
            attempt(url, "opened-no-match", "The public API did not resolve a unique matching book title.")
            return result
        attempt(url, "opened", "Matched the title or its exact ISBN in the publisher catalog.")
        url = f"{API}/titles/{slug}"
        result["rows"] = sale_rows(get_data(url, deadline), scope, url, stamp, clock)
    except READ_ERRORS as error:
        attempt(url, "unavailable", str(error) if isinstance(error, SourceError) else "The public transaction lookup could not be completed.")
    else:
        status = "confirmed" if result["rows"] else "opened-no-match"
        attempt(url, status, "Found dated completed sales with exact ISBN, quantity and condition." if result["rows"] else
                "No one-copy sale met the ISBN, condition and 30-day bounds.")
        verify_newest_copy(result["rows"], deadline, attempt)
    return result

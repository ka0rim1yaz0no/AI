"""Read dated camera sale references from CameraWorth's reusable public JSON."""
from datetime import date, timedelta
from decimal import Decimal
import http.client
import json
import os
import re
import time
import unicodedata
from urllib.parse import urlsplit

from site_crawl import pace
from site_products import amount_key, boundary
from sources import SourceError, discover, now, read_public


ORIGIN = "https://www.cameraworth.com"
METHOD = ORIGIN + "/methodology/"
PUBLISHER = "CameraWorth"
READ_ERRORS = (SourceError, ValueError, OSError, http.client.HTTPException)
RECORD_PATH = re.compile(r"/[a-z0-9]/[a-z0-9-]{1,55}/[a-z0-9-]{1,100}(?:/v/[a-z0-9-]{1,100})?/?")
BRAND = re.compile(r"^(?:Canon|Fujifilm|Fuji|Sony|Nikon|Leica|Olympus|OM System|Panasonic|Pentax|Ricoh|"
                   r"Sigma|Tamron|Tokina|Hasselblad|Contax|Minolta|Konica|Fujinon|Voigtl[aä]nder|Zeiss|"
                   r"Viltrox|TTArtisan|7Artisans|Samyang|Rokinon|Laowa|DJI|GoPro)\b", re.I)
PRIVATE = re.compile(r"\b(?:password|account|invoice|supplier|shipping|quote|order|my (?:address|email)|profit|cost)\b", re.I)
EXCLUDED_TITLE = re.compile(r"\b(?:for parts|repair only|not working|broken|untested|bundle|lot of|"
                            r"with (?:[\w.-]+\s+){0,2}lens|with (?:adapter|teleconverter)|body only no camera)\b|"
                            r"(?:\+|w/)\s*(?:\d+\s*)?lens(?:es)?\b", re.I)
KNOWN = {
    "fujifilm x pro2": ORIGIN + "/f/fujifilm/x-pro2/",
    "canon 50mm f 1 4": ORIGIN + "/c/canon/50mm-f-1-4/",
}
CURRENCIES = {"USD", "GBP", "EUR", "CAD", "AUD", "JPY", "CHF"}
VENUE_MARKETS = {"Tamarkin Rare Camera Auctions":"United States", "Leitz Photographica Auction":"Austria",
                 "Flints Auctions":"United Kingdom", "Special Auction Services":"United Kingdom",
                 "Bonhams":"United Kingdom", "Harper Field":"United Kingdom", "Chiswick Auctions":"United Kingdom",
                 "David Duggleby":"United Kingdom", "Tennants":"United Kingdom", "Cullens of Surrey":"United Kingdom",
                 "London Camera & Antique Auction":"United Kingdom"}


def identity(value):
    name = unicodedata.normalize("NFKC", value).casefold() if isinstance(value, str) else ""
    name = re.sub(r"^fuji\b", "fujifilm", name)
    name = re.sub(r"^sony alpha\b", "sony", name)
    name = re.sub(r"(\d+)\s*mm\b", r"\1mm", name)
    name = re.sub(r"\bf\s*/?\s*(?=\d)", "f ", name)
    name = " ".join(re.findall(r"[^\W_]+", name))
    return re.sub(r"\s+(?:camera body|digital camera|mirrorless camera|camera|lens)$", "", name)


def catalog_url(value):
    try:
        parts = urlsplit(str(value))
        path = parts.path.removesuffix("/data.json").rstrip("/")
        if (parts.scheme == "https" and parts.netloc in {"www.cameraworth.com", "cameraworth.com"}
                and not parts.query and RECORD_PATH.fullmatch(path)):
            return ORIGIN + path + "/"
    except ValueError:
        pass
    return None


def subject_name(subject):
    return str(subject.get("name") if isinstance(subject, dict) else subject or "").strip()


def eligible(subject, direction):
    if direction != "CN_US" or isinstance(subject, dict) and str(subject.get("kind", "")).startswith("photo"):
        return False
    name = subject_name(subject)
    return bool(catalog_url(name) or BRAND.match(name) and re.fullmatch(r"[\w ./+'-]{5,100}", name)
                and not PRIVATE.search(name) and len(identity(name).split()) > 1)


def exact_listing_url(value):
    try:
        parts = urlsplit(str(value or ""))
        if (parts.scheme == "https" and parts.hostname and not parts.username and not parts.password
                and parts.path.strip("/") and not parts.fragment):
            return value
    except ValueError:
        pass
    return None


def sale_row(item, document, record_url, checked, stamp):
    if not isinstance(item, dict) or item.get("in_typical_price") is not True or item.get("flags") or item.get("set_apart"):
        return None
    entry_id, title, venue, basis, currency = (item.get(k) for k in ("id", "title", "venue", "basis", "currency"))
    if (type(entry_id) is not int or entry_id <= 0 or not isinstance(title, str) or not 4 <= len(title) <= 260
            or EXCLUDED_TITLE.search(title) or not isinstance(venue, str) or not 1 <= len(venue) <= 90
            or not isinstance(basis, str) or basis not in {"marketplace", "hammer", "premium_inclusive"}
            or not isinstance(currency, str) or currency not in CURRENCIES):
        return None
    observed = item.get("date")
    if not isinstance(observed, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", observed):
        return None
    try:
        sold = date.fromisoformat(observed)
    except ValueError:
        return None
    if not timedelta(0) <= checked.date() - sold <= timedelta(days=90):
        return None
    amount = amount_key(item.get("price"))
    if amount is None or not 0 < amount <= 10_000_000 or amount != amount.quantize(Decimal(".01")):
        return None
    version = str(item.get("version") or "").strip()
    if document.get("type") == "product" and document.get("versions"):
        if not version or item.get("version_status") != "matched":
            return None
        variant = f"{document['name']} · {version}"
    else:
        variant = document["name"]
    listing = exact_listing_url(item.get("source_url"))
    if basis == "marketplace" and not listing:
        return None
    market = VENUE_MARKETS.get(venue)
    if not market and listing and urlsplit(listing).hostname in {"www.ebay.co.uk", "ebay.co.uk"}:
        market = "eBay UK storefront"
    fee_scope = {"marketplace":"Archived marketplace item sale price, excluding postage.",
                 "hammer":"Auction hammer price, before buyer premiums and delivery.",
                 "premium_inclusive":"Original auction price includes the buyer’s premium."}[basis]
    return {"label":f"{venue} · " + ("closed auction hammer price" if basis == "hammer" else "archived sale price"),
            "sourceName":PUBLISHER, "status":"sourced", "evidenceMode":"published-sale-archive",
            "priceRole":"auction-archive-hammer" if basis == "hammer" else "camera-archive-completed-sale",
            "priceBasis":basis, "displayOnly":True, "useForCost":False,
            "source":record_url, "recordUrl":record_url, "catalogUrl":document["url"],
            "recordLocator":f"sales_shown entry {entry_id} · date, venue, original price and title",
            "methodologyUrl":METHOD, "checkedAt":stamp, "observationDate":observed,
            "marketplace":venue, "market":market or "Market not specified", "currency":currency,
            "variant":variant, "quantity":"1 archived listing; item count as described",
            "unit":f"{currency} per archived lot" if basis != "marketplace" else f"{currency} per archived listing",
            "value":f"{currency} {amount:,.2f}", "amount":f"{amount:.2f}",
            "conditions":f"{fee_scope} CameraWorth records the venue and original currency. Listing: {title}. "
                         "This archive alone does not establish U.S. seller charges, a matching purchase offer or a profit.",
            **({"listingUrl":listing, "officialListingUrl":listing} if listing else {})}


def parse_sales(body, product_url, subject, checked, stamp):
    document = json.loads(body)
    method = document.get("method") if isinstance(document, dict) else None
    if (not isinstance(document, dict) or document.get("url") != product_url or document.get("type") not in ("product", "version")
            or not isinstance(document.get("attribution"), str) or "cameraworth.com" not in document["attribution"]
            or not isinstance(method, dict) or method.get("url") != METHOD or not identity(document.get("name"))
            or not isinstance(document.get("sales_shown"), list)):
        raise SourceError("CameraWorth did not return the expected dated sales document.")
    if not catalog_url(subject) and identity(subject) != identity(document["name"]):
        return []
    record_url = product_url + "data.json"
    rows = [row for item in document["sales_shown"][:50] if (row := sale_row(item, document, record_url, checked, stamp))]
    return sorted(rows, key=lambda row: row["observationDate"], reverse=True)[:4]


def lookup_cameraworth_sales(subject, direction, *, as_of=None):
    result = {"rows":[], "attempts":[]}
    stamp = as_of or now()
    checked = boundary(stamp)
    if (not checked or not eligible(subject, direction)
            or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}):
        return result
    name = subject_name(subject)
    direct = catalog_url(name) or KNOWN.get(identity(name))
    deadline = time.monotonic() + 5

    def attempt(url, status, reason):
        result["attempts"].append({"sourceName":PUBLISHER, "url":url, "checkedAt":stamp, "status":status, "reason":reason})

    try:
        candidates = [direct] if direct else list(dict.fromkeys(url for value in
                      discover(f'site:www.cameraworth.com "{name}"', "en-US", limit=4) if (url := catalog_url(value))))[:2]
        if not candidates:
            attempt(METHOD, "opened-no-match", "No exact CameraWorth catalog page surfaced in the free index.")
            return result
    except READ_ERRORS:
        attempt(METHOD, "unavailable", "The public CameraWorth source could not be opened.")
        return result
    for url in candidates:
        record_url = url + "data.json"
        try:
            # The publisher documents reuse of this JSON. No catalog HTML or paginated ledgers are read here.
            pace(ORIGIN, 0.5, deadline)
            actual, body = read_public(record_url, redirects=0, json_data=True, until=deadline, limit=256_000, socket_timeout=2)
            if actual != record_url:
                raise SourceError("CameraWorth changed the exact record endpoint.")
            result["rows"] = parse_sales(body, url, name, checked, stamp)
            if result["rows"]:
                attempt(record_url, "confirmed", "Opened the exact camera catalog and its dated original-price sale rows.")
                break
            attempt(record_url, "opened-no-match", "The archive showed no exact completed sale within 90 days.")
        except READ_ERRORS:
            attempt(record_url, "unavailable", "The exact CameraWorth pricing document could not be verified.")
    return result

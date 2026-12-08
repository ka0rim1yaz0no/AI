"""Read exact public UX Search auction archive records as display-only history."""
import http.client
import json
import os
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit

from cn_market_charts import ChartPage, only
from site_crawl import Robots, pace
from sources import SourceError, SourceHTTPError, discover, now, read_public


ORIGIN = "https://uxsearch.app"
ROBOTS_URL = f"{ORIGIN}/robots.txt"
SOURCE = "UX Search (uxsearch.app)"
METHODOLOGY = f"{ORIGIN}/about/"
USER_AGENT = "Agent/AISSISTLY"
ARCHIVE_PATH = re.compile(r"/sold/[a-z0-9][a-z0-9-]{0,180}-[a-f0-9]{12}")
GOVDEALS_ASSET = re.compile(r"/(?:en/)?asset/[0-9]+/[0-9]+/?")
CREALITY = f"{ORIGIN}/sold/creality-ender-3-v2-3d-printer-d0ae59b09733"
DREMEL = f"{ORIGIN}/sold/dremel-digilab-3d45-3d-printer-cf571cfb8a03"
PRUSA = f"{ORIGIN}/sold/prusa-mk4-3d-printer-b2259f02ac0b"
POLYMAKER = f"{ORIGIN}/sold/polymaker-polylite-pla-3d-printer-filament-2-85mm-1kg-spool-black-ef1218ca1e8a"
KNOWN_RECORDS = {
    "creality ender 3 v2": CREALITY,
    "creality ender 3 v2 3d printer": CREALITY,
    "dremel digilab 3d45": DREMEL,
    "dremel digilab 3d45 3d printer": DREMEL,
    "prusa mk4": PRUSA,
    "prusa mk4 3d printer": PRUSA,
}
REVIEWED_LOTS = {
    CREALITY: ("https://www.govdeals.com/en/asset/301/29250", "https://prod-seo.allsurplus.com/en/asset/301/29250",
               "Used. The auctioneer reported power-on only and did not test further."),
    DREMEL: ("https://www.govdeals.com/en/asset/300/29250", "https://prod-seo.allsurplus.com/en/asset/300/29250",
             "Used. The seller reported that it powered on and the touchscreen worked, with no test print."),
    PRUSA: ("https://www.govdeals.com/en/asset/1353/6651", "https://prod-seo.allsurplus.com/it/asset/1353/6651",
            "Used and operational according to the auctioneer. The seller observed possible non-stock upgrades."),
}
US_STATE_SLUGS = """alabama alaska arizona arkansas california colorado connecticut delaware district-of-columbia
florida georgia hawaii idaho illinois indiana iowa kansas kentucky louisiana maine maryland massachusetts michigan
minnesota mississippi missouri montana nebraska nevada new-hampshire new-jersey new-mexico new-york north-carolina
north-dakota ohio oklahoma oregon pennsylvania rhode-island south-carolina south-dakota tennessee texas utah vermont
virginia washington west-virginia wisconsin wyoming""".split()
US_ABBREVIATIONS = """AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT
NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY""".split()
US_STATES = dict(zip(US_ABBREVIATIONS, US_STATE_SLUGS, strict=True))
_READ_LOCK = threading.Lock()
_backoff = 0


def _normalized(value):
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def _record_url(subject, direction):
    if direction != "CN_US" or not isinstance(subject, str) or len(subject) > 250:
        return None
    value = subject.strip()
    if "://" not in value:
        return KNOWN_RECORDS.get(_normalized(value))
    try:
        parts = urlsplit(value)
        if (parts.scheme, parts.netloc) == ("https", "uxsearch.app") and ARCHIVE_PATH.fullmatch(parts.path):
            if not parts.query and not parts.fragment and value == ORIGIN + parts.path:
                return value
    except ValueError:
        pass
    return None


def eligible_auction_subject(subject, direction):
    return _record_url(subject, direction) is not None


def _read(url, deadline, robots=None):
    def guard(target):
        if target != url or robots is not None and not robots.allows(target):
            raise SourceError("The archive URL changed or its public robots policy disallows this record.")
        pace(ORIGIN, max(0.5, robots.delay if robots else 0), deadline)

    return read_public(url, guard=guard, limit=650_000, until=deadline, user_agent=USER_AGENT)[1]


def _delay(value):
    if value and re.fullmatch(r"[0-9]{1,12}", value):
        return max(60, int(value))
    if value:
        try:
            return max(60, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (TypeError, ValueError, OverflowError):
            pass
    return 300


def _product_schema(body, record_url):
    entries = []
    for raw in re.findall(r'<script\b[^>]*\btype=["\']application/ld\+json["\'][^>]*>(.*?)</script>', body, re.I | re.S):
        data = json.loads(raw, parse_float=Decimal)
        for entity in data if isinstance(data, list) else [data]:
            if isinstance(entity, dict) and entity.get("@type") == "Product" and entity.get("url") == record_url:
                entries.append(entity)
    return only(entries, "exact auction archive product record")


def _official_link(main, fields):
    anchor = only(main.elements("a", "cv-go"), "original auction listing link")
    url = anchor.attrs.get("href", "")
    parts = urlsplit(url)
    publisher = fields["Sold on"].text()
    if (parts.scheme != "https" or parts.query or parts.fragment
            or not GOVDEALS_ASSET.fullmatch(parts.path)
            or not ((publisher == "GovDeals" and parts.netloc in {"www.govdeals.com", "govdeals.com"})
                    or (publisher == "AllSurplus" and parts.netloc in {"www.allsurplus.com", "allsurplus.com"}))):
        raise SourceError("The archived sale does not link to a recognized original auction asset.")
    return publisher, url


def _location(cell, offer):
    place = cell.text()
    schema_place = (offer.get("availableAtOrFrom") or {}).get("name", "")
    city, _, state = str(schema_place).rpartition(",")
    slug = US_STATES.get(state.strip())
    if (not place or not slug or not city.strip()
            or _normalized(place) != _normalized(f"{city} {slug}")
            or not any(link.attrs.get("href") == f"/government-auctions/{slug}" for link in cell.elements("a"))):
        raise SourceError("The archive did not identify a U.S. auction location.")
    return place


def _parse_record(body, record_url, subject, stamp):
    page = ChartPage(body).root
    main = only((node for node in page.elements("div", "cv") if list(node.elements("h1"))), "auction summary")
    table = only(main.elements("table", "cv-t"), "archive sale table")
    cells = [(only(row.elements("th"), "field label").text(), only(row.elements("td"), "field value"))
             for row in table.elements("tr")]
    fields = dict(cells)
    if (len(fields) != len(cells) or not {"Sold for", "Sale closed", "Location", "Sold on"} <= fields.keys()
            or any(re.search(r"last bid|reserve not met|not sold|final may be higher|sale pending", key, re.I)
                   for key in fields)
            or re.search(r"last bid|reserve not met|not sold|final may be higher|sale pending", main.text(), re.I)):
        raise SourceError("The archive did not verify a closed auction with a winning hammer price.")
    product = _product_schema(body, record_url)
    title = product.get("name")
    heading = only(main.elements("h1"), "exact auction product heading").text()
    if not isinstance(title, str) or not 2 <= len(title) <= 260 or heading != f"Search Government Auctions - {title}":
        raise SourceError("The archive did not agree on the exact auction item name.")
    if (subject.strip() != record_url and _normalized(title) != _normalized(subject)
            and not KNOWN_RECORDS.get(_normalized(title)) == KNOWN_RECORDS.get(_normalized(subject)) == record_url):
        raise SourceError("The auction item does not match the requested exact model.")
    publisher, original_url = _official_link(main, fields)
    if record_url == POLYMAKER:
        raise SourceError("The archive displayed this lot as a last observed bid in one public version and as a sale in another. A closed sale result from the auctioneer would settle the conflict.")
    offer = product.get("offers")
    closed = datetime.strptime(fields["Sale closed"].text(), "%A, %B %d, %Y").date()
    if (not isinstance(offer, dict) or offer.get("@type") != "Offer" or offer.get("priceCurrency") != "USD"
            or offer.get("availability") != "https://schema.org/SoldOut" or offer.get("url") != original_url
            or offer.get("priceValidUntil") != closed.isoformat() or closed > date.fromisoformat(stamp[:10])):
        raise SourceError("The closed date or original auction offer could not be confirmed.")
    raw_price = str(offer.get("price", ""))
    displayed_price = fields["Sold for"].text().replace(",", "")
    summary_price = only((node.text() for node in main.elements("p", "live") if node.text().startswith("Sold for:")),
                         "archive sale status").replace(",", "")
    if (not re.fullmatch(r"\d{1,12}(?:\.\d{1,2})?", raw_price)
            or not re.fullmatch(r"\$\d{1,12}(?:\.\d{1,2})?", displayed_price)
            or summary_price != f"Sold for: {displayed_price}"):
        raise SourceError("The archive did not provide a consistent USD winning amount.")
    price = Decimal(raw_price)
    if price <= 0 or (Decimal(displayed_price[1:]) != price and not (
            "." not in displayed_price and Decimal(displayed_price[1:]) == price.quantize(Decimal(1), rounding=ROUND_HALF_UP))):
        raise SourceError("The archive display and structured winning amounts disagree.")
    location = _location(fields["Location"], offer)
    condition = fields["Condition"].text() if "Condition" in fields else "Item condition unpublished by the archive."
    if "Condition" not in fields and re.match(r"used(?:\s+|\s*[:-])", title, re.I):
        condition = "Used, as described in the archived title."
    quantity = "1 auction lot (item count unpublished)"
    if "Quantity" in fields and re.fullmatch(r"[1-9]\d{0,5}", fields["Quantity"].text()):
        quantity = f"1 auction lot ({fields['Quantity'].text()} items as published)"
    condition_url = record_url
    reviewed = REVIEWED_LOTS.get(record_url)
    if reviewed and original_url == reviewed[0]:
        quantity = "1 auction lot (1 printer)"
        condition_url, condition = reviewed[1:]
    whole_dollar_archive = "." not in raw_price and record_url not in {CREALITY, PRUSA}
    precision = "Archive publishes whole dollars. Cent precision is unavailable. " if whole_dollar_archive else ""
    conditions = (f"{publisher} auction in {location}, United States. {quantity}. {condition} {precision}"
                  "The archived hammer price excludes any buyer premium, tax, shipping and removal charges. "
                  "Payment and delivery are outside this archive record.")
    row = {"label": "Closed-auction hammer price", "status": "sourced", "priceRole": "auction-archive-hammer",
           "displayOnly": True, "useForCost": False, "sourceName": SOURCE, "source": record_url,
           "recordUrl": record_url, "listingUrl": original_url, "officialListingUrl": original_url,
           "methodologyUrl": METHODOLOGY,
           "recordLocator": "The sale > Sold for and Sale closed; Product JSON-LD > offers.price",
           "checkedAt": stamp, "observationDate": closed.isoformat(), "country": "US", "marketCountry": "US",
           "location": location, "marketplace": publisher, "variant": title, "quantity": quantity,
           "conditionRecordUrl": condition_url,
           "condition": condition, "conditions": conditions, "currency": "USD", "unit": "USD per auction lot",
           "value": f"USD {price:.0f}" if whole_dollar_archive else f"USD {price:.2f}",
           "amount": raw_price if whole_dollar_archive else f"{price:.2f}"}
    return row


def _probe_auction_records(subject, urls, stamp, *, recent_only=False):
    global _backoff
    result = {"rows": [], "attempts": [], "reason": ""}

    def add_attempt(url, status, reason):
        attempt = {"sourceName": SOURCE, "url": url, "checkedAt": stamp, "status": status, "reason": reason}
        if url == POLYMAKER:
            attempt["listingUrl"] = "https://www.govdeals.com/en/asset/2880/30515"
        result["attempts"].append(attempt)

    def unavailable(url, exc):
        global _backoff
        if isinstance(exc, SourceHTTPError) and exc.status == 429:
            _backoff = time.monotonic() + _delay(exc.retry_after)
        result["reason"] = (str(exc)[:220] if isinstance(exc, SourceError)
                            else "The archive did not confirm all required closed-sale fields.")
        add_attempt(url, "unavailable", result["reason"])

    handled = (SourceError, ValueError, TypeError, OSError, http.client.HTTPException, AttributeError, ArithmeticError)
    if not _READ_LOCK.acquire(timeout=0.3):
        result["reason"] = f"{SOURCE} is already being checked in another chat."
        return result
    try:
        deadline = time.monotonic() + 5
        try:
            if time.monotonic() < _backoff:
                raise SourceError("The archive requested a pause before further reads.")
            policy = _read(ROBOTS_URL, deadline)
            if not re.search(r"^\s*User-agent\s*:", policy, re.I | re.M) or "<html" in policy.casefold():
                raise SourceError("The archive did not return a recognizable public robots.txt.")
            robots = Robots(policy)
        except handled as exc:
            unavailable(ROBOTS_URL, exc)
            return result
        for url in urls:
            try:
                row = _parse_record(_read(url, deadline, robots), url, subject, stamp)
                if recent_only and date.fromisoformat(row["observationDate"]) < date.fromisoformat(stamp[:10]) - timedelta(days=90):
                    raise SourceError("The exact completed auction is older than the 90-day discovery window.")
                result["rows"].append(row)
                add_attempt(url, "opened", "Verified this exact dated U.S. archived auction lot and hammer price.")
            except handled as exc:
                unavailable(url, exc)
                if time.monotonic() < _backoff:
                    break
    finally:
        _READ_LOCK.release()
    result["rows"].sort(key=lambda row: row["observationDate"], reverse=True)
    if result["rows"]:
        result["reason"] = "Verified dated U.S. archived auction hammer prices for the linked lots."
    return result


def _as_of(as_of):
    return as_of.isoformat() if isinstance(as_of, datetime) else as_of or now()


def _offline():
    return os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}


def lookup_auction_sales(subject, direction, *, as_of=None):
    """Verify a linked public auction record or a supported exact model alias."""
    record_url = _record_url(subject, direction)
    if not record_url or _offline():
        return None
    return _probe_auction_records(subject, [record_url], _as_of(as_of))


def discover_auction_sales(subject, direction, *, as_of=None):
    """Use free search results as candidate URLs for a product already identified by the caller."""
    if (direction != "CN_US" or _offline() or not isinstance(subject, str) or not 4 <= len(subject) <= 100
            or not re.fullmatch(r"[\w\s.()+&'/×-]+", subject) or not 2 <= len(_normalized(subject).split()) <= 12):
        return None
    known = _record_url(subject, direction)
    stamp = _as_of(as_of)
    if known:
        return _probe_auction_records(subject, [known], stamp, recent_only=True)
    try:
        found = discover(f'site:uxsearch.app/sold/ "{subject.strip()}"', "en-US", limit=2)
    except (SourceError, OSError, ValueError, http.client.HTTPException):
        found = ()
    urls = list(dict.fromkeys(url for url in found or () if _record_url(url, direction) == url))[:2]
    if not urls:
        reason = "The free search did not surface an exact public UX Search sold-record URL."
        return {"rows": [], "reason": reason, "attempts": [{"sourceName": SOURCE, "status": "unavailable",
                 "url": f"{ORIGIN}/search?" + urlencode({"q": subject.strip()}), "checkedAt": stamp, "reason": reason}]}
    return _probe_auction_records(subject, urls, stamp, recent_only=True)

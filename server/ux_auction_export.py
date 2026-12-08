"""Bounded, license-backed lookup of completed government auction lot prices."""

import argparse
import csv
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import gzip
import http.client
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import time
import unicodedata
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from sources import SourceError, now


PUBLISHER = "UX Search · Licensed government auction data"
LICENSE = "https://uxsearch.app/research/data"
EXPORT = LICENSE + "/government-auction-sales.csv"
REFERENCE = "auction-archive-price-reference"
HAMMER = "auction-archive-hammer"
FIELDS = ("sold_date", "item", "model_year", "final_price_usd", "seller", "city", "state", "auction_site", "page", "official_listing")
REFRESH_AFTER = timedelta(hours=6)
MAX_SNAPSHOT_AGE = timedelta(hours=36)
SALE_WINDOW = timedelta(days=90)
MAX_BYTES = 256 * 1024 * 1024
MAX_LINES = 1_500_000
REFRESH_SECONDS = 240
US_STATES = frozenset("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split())
ARCHIVE_PAGE = re.compile(r"https://uxsearch\.app/sold/[a-z0-9][a-z0-9-]{0,220}-[a-f0-9]{12}")
# The export also puts last observed bids in final_price_usd. These reviewed links
# explicitly publish a sold price, which must still match the downloaded row.
REVIEWED_HAMMERS = {
    "https://uxsearch.app/sold/tektronix-tds2014b-digital-oscilloscope-0a91ea28ce49": ("2026-12-04", "140.00"),
    "https://uxsearch.app/sold/tektronix-tds2014b-digital-oscilloscope-e389d8b2fdf2": ("2026-11-20", "125.00"),
    "https://uxsearch.app/sold/creality-ender-3-v2-3d-printer-d0ae59b09733": ("2026-11-30", "44.00"),
}
ORIGINAL_SITES = {
    "GovDeals": {"govdeals.com", "www.govdeals.com"}, "AllSurplus": {"allsurplus.com", "www.allsurplus.com"},
    "GSA Auctions": {"gsaauctions.gov", "www.gsaauctions.gov"}, "GSA Fleet": {"autoauctions.gsa.gov", "gsafleet.gov"},
    "Public Surplus": {"publicsurplus.com", "www.publicsurplus.com"}, "Municibid": {"municibid.com", "www.municibid.com"},
}
SECTOR = re.compile(
    r"\b(?:oscilloscopes?|multimeters?|microscopes?|voltmeters?|analy[sz]ers?|testers?|scanners?|cameras?|thermographs?|"
    r"lenses?|printers?|plotters?|laptops?|notebooks?|desktops?|monitors?|projectors?|computers?|"
    r"routers?|switches|receivers?|transceivers?|mixers?|synthesisers?|synthesizers?|headphones?|hubs?|consoles?|radios?|"
    r"drills?|drivers?|impacts?|grinders?|saws?|sand(?:er|ers)|planers?|trimmers?|blowers?|torque|meters?|nailers?|"
    r"soldering|welders?|welding|laser level|air compressor|vacuum pumps?|scopes?|tool(?:s|ing)?|dremel|fluke|"
    r"tek(?:tronix)?|keysight|agilent|rigol|siglent|fnirsi|uni t|hakko|weller|milwaukee|dewalt|ryobi|makita|"
    r"ridgid|bosch|hikoki|metabo|knipex|wen|creality|prusa|bambu|insta360|gopro|lenovo|dell|hp|canon|nikon|"
    r"panasonic|samsung|apple|ibm|sony|nintendo|xbox|playstation|flir|dji|garmin|ubiquiti)\b",
)
MULTIPLE = r"(?:[2-9]|[1-9]\d+)"
MIXED = re.compile(
    rf"\b(?:lots? of|bulk|wholesale|pallet|mixed|assorted|assortment|various|bundle|combo|pair of|{MULTIPLE} pack|"
    rf"(?:qty|quantity|count|pcs|pieces|units) {MULTIPLE}|{MULTIPLE} (?:copies|pieces|pcs|units)|"
    rf"set of {MULTIPLE}|{MULTIPLE}x|x{MULTIPLE}|parts only|for parts|scrap|shell only|body only|empty box|manual only)\b"
)
QUANTITY_PREFIX = re.compile(rf"^\s*(?:\(\s*{MULTIPLE}\s*\)|{MULTIPLE}\s+[-–×x:]\s+|{MULTIPLE}\s*(?:pcs|ea|units?)\b)", re.I)
COUNT_TAG = re.compile(r"\(\s*[1-9]\d*\s*\)")
PRIVATE = re.compile(r"\b(?:my|your|our|password|token|invoice|quote|email|address|account|contact|shipping|profit)\b", re.I)
PRODUCT_TEXT = re.compile(r"[\w][\w +.&(),'’/−–-]{2,109}")
MODEL_SEGMENT = re.compile(r"(?=[a-z0-9]{2,20}\Z)(?=.*[a-z])(?=.*[0-9])[a-z0-9]+")
NUMERIC_MODEL = re.compile(r"\b[0-9]{2,6}(?:-[0-9]{2,5}){1,3}\b")
BARE_MODEL = re.compile(r"(?!(?:19|20)\d\d\Z)[0-9]{4,7}")
NONMODEL = {"2d", "3d", "4k", "8k", "3in1", "12v", "18v", "20v", "24v", "40v", "60v", "120v", "220v"}
SUFFIXES = {"plus", "pro", "max", "mini", "lite", "ultra", "neo", "case", "charger", "battery", "accessory",
            "accessories", "manual", "compatible", "adapter"}
ACCESSORY_FOR = re.compile(r"\b(?:replacement|compatible with|adapter for|batter(?:y|ies) for|chargers? for|case for|stand for)\b")
MARKER = threading.Lock()
_next_refresh = 0.0


def key(value):
    text = unicodedata.normalize("NFKC", value).casefold().replace("+", " plus ")
    return " ".join(re.findall(r"[^\W_]+", text))


def model_keys(raw, normalized):
    numeric = [key(code) for code in NUMERIC_MODEL.findall(unicodedata.normalize("NFKC", raw).replace("–", "-"))]
    codes = [token for token in normalized.split() if token not in NONMODEL
             and (MODEL_SEGMENT.fullmatch(token) or BARE_MODEL.fullmatch(token))]
    return tuple(dict.fromkeys([*numeric, *codes]))


def subject_scope(subject, direction):
    product = subject if isinstance(subject, dict) else {"name": subject}
    name = product.get("name")
    if (direction != "CN_US" or not isinstance(name, str) or not PRODUCT_TEXT.fullmatch(name)
            or product.get("kind") in {"photo category", "photo candidate"} or PRIVATE.search(name)):
        return None
    variant = key(name)
    tokens = variant.split()
    if not 2 <= len(tokens) <= 12 or not SECTOR.search(variant) or MIXED.search(variant):
        return None
    models = model_keys(name, variant)
    if not models:
        return None
    model = max(models, key=len)
    qualifiers = tuple(token for token in tokens if token not in model.split())
    return (model, qualifiers) if qualifiers else None


def eligible(subject, direction):
    return subject_scope(subject, direction) is not None


def cache_path():
    db = os.getenv("AISSISTLY_DB")
    if db:
        return Path(db).with_name("ux-auction-export.sqlite3")
    return Path(__file__).parent / "data" / "ux-auction-export.sqlite3"


def timestamp(value):
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (TypeError, ValueError):
        return None


def official_link(link, platform):
    try:
        parsed = urlsplit(link)
        return (parsed.scheme == "https" and parsed.netloc in ORIGINAL_SITES.get(platform, ()) and
                parsed.path.strip("/") and len(link) <= 900 and not parsed.fragment and not any(ord(char) < 32 for char in link))
    except ValueError:
        return False


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def export_lines(deadline):
    """Stream the immutable publisher URL without redirects or an in-memory response copy."""
    client = build_opener(ProxyHandler({}), NoRedirect())
    request = Request(EXPORT, headers={"Accept":"text/csv", "Accept-Encoding":"gzip", "User-Agent":"AISSISTLY/1.0 (auction research)"})
    with client.open(request, timeout=20) as response:
        if (response.geturl() != EXPORT or response.headers.get_content_type() != "text/csv"
                or "https://creativecommons.org/licenses/by/4.0/" not in response.headers.get("Link", "")):
            raise SourceError("The source did not return the licensed auction export.")
        encoding = response.headers.get("Content-Encoding", "identity").lower()
        if encoding not in {"gzip", "identity"}:
            raise SourceError("The export transport encoding is unsupported.")
        stream = gzip.GzipFile(fileobj=response) if encoding == "gzip" else response
        with closing(stream):
            total = 0
            tail = b""
            while chunk := stream.read1(64 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise SourceError("The auction export exceeded its 256 MiB decoded byte limit.")
                if time.monotonic() > deadline:
                    raise SourceError(f"The auction export refresh timed out after reading {total:,} bytes.")
                *lines, tail = (tail + chunk).split(b"\n")
                if len(tail) > 65_536:
                    raise SourceError("The auction export contains an unsupported record length.")
                for line in lines:
                    yield (line + b"\n").decode("utf-8", errors="strict")
            if tail:
                yield tail.decode("utf-8", errors="strict")


def export_lot(record, today):
    if (None in record or any(record.get(name) is None for name in FIELDS) or not record["item"].strip()
            or len(record["item"]) > 220):
        return None
    title, platform, state = record["item"].strip(), record["auction_site"], record["state"].upper()
    normalized = key(title)
    if (state not in US_STATES or not SECTOR.search(normalized) or MIXED.search(normalized) or QUANTITY_PREFIX.search(title)
            or len(COUNT_TAG.findall(title)) > 1
            or not ARCHIVE_PAGE.fullmatch(record["page"]) or not official_link(record["official_listing"], platform)):
        return None
    try:
        sold = date.fromisoformat(record["sold_date"])
        amount = Decimal(record["final_price_usd"])
        if sold.isoformat() != record["sold_date"] or not timedelta(0) <= today - sold <= SALE_WINDOW:
            return None
        if not amount.is_finite() or not 0 < amount < 100_000_000 or amount != amount.quantize(Decimal("0.01")):
            return None
    except (ValueError, InvalidOperation):
        return None
    models = model_keys(title, normalized)
    if not models:
        return None
    return (record["page"], record["official_listing"], sold.isoformat(), title, normalized, f"{amount:.2f}",
            platform, state, record["city"][:72], record["seller"][:140]), models


def index_export(lines, path, checked):
    """Build a compact read-only index from one download, then publish it atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.stem + "-", suffix=".tmp", delete=False) as file:
        pending = Path(file.name)
    try:
        with closing(sqlite3.connect(pending)) as db, db:
            db.executescript("""CREATE TABLE meta(checked TEXT NOT NULL);
                CREATE TABLE lots(page TEXT PRIMARY KEY, official TEXT, sold TEXT, title TEXT, keywords TEXT,
                                  amount TEXT, platform TEXT, state TEXT, city TEXT, seller TEXT) WITHOUT ROWID;
                CREATE TABLE models(model TEXT, sold TEXT, page TEXT, PRIMARY KEY(model, sold, page)) WITHOUT ROWID;""")
            records = csv.DictReader(lines)
            if tuple(records.fieldnames or ()) != FIELDS:
                raise SourceError("The auction export schema changed.")
            for position, record in enumerate(records, 1):
                if position > MAX_LINES:
                    raise SourceError("The auction export exceeded its row limit.")
                if entry := export_lot(record, checked.date()):
                    lot, models = entry
                    existing = db.execute("SELECT * FROM lots WHERE page = ?", (lot[0],)).fetchone()
                    if existing:
                        if existing != lot:
                            db.execute("UPDATE lots SET amount = '' WHERE page = ?", (lot[0],))
                        continue
                    db.execute("INSERT INTO lots VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", lot)
                    db.executemany("INSERT INTO models VALUES (?, ?, ?)", ((model, lot[2], lot[0]) for model in models))
            if not db.execute("SELECT 1 FROM lots WHERE amount != '' LIMIT 1").fetchone():
                raise SourceError("The auction export had no eligible recent tools or electronics lots.")
            db.execute("INSERT INTO meta VALUES (?)", (checked.isoformat(),))
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


def refresh(path):
    started = datetime.now(timezone.utc).replace(microsecond=0)
    index_export(export_lines(time.monotonic() + REFRESH_SECONDS), path, started)


def cached_rows(path, scope, checked):
    if not path.is_file():
        return None, []
    db_uri = path.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(db_uri, uri=True, timeout=0.25)) as db:
        stamp, = db.execute("SELECT checked FROM meta").fetchone() or (None,)
        downloaded = timestamp(stamp)
        if not downloaded or not timedelta(0) <= checked - downloaded <= MAX_SNAPSHOT_AGE:
            return downloaded, []
        model, qualifiers = scope
        term = f"% {qualifiers[0]} %"
        limit = (checked.date() - SALE_WINDOW).isoformat()
        rows = list(db.execute("""SELECT lots.* FROM models JOIN lots USING (page)
                                  WHERE models.model = ? AND models.sold >= ? AND models.sold <= ? AND amount != ''
                                    AND (' ' || keywords || ' ') LIKE ?
                                  ORDER BY models.sold DESC, models.page LIMIT 64""",
                               (model, limit, checked.date().isoformat(), term)))
    return downloaded, [row for row in rows if exact_variant(row[4], model, qualifiers)][:3]


def exact_variant(title, model, qualifiers):
    # Do not match a bare model against a plus/pro/max edition or attachment title.
    lead, separator, tail = f" {title} ".partition(f" {model} ")
    suffix = next(iter(tail.split()), "")
    return (bool(separator) and set(qualifiers) <= set(title.split()) and not ACCESSORY_FOR.search(lead)
            and (suffix not in SUFFIXES or suffix in qualifiers))


def refresh_later(path):
    global _next_refresh
    with MARKER:
        clock = time.monotonic()
        if clock < _next_refresh:
            return
        _next_refresh = clock + REFRESH_AFTER.total_seconds()

    def worker():
        global _next_refresh
        try:
            refresh(path)
        except (OSError, csv.Error, sqlite3.Error, SourceError, UnicodeError, EOFError, http.client.HTTPException):
            with MARKER:
                _next_refresh = time.monotonic() + 900

    threading.Thread(target=worker, name="ux-auction-export", daemon=True).start()


def lookup_ux_auction_sales(subject, direction, *, as_of=None):
    result = {"rows":[], "attempts":[]}
    scope = subject_scope(subject, direction)
    stamp = as_of or now()
    checked = timestamp(stamp)
    if not scope or not checked or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return result
    path = cache_path()
    try:
        downloaded, found = cached_rows(path, scope, checked)
    except (OSError, sqlite3.Error, ValueError):
        downloaded, found = None, []
    if not downloaded or checked - downloaded >= REFRESH_AFTER:
        refresh_later(path)
    ready = downloaded and timedelta(0) <= checked - downloaded <= MAX_SNAPSHOT_AGE
    reason = ("Matched exact model text in the licensed auction export." if found else
              "The licensed export has no recent matching auction lot." if ready else
              "A current local snapshot is unavailable. The export refreshes in the background.")
    result["attempts"].append({"sourceName":PUBLISHER, "url":LICENSE, "checkedAt":downloaded.isoformat() if ready else stamp,
                               "status":"confirmed" if found else "opened-no-match" if ready else "unavailable", "reason":reason})
    for page, official, sold, item, _, amount, platform, state, city, seller in found:
        reviewed = REVIEWED_HAMMERS.get(page) == (sold, amount)
        exact_source = page if reviewed else EXPORT
        locator = ("Reviewed auction record · Sold for and sale closed" if reviewed else
                   f"CSV row {page.rsplit('/', 1)[-1]} · sold_date and final_price_usd")
        result["rows"].append({"label":f"{platform} · {'completed auction hammer price' if reviewed else 'closed lot price reference'}",
                               "value":f"USD {Decimal(amount):,.2f}",
                               "amount":amount, "currency":"USD", "country":"US", "unit":"USD per auction lot",
                               "variant":item, "market":f"{platform} · {city}, {state}" if city else f"{platform} · {state}",
                               "seller":seller, "status":"sourced", "priceRole":HAMMER if reviewed else REFERENCE,
                               "priceBasis":"hammer" if reviewed else "unconfirmed-auction-amount",
                               "saleState":"completed-auction" if reviewed else "closed-price-unconfirmed",
                               "sourceName":PUBLISHER, "source":exact_source, "recordUrl":exact_source, "recordLocator":locator,
                               "listingUrl":official, "marketRecordUrl":page, "marketRecordLocator":"UX Search auction record",
                               "guidanceUrl":LICENSE, "observationDate":sold, "checkedAt":downloaded.isoformat(),
                               "conditions":("Licensed auction export (CC BY 4.0). "
                                             + ("The reviewed sold price excludes buyer premiums, taxes and shipping. " if reviewed else
                                                "This field can report the last observed bid. The export leaves the final sale price unconfirmed. ")
                                             + "Quantity, condition, paid settlement and seller proceeds require separate evidence."),
                               "evidenceMode":"licensed-publisher-export", "displayOnly":True, "useForCost":False})
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Refresh the local index of licensed auction records.")
    parser.add_argument("--refresh", action="store_true", required=True)
    parser.add_argument("--cache", type=Path, default=cache_path())
    options = parser.parse_args()
    refresh(options.cache)
    print(f"Refreshed {options.cache}")

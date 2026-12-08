"""Read DHL China published parcel tariffs and the current China fuel schedule."""
import hashlib
import http.client
import os
import re
import time
from datetime import date, datetime, time as clock_time
from decimal import Decimal, ROUND_HALF_UP
from threading import Lock
from urllib.parse import urlsplit

from cn_market_charts import CN_TIME, ChartPage
from postal_rates import PACKAGES
from sources import SourceError, clipped, in_parallel, now, read_public


BASE_URL = "https://mydhlplus.dhl.com"
TARIFF = BASE_URL + "/content/dam/downloads/cn/en/rate-guide/service_and_rate_guide_cn_en_2026.pdf.coredownload.pdf"
NOTICE = BASE_URL + "/cn/en/important-information.important-info-active-items.html"
FUEL = BASE_URL + "/cn/en/ship/surcharges.html"
QUOTE = BASE_URL + "/cn/en/ship/get-a-quote.html"
# Guide p.24 identifies USA zone 6, and pp.25/27 price the non-document 0.5 kg tier.
TARIFF_DIGEST = "6aeac8257bf99b21d164f648968f2a1117a74106b393286e5e2ac3c9e73cc101"
EDITION_START = date(2026, 1, 1)
NEXT_EDITION = date(2027, 1, 1)
EDITION_CACHE_TTL = 600
_edition_cache_lock = Lock()
_edition_cache = None
FUEL_HEADING = "Domestic and International Time Definite services"
MONTHS = {name: n for n, name in enumerate((
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
), 1)}
WINDOW = re.compile(r"([A-Z][a-z]+) (\d{1,2})\s*[-–—]\s*(?:([A-Z][a-z]+) )?(\d{1,2}), (20\d{2})")
PERCENT = re.compile(r"\d{1,3}(?:\.\d{1,2})?%")
LANES = {
    "CN_US": ("United States", "Mainland China → USA", "Express Worldwide", 25, Decimal("505.00"), "export"),
    "US_CN": ("China", "USA → mainland China", "Express Worldwide Import", 27, Decimal("545.00"), "import"),
}
OTHER_CARRIER = re.compile(r"\b(?:FedEx|UPS|USPS|SF Express|SF International|China Post|EMS|Maersk)\b|顺丰|郵政|邮政", re.I)
OUT_OF_SCOPE = re.compile(
    r"\b(?:Hong Kong|Maca[ou]|Taiwan|Puerto Rico|Guam|military mail|APO|FPO|"
    r"(?:from|to|origin:?|destination:?) (?:the )?(?:Canada|Mexico|Japan|Australia|Philippines|Vietnam|Germany|United Kingdom)|"
    r"(?:U\.?S\.?(?:A\.?)?|United States|third.party) (?:payer|billing|billed|shipper.paid)|"
    r"pallets?|FCL|LCL|container load|ocean freight|sea freight|air freight|air cargo|DDP|"
    r"battery|batteries|lithium|pesticides?|alcohol|spirits|wine|liquor|beer|vodka|whisk(?:y|ey)|"
    r"tequila|rum|gin|brandy|champagne|flammable|hazmat|dangerous (?:goods|cargo)|aerosols?|"
    r"perfumes?|weapons?|ammunition|explosives?|hazardous|medical|medicine|pharmaceuticals?|vapes?|"
    r"cannabis|liquids?)\b|"
    r"香港|澳门|澳門|台湾|臺灣|海运|空运|整柜|拼箱|托盘|电池|易燃|危险品|酒精|酒类|液体|药品",
    re.I,
)
QUOTE_SCOPE = (
    "One eligible merchandise parcel at the published 0.5 kg chargeable tier. DHL uses the greater of packed weight "
    "and volume in cm³ divided by 5,000. Confirm packaging, postal codes, contents, declared value and China billing. "
    "Demand, remote-area, handling, duties and taxes may add charges. The benchmark excludes them and any fuel "
    "charged on additional fees."
)


def _row_cells(row):
    return tuple(cell.text() for cell in row.elements() if cell.tag in {"th", "td"})


def _week_window(label):
    match = WINDOW.fullmatch(label)
    if not match:
        return None
    first_month, first_day, last_month, last_day, year = match.groups()
    start_month, end_month = MONTHS.get(first_month), MONTHS.get(last_month or first_month)
    if start_month is None or end_month is None:
        return None
    year = int(year)
    try:
        start = date(year - (start_month > end_month), start_month, int(first_day))
        end = date(year, end_month, int(last_day))
    except ValueError:
        return None
    return (start, end) if (end - start).days == 6 else None


def mainland_fuel(html, today):
    """Use the current seven-day row, with the market and service tied to the publisher page."""
    elements = list(ChartPage(html).root.elements())
    schedules = set()
    for index, element in enumerate(elements):
        if element.tag not in {"strong", "h2", "h3", "h4"} or element.text() != FUEL_HEADING:
            continue
        table = next((node for node in elements[index + 1:] if node.tag == "table"), None)
        if table is None:
            continue
        rows = list(table.elements("tr"))
        if rows and _row_cells(rows[0]) == ("Effective Date", "Surcharges"):
            schedules.add(table)
    if len(schedules) != 1:
        raise SourceError("DHL did not identify one China Time Definite fuel schedule.")
    matches = set()
    for row in schedules.pop().elements("tr"):
        cells = _row_cells(row)
        if len(cells) != 2 or not PERCENT.fullmatch(cells[1]):
            continue
        period = _week_window(cells[0])
        if period and period[0] <= today <= period[1]:
            matches.add((*period, Decimal(cells[1][:-1])))
    if len(matches) != 1:
        raise SourceError("DHL's China fuel schedule did not publish one rate for today's window.")
    return matches.pop()


def fetch_record(url, deadline):
    def guard(target):
        if urlsplit(target) != urlsplit(url):
            raise SourceError("DHL's source redirected outside the verified publisher record.")

    try:
        pdf = url == TARIFF
        return read_public(url, guard=guard, limit=7_000_000 if pdf else 1_000_000,
                           until=deadline, pdf_data=pdf)[1]
    except (OSError, UnicodeError, ValueError, LookupError, http.client.HTTPException) as exc:
        raise SourceError("The DHL publisher record could not be opened.") from exc


def _edition_confirmed(notice, tariff):
    notice_text = ChartPage(notice).root.text()
    if ("DHL Express Announces 2027 Rate Adjustment" not in notice_text or
            not re.search(r"effective\s+January 2027\. In China, the average price increase will be "
                          r"[\d.]+% for Time Definite International products", notice_text)):
        raise SourceError("DHL's China notice did not confirm the next tariff edition start.")
    if not tariff.startswith(b"%PDF-") or hashlib.sha256(tariff).hexdigest() != TARIFF_DIGEST:
        raise SourceError("The DHL China rate guide changed from the reviewed edition.")


def check_edition(today, deadline):
    """Cache only a successful check and keep the publisher PDF out of the cache."""
    global _edition_cache
    verified = [(TARIFF, "opened", "Verified the exact DHL China tariff file and its Zone 6 rows."),
                (NOTICE, "opened", "DHL announces its next China Time Definite International adjustment for January 2027.")]
    remaining = deadline - time.monotonic()
    if remaining <= 0 or not _edition_cache_lock.acquire(timeout=remaining):
        return None, [(TARIFF, "unavailable", "The DHL China tariff check reached its time limit.")]
    try:
        if _edition_cache:
            day, expiry, stamp = _edition_cache
            if day == today and time.monotonic() < expiry:
                return stamp, verified
        _edition_cache = None
        documents, problems = {}, []
        for url, document, error in in_parallel(
                [(url, fetch_record, (url, deadline)) for url in (TARIFF, NOTICE)], workers=2):
            if error:
                problems.append((url, "unavailable", error))
            else:
                documents[url] = document
        if problems:
            return None, problems
        try:
            _edition_confirmed(documents[NOTICE], documents[TARIFF])
        except (SourceError, ValueError) as exc:
            return None, [(TARIFF, "unavailable", exc)]
        stamp = now()
        _edition_cache = (today, time.monotonic() + EDITION_CACHE_TTL, stamp)
        return stamp, verified
    finally:
        _edition_cache_lock.release()


def lookup_dhl_benchmark(direction, variant=None, query=""):
    """Return one optional benchmark for a China-billed parcel without treating it as a quote."""
    if direction not in LANES or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return None
    requested_item = f"{variant or ''} {query}"
    wrong_way = (r"\b(?:from\s+(?:the\s+)?(?:U\.?S\.?A?\.?|United States)|to\s+(?:mainland\s+)?China)\b"
                 if direction == "CN_US" else
                 r"\b(?:from\s+(?:mainland\s+)?China|to\s+(?:the\s+)?(?:U\.?S\.?A?\.?|United States))\b")
    if (OUT_OF_SCOPE.search(requested_item) or re.search(wrong_way, query, re.I) or
            (OTHER_CARRIER.search(query) and not re.search(r"\bDHL\b", query, re.I)) or
            any(hit[1].isdigit() and int(hit[1]) != 1 for hit in PACKAGES.finditer(query))):
        return None
    country, route, service, page, base, scope = LANES[direction]
    result = {"rows": [], "attempts": [], "reason": "", "benchmark": True}
    stamp = now()
    today = datetime.fromisoformat(stamp).astimezone(CN_TIME).date()
    if not EDITION_START <= today < NEXT_EDITION:
        result["reason"] = "The DHL China tariff for this calendar year still needs verification."
        return result

    def note(url, status, reason, checked=stamp):
        result["attempts"].append({"sourceName": "DHL Express China", "url": url, "status": status,
                                   "checkedAt": checked, "reason": clipped(reason, 210)})

    deadline = time.monotonic() + 7
    records = {}
    for url, document, error in in_parallel(
            [(TARIFF, check_edition, (today, deadline)), (FUEL, fetch_record, (FUEL, deadline))], workers=2):
        if error:
            note(url, "unavailable", error)
        else:
            records[url] = document
    guide_stamp, guide_attempts = records.get(TARIFF, (None, []))
    for url, status, reason in guide_attempts:
        note(url, status, reason, guide_stamp or stamp)
    if not guide_stamp:
        result["reason"] = "DHL base freight is pending verification. The publisher tariff or its date could not be confirmed."
        return result

    tariff_url = f"{TARIFF}#page={page}"
    core = {"country": country, "checkedAt": stamp, "observationDate": stamp[:10],
            "variant": "One eligible non-document parcel at 0.5 kg chargeable weight",
            "quantity": "1 eligible parcel", "shippingTerms": f"{route}, DHL {service}, mainland China billing",
            "priceScope": f"dhl-china-worldwide-{scope}-benchmark", "displayOnly": True, "useForCost": False,
            "quoteUrl": QUOTE}
    money_fields = {"currency": "CNY", "unit": "CNY per eligible parcel"}
    tariff_locator = f"Page {page} > {service} > non-documents > 0.5 kg > Zone 6"
    result["rows"].append({
        **core, **money_fields, "checkedAt": guide_stamp, "observationDate": guide_stamp[:10],
        "label": f"DHL {service} published China base freight", "value": f"CNY {base:.2f}",
        "amount": str(base), "status": "sourced", "sourceName": "DHL Express China 2026 Service & Rate Guide",
        "source": tariff_url, "recordUrl": tariff_url, "recordLocator": tariff_locator,
        "effectiveDate": EDITION_START.isoformat(), "expiresAt": "2026-12-31T23:59:59+08:00",
        "conditions": QUOTE_SCOPE + " Fuel is separate from base freight.", "shippingRole": "carrier-base-tariff",
        "tariffSha256": TARIFF_DIGEST, "guidanceUrl": TARIFF + "#page=24", "tariffNoticeUrl": NOTICE,
    })
    try:
        if FUEL not in records:
            raise SourceError("The DHL China fuel schedule could not be opened.")
        start, end, percent = mainland_fuel(records[FUEL], today)
    except (SourceError, ValueError) as exc:
        if FUEL in records:
            note(FUEL, "unavailable", exc)
        result["reason"] = (f"DHL {service} publishes CNY {base:.2f} base freight for one eligible 0.5 kg parcel "
                            f"on {route} with mainland China billing. Current fuel and the full quote are pending verification.")
        return result

    note(FUEL, "opened", "Matched the dated China Time Definite fuel rate for the current week.")
    validity = {"effectiveDate": datetime.combine(start, clock_time.min, CN_TIME).isoformat(),
                "validUntil": end.isoformat(), "expiresAt": datetime.combine(end, clock_time(23, 59, 59), CN_TIME).isoformat()}
    result["rows"].append({
        **core, **validity, "label": "DHL China Time Definite fuel surcharge", "value": f"{percent:.2f}%",
        "ratePercent": str(percent), "unit": "percent of eligible charges", "status": "sourced",
        "sourceName": "DHL Express China fuel surcharge", "source": FUEL, "recordUrl": FUEL,
        "recordLocator": f"{FUEL_HEADING} > {start} to {end}",
        "conditions": "The China fuel rate applies to transportation and some additional charges when applicable.",
        "shippingRole": "carrier-fuel-surcharge",
    })
    total = (base * (1 + percent / 100)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    result["rows"].append({
        **core, **validity, **money_fields, "label": f"DHL {service} base freight and fuel benchmark",
        "value": f"CNY {total:.2f}", "amount": str(total), "status": "calculated",
        "sourceName": "DHL Express China published tariff and fuel surcharge", "source": tariff_url,
        "recordUrl": tariff_url, "recordLocator": tariff_locator + " + current China fuel rate", "guidanceUrl": FUEL,
        "formula": f"CNY {base:.2f} × (1 + {percent:.2f}%) = CNY {total:.2f}",
        "conditions": QUOTE_SCOPE, "shippingRole": "carrier-shipping-benchmark",
    })
    result["reason"] = (
        f"DHL {service} publishes CNY {base:.2f} in base freight on {route} for one eligible 0.5 kg chargeable parcel "
        f"with mainland China billing. Its fuel rate of {percent:.2f}% for {start} through {end} gives a CNY {total:.2f} "
        "base-and-fuel benchmark. The shipment still needs a quote for its applicable surcharges, customs and other charges."
    )
    return result

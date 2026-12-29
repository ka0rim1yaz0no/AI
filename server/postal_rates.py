"""Read the USPS retail small-packet tariff for a specified US-to-China parcel."""
import http.client
import os
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from html import unescape
from functools import lru_cache
from threading import Lock
from urllib.parse import quote, urlsplit

from sources import SourceError, clipped, in_parallel, now, read_public


COUNTRY = "https://pe.usps.com/text/imm/ce_009.htm"
NOTICE = "https://pe.usps.com/text/dmm300/Notice123.htm"
PHYSICAL = "https://pe.usps.com/text/imm/immc2_022.htm"
ELIGIBILITY = "https://pe.usps.com/text/imm/immc2_023.htm"
SERVICE = "First-Class Package International Service"
SERVICE_NAME = re.compile(r"\b(?:first[- ]class package international(?: service)?|FCPIS)\b", re.I)
POSTAL = re.compile(r"\b(?:USPS|US Postal Service|U\.S\. Postal Service)\b|美国邮政", re.I)
NUMBER = r"(?:\d{1,6}(?:\.\d{1,6})?|\.\d{1,6})"
PACKAGES = re.compile(r"(?<![\w.-])(\d{1,4}|one)\s+(?:parcels?|packages?|boxes|box|cartons?)\b", re.I)
WEIGHT = re.compile(
    rf"\b(?:packed weight|gross weight|(?:parcel|package|carton) weight)\s*[:=]?\s*({NUMBER})\s*"
    rf"(pounds?|lbs?|ounces?|oz|kilograms?|kgs?|grams?|g)\b(?:\.?\s+({NUMBER})\s*(?:ounces?|oz)\b)?", re.I,
)
DIMENSIONS = re.compile(
    rf"(?:^|[;,\n]\s*|\b(?:packed|parcel|package|carton)\s+)dimensions\s*[:=]?\s*"
    rf"({NUMBER})\s*(?:x|×|by)\s*({NUMBER})\s*(?:x|×|by)\s*({NUMBER})\s*(inches?|in|cm)\b", re.I,
)
VALUE = re.compile(rf"\bdeclared value\s*[:=]?\s*(?:US\$|USD|\$)\s*({NUMBER})(?!\d|[.,]\d)", re.I)
WEIGHT_TO_OZ = {"lb": Decimal(16), "oz": Decimal(1), "kg": Decimal(1000) / Decimal("28.349523125"),
                "g": Decimal(1) / Decimal("28.349523125")}
DESTINATION_EXCEPTIONS = re.compile(
    r"\b(?:Hong Kong|Maca[ou]|Taiwan|(?:from|origin:?) (?:mainland )?China|"
    r"(?:from|to) (?:Canada|Mexico|Japan|Australia|Philippines|Vietnam|South Korea|United Kingdom|Europe)|"
    r"China to (?:the )?U\.?S\.?)\b|香港|澳门|澳門|台湾|臺灣", re.I,
)
UNSUPPORTED = re.compile(r"\b(?:commercial (?:base|plus|rate)|DDP|roll(?:ed)? (?:tube|package)|(?:tube|cylinder) packaging)\b", re.I)
OTHER_SHIPPING_SERVICE = re.compile(r"\b(?:pallets?|FCL|LCL|container load|ocean freight|sea freight|air freight|air cargo|"
                                   r"DHL|FedEx|UPS|Maersk|SF Express)\b|海运|空运|整柜|拼箱|托盘|顺丰", re.I)
REFRESH_POSTAGE = re.compile(r"\b(?:recheck|refresh|verify again|check again|latest|current(?:ly)?|today|as of now)\b|今天|最新|重新查询", re.I)
ALTERNATIVE = re.compile(rf"\s*(?:[-–—±/]|\b(?:to|or|and)\b)\s*(?:\$|USD\s*)?{NUMBER}", re.I)


def plain(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def only_value(values, message):
    if len(values) != 1:
        raise SourceError(message)
    return next(iter(values))


def shipment_matches(pattern, query):
    for match in pattern.finditer(query):
        if ALTERNATIVE.match(query, match.end()):
            raise SourceError("Supply a single parcel specification instead of a range or alternatives.")
        yield match.groups()


def shipment(query):
    counts = {1 if m[1].lower() == "one" else int(m[1]) for m in PACKAGES.finditer(query)}
    if counts != {1} or re.search(r"\b(?:or|to|and)\s+(?:one|1)\s+(?:parcel|package|box|carton)\b", query, re.I):
        raise SourceError("Confirm that the shipment is one parcel.")
    weights = set()
    for first, unit, rest in shipment_matches(WEIGHT, query):
        unit = unit.lower()
        basis = ("lb" if unit.startswith(("pound", "lb")) else "oz" if unit.startswith(("ounce", "oz")) else
                 "kg" if unit.startswith(("kilo", "kg")) else "g")
        if rest and basis != "lb":
            raise SourceError("Confirm one packed weight including the packaging.")
        weights.add(Decimal(first) * WEIGHT_TO_OZ[basis] + Decimal(rest or 0))
    weight = only_value(weights, "Supply one packed parcel weight with units.")
    sizes = set()
    for length, width, height, unit in shipment_matches(DIMENSIONS, query):
        factor = Decimal("2.54") if unit.lower() == "cm" else Decimal(1)
        sizes.add(tuple(sorted((Decimal(n) / factor for n in (length, width, height)), reverse=True)))
    size = only_value(sizes, "Supply one set of packed dimensions with inches or cm.")
    value = only_value({Decimal(n) for n, in shipment_matches(VALUE, query)}, "Supply the parcel's declared value in USD.")
    if weight <= 0 or min(size) <= 0:
        raise SourceError("The packed weight and dimensions must be positive.")
    return weight, size, value


def country_group(html):
    body = plain(html)
    if not re.search(r"<title[^>]*>\s*China\s*\|\s*Postal Explorer\s*</title>", html, re.I):
        raise SourceError("The publisher response did not identify the China country listing.")
    lines = set(re.findall(
        re.escape(SERVICE) + r"\s*\(\s*250\s*\)\s*Price Group (\d+)\s*"
        r"Refer to Notice 123\s*,\s*Price List\s*,\s*for the applicable retail, Commercial Base, or Commercial Plus price\.\s*"
        r"Weight Limit:\s*(\d+(?:\.\d+)?)\s*(?:lbs?\.?|pounds?)",
        body, re.I,
    ))
    group, pounds = only_value(lines, "The China country record did not expose one service price group and weight limit.")
    return group, Decimal(pounds) * 16


def physical_limits(html):
    body = plain(html)
    part = re.search(r"251\.22 Dimensions\s*[^\w]*\s*Other Than Rolls\b(.*?)251\.23 Dimensions", body, re.I)
    if not part:
        raise SourceError("USPS did not expose its rectangular parcel dimensions.")
    limits = []
    for field in ("minimum length", "minimum height", "maximum length", "combined"):
        numbers = re.findall(r"\b"+field+r":\s*(\d+(?:\.\d+)?) inches", part[1], re.I)
        limits.append(Decimal(only_value(set(numbers), "The published dimension limit could not be matched: "+field+".")))
    return tuple(limits)


def value_limit(html):
    body = plain(html)
    limits = re.findall(r"(?:the maximum value cannot exceed|maximum value is)\s*\$([\d,]+(?:\.\d{2})?)\b", body, re.I)
    value = only_value({Decimal(n.replace(",", "")) for n in limits}, "USPS did not confirm the service's value limit.")
    return value


def rate(html, group, weight, checked):
    html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", html, flags=re.I | re.S)
    dates = set(re.findall(r"\bNotice 123\s*[^\w ]{0,8}\s*Effective\s+([A-Za-z]+ \d{1,2}, \d{4})\b", plain(html), re.I))
    date_text = only_value(dates, "USPS Notice 123 did not expose a unique effective date.")
    effective = datetime.strptime(date_text, "%B %d, %Y").date()
    # On a transition date, wait until the published day has started across US origins.
    if effective > (checked - timedelta(hours=10)).date():
        raise SourceError("The published tariff is future-dated for a US-origin parcel.")
    has_service = retail = False
    anchor = ""
    matches = set()
    for node in re.finditer(r"<(h[1-6]|table)\b[^>]*>(.*?)</\1>", html, re.I | re.S):
        tag, markup = node[1].lower(), node[2]
        if tag in ("h1", "h2", "h3", "h4"):
            has_service = plain(markup).strip(" ®") == SERVICE
            retail = False
        elif tag == "h5":
            retail = has_service and plain(markup) == "Retail Packages"
            if retail:
                anchor_match = re.search(r"<a\b[^>]*\bid\s*=\s*([\"'])([A-Za-z0-9_. -]{1,100})\1", markup, re.I)
                anchor = quote(anchor_match[2]) if anchor_match else ""
        elif tag == "table" and retail:
            matches.update((band, amount, anchor) for band, amount in tariff_cells(markup, group, weight))
    band, amount, anchor = only_value(matches, "The USPS retail table did not identify an unambiguous postage row.")
    return effective.isoformat(), band, amount, NOTICE + ("#" + anchor if anchor else "")


def tariff_cells(markup, group, weight):
    rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", markup, re.I | re.S)
    headings = [
        [plain(cell) for cell in re.findall(r"<th\b[^>]*>(.*?)</th>", row, re.I | re.S)]
        for row in rows[:2]
    ]
    if (len(headings) != 2 or headings[0] != ["Weight Not Over (oz.)", "Price Groups"]
            or group not in headings[1] or len(headings[1]) != len(set(headings[1]))):
        return set()
    column = headings[1].index(group) + 1
    matches = set()
    for row in rows[2:]:
        cells = [plain(cell) for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.I | re.S)]
        if len(cells) != len(headings[1]) + 1:
            continue
        band = re.fullmatch(r"(\d+)\s*[-–—\ufffd]\s*(\d+)", cells[0])
        amount = re.fullmatch(r"\$?(\d+\.\d{2})", cells[column])
        if band and amount and int(band[1]) <= weight <= int(band[2]):
            matches.add((f"{band[1]}–{band[2]}", Decimal(amount[1])))
    return matches


def fetch_record(url, deadline):
    expected = urlsplit(url)

    def guard(value):
        actual = urlsplit(value)
        if (actual.scheme != "https" or actual.netloc != expected.netloc or actual.path.lower() != expected.path.lower()
                or actual.query):
            raise SourceError("The USPS source redirected away from its official record.")

    try:
        return read_public(url, guard=guard, limit=2_500_000, until=deadline)[1]
    except (OSError, UnicodeError, ValueError, LookupError, http.client.HTTPException) as exc:
        raise SourceError("The USPS publisher record could not be opened.") from exc


def domestic_retail_rate(html, as_of, pounds=1, *, zone=1):
    """Read the whole-pound retail tariff for the selected postal zone."""
    if type(zone) is not int or not 1 <= zone <= 9:
        raise ValueError("USPS Ground Advantage retail zones run from 1 to 9.")
    effective_text, = set(re.findall(r"\bNotice 123\s*[^\w ]{0,8}\s*Effective\s+([A-Za-z]+ \d{1,2}, \d{4})\b", plain(html), re.I))
    effective = datetime.strptime(effective_text, "%B %d, %Y").date()
    if effective > (as_of - timedelta(hours=10)).date():
        raise ValueError("The USPS price list is future-dated.")
    headings = re.finditer(r"<h[2-5]\b[^>]*>(.*?)</h[2-5]>", html, re.I | re.S)
    for heading in headings:
        title = plain(heading[1]).replace("®", "").strip()
        if not re.fullmatch(r"USPS Ground Advantage\s*[-–—]\s*Retail", title, re.I):
            continue
        table = re.search(r"<table\b[^>]*>(.*?)</table>", html[heading.end():], re.I | re.S)
        if not table:
            continue
        cells = [[plain(cell) for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.I | re.S)]
                 for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.I | re.S)]
        if (len(cells) < 3 or not cells[0] or not cells[0][0].startswith("Weight Not Over")
                or cells[1] != list(map(str, range(1, 10)))):
            continue
        amount, = {Decimal(row[zone].lstrip("$")) for row in cells[2:] if len(row) == 10
                   and row[0] in {str(pounds), f"{pounds} lb", f"{pounds} lb."}
                   and re.fullmatch(r"\$?\d+\.\d{2}", row[zone])}
        if amount <= 0:
            raise ValueError("Invalid USPS postage.")
        anchor = re.search(r'<a\b[^>]*\bid=[\"\']([A-Za-z0-9_. -]+)[\"\']', heading[1], re.I)
        return amount, effective.isoformat(), NOTICE + ("#" + quote(anchor[1]) if anchor else "")
    raise ValueError(f"USPS Ground Advantage retail Zone {zone} was not found.")


_domestic_notice_lock = Lock()


@lru_cache(maxsize=2)
def _domestic_notice(hour):
    try:
        return fetch_record(NOTICE, time.monotonic() + 3), datetime.now(timezone.utc)
    except SourceError:
        return None


def _domestic_publication(hour, pounds, zone):
    with _domestic_notice_lock:
        publication = _domestic_notice(hour)
    if not publication:
        return None
    html, checked = publication
    try:
        amount, effective, url = domestic_retail_rate(html, checked, pounds, zone=zone)
    except (SourceError, ValueError):
        return None
    band = f"{pounds} {'pound' if pounds == 1 else 'pounds'}"
    return {"label":f"USPS Ground Advantage · Zone {zone} parcel up to {band}", "value":f"USD {amount:.2f}",
            "amount":str(amount), "unit":"USD per eligible parcel", "currency":"USD", "country":"US",
            "sourceName":"USPS", "source":url, "recordUrl":url,
            "recordLocator":f"Notice 123 > Ground Advantage–Retail > Retail Parcels > {band} > Zone {zone}",
            "status":"sourced", "checkedAt":checked.isoformat(), "effectiveDate":effective,
            "conditions":f"Public retail postage for one eligible parcel up to {band} in USPS Zone {zone}. "
                         "Packed weight, dimensions and the origin and destination ZIP codes determine the applicable charge."}


def us_domestic_postage(weight_lb=None, *, zone=1):
    if (os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes")
            or type(zone) is not int or not 1 <= zone <= 9):
        return None
    try:
        weight = Decimal(str(weight_lb)) if weight_lb is not None else Decimal(1)
    except (InvalidOperation, ValueError):
        return None
    if not weight.is_finite() or not 0 < weight <= 70:
        return None
    pounds = int(weight.to_integral_value(rounding=ROUND_CEILING))
    return _domestic_publication(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H"), pounds, zone)


@lru_cache(maxsize=2)
def _local_options(hour):
    """Use the same dated notice and postal zone for every what-if weight."""
    entries = []
    for pounds in (1, 2, 5):
        row = _domestic_publication(hour, pounds, 1)
        if not row:
            if pounds == 1:
                return None
            continue
        if not entries or all(row[key] == entries[0][key] for key in ("checkedAt", "effectiveDate", "recordUrl")):
            entries.append({**row, "weightLb": pounds, "zone": 1})
    return {**entries[0], "alternatives": entries[1:]}


def local_postage_options():
    """Published retail postage scenarios for one local sale, never a label purchase."""
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return None
    from copy import deepcopy
    return deepcopy(_local_options(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")))


def domestic_letter_price(html, checked):
    """Read the one-ounce stamped table and its nonmachinable surcharge."""
    notice = plain(html)
    effective_text, = set(re.findall(r"\bNotice 123\s*[^\w ]{0,8}\s*Effective\s+([A-Za-z]+ \d{1,2}, \d{4})\b", notice, re.I))
    effective = datetime.strptime(effective_text, "%B %d, %Y").date()
    if effective > (checked - timedelta(hours=10)).date():
        raise ValueError("The USPS price list is future-dated.")
    heading = next((match for match in re.finditer(r"<h[3-5]\b[^>]*>(.*?)</h[3-5]>", html, re.I | re.S)
                    if plain(match[1]).startswith("Letters (Stamped)")), None)
    if not heading:
        raise ValueError("The USPS stamped letter table was not found.")
    table = re.search(r"^\s*<table\b[^>]*>(.*?)</table>", html[heading.end():], re.I | re.S)
    if not table:
        raise ValueError("The USPS stamped letter table was not found.")
    rows = [[plain(cell) for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.I | re.S)]
            for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table[1], re.I | re.S)]
    base, = {Decimal(row[1].lstrip("$")) for row in rows if len(row) == 2 and row[0] == "1"
             and re.fullmatch(r"\$?\d+\.\d{2}", row[1])}
    footnote = plain(html[heading.end():]).split("USPS Ground Advantage", 1)[0]
    surcharge, = {Decimal(rate) for rate in re.findall(r"subject to the \$(\d+\.\d{2}) nonmachinable surcharge", footnote, re.I)}
    if base <= 0 or surcharge <= 0:
        raise ValueError("The USPS stamped letter prices are invalid.")
    return base, surcharge, effective.isoformat()


def us_domestic_nonmachinable_letter():
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return None
    with _domestic_notice_lock:
        publication = _domestic_notice(datetime.now(timezone.utc).strftime("%Y-%m-%dT%H"))
    if not publication:
        return None
    html, checked = publication
    try:
        base, surcharge, effective = domestic_letter_price(html, checked)
    except ValueError:
        return None
    amount = base + surcharge
    return {"label":"USPS First-Class stamped letter with nonmachinable surcharge", "value":f"USD {amount:.2f}",
            "amount":str(amount), "unit":"USD per eligible letter", "currency":"USD", "country":"US",
            "sourceName":"USPS", "source":NOTICE, "recordUrl":NOTICE,
            "recordLocator":"Notice 123 > First-Class Mail > Retail—Single Piece > Letters (Stamped) > 1 oz and footnote 1",
            "status":"sourced", "checkedAt":checked.isoformat(), "effectiveDate":effective,
            "conditions":(f"Eligible stamped domestic letter up to one ounce, with USD {base:.2f} base postage and "
                          f"USD {surcharge:.2f} nonmachinable surcharge. This modeled letter is untracked.")}


def publisher_records(result, endpoints):
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        raise SourceError("Live USPS rate lookup is disabled.")
    deadline = time.monotonic() + 6
    checked = now()
    bodies = {}
    for url, html, error in in_parallel([(url, fetch_record, (url, deadline)) for url in endpoints], workers=len(endpoints)):
        result["attempts"].append({"sourceName": "USPS Postal Explorer", "url": url, "checkedAt": checked,
                                   "status": "unavailable" if error else "opened",
                                   "reason": clipped(error, 200) if error else "Opened the official USPS record."})
        if not error:
            bodies[url] = html
    if len(bodies) != len(endpoints):
        raise SourceError("A required USPS tariff or mailing-standards record could not be verified.")
    return checked, bodies


def price_group_row(group, checked, variant):
    return {"label": "USPS China retail service price group", "value": group, "quantity": "1 parcel",
            "unit": "USPS price group", "country": "China", "sourceName": "USPS China Country Listing",
            "source": COUNTRY, "recordUrl": COUNTRY, "status": "sourced", "checkedAt": checked, "variant": variant,
            "recordLocator": f"China > {SERVICE} (250) > Price Group {group}",
            "conditions": "Mainland China country service record. Check its contents restrictions and customs instructions."}


def lookup_usps_benchmark(direction, variant=None, query=""):
    """Return the first official small-parcel band as a display-only comparison."""
    if (direction != "US_CN" or any(pattern.search(query) for pattern in
            (DESTINATION_EXCEPTIONS, UNSUPPORTED, OTHER_SHIPPING_SERVICE, SERVICE_NAME, WEIGHT, DIMENSIONS, VALUE))):
        return None
    if any(int(hit[1]) != 1 for hit in PACKAGES.finditer(query) if hit[1].isdigit()):
        return None
    result = {"rows": [], "attempts": [], "reason": "", "benchmark": True}
    try:
        checked, bodies = publisher_records(result, (COUNTRY, NOTICE))
        group, maximum = country_group(bodies[COUNTRY])
        day, band, amount, record = rate(bodies[NOTICE], group, Decimal(1), datetime.fromisoformat(checked))
        if Decimal(band.partition("–")[2]) > maximum:
            raise SourceError("The lowest published tariff band exceeds the service's country weight limit.")
        parcel = f"One eligible rectangular small parcel in the {band} oz tariff band"
        result["rows"] = [
            {"label": "USPS published small-parcel postage benchmark", "value": f"USD {amount:,.2f}", "amount": str(amount),
             "currency": "USD", "unit": "USD per parcel", "quantity": "1 parcel", "country": "China",
             "sourceName": "USPS Notice 123", "source": record, "recordUrl": record, "status": "sourced",
             "checkedAt": checked, "observationDate": checked[:10], "effectiveDate": day, "variant": parcel,
             "shippingTerms": "United States → mainland China, USPS retail base postage",
             "recordLocator": f"Notice 123 > International > {SERVICE} > Retail Packages > Price Group {group} > {band} oz",
             "conditions": (f"Applies to {parcel.lower()}. Packed weight, size, value and contents eligibility still need confirmation"
                            + (f" for {clipped(variant,100)}" if variant else "")
                            + ". Duties, taxes and extra services are separate."),
             "displayOnly": True, "useForCost": False},
            price_group_row(group, checked, parcel),
        ]
        result["reason"] = (f"USPS publishes USD {amount:,.2f} in base postage for one eligible {band} oz parcel from the U.S. "
                            f"to mainland China under Notice 123 effective {day}. Use the packed weight, size, declared value and contents "
                            "to confirm which service and rate apply to the product.")
    except (SourceError, ValueError) as exc:
        result["reason"] = f"USPS postage benchmark is pending verification. {clipped(exc, 220)}"
    return result


def carry_postage(previous, query, direction, variant, quantity, freight, as_of):
    """Keep the dated rate when the same order explicitly uses it as scenario freight."""
    if (not previous or direction != "US_CN" or previous.get("direction") != direction or not quantity or
        previous.get("economicInputs", {}).get("quantity") != quantity or freight is None or
        any(pattern.search(query) for pattern in (PACKAGES, WEIGHT, DIMENSIONS, VALUE, DESTINATION_EXCEPTIONS,
                                                  UNSUPPORTED, SERVICE_NAME, REFRESH_POSTAGE))):
        return None
    rows = next((section["items"] for section in previous.get("sections", []) if section.get("title") == "Official USPS parcel rate"), [])
    rate = next((row for row in rows if row.get("label") == "USPS published base postage" and row.get("variant") == variant), None)
    if not rate:
        return None
    try:
        checked = datetime.fromisoformat(rate["checkedAt"])
        current = datetime.fromisoformat(as_of)
        matched_amount = Decimal(rate["amount"]) == Decimal(str(freight))
    except (ArithmeticError, KeyError, TypeError, ValueError):
        return None
    if (not matched_amount or checked.tzinfo is None or current.tzinfo is None or checked > current
            or checked.astimezone(timezone.utc).date() != current.astimezone(timezone.utc).date()):
        return None
    return {"rows": rows, "attempts": [], "reason": (
        f"This scenario uses the previously checked USPS base postage of {rate['value']} for the same parcel. "
        "The official rate and original check date are in the evidence.")}


def lookup_usps(query, direction, variant=None):
    """Return evidence for base postage only. Leave the all-in freight input pending."""
    if not (POSTAL.search(query) or SERVICE_NAME.search(query)):
        return None
    result = {"rows": [], "attempts": [], "reason": ""}
    try:
        if direction != "US_CN" or DESTINATION_EXCEPTIONS.search(query):
            raise SourceError("The public USPS tariff lookup covers US-origin parcels to mainland China.")
        if UNSUPPORTED.search(query) or not SERVICE_NAME.search(query):
            raise SourceError("Specify USPS First-Class Package International Service retail postage for one rectangular parcel.")
        weight, size, declared = shipment(query)
        checked, bodies = publisher_records(result, (COUNTRY, NOTICE, PHYSICAL, ELIGIBILITY))
        group, maximum = country_group(bodies[COUNTRY])
        min_length, min_height, max_length, max_combined = physical_limits(bodies[PHYSICAL])
        if weight > maximum or not min_length <= size[0] <= max_length or size[1] < min_height or sum(size) > max_combined:
            raise SourceError("The parcel falls outside the published USPS weight or size limits for this service.")
        if declared > value_limit(bodies[ELIGIBILITY]):
            raise SourceError("The parcel exceeds the published USPS declared-value limit for this service.")
        day, band, amount, notice_record = rate(
            bodies[NOTICE], group, weight.to_integral_value(rounding=ROUND_CEILING), datetime.fromisoformat(checked))
        scope = "United States → mainland China"
        result["rows"] = [
            {"label": "USPS published base postage", "value": f"USD {amount:,.2f}", "amount": str(amount),
             "currency": "USD", "unit": "USD per parcel", "quantity": "1 parcel", "country": "China",
             "sourceName": "USPS Notice 123", "source": notice_record, "recordUrl": notice_record, "status": "sourced",
             "checkedAt": checked, "effectiveDate": day, "variant": variant, "shippingTerms": f"{scope}, retail base postage",
             "recordLocator": f"Notice 123 > International > {SERVICE} > Retail Packages > Price Group {group} > {band} oz",
             "conditions": (f"One rectangular parcel at {weight:.3f} oz, "
                            f"{' × '.join(format(n, '.3f') for n in size)} in and USD {declared:,.2f} declared value. "
                            "Base postage only. Confirm contents, customs eligibility, taxes and extra services separately."),
             "displayOnly": True, "useForCost": False},
            price_group_row(group, checked, variant),
        ]
        result["reason"] = (f"USPS lists USD {amount:,.2f} in retail base postage for this one parcel to mainland China "
                            f"under Notice 123 effective {day}. Import charges and contents acceptance remain separate.")
    except (SourceError, ValueError) as exc:
        result["reason"] = f"USPS postage is pending verification. {clipped(exc, 220)}"
    return result

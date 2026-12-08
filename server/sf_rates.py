"""Verify SF International's public tariff and weekly mainland-paid fuel rate."""
import hashlib
import http.client
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlsplit, urlunsplit

from cn_market_charts import ChartPage
from postal_rates import PACKAGES
from sources import SourceError, clipped, in_parallel, now, read_public


INDEX = "https://www.sf-international.com/cn/sc/support/querySupport/fee_rate"
FUEL = "https://www.sf-express.com/chn/sc/support-more/international_fuel_surcharge_introduction"
TARIFF = ("https://www.sf-international.com/cms/cms-service/admin/file/get/"
          "d47b68236d174adea90e2ba383d072001488926341242949632.pdf")
# The inspected PDF maps e.g. U.S.A. to Zone 6 (page 2) and prices Economy Express
# Parcels, 0.5 kg chargeable, China export shipper-pay at RMB 299 (page 4).
TARIFF_DIGEST = "c3a7a8ea93a91efff6fdd55acc3c90d2ecaf2b0c0df3ffe87a71c9022317ff97"
ZONE = 6
BASE = Decimal("299.00")
EFFECTIVE = date(2026, 1, 20)
CN_TIME = timezone(timedelta(hours=8))
WINDOW = re.compile(r"(20\d{2})年(\d{1,2})月(\d{1,2})日\s*[-–—－至]\s*(?:(20\d{2})年)?(\d{1,2})月(\d{1,2})日")
PERCENT = re.compile(r"\d{1,3}(?:\.\d{1,2})?%")
FUEL_HEADERS = (
    (("生效期", "3", "1"), ("燃油附加费费率", "1", "4")),
    (("欧美以外国家和地区付款的进出口业务", "1", "2"), ("欧美国家付款的进出口业务", "2", "1"), ("适用产品", "2", "1")),
    (("中国内地", "1", "1"), ("中国香港，澳门，台湾地区及亚洲等地区付款的进出口业务", "1", "1")),
)
UNSUPPORTED = re.compile(
    r"\b(?:Hong Kong|Maca[ou]|Taiwan|Puerto Rico|Guam|military mail|APO|FPO|"
    r"(?:from|origin:?) (?:the )?(?:US|USA|United States|Canada|Japan)|"
    r"(?:to|destination:?) (?:the )?(?:Canada|Mexico|Japan|Australia|Philippines|Vietnam|Germany|United Kingdom)|"
    r"pallets?|FCL|LCL|container load|ocean freight|sea freight|air freight|air cargo|DDP|"
    r"DHL|FedEx|UPS|USPS|Maersk|(?:China Post|EMS)|expected fuel rate|"
    r"battery|batteries|lithium|pesticides?|alcohol|spirits|wine|liquor|beer|vodka|whisk(?:y|ey)|"
    r"tequila|rum|gin|brandy|champagne|flammable|"
    r"hazmat|dangerous (?:goods|cargo)|aerosols?|perfumes?|weapons?|ammunition|explosives?|"
    r"hazardous|medical|medicine|pharmaceuticals?|vapes?|cannabis|liquids?)\b|"
    r"香港|澳门|澳門|台湾|臺灣|海运|空运|整柜|拼箱|托盘|电池|易燃|危险品|酒精|酒类|液体|药品", re.I)


def china_export_tariff(html, today):
    """Find the publisher's currently indexed mainland export PDF for this year."""
    matches = set()
    for link in ChartPage(html).root.elements("a"):
        title = next(link.elements(css="title"), None)
        subject = next(link.elements(css="sub_title"), None)
        if not title or not subject or not re.fullmatch(fr"{today.year}年中国内[陆地]出口", title.text()):
            continue
        if not re.fullmatch(r"国际标快\s*&\s*国际特惠公布价格表", subject.text()):
            continue
        target = urlsplit(link.attrs.get("href", ""))
        if (target.scheme != "https" or target.netloc != "www.sf-international.com" or target.fragment or
                not re.fullmatch(r"/cms/cms-service/admin/file/get/[a-f0-9]{40,80}\.pdf", target.path)):
            raise SourceError("The tariff link was outside the official SF International file directory.")
        matches.add(urlunsplit((target.scheme, target.netloc, target.path, "", "")))
    if len(matches) != 1:
        raise SourceError("SF's current index did not identify one mainland export tariff for this year.")
    return matches.pop()


def row_headers(row):
    return tuple((cell.text(), cell.attrs.get("rowspan", "1"), cell.attrs.get("colspan", "1"))
                 for cell in row.elements() if cell.tag in {"th", "td"})


def date_window(text):
    match = WINDOW.fullmatch(text)
    if not match:
        return None
    start = date(*(int(value) for value in match.groups()[:3]))
    end_month = int(match[5])
    end_year = int(match[4]) if match[4] else start.year + (end_month < start.month)
    end = date(end_year, end_month, int(match[6]))
    return (start, end) if 0 <= (end - start).days <= 35 else None


def mainland_paid_fuel(html, today):
    """Match the Economy Express row to its date and mainland payer column."""
    matches = set()
    tables = []
    for table in ChartPage(html).root.elements("table"):
        rows = list(table.elements("tr"))
        if tuple(row_headers(row) for row in rows[:3]) == FUEL_HEADERS:
            tables.append(rows[3:])
    if len(tables) != 1:
        raise SourceError("SF did not expose one fuel schedule with a mainland payer column.")
    window, remaining = None, 0
    for row in tables[0]:
        cells = list(row_headers(row))
        if not cells:
            continue
        if len(cells) == 5:
            window = date_window(cells[0][0])
            remaining = int(cells[0][1]) if cells[0][1] in {"1", "2", "3"} else 0
            cells = cells[1:]
        if not window or remaining < 1 or len(cells) != 4 or any(c[1:] != ("1", "1") for c in cells):
            continue
        remaining -= 1
        start, end = window
        products = {item.strip() for item in re.split(r"[、，,]", cells[-1][0])}
        if start <= today <= end and "国际特惠" in products and PERCENT.fullmatch(cells[0][0]):
            matches.add((start, end, Decimal(cells[0][0][:-1])))
    if len(matches) != 1:
        raise SourceError("SF's fuel table did not expose an unambiguous Economy Express rate for today's date.")
    return matches.pop()


def fetch_record(url, deadline, *, pdf=False):
    expected = urlsplit(url)

    def guard(target):
        actual = urlsplit(target)
        if (actual.scheme, actual.netloc, actual.path.rstrip("/"), actual.query) != (
                "https", expected.netloc, expected.path.rstrip("/"), ""):
            raise SourceError("SF's record redirected outside its verified publisher path.")

    try:
        return read_public(url, guard=guard, limit=1_600_000 if not pdf else 800_000, until=deadline, pdf_data=pdf)[1]
    except (OSError, UnicodeError, ValueError, LookupError, http.client.HTTPException) as exc:
        raise SourceError("The SF publisher record could not be opened.") from exc


def lookup_sf_benchmark(direction, variant=None, query=""):
    """Return public shipper-pay references without binding them to an actual order."""
    if direction != "CN_US" or UNSUPPORTED.search(f"{variant or ''} {query}") or any(
            int(hit[1]) != 1 for hit in PACKAGES.finditer(query) if hit[1].isdigit()):
        return None
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return None
    result = {"rows": [], "attempts": [], "reason": "", "benchmark": True}
    stamp = now()
    today = datetime.fromisoformat(stamp).astimezone(CN_TIME).date()
    deadline = time.monotonic() + 6

    def note(url, status, explanation):
        result["attempts"].append({"sourceName": "SF International", "url": url, "checkedAt": stamp,
                                   "status": status, "reason": clipped(explanation, 210)})

    pages = {}
    for url, page, error in in_parallel([(url, fetch_record, (url, deadline)) for url in (INDEX, FUEL)], workers=2):
        if error:
            note(url, "unavailable", error)
        else:
            pages[url] = page
    parcel = "One eligible Economy Express parcel at 0.5 kg chargeable weight"
    core = {"country": "United States", "checkedAt": stamp, "observationDate": stamp[:10], "variant": parcel,
            "quantity": "1 eligible parcel", "shippingTerms": "Mainland China → USA, SF Economy Express, mainland China payer",
            "displayOnly": True, "useForCost": False}
    start = end = percent = None
    if FUEL in pages:
        try:
            start, end, percent = mainland_paid_fuel(pages[FUEL], today)
            validity = {"effectiveDate": datetime(start.year,start.month,start.day,tzinfo=CN_TIME).isoformat(),
                        "validUntil": end.isoformat(),
                        "expiresAt": datetime(end.year,end.month,end.day,23,59,59,tzinfo=CN_TIME).isoformat()}
            note(FUEL, "opened", "Matched the current Economy Express mainland-payer fuel surcharge.")
            result["rows"].append({**core, **validity, "label": "SF Economy Express mainland-paid fuel surcharge", "value": f"{percent:.2f}%",
                                   "unit": "percent of base freight", "ratePercent": str(percent), "status": "sourced",
                                   "sourceName": "SF Express fuel surcharge", "source": FUEL, "recordUrl": FUEL,
                                   "recordLocator": f"International fuel surcharge > {start} to {end} > mainland China payer > Economy Express",
                                   "conditions": "Surcharge multiplies the applicable base freight. Eligibility, payer location and the quote's shipment date must match.",
                                   "shippingRole": "carrier-fuel-surcharge"})
        except (SourceError, ValueError) as exc:
            note(FUEL, "unavailable", str(exc))

    active = None
    try:
        if INDEX not in pages:
            raise SourceError("The current SF rate index could not be opened.")
        active = china_export_tariff(pages[INDEX], today)
        note(INDEX, "opened", "Identified the mainland export tariff linked by SF for this year.")
        if active != TARIFF or not EFFECTIVE <= today or today.year != EFFECTIVE.year:
            raise SourceError("The rate index points to an edition whose U.S. Economy Express row still needs verification.")
        body = fetch_record(active, deadline, pdf=True)
        if not body.startswith(b"%PDF-") or hashlib.sha256(body).hexdigest() != TARIFF_DIGEST:
            raise SourceError("The active tariff PDF changed from the reviewed document.")
        note(active, "opened", "Verified the exact previously reviewed PDF against SF's current index and its SHA-256.")
    except (SourceError, ValueError) as exc:
        if INDEX in pages:
            note(active or INDEX, "unavailable", str(exc))
        result["reason"] = "SF base freight is pending verification. " + clipped(exc, 235)
        if percent is not None:
            result["reason"] += f" SF published a {percent:.2f}% mainland-paid Economy Express fuel rate for {start} through {end}."
        return result

    scope = ("Chargeable weight is the greater of packed gross weight and volume in cm³ divided by 5,000. "
             "Confirm parcel dimensions, contents, declared value and collection and delivery postal codes. "
             "Remote-area and handling fees, customs duties and taxes are separate.")
    tariff_url = active + "#page=4"
    result["rows"].insert(0,{**core, "label": "SF published Economy Express base freight", "value": f"CNY {BASE:,.2f}",
                            "currency": "CNY", "amount": str(BASE), "unit": "CNY per eligible parcel", "status": "sourced",
                            "sourceName": "SF International mainland China export tariff", "source": tariff_url, "recordUrl": tariff_url,
                            "effectiveDate": EFFECTIVE.isoformat(), "recordLocator": f"Page 4 > Economy Express > Parcels > 0.5 kg > Zone {ZONE}",
                            "conditions": scope + " Fuel is separate from the base charge.", "shippingRole": "carrier-base-tariff",
                            "tariffSha256": TARIFF_DIGEST, "guidanceUrl": INDEX})
    if percent is None:
        result["reason"] = (f"SF publishes base freight of CNY {BASE:,.2f} for the eligible 0.5 kg parcel. "
                            "The currently applicable fuel surcharge remains pending.")
        return result

    subtotal = (BASE * (1 + percent / Decimal(100))).quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    result["rows"].append({**core, **validity, "label": "SF Economy Express base freight and fuel benchmark", "value": f"CNY {subtotal:,.2f}",
                           "currency": "CNY", "amount": str(subtotal), "unit": "CNY per eligible parcel", "status": "calculated",
                           "sourceName": "SF public tariff and fuel surcharge", "source": tariff_url, "recordUrl": tariff_url,
                           "recordLocator": f"Page 4 0.5 kg Zone {ZONE} tariff plus mainland-paid Economy Express fuel rate",
                           "formula": f"CNY {BASE:.2f} × (1 + {percent:.2f}%) = CNY {subtotal:.2f}",
                           "conditions": scope, "shippingRole": "carrier-shipping-benchmark", "guidanceUrl": FUEL})
    result["reason"] = (f"SF Economy Express publishes CNY {BASE:,.2f} in base freight for one eligible 0.5 kg chargeable parcel "
                        f"from mainland China to the U.S. plus {percent:.2f}% fuel for mainland China payment from {start} through {end}. "
                        f"Together they give a public benchmark of CNY {subtotal:,.2f} before other charges. "
                        "The product and shipment still need a route-specific quote.")
    return result

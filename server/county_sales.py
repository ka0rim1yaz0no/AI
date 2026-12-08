"""Exact public county retail and warehouse sales observations."""

from calendar import monthrange
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from io import StringIO
import json
import os
import re
from socket import gaierror
import time
import unicodedata
from urllib.parse import urlencode

from site_crawl import Robots, ScanStop, pace
from sources import SourceError, SourceHTTPError, now, read_public


HOST = "https://data.montgomerycountymd.gov"
SALES = HOST + "/resource/v76h-r7br.json"
BEER_SALES = HOST + "/resource/jiax-q27w.json"
SALES_EXPORT = HOST + "/resource/v76h-r7br.csv"
SALES_VIEWS = (SALES, BEER_SALES, SALES_EXPORT)
INVENTORY = HOST + "/resource/ib5t-5ncy.json"
INVENTORY_EXPORT = HOST + "/resource/ib5t-5ncy.csv"
PUBLISHER = "Montgomery County Alcohol Beverage Services"
MEASURE = r"(?P<number>[1-9]\d{0,3}(?:\.\d{1,3})?)\s*(?P<unit>ml|l|[- ]?pack|pk)"
PACKAGE = re.compile(rf"(?P<separator>[\s(-]+){MEASURE}\)?$", re.I)
PUBLIC_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,'’&()\-]{3,90}")
PRODUCT = re.compile(
    r"\b(?:vodka|tequila|gin|bourbon|whisk(?:e)?y|rum|brandy|cognac|liqueur|schnapps|beer|ale|lager|"
    r"wine|chardonnay|pinot|sauvignon|merlot|riesling|cabernet|champagne|prosecco|"
    r"allagash|don julio|bacardi|hennessy|crown royal|wild turkey|j[aä]germeister|jose cuervo|"
    r"jim beam|jack daniels|jameson|buffalo trace|fireball|smirnoff)\b",
    re.I,
)
PRIVATE = re.compile(r"\b(?:my|our|your|supplier|quote|order|address|checkout|password|customer|ebay|amazon|"
                     r"shipping|freight|cost|profit|contact|invoice|phone|email)\b", re.I)
BEER_PACK_SUFFIX = re.compile(
    r"\s+\d{1,3}/(?P<count>\d{1,3})\s+(?:NR|CANS?|BTL|BOTTLES?)\b"
    r"(?:\s*[-–]\s*(?P<volume>\d{1,3}(?:\.\d{1,3})?)\s*(?:FL\s*\.?\s*OZ|[O0]Z|(?<=\d)Z))?$", re.I,
)
NON_ALCOHOLIC = re.compile(r"\b(?:non[- ]?alcoholic|alcohol[- ]?free|n/?a|zero alcohol|0\.0+\s*%?)\b", re.I)
ROW_ID = re.compile(r"row-[A-Za-z0-9_.~-]{12,45}")
CODE = re.compile(r"\d{3,10}")
SALES_FIELDS = ":id,calendar_year,cal_month_num,item_code,item_description,item_type,rtl_sales,whs_sales"
INVENTORY_FIELDS = ":id,:updated_at,code,description,category,size,totalinventory,price"
TRANSIENT_IO = (TimeoutError, ConnectionError, gaierror)


class CountyTransportError(SourceError):
    """A bounded publisher request could not finish because of a transport issue."""


def words(value):
    return " ".join(re.findall(r"[A-Z0-9]+", unicodedata.normalize("NFKC", str(value or "")).upper()))


def package_size(number, unit):
    quantity = Decimal(number)
    unit = unit.strip(" -").lower()
    if unit in ("ml", "l"):
        return ("ml", quantity * (1000 if unit == "l" else 1))
    return ("pack", quantity) if quantity == quantity.to_integral_value() else None


def product_request(subject):
    if isinstance(subject, dict):
        subject = subject.get("name")
    if not isinstance(subject, str) or not PUBLIC_NAME.fullmatch(subject.strip()) or PRIVATE.search(subject):
        return None
    match = PACKAGE.search(subject.strip())
    if not match:
        return None
    public_name = subject.strip()[:match.start()]
    size = package_size(match["number"], match["unit"])
    return (words(public_name), size) if size and PRODUCT.search(public_name) else None


def eligible(subject):
    return product_request(subject) is not None


def exact_inventory(requested, item):
    name, size = requested
    description, listed = item.get("description"), item.get("size")
    if not isinstance(description, str) or not isinstance(listed, str):
        return False
    listed_size = re.fullmatch(MEASURE, listed.strip(), re.I)
    if not listed_size or package_size(listed_size["number"], listed_size["unit"]) != size:
        return False
    description = re.sub(r"\s*\(1 Bottle\)$", "", description, flags=re.I)
    declared_pack = PACKAGE.search(description)
    if size[0] == "pack":
        if not declared_pack or package_size(declared_pack["number"], declared_pack["unit"]) != size:
            return False
        description = BEER_PACK_SUFFIX.sub("", description[:declared_pack.start()].rstrip(" -"))
    elif declared_pack:
        if package_size(declared_pack["number"], declared_pack["unit"]) != size:
            return False
        description = description[:declared_pack.start()]
    return words(description) == name


def beer_pack(item):
    """Read the container count and fluid ounces from the county's labeled retail pack."""
    description, category, listed_size = (str(item.get(key) or "") for key in ("description", "category", "size"))
    if not re.search(r"\bbeer\b", category, re.I) or NON_ALCOHOLIC.search(f"{category} {description}"):
        return None
    declared = PACKAGE.search(description)
    listed = re.fullmatch(MEASURE, listed_size.strip(), re.I)
    if not declared or not listed or not (size := package_size(listed["number"], listed["unit"])):
        return None
    suffix = BEER_PACK_SUFFIX.search(description[:declared.start()].rstrip(" -")) if size[0] == "pack" else None
    if (not suffix or not suffix["volume"] or Decimal(suffix["count"]) != size[1]
            or package_size(declared["number"], declared["unit"]) != size):
        return None
    volume = Decimal(suffix["volume"])
    return (int(size[1]), volume) if 1 <= size[1] <= 48 and 0 < volume <= 64 else None


def open_record(url, deadline, policy=None, retry=True):
    if policy and not policy.allows(url):
        raise SourceError("The county portal does not permit this record lookup.")
    csv_data = url.startswith((SALES_EXPORT + "?", INVENTORY_EXPORT + "?"))
    types = {"csv_data": True} if csv_data else {}
    for attempt, timeout in enumerate((3.5, 4.5) if retry else (3.5,)):
        try:
            pace(HOST, policy.delay if policy else 1, deadline)
            final_url, result = read_public(url, redirects=0, json_data=bool(policy) and not csv_data, limit=90_000,
                                            until=deadline, socket_timeout=timeout, **types)
        except ScanStop as exc:
            raise CountyTransportError("The county request could not fit within the crawl delay and lookup budget.") from exc
        except TRANSIENT_IO as exc:
            if retry and attempt == 0 and deadline - time.monotonic() > 1.5:
                continue
            raise CountyTransportError("The county portal connection timed out or was interrupted.") from exc
        except SourceHTTPError as exc:
            if exc.status not in (502, 503, 504):
                raise
            raise CountyTransportError(f"The county portal was temporarily unavailable (HTTP {exc.status}).") from exc
        except SourceError as exc:
            if "time limit" not in str(exc) and "too long" not in str(exc):
                raise
            raise CountyTransportError("The county portal did not finish within the lookup budget.") from exc
        if final_url != url:
            raise SourceError("The county portal redirected away from the exact record.")
        return result


def county_policy(deadline):
    body = open_record(HOST + "/robots.txt", deadline)
    if not re.search(r"(?im)^\s*user-agent\s*:\s*\S+", body) or "<html" in body[:400].lower():
        raise SourceError("The county portal's crawl policy was unavailable.")
    return Robots(body)


def query(endpoint, policy, deadline, *, retry=True, **params):
    url = endpoint + "?" + urlencode({"$" + key: value for key, value in params.items()})
    try:
        body = open_record(url, deadline, policy, retry=retry)
        if endpoint in (SALES_EXPORT, INVENTORY_EXPORT):
            reader = csv.DictReader(StringIO(body), strict=True)
            if reader.fieldnames != params["select"].split(","):
                raise SourceError("The county export did not contain the requested fields.")
            entries = list(reader)
            if any(None in row or None in row.values() for row in entries):
                raise SourceError("The county export contained a malformed row.")
        else:
            entries = json.loads(body)
    except (ValueError, csv.Error) as exc:
        raise SourceError("The county dataset did not return a readable record.") from exc
    if not isinstance(entries, list) or any(not isinstance(row, dict) for row in entries):
        raise SourceError("The county dataset did not return the requested rows.")
    return url, entries


def amount(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{1,9}(?:\.\d{1,5})?", value):
        return None
    try:
        return Decimal(value)
    except InvalidOperation:
        return None


def evidence(item, url, row_id, column, stamp):
    return {
        "source": url, "recordUrl": url, "sourceName": PUBLISHER, "country": "US", "destinationRegion": "MD",
        "market": "Montgomery County, Maryland", "sku": item["code"], "variant": item["description"],
        "packSize": item["size"], "checkedAt": stamp, "recordLocator": f"Item {item['code']} · {row_id} · {column}",
        "status": "sourced", "displayOnly": True, "useForCost": False, "actionablePrice": False,
    }


def catalog_price(item, url, stamp, day):
    published = item.get(":updated_at")
    if not isinstance(published, str):
        return None
    if published.endswith("Z"):
        published = published[:-1] + "+00:00"
    try:
        observed = datetime.fromisoformat(published).date()
    except ValueError:
        return None
    level, price = amount(item.get("totalinventory")), amount(item.get("price"))
    age = (day - observed).days
    if price is None or price <= 0 or not 0 <= age <= 30:
        return None
    current = level is not None and level > 0 and age <= 7
    availability = "reported-available" if current else "reported-unavailable" if level == 0 else "not-reconfirmed"
    return {
        **evidence(item, url, item[":id"], "price", stamp),
        "label": "Montgomery County published retail price" if current else "Montgomery County catalog price",
        "value": f"USD {price:,.2f}",
        "amount": str(price), "currency": "USD", "unit": "listed bottle or pack", "observationDate": observed.isoformat(),
        "priceRole": "county-retail-ask" if current else "county-catalog-price", "availabilityStatus": availability,
        "countyCategory": item.get("category"),
        "conditions": ("County ABS inventory and price for the exact catalog item. Store availability, promotions, tax and delivery are separate."
                       if current else "Price in the dated county catalog. This record does not establish a currently available offer."),
    }


def latest_sales(item, entries, as_of):
    periods = {}
    for row in entries:
        row_id = row.get(":id")
        if not isinstance(row_id, str) or not ROW_ID.fullmatch(row_id) or row.get("item_code") != item["code"]:
            continue
        try:
            year, month = int(row["calendar_year"]), int(row["cal_month_num"])
            start = date(year, month, 1)
            end = date(year, month, monthrange(year, month)[1])
        except (KeyError, TypeError, ValueError):
            continue
        if not 0 <= (as_of - end).days <= 65:
            continue
        variants = periods.setdefault((start, end), {})
        if row_id in variants and variants[row_id] != row:
            return None
        variants[row_id] = row
    if not periods:
        return None
    dates, matches = max(periods.items())
    if len(matches) != 1:
        return None
    row_id, row = next(iter(matches.items()))
    return dates, row_id, row


def sales_rows(item, url, selected, stamp):
    dates, row_id, row = selected
    first, last = (d.isoformat() for d in dates)
    rows = []
    for key, channel, label in (
        ("rtl_sales", "county retail dispensaries", "Montgomery County retail cases sold"),
        ("whs_sales", "county warehouse sales to its licensees", "Montgomery County warehouse cases sold"),
    ):
        volume = amount(row.get(key))
        if volume is None:
            continue
        rows.append({
            **evidence(item, url, row_id, f"{key} for {first[:7]}", stamp), "label": label, "value": f"{volume:,f} cases",
            "quantity": str(volume), "unit": "source-reported cases", "periodStart": first, "periodEnd": last,
            "observationDate": last, "priceRole": "county-reported-sold-units",
            "conditions": f"Cases reported in {channel} for this item and calendar month. County transfers, other sellers and other markets are outside this measure.",
        })
    return rows


def read_sales(item, endpoint, day, stamp, policy, deadline):
    product_id = item["code"]
    earliest = day - timedelta(days=65)
    where = (f"item_code = '{product_id}' and (calendar_year > {earliest.year} or "
             f"(calendar_year = {earliest.year} and cal_month_num >= {earliest.month}))")
    scope_url, data = query(endpoint, policy, deadline, retry=False, select=SALES_FIELDS, where=where,
                            order="calendar_year DESC, cal_month_num DESC", limit=8)
    selected = latest_sales(item, data, day) if len(data) < 8 else None
    if not selected:
        return []
    dates, row_id, discovered = selected
    start = dates[0]
    exact_where = (f"item_code = '{product_id}' and calendar_year = {start.year} and "
                   f"cal_month_num = {start.month} and :id = '{row_id}'")
    try:
        sales_url, exact_rows = query(endpoint, policy, deadline, select=SALES_FIELDS, where=exact_where, limit=2)
    except CountyTransportError:
        rows = sales_rows(item, scope_url, selected, stamp)
        for row in rows:
            row["conditions"] += " Opened in the publisher's scoped results. The separate single-row recheck did not complete."
    else:
        if exact_rows != [discovered]:
            raise SourceError("The county sales row changed during the lookup.")
        rows = sales_rows(item, sales_url, selected, stamp)
    if endpoint != SALES:
        for row in rows:
            row["salesEvidenceMode"] = "alternate-publisher-record"
            row["conditions"] += " Verified through the county's alternate public record after the primary request timed out."
    return rows


def alternate_sales(item, day, stamp, policy, deadline):
    endpoints = (BEER_SALES, SALES_EXPORT) if re.search(r"\bbeer\b", str(item.get("category")), re.I) else (SALES_EXPORT,)
    for endpoint in endpoints:
        try:
            return read_sales(item, endpoint, day, stamp, policy, deadline)
        except CountyTransportError:
            if endpoint == endpoints[-1]:
                raise


def read_observations(requested, stamp, day, deadline):
    policy = county_policy(deadline)
    key = "%".join(requested[0].split()[:4])
    fields = {"select": INVENTORY_FIELDS, "where": f"upper(description) like '{key}%'", "limit": 32}
    inventory_endpoint = INVENTORY
    try:
        inventory_url, inventory = query(inventory_endpoint, policy, deadline, retry=False, **fields)
    except CountyTransportError:
        inventory_endpoint = INVENTORY_EXPORT
        inventory_url, inventory = query(inventory_endpoint, policy, deadline, retry=False, **fields)
    matching = [row for row in inventory if exact_inventory(requested, row)
                and CODE.fullmatch(str(row.get("code"))) and ROW_ID.fullmatch(str(row.get(":id")))]
    if len(inventory) >= 32 or len(matching) != 1:
        return [], None
    item = matching[0]
    product_id = item["code"]
    product_record = item[":id"]
    price_error = None
    try:
        catalog_url, exact = query(inventory_endpoint, policy, deadline, select=INVENTORY_FIELDS,
                                   where=f"code = '{product_id}' and :id = '{product_record}'", limit=2)
    except CountyTransportError:
        price = catalog_price(item, inventory_url, stamp, day)
        if price:
            price["conditions"] += " Opened in the publisher's catalog results. The separate single-row recheck did not complete."
    except (SourceError, OSError) as exc:
        price = None
        price_error = exc
    else:
        if len(exact) != 1 or not exact_inventory(requested, exact[0]) or any(exact[0].get(key) != item.get(key) for key in ("code", ":id")):
            raise SourceError("The county product identity changed during the lookup.")
        price = catalog_price(exact[0], catalog_url, stamp, day)
    rows = []
    sales_error = None
    try:
        try:
            rows = read_sales(item, SALES, day, stamp, policy, deadline)
        except CountyTransportError:
            rows = alternate_sales(item, day, stamp, policy, deadline)
    except (SourceError, OSError) as exc:
        sales_error = exc
    if not rows and not price and price_error and not sales_error:
        raise price_error
    return ([price] if price else []) + rows, sales_error


def observations(subject, direction, as_of=None, *, deadline=None):
    """Return rows for one exact county SKU and the latest completed month."""
    requested = product_request(subject)
    if not requested or direction != "CN_US" or os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return []
    from county_sales_cache import cached_records, save_records

    stamp = now()
    as_of = as_of or stamp
    day = datetime.fromisoformat(as_of).date()
    county_deadline = time.monotonic() + 18
    if deadline is not None:
        county_deadline = min(county_deadline, deadline)
    try:
        rows, sales_error = read_observations(requested, stamp, day, county_deadline)
    except CountyTransportError as exc:
        rows, sales_error = [], exc
    if isinstance(sales_error, CountyTransportError):
        rows.extend(cached_records(requested, as_of))
    elif any(row["priceRole"] == "county-reported-sold-units" for row in rows):
        save_records(requested, [row for row in rows if row["priceRole"] == "county-reported-sold-units"])
    if not rows and sales_error:
        raise sales_error
    return rows

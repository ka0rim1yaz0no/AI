"""Read Iowa's official month-specific wholesale price book and 14-day delivery register."""
import calendar
import csv
import io
import os
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from cn_market_charts import ChartPage
from county_sales import PACKAGE, PRIVATE, PUBLIC_NAME, package_size
from site_crawl import BOT, Robots, pace
from sources import SourceError, SourceHTTPError, now, read_public


HOST = "https://admin.iowaabd.com"
CATALOG = HOST + "/pricing"
INVENTORY = HOST + "/snapshot/inventory"
SOURCE = "Iowa Department of Revenue · Alcohol Operations Bureau"
SPIRIT = re.compile(r"\b(?:vodka|tequila|gin|bourbon|whisk(?:e)?y|scotch|rum|brandy|cognac|liqueur|schnapps|"
                    r"baijiu|mezcal|amaretto|aperitif|bitters|absinthe|smirnoff|bacardi|hennessy|"
                    r"fireball|don julio|jameson|kahlua|crown royal|wild turkey|buffalo trace)\b", re.I)
CSV_PATH = re.compile(r"/assets/media/[A-Za-z0-9_-]{4,80}\.csv")
MONEY = re.compile(r"(?:0|[1-9]\d{0,5})\.\d\d")
DELIVERY_HEAD = ["Product Code", "Product", "Size", "Bottles Available", "Bottles Delivered", "Category", "Listing Type", "Actions"]


def key(value):
    return " ".join(value.casefold().replace("’", "").replace("'", "").split())


def requested(subject):
    value = subject.get("name") if isinstance(subject, dict) else subject
    if not isinstance(value, str) or not PUBLIC_NAME.fullmatch(value.strip()) or PRIVATE.search(value) or not SPIRIT.search(value):
        return None
    ending = PACKAGE.search(value.strip())
    if not ending:
        return None
    name = key(value.strip()[:ending.start()])
    unit, volume = package_size(ending["number"], ending["unit"]) or (None, None)
    if unit == "ml" and volume == int(volume) and 0 < volume <= 20000 and len(name) > 3:
        return name, int(volume)


def eligible(subject):
    return requested(subject) is not None


def fetch(url, deadline, policy=None, *, csv_file=False):
    if policy and not policy.allows(url):
        raise SourceError("The state portal disallows access to this record.")
    pace(HOST, policy.delay if policy else 0, deadline)
    return read_public(url, redirects=0, limit=1_200_000, until=deadline, csv_data=csv_file,
                       user_agent=f"Agent/{BOT.upper()}")[1]


def price_file(html, month):
    current = False
    links = []
    for node in ChartPage(html).root.elements():
        if node.tag in ("h2", "h3"):
            current = node.tag == "h3" and node.text() == month.strftime("%B %Y")
        elif current and node.tag == "a" and node.text() == "CSV Price File":
            if CSV_PATH.fullmatch(path := node.attrs.get("href") or ""):
                links.append(HOST + path)
    return links[0] if len(links) == 1 else None


def listed_product(content, item):
    reader = csv.DictReader(io.StringIO(content.lstrip("\ufeff"), newline=""))
    names = ("Item number", "Barcode", "Description", "Bottle size (ml)", "Case quantity", "Bottle price", "Case price", "Proof")
    if not reader.fieldnames or not all(reader.fieldnames.count(name) == 1 for name in names):
        return None
    rows = [r for r in reader if key(r.get("Description") or "") == item[0] and r.get("Bottle size (ml)") == str(item[1])]
    if len(rows) != 1:
        return None
    row = rows[0]
    if (not re.fullmatch(r"\d{3,9}", row["Item number"] or "") or not re.fullmatch(r"\d{8,14}", row["Barcode"] or "")
            or not re.fullmatch(r"[1-9]\d{0,3}", row["Case quantity"] or "")
            or not all(MONEY.fullmatch(row[k] or "") for k in ("Bottle price", "Case price"))
            or not re.fullmatch(r"\d{1,3}(?:\.\d+)?", row["Proof"] or "")):
        return None
    if Decimal(row["Bottle price"]) <= 0 or Decimal(row["Case price"]) <= 0:
        return None
    return row


def delivery_count(html, item, listed, today):
    doc = ChartPage(html).root
    dates = {m[1] for n in doc.elements("strong") if (m := re.fullmatch(r"Data is current as of ([A-Z][a-z]+ \d{1,2}, \d{4})", n.text()))}
    if len(dates) != 1 or not any("Spirits delivered to Iowa Class “E” liquor licensees in the last 14 days." in p.text()
                                  for p in doc.elements("p")):
        return None
    try:
        end = datetime.strptime(dates.pop(), "%B %d, %Y").date()
    except ValueError:
        return None
    if not 0 <= (today - end).days <= 14:
        return None
    matches = []
    for table in doc.elements("table"):
        if [c.text() for c in table.elements("th")] != DELIVERY_HEAD:
            continue
        for tr in table.elements("tr"):
            cells = [c.text() for c in tr.elements("td")]
            if len(cells) != len(DELIVERY_HEAD) or cells[0] != listed["Item number"] or key(cells[1]) != item[0]:
                continue
            size = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(mL|L)", cells[2], re.I)
            if not size or package_size(*size.groups()) != ("ml", item[1]):
                continue
            if re.fullmatch(r"(?:0|[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d{0,8})", cells[4]):
                matches.append(int(cells[4].replace(",", "")))
    return (matches[0], end) if len(matches) == 1 else None


def observations(subject, direction, as_of=None):
    item = requested(subject)
    if direction != "CN_US" or not item or os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes"):
        return []
    stamp = now()
    today = date.fromisoformat((as_of or stamp)[:10])
    deadline = time.monotonic() + 12
    try:
        robots = fetch(HOST + "/robots.txt", deadline)
    except SourceHTTPError as exc:
        if exc.status != 404:
            raise
        robots = ""
    if re.search(r"<(?:!doctype|html)\b", robots, re.I):
        raise SourceError("The state portal did not publish a readable crawl policy.")
    policy = Robots(robots)
    url = price_file(fetch(CATALOG, deadline, policy), today)
    if not url:
        return []
    listed = listed_product(fetch(url, deadline, policy, csv_file=True), item)
    if not listed:
        return []
    sku, name = listed["Item number"], listed["Description"]
    variant = f"{name}, {item[1]} mL, {listed['Proof']} proof"
    base = {"sourceName":SOURCE, "sku":sku, "gtin":listed["Barcode"], "variant":variant, "country":"US",
            "marketScope":"Iowa state wholesaler to Class E retail licensees", "checkedAt":stamp, "status":"sourced",
            "displayOnly":True, "actionablePrice":False, "useForCost":False}
    month_end = today.replace(day=calendar.monthrange(today.year, today.month)[1])
    price = {**base, "label":"Iowa regulated wholesale bottle price", "value":"USD " + listed["Bottle price"],
             "amount":listed["Bottle price"], "currency":"USD", "unit":"USD per bottle", "quantity":1,
             "priceRole":"iowa-wholesale-bottle-price", "source":url, "recordUrl":url,
             "recordLocator":f"{today:%B %Y} CSV price file · Item number {sku} · Bottle price",
             "effectiveDate":today.replace(day=1).isoformat(), "expiresAt":month_end.isoformat(),
             "observationDate":stamp[:10], "guidanceUrl":CATALOG,
             "conditions":f"Published wholesale schedule for Iowa Class E licensees. Case pack {listed['Case quantity']}. Consumer checkout price and individual invoice price are separate."}
    record = INVENTORY + "?" + urlencode({"search":name})
    try:
        result = delivery_count(fetch(record, deadline, policy), item, listed, today)
    except (SourceError, OSError):
        return [price]
    if result is None:
        return [price]
    count, end = result
    return [price, {**base, "label":"Iowa wholesale bottles delivered in 14 days", "value":f"{count:,} bottles",
                    "quantity":count, "unit":"bottles delivered", "priceRole":"iowa-wholesale-delivered-bottles",
                    "source":record, "recordUrl":record, "recordLocator":f"Product Code {sku} · Bottles Delivered",
                    "observationDate":end.isoformat(), "periodStart":(end-timedelta(days=13)).isoformat(),
                    "periodEnd":end.isoformat(), "conditions":"Iowa’s published 14-day count of bottles delivered to licensed retailers. It measures wholesale distribution."}]

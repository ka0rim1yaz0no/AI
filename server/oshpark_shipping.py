"""Public fabrication price and published standard delivery for an exact bare-board design."""
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from cn_market_charts import ChartPage
from delivered_offers import BEFORE_DUTIES, FREIGHT, cash, components, fresh
from hardware_supply import read
from site_products import boundary
from sources import SourceError, now


NAME = "ColecoVision Composite Video Board v1.3"
PROJECT = "0WAVS0KY"
PRODUCT = "https://oshpark.com/shared_projects/" + PROJECT
FABRICATION = "https://docs.oshpark.com/services/"
SHIPPING = "https://docs.oshpark.com/submitting-orders/shipping-information/"
WORLD = "shipped for free to anywhere in the world."
ORIGIN = "All PCBs ship from Lake Oswego, Oregon, and are fully manufactured in the United States."


def eligible(name, direction):
    if direction != "US_CN" or not isinstance(name, str):
        return False
    normalized = " ".join(name.casefold().split())
    return normalized in {PRODUCT.casefold(), NAME.casefold(), "osh park " + NAME.casefold(),
                          "osh park " + PROJECT.casefold(), "osh park " + NAME.casefold() + " pcb"}


def fetch(url):
    docs = []
    page = read(url, lambda final, html: docs.append(ChartPage(html).root) if final == url else None)
    if len(docs) != 1 or page.get("url") != url:
        raise SourceError("The original record did not open at its published URL.")
    return docs[0], page["checkedAt"]


def project_price(doc):
    if [node.text() for node in doc.elements("h3")] != [NAME]:
        return None
    links = {(a.text(), a.attrs.get("href")) for a in doc.elements("a")}
    if ("Order Board", "/projects/" + PROJECT + "/order") not in links:
        return None
    paragraphs = [p.text() for p in doc.elements("p")]
    prices = [match[1] for line in paragraphs if line.startswith("2 layer board of ")
              if (match := re.search(r"\bTotal Price: \$(\d{1,6}\.\d\d)$", line))]
    if len(prices) != 1 or not any("only compatible with the NTSC model" in text for text in paragraphs):
        return None
    amount = Decimal(prices[0])
    return amount if amount > 0 else None


def service_scope(doc):
    worldwide = any(p.text().endswith(WORLD) for p in doc.elements("p"))
    if not worldwide or not any(h.text() == "Two Layer Boards" for h in doc.elements("h2")):
        return False
    tables = list(doc.elements("table"))
    rows = [[c.text() for c in tr.elements("td")] for tr in tables[0].elements("tr")] if tables else []
    return any(len(row) >= 2 and row[0] == "Prototype"
               and re.fullmatch(r"\$\d+(?:\.\d+)? per square inch, per set of 3", row[1]) for row in rows)


def china_excluded(doc):
    country_exceptions = re.compile(r"\b(?:China|mainland Chinese destinations|all international shipments)\b", re.I)
    return any(country_exceptions.search(block.text()) and re.search(
            r"\b(?:except|excluded|suspend\w*|unavailable|unable|extra|surcharge|only|no longer|do not)\b",
            block.text(), re.I) for tag in ("li", "p", "tr") for block in doc.elements(tag))


def standard_freight(doc):
    if not any(p.text() == ORIGIN for p in doc.elements("p")) or china_excluded(doc):
        return False
    tables = [t for t in doc.elements("table") if "Tracking" in [v.text() for v in t.elements("th")]]
    if len(tables) != 1 or not any(h.text() == "International orders" for h in doc.elements("h3")):
        return False
    choices = [[c.text() for c in row.elements("td")] for row in tables[0].elements("tr")]
    matches = [row for row in choices if "International First Class" in row]
    return len(matches) == 1 and matches[0][-2:] == ["No", "$0"]


def observations(name, direction, as_of=None):
    from evidence_prices import checked
    clock = boundary(as_of or now())
    if not eligible(name, direction) or not clock:
        return [], []
    urls = (PRODUCT, FABRICATION, SHIPPING)
    attempts, records = [], {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        work = {url:pool.submit(fetch, url) for url in urls}
        for url, request in work.items():
            try:
                doc, timestamp = request.result()
                if not fresh({"checkedAt":timestamp}, clock):
                    raise SourceError("The source check is outside the current observation window.")
                records[url] = (doc, timestamp)
            except (SourceError, ValueError) as exc:
                status = getattr(exc, "status", None)
                attempt = checked("OSH Park", url, "blocked" if status == 403 else "unavailable", exc)
                if status:
                    attempt["httpStatus"] = status
                attempts.append(attempt)
    if not all(url in records for url in (PRODUCT, FABRICATION)):
        return [], attempts
    amount = project_price(records[PRODUCT][0])
    if amount is None or not service_scope(records[FABRICATION][0]):
        return [], attempts + [checked("OSH Park", PRODUCT, "opened-no-match", "Could not bind a two-layer price to one prototype set of three boards.")]
    base = {"sourceName":"OSH Park", "seller":"OSH Park", "matchedProduct":name, "sku":PROJECT, "brand":"OSH Park",
            "variant":NAME + " · set of 3 bare PCBs", "packQuantity":3, "quantity":1, "currency":"USD",
            "status":"sourced", "displayOnly":True, "useForCost":False, "crossBorderOffer":True}
    def record(url, locator):
        stamp = records[url][1]
        return {**base, "source":url, "recordUrl":url, "recordLocator":locator, "checkedAt":stamp, "observationDate":stamp[:10]}
    pack = {**record(FABRICATION, "Two Layer Boards > Prototype > Cost"), "label":"Minimum fabrication unit",
            "value":"3 bare boards", "country":"US", "unit":"boards per set",
            "conditions":"Standard two-layer prototype fabrication is sold per set of three. Components and assembly are separate."}
    price = {**record(PRODUCT, "Shared project > 2 layer board > Total Price"), "priceRole":"merchant-retail-ask",
             "label":"US fabrication price for one set of three bare boards", "amount":str(amount), "value":cash("USD", amount),
             "availabilityStatus":"reported-available", "country":"US", "unit":"USD per set of 3",
             "conditions":"Made to order. One set contains three unpopulated two-layer PCBs for the NTSC design.",
             "calculationInputs":components(pack)}
    checks = [checked("OSH Park", PRODUCT, "confirmed", "Matched the exact design revision, order link and fabrication price."),
              checked("OSH Park", FABRICATION, "confirmed", "Confirmed the set size and the standard worldwide shipping policy.")]
    if SHIPPING not in records:
        return [price], attempts + checks
    if not standard_freight(records[SHIPPING][0]) or china_excluded(records[FABRICATION][0]):
        return [price], attempts + checks + [checked("OSH Park", SHIPPING, "opened-no-match", "A matching US-origin international rate was unavailable.")]
    scope = "Published worldwide standard rate applied to mainland China. Origin is Lake Oswego, Oregon. Untracked, before import charges."
    freight = {**record(SHIPPING, "International orders > International First Class > Typical Cost"),
               "priceRole":FREIGHT, "label":"Published international delivery for one set", "amount":"0.00", "value":"USD 0.00",
               "country":"CN", "shipsFromCountry":"US", "shippingOrigin":"Oregon, USA",
               "destinationRegion":"Mainland China", "unit":"USD per order", "route":direction, "conditions":scope,
               "calculationInputs":components({**pack, "label":"Worldwide shipping coverage", "value":"Worldwide",
                                             "recordLocator":"Fabrication Services > introductory paragraph",
                                             "unit":"destination coverage","conditions":"Standard shipping to anywhere worldwide is included."})}
    total = {**price, "priceRole":BEFORE_DUTIES, "label":"Goods and published international delivery",
             "country":"CN", "shipsFromCountry":"US", "route":direction, "status":"calculated", "conditional":True,
             "formula":cash("USD", amount) + " per set + USD 0.00 standard delivery = " + cash("USD", amount),
             "conditions":"One set of three bare boards, before China import duty, tax or clearance. Site-wide published shipping schedule. No address-specific checkout was quoted.",
             "calculationInputs":components(price, pack, freight)}
    return [price, freight, total], attempts + checks + [checked("OSH Park", SHIPPING, "confirmed", scope)]

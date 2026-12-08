"""Exact U.S. federal excise scenarios for verified beverage product records."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
import re
import time
from urllib.parse import urlsplit

import county_sales
from cn_market_charts import ChartPage
from marketplace_directory import record_restriction
from site_crawl import Robots, pace
from site_products import boundary
from sources import SourceError, SourceHTTPError, now, read_public


TTB = "U.S. Alcohol and Tobacco Tax and Trade Bureau"
RATES = "https://www.ttb.gov/taxes/tax-audit/taxes-and-filing/tax-rates"
CONVERSION = "https://www.ttb.gov/regulated-commodities/beverage-alcohol/cbma/cbma-imports"
BEER_BARREL = "https://www.ttb.gov/regulated-commodities/beverage-alcohol/beer/beer-faqs"
LIQUID_GALLON = "https://www.ttb.gov/scientific-services-division/dbmenu1sub5/"
BEER_STATUTE = "https://uscode.house.gov/us/usc/t26/subtitleE-chapter51-subchapterA.html"
SMIRNOFF = "https://www.smirnoff.com/en-us/products/vodkas-and-flavors/smirnoff-no-21-vodka"
NO21_750 = re.compile(r"Smirnoff\s+(?:(?:No\.?\s*)?21\s+(?:80\s*proof\s+)?)?vodka(?:\s+80\s*proof)?\s+750\s*ml", re.I)
VARIANT = "Smirnoff No. 21 Vodka · 750 mL bottle"
NON_PACK_QUANTITY = re.compile(r"\b(?:cases?|bottles?|cans?|cartons?|pallets?|barrels?|kegs?)\b", re.I)


def beer_catalog_pack(report):
    """Select one dated county catalog row for the exact beer retail pack."""
    if report.get("direction") != "CN_US":
        return None
    requested = county_sales.product_request(report.get("description"))
    as_of = boundary(report.get("checkedAt"))
    order = (report.get("investmentContext") or {}).get("fields", {}).get("quantity") or {}
    if (not requested or requested[1][0] != "pack" or not as_of
            or NON_PACK_QUANTITY.search(str(order.get("text") or ""))):
        return None
    candidates = {}
    for row in (report.get("productEvidence") or {}).get("facts", []):
        url = str(row.get("recordUrl") or "")
        locator = str(row.get("recordLocator") or "")
        sku = str(row.get("sku") or "")
        observed = boundary(row.get("observationDate"))
        item = {"description":row.get("variant"), "size":row.get("packSize"), "category":row.get("countyCategory")}
        if (row.get("priceRole") not in {"county-catalog-price", "county-retail-ask"} or row.get("status") != "sourced"
                or row.get("sourceName") != county_sales.PUBLISHER or row.get("country") != "US"
                or not url.startswith((county_sales.INVENTORY + "?", county_sales.INVENTORY_EXPORT + "?"))
                or not county_sales.CODE.fullmatch(sku) or not locator.startswith(f"Item {sku} · ")
                or not locator.endswith(" · price") or not boundary(row.get("checkedAt")) or not observed
                or not 0 <= (as_of.date() - observed.date()).days <= 30
                or not county_sales.exact_inventory(requested, item)):
            continue
        key = (sku, locator, item["description"], item["size"], item["category"])
        candidates[key] = (row, county_sales.beer_pack(item))
    if len(candidates) != 1:
        return None
    row, pack = next(iter(candidates.values()))
    return (row, *pack) if pack else None


def eligible(report):
    state = report.get("investmentContext") or {}
    quantity = (report.get("economicInputs") or {}).get("quantity")
    fields = state.get("fields") or {}
    return (state.get("destination") == "USA" and type(quantity) is int and 1 <= quantity <= 999_999_999
            and not fields.keys() & {"tax", "taxRate", "allEntry"}
            and (bool(NO21_750.fullmatch(report.get("description") or "")) or bool(beer_catalog_pack(report))))


def official_text(*urls):
    parsed = urlsplit(urls[0])
    origin = f"{parsed.scheme}://{parsed.netloc}"
    deadline = time.monotonic()+7
    robots_url = origin+"/robots.txt"
    try:
        _, robots = read_public(robots_url, redirects=0, limit=64_000, until=deadline)
        if not re.search(r"(?im)^\s*user-agent\s*:", robots) or "<html" in robots[:400].lower():
            raise SourceError("The publisher's crawl policy could not be read.")
        policy = Robots(robots)
    except SourceHTTPError as exc:
        if exc.status not in (404, 410):
            raise
        policy = Robots()
    pages = []
    for url in urls:
        if record_restriction(url) or not policy.allows(url):
            raise SourceError("The publisher restricts automated access to the record.")
        pace(origin, policy.delay, deadline)
        _, body = read_public(url, redirects=0, limit=1_300_000, until=deadline)
        pages.append(ChartPage(body).root.text())
    return pages


def one_value(text, pattern, description):
    choices = set(re.findall(pattern, text, re.I))
    if len(choices) != 1:
        raise SourceError(f"The publisher did not expose one verified {description}.")
    return Decimal(choices.pop())


def beer_amount(quantity, catalog, count, fill):
    rate_text, barrel_text, gallon_text = official_text(RATES, BEER_BARREL, LIQUID_GALLON)
    rate = one_value(rate_text, r"beer.{0,12}general tax rate on domestic removals or imports.{1,1400}?"
                     r"all barrels\s*\(rate per barrel\)\s*\$([0-9]+\.\d{2})", "standard beer tax rate")
    barrel = one_value(barrel_text, r"\bone barrel\s+equals\s+([0-9]+)\s+U\.S\.\s+gallons", "beer barrel conversion")
    gallon = one_value(gallon_text, r"(?<![\d.])1 gallon\s*=\s*([0-9]+)\s+fluid ounces", "U.S. gallon conversion")
    if rate <= 0 or (barrel, gallon) != (31, 128):
        raise SourceError("The beer rate or conversion was outside the expected scope.")
    total = (quantity * count * fill / gallon / barrel * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    stamp = now()
    package = f"{count} × {fill.normalize():f} U.S. fl oz per pack"
    packs = "pack" if quantity == 1 else "packs"
    formula = (f"{quantity:,} {packs} × ({package}) ÷ {gallon} fl oz per gallon ÷ {barrel} gallons per barrel "
               f"× USD {rate} per barrel ≈ USD {total:,.2f}")
    return {
        "label":"U.S. federal beer excise at the standard rate", "priceRole":"us-beer-excise",
        "value":f"USD {total:,.2f}", "amount":str(total), "currency":"USD", "unit":"USD per order",
        "country":"US", "quantity":quantity, "variant":catalog["variant"], "packSize":package,
        "source":RATES, "recordUrl":RATES, "sourceName":TTB,
        "recordLocator":"Beer · General Tax Rate on Domestic Removals or Imports · All Barrels",
        "checkedAt":stamp, "observationDate":stamp[:10], "status":"calculated", "displayOnly":True, "useForCost":False,
        "guidanceUrl":BEER_STATUTE, "formula":formula,
        "conditions":("Assumes the selected retail packs are taxable beer entered for U.S. commercial consumption at the general rate. "
                      "Pack contents come from the county catalog. Manufacturing origin and shipment eligibility require their own records. "
                      "Reduced rates, credits, refunds, customs duty, state taxes and other entry fees are separate."),
        "calculationInputs":[
            {"recordUrl":catalog["recordUrl"], "label":"Montgomery County ABS · beer package specification", "value":package,
             "recordLocator":catalog["recordLocator"].rsplit(" · ", 1)[0] + " · category, description and size",
             "checkedAt":catalog["checkedAt"], "observationDate":catalog["observationDate"]},
            {"recordUrl":BEER_BARREL, "label":"TTB · U.S. beer barrel", "value":f"{barrel} U.S. gallons per barrel",
             "recordLocator":"Beer FAQs · B2 · barrel equivalent (26 U.S.C. § 5051(a)(1)(B))", "checkedAt":stamp},
            {"recordUrl":LIQUID_GALLON, "label":"TTB · U.S. liquid gallon", "value":f"{gallon} U.S. fl oz per gallon",
             "recordLocator":"Important unit conversions · 1 gallon", "checkedAt":stamp},
        ],
    }


def amount(report):
    """Open the product and rate records before quoting the standard tax component."""
    if not eligible(report):
        raise SourceError("The report lacks an exact eligible beverage and U.S. order quantity.")
    quantity = report["economicInputs"]["quantity"]
    if pack := beer_catalog_pack(report):
        return beer_amount(quantity, *pack)
    with ThreadPoolExecutor(max_workers=2) as pool:
        specs = pool.submit(official_text, SMIRNOFF)
        tax_rules = pool.submit(official_text, RATES, CONVERSION)
        product, = specs.result()
        rate_text, conversion_text = tax_rules.result()
    if not re.search(r"(?<!\d)750\s*mL(?!\d)", product, re.I):
        raise SourceError("The manufacturer's product page did not establish a 750 mL bottle.")
    abv = one_value(product, r"smirnoff\s+no\.\s*21\s+vodka\.\s*distilled from grain\.\s*([0-9.]+)%\s*alc/vol\.", "No. 21 alcohol strength")
    if not 0 < abv <= 100 or "80 proof" in report["description"].casefold() and abv*2 != 80:
        raise SourceError("The current published strength differs from the requested bottle.")
    rate = one_value(rate_text, r"distilled spirits.{0,9}general tax rate on domestic removals or imports.{1,1400}?"
                     r"all proof gallons\s*\(rate per proof gallon\)\s*\$([0-9]+\.\d{2})", "standard distilled-spirits tax rate")
    factor = one_value(conversion_text, r"distilled spirits conversion factor:\s*1 proof liter\s*=\s*([0-9.]+)\s+proof gallon", "proof-liter conversion")
    if not rate > 0 or not Decimal("0.26") <= factor <= Decimal("0.27"):
        raise SourceError("The federal rate or conversion was outside the expected scope.")
    liters = Decimal("0.750")
    proof = abv*2
    total = (quantity*liters*(proof/100)*factor*rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    stamp = now()
    formula = f"{quantity:,} × {liters} L × ({proof:f} proof ÷ 100) × {factor} proof gallons per proof liter × USD {rate} ≈ USD {total:,.2f}"
    return {
        "label": "U.S. federal excise at the standard rate", "priceRole": "us-distilled-spirits-excise",
        "value": f"USD {total:,.2f}", "amount": str(total), "currency": "USD", "unit": "USD per order",
        "country": "US", "quantity": quantity, "variant": VARIANT, "packSize": "750 mL per bottle",
        "source": RATES, "recordUrl": RATES, "sourceName": TTB, "recordLocator": "Distilled Spirits · General Tax Rate on Domestic Removals or Imports",
        "checkedAt": stamp, "observationDate": stamp[:10], "status": "calculated", "displayOnly": True, "useForCost": False,
        "guidanceUrl": SMIRNOFF, "formula": formula,
        "conditions": (f"Scenario for {quantity:,} bottles of Smirnoff No. 21 at the manufacturer’s {abv:f}% ABV and 750 mL fill. "
                       "Assumes a U.S. commercial consumption entry at the checked standard federal rate before any credits or refunds. "
                       "Customs duty, state tax, entry fees, and shipment eligibility remain separate."),
        "calculationInputs": [
            {"recordUrl": SMIRNOFF, "label": "Smirnoff No. 21 Vodka · U.S. product specifications",
             "value": f"{abv:f}% ABV and 750 mL per bottle",
             "recordLocator": "Smirnoff No. 21 Vodka product statement · alcohol strength and 750 mL product selector", "checkedAt": stamp},
            {"recordUrl": CONVERSION, "label": "TTB · Proof-liter to proof-gallon conversion",
             "value": f"1 proof liter = {factor} proof gallon", "recordLocator": "CBMA Import Resources · FAQ CB-C6", "checkedAt": stamp},
        ],
    }

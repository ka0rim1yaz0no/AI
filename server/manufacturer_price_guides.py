"""Keep a factory's published indicative merchandise rates as planning evidence."""

import re
from urllib.parse import urlsplit

from site_crawl import normalize, origin_of, scan_site
from site_products import MAX_HTML, Markup, Records, amount_key, exact_text, human, types


AMOUNT = r"\d{1,7}(?:\.\d{1,4})?"
QUANTITY = r"[1-9]\d{0,6}(?:,\d{3})*"
UNIT = r"(?:pieces?|pcs?|sets?|units?|mugs?|pairs?|packs?|bags?|boxes?|cartons?)"
CURRENCY = r"(?:USD|CNY|EUR|GBP|HKD|CAD|AUD|\$)"
RATE = re.compile(rf"({CURRENCY})\s*({AMOUNT})(?:\s*[-–—]\s*({AMOUNT}))?\s+(?:per|/)\s*({UNIT})", re.I)
MINIMUM = re.compile(rf"^({QUANTITY})\s*[- ]?\s*({UNIT})\b", re.I)
MOQ = re.compile(r"^(?:order floor|(?:minimum order|moq)(?: quantity)?)$", re.I)
ITEM_MINIMUM = re.compile(rf"^(?:MOQ|minimum order)\s+(?:is\s+)?({QUANTITY})\s+({UNIT})\b", re.I)
GUIDANCE = re.compile(r"\b(?:indicative|guide|budget|planning|benchmark)\b", re.I)
TRADE = re.compile(r"\b(?:FOB|EXW|FCA|CIF|CFR)\b(?:\s+[A-Z][A-Za-z-]+){0,3}", re.I)
TIER_CHANGE = re.compile(rf"\b(?:rate|price)\s+from\s+({CURRENCY})\s*({AMOUNT})\s+to\s+\1\s*({AMOUNT})", re.I)
FIRST_TIER = re.compile(rf"\b({QUANTITY})[- ]({UNIT})\s+(?:level|tier)\s+(?:is|at)\s+({CURRENCY})\s*({AMOUNT})", re.I)
NEXT_TIER = re.compile(rf"\b(?:steps|falls|drops)\s+to\s+({CURRENCY})\s*({AMOUNT})\s+at\s+({QUANTITY})\s+({UNIT})\b", re.I)
FACTORY = re.compile(r"\b(?:manufacturer|(?:our|in-house|own|dedicated)\s+(?:[\w-]+\s+){0,2}(?:factory|production|factories|manufacturing))\b", re.I)
INTERMEDIARY = re.compile(r"\b(?:we (?:are|act as) (?:an? )?(?:trading company|reseller|distributor|sourcing agent)|"
                          r"we (?:outsource|do not manufacture)|(?:factory|manufacturing|production) partners?|"
                          r"third.party manufacturer|(?:not|isn.t) (?:a )?(?:manufacturer|factory))\b", re.I)
DIRECT_RATE = re.compile(rf"Unit Price\s*:\s*(US\s*\$|USD|CNY)\s*({AMOUNT})(?:\s*[-–—]\s*({AMOUNT}))?"
                         rf"\s*(?:per\s+|/\s*)({UNIT})", re.I)
BRAND_MAKER = re.compile(r"Brand\s*:\s*([\w&. -]{3,80}\s+Manufacturer)", re.I)
ORDER = re.compile(rf"(?:MOQ|Minimum Order(?: Quantity)?)\s*:\s*({QUANTITY})\s*({UNIT})", re.I)
CATALOG_MINIMUM = re.compile(rf"(?:Custom(?:ized)?\s+)?(?:MOQ|Minimum Order(?: Quantity)?)\s*[:：]\s*({QUANTITY})\s*({UNIT})\.?",re.I)
ORDER_NOTE = re.compile(rf"({ORDER.pattern})\s*(\([a-z ,.-]{{2,100}}\))",re.I)
NO_CONSUMER_PRICE = re.compile(r"\b(?:rental|sample only|previously|expired|subscription|coupon|third.party estimate)\b", re.I)
# Direct public catalog records with a published pricing guide. Amounts are fetched,
# and the normal product checks still apply before any row is accepted.
CATALOG_SEEDS = (
    ("Custom Ceramic Mugs", "https://custommugfactory.com/product/ceramic-mugs"),
    ("11 oz Matte Glazed Ceramic Gift Mug",
     "https://kmceramic.company/en/product/11oz-matte-glazed-ceramic-gift-mug-for-branded-merchandise-daily-use/"),
    ("Custom Packing Cubes", "https://custombagmfg.com/custom-packing-cube-manufacturer/"),
    ("Customized Alcohol Free Make-up Remover Wipes",
     "https://ankangwetwipes.com/product/customized-alcohol-free-make-up-remover-wipes/"),
    ("Natural Unscented 99.9% Water Baby Wipes",
     "https://ankangwetwipes.com/product/wholesale-natural-unscented-99-pure-water-baby-wipes-oem-odm/"),
    ("Low Cost Ceramic Coffee Mug", "https://kmceramic.company/en/product/low-cost-ceramic-coffee-mug/"),
)
SINGULAR_UNIT = {"pcs":"piece", "pc":"piece", "pieces":"piece", "sets":"set", "units":"unit", "mugs":"mug",
                 "pairs":"pair", "packs":"pack", "bags":"bag", "boxes":"box", "cartons":"carton"}


class CatalogMarkup(Markup):
    """Keep short visible terms that general-purpose passage extraction may omit."""
    def __init__(self):
        super().__init__()
        self.conditions = []

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag in {"p", "li"} and self.stack and self.stack[-1]["tag"] == tag:
            self.stack[-1]["capture"] = True

    def handle_endtag(self, tag):
        if tag in {"p", "li"} and self.stack and self.stack[-1]["tag"] == tag and not self.stack[-1]["hidden"]:
            line = " ".join(" ".join(self.stack[-1]["data"]).split())
            if len(self.conditions) < 50 and (CATALOG_MINIMUM.fullmatch(line) or
                    re.match(r"^(?:FOB port|MOQ|Minimum Order(?: Quantity)?|Unit Price)\s*:",line,re.I)):
                self.conditions.append(line)
        super().handle_endtag(tag)


def same_unit(left, right):
    left, right = (SINGULAR_UNIT.get(value.lower(), value.lower()) for value in (left, right))
    return left == right or "unit" in (left, right) or {left, right} == {"piece","mug"}


def guide(price, high, currency, quantity, unit, locator, terms):
    amounts = [amount_key(price), amount_key(high or price)]
    if any(amount is None for amount in amounts) or not 0 < amounts[0] <= amounts[1] <= 1_000_000_000:
        return None
    currency = currency.upper()
    unit = unit.lower()
    return {"priceLow": float(amounts[0]), "priceHigh": float(amounts[1]),
            **({"currency": currency} if currency != "$" else {"displayCurrency": "$"}),
            **({"minOrderQuantity": int(quantity.replace(",", ""))} if quantity else {}),
            "unit": SINGULAR_UNIT.get(unit, unit),
            "recordLocator": locator, "terms": terms}


def table_guides(page):
    for index, table in enumerate(page.get("tables", []), 1):
        floors = [match for row in table["rows"] if len(row) >= 2 and MOQ.fullmatch(row[0].strip())
                  and (match := MINIMUM.match(row[1]))]
        if len(floors) != 1:
            continue
        for row in table["rows"]:
            if (len(row) < 2 or not (trade := TRADE.search(row[0]))
                    or not GUIDANCE.search(row[0] + " " + table.get("caption", ""))
                    or NO_CONSUMER_PRICE.search(" ".join(row))
                    or not (price := RATE.fullmatch(row[1].strip()))):
                continue
            currency, low, high, unit = price.groups()
            if not same_unit(unit, floors[0][2]):
                continue
            notes = row[2] if len(row) > 2 else ""
            item = guide(low, high, currency, floors[0][1], unit,
                         f"Table {index} · {row[0]} / order floor",
                         " · ".join(filter(None, [trade[0], notes, "Indicative merchandise price"])))
            if item:
                yield item


def faq_guides(graph):
    for faq in graph.nodes:
        if "FAQPage" not in types(faq):
            continue
        for question in graph.related(faq.get("mainEntity")):
            title = exact_text(question.get("name"))
            change = TIER_CHANGE.search(title)
            if not change:
                continue
            replies = list(graph.related(question.get("acceptedAnswer")))
            if len(replies) != 1:
                continue
            body = human(replies[0].get("text"))
            initial = MINIMUM.match(body)
            first = FIRST_TIER.search(body)
            trade = TRADE.search(body)
            if (not initial or not first or not trade or NO_CONSUMER_PRICE.search(body)
                    or first[3].upper() != change[1].upper() or amount_key(first[4]) != amount_key(change[2])):
                continue
            first_sentence = body[:body.find(".", trade.start()) + 1] or body
            description = re.sub(r"^\s+of\s+", "", first_sentence[initial.end():])
            terms = description[:200] + " · Published merchandise price guide"
            for amount, quantity, unit in [(first[4], first[1], first[2]), (change[3], initial[1], initial[2]),
                                          *((step[2], step[3], step[4]) for step in NEXT_TIER.finditer(body)
                                            if step[1].upper() == change[1].upper())]:
                if not same_unit(unit, initial[2]):
                    continue
                item = guide(amount, amount, change[1], quantity, unit, f"FAQ · {title}", terms)
                if item:
                    yield {**item,"minimumBasis":"price-tier"}


def catalog_asking_guide(graph, name, title, passages, publisher_names):
    from manufacturer_public import _listed_price
    from manufacturer_search import matches_finished_product
    from site_products import boundary

    floors = [sentence for line in passages for sentence in re.split(r"(?<=[.!?])\s+",line)
              if ITEM_MINIMUM.search(sentence)]
    if len({(ITEM_MINIMUM.search(line)[1].replace(",",""),ITEM_MINIMUM.search(line)[2].lower())
            for line in floors}) != 1:
        return []
    terms = floors[0]
    minimum = ITEM_MINIMUM.search(terms)
    matched = [(p, offer) for p in graph.nodes if "Product" in types(p) and id(p) not in graph.listed
               for offer in graph.related(p.get("offers"))
               if normalize(offer.get("url"), graph.page) == graph.page and p.get("name")]
    if not minimum or len(matched) != 1:
        return []
    product, offer = matched[0]
    if (not matches_finished_product(name, exact_text(product.get("name")))
            or product.get("url") and normalize(product["url"], graph.page) != graph.page
            or product.get("sku") and offer.get("sku") and product["sku"] != offer["sku"]):
        return []
    sellers = list(graph.related(offer.get("seller")))
    if (len(sellers) != 1 or human(sellers[0].get("name")).casefold() not in publisher_names
            or origin_of(normalize(sellers[0].get("url"), graph.page)) != origin_of(graph.page)):
        return []
    clock = boundary(graph.stamp)
    if not clock:
        return []
    tax = any(str(spec.get("valueAddedTaxIncluded")).lower() == "false"
              for spec in graph.related(offer.get("priceSpecification")))
    brief = re.split(r"(?<=\.)\s+[A-Z]", terms, maxsplit=1)[0]
    notes = f"{brief} Catalog asking price. Delivery and import charges require a quote."
    if tax:
        notes += " The offer excludes VAT."
    rows = []
    for amount, currency, (low, high, unit) in _listed_price(graph, offer, clock):
        if low or high or (unit != "listed unit" and not same_unit(unit, minimum[2])):
            continue
        if item := guide(str(amount), str(amount), currency, minimum[1], minimum[2],
                         graph.loc[id(offer)] + ".price · published minimum order", notes):
            rows.append({**item, "kind":"factory-catalog-asking-price", "title":title})
    return rows


def declared_unit_guide(page, passages):
    """Accept a single labelled manufacturer rate, never a sample or an order total."""
    prices = [m for line in passages if (m := DIRECT_RATE.fullmatch(line.strip()))]
    brands = {m[1] for line in passages if (m := BRAND_MAKER.fullmatch(line.strip()))}
    if len(prices) != 1 or len(brands) != 1 or page.get("kind") != "product":
        return []
    supplier = next(iter(brands))
    if (supplier.casefold() not in {line.strip().casefold() for line in passages}
            or not any(re.search(r"\b(?:City|Province|District)\b.{0,65},\s+China\s*$", line, re.I)
                       for line in passages)
            or any(INTERMEDIARY.search(line) or NO_CONSUMER_PRICE.search(line) for line in passages)):
        return []
    declared, notes = [], []
    for line in passages:
        if detail := ORDER_NOTE.fullmatch(line.strip()):
            notes.append(detail[4])
            line=detail[1]
        if (order:=ORDER.fullmatch(line.strip())):
            declared.append(order)
        elif re.match(r"^(?:MOQ|Minimum Order(?: Quantity)?)\s*:",line,re.I):
            return []
    currency, low, high, unit = prices[0].groups()
    if len(declared) > 1 or declared and not same_unit(unit, declared[0][2]):
        return []
    minimum = declared[0][1] if declared else None
    if "$" in currency:
        currency = "USD"
    port = next((m[1] for line in passages if (m := re.fullmatch(r"FOB port:\s*([a-z -]{2,32})",line,re.I))), "")
    terms = [f"FOB {port}" if port else "Merchandise only", "Pack and customization options may change the rate"]
    terms.extend(notes)
    if not minimum:
        terms.append("No minimum quantity published")
    basis = guide(low, high, currency, minimum, unit, "Product details · Unit Price", " · ".join(terms))
    if not basis:
        return []
    return [{**basis,"supplier":supplier,"manufacturerStatus":"factory-owner-declared",
             "kind":"factory-catalog-price-guide","supplierRoleEvidence":{
                 "recordUrl":page["url"],"checkedAt":page["checkedAt"],
                 "locator":"Product details · Brand and manufacturer masthead","declaration":supplier}}]


def price_guides(name, page, html, *, checked_catalogs=None):
    from manufacturer_public import CHINA
    from manufacturer_search import matches_finished_product

    parser = CatalogMarkup()
    parser.feed(html[:MAX_HTML])
    parser.close()
    url = page["url"]
    headline = parser.headings["h1"]
    if len(headline) != 1 or not matches_finished_product(name, headline[0][0]):
        return []
    graph = Records(parser, url, page["checkedAt"])
    if parser.canonical and normalize(graph.canonical) != url:
        return []
    publisher = {}
    for organization in graph.nodes:
        if "Organization" not in types(organization):
            continue
        legal_name = exact_text(organization.get("legalName") or organization.get("name"))
        if legal_name and origin_of(normalize(organization.get("url"), url)) == origin_of(url):
            addresses = list(graph.related(organization.get("address")))
            countries = {human(a.get("addressCountry")).casefold() for a in addresses if a.get("addressCountry")}
            if countries and countries <= CHINA:
                publisher[legal_name] = {legal_name.casefold(), human(organization.get("name")).casefold()}
    title = headline[0][0]
    passages = list(dict.fromkeys([*page.get("passages", []), *parser.conditions]))
    asking = []
    declaration = next((value for value in [title, *passages] if FACTORY.search(value)), "")
    role = {}
    if len(publisher) == 1 and declaration and not any(INTERMEDIARY.search(line) for line in passages):
        supplier, aliases = next(iter(publisher.items()))
        manufacturer_status = "factory-owner-declared"
        role = {"supplierRoleEvidence":{"recordUrl":url, "checkedAt":page["checkedAt"],
                                      "locator":"Publisher organization and factory statement",
                                      "declaration":declaration[:180]}}
        if page["kind"] == "product":
            asking = catalog_asking_guide(graph, name, title, passages, aliases)
    else:
        supplier, manufacturer_status = urlsplit(url).hostname, "factory-unconfirmed"
    # Keep the exact wording of a minimum, especially for customization.
    # It cannot establish an offer or change the requested order.
    if (checked_catalogs is not None and page["kind"] == "product" and
            (declaration or re.search(r"\b(?:OEM|ODM)\b",title,re.I))):
        notes = [line.strip() for line in passages if CATALOG_MINIMUM.fullmatch(line.strip())]
        checked_catalogs.append({"url":url,"title":title,"checkedAt":page["checkedAt"],
                                 "manufacturerStatus":manufacturer_status,
                                 **({"minimumNote":notes[0]} if len(set(notes))==1 else {})})
    rates = [*table_guides(page), *faq_guides(graph), *asking]
    if not rates:
        rates = declared_unit_guide(page, passages)
    return [{"title": title, "url": url, "supplier": supplier, "checkedAt": page["checkedAt"], **role,
             "manufacturerStatus": manufacturer_status,
             **({"publishedDate":page["publishedDate"]} if page.get("publishedDate") else {}), **item}
            for item in rates][:8]


def read_factory_records(name, url, seconds, *, ali_references=None, market_offers=None, checked_catalogs=None):
    """One policy-checked read serves both the exact offer and price guide parsers."""
    from manufacturer_public import _page_offers

    bodies = {}
    scan = scan_site(url, name, max_pages=1, max_seconds=seconds,
                     on_page=lambda final, html: bodies.update({final: html}))
    for page in scan["pages"]:
        if (html := bodies.get(page["url"])) and not page.get("publicOfferPriceGated"):
            exact = (_page_offers(name, page["url"], html, page["checkedAt"],ali_references=ali_references,
                                  market_offers=market_offers)
                     if page["kind"] == "product" else [])
            return exact, price_guides(name, page, html, checked_catalogs=checked_catalogs)
    return [], []

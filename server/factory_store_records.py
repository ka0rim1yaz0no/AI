"""Check a public Shopify merchant page for a manufacturer selling its own product."""
import http.client
import os
import re
import time
from collections import defaultdict
from urllib.parse import parse_qsl, urlsplit

from evidence_prices import RESTRICTED_MERCHANTS
from manufacturer_price_guides import INTERMEDIARY, price_guides
from manufacturer_public import _ali_references, _current, _identified, _listed_price, _maker, _minimum_order
from manufacturer_search import direct_product_url, matches_finished_product
from marketplace_directory import record_restriction
from site_crawl import normalize, origin_of, scan_site
from site_products import (MAX_HTML, PACK_LABELS, Markup, Records, amount_key,
                           boundary, exact_count, exact_text, human, types)
from sources import SourceError


def _store_url(raw, base=""):
    """Keep the exact variant. Never send session, analytics, or other selectors."""
    url = direct_product_url(normalize(raw, base))
    if not url or record_restriction(url):
        return ""
    parsed = urlsplit(url)
    if (not re.fullmatch(r"/(?:[a-z]{2}(?:-[a-z]{2})?/)?(?:collections/[^/]+/)?products/[^/]+/?", parsed.path, re.I)
            or any(parsed.hostname == host or parsed.hostname.endswith("." + host)
                   for host in (*RESTRICTED_MERCHANTS, "shop.app", "shopify.com", "tiktok.com"))):
        return ""
    params = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
              if key != "_gsid"]
    if params and (len(params) != 1 or params[0][0] != "variant" or not re.fullmatch(r"[1-9]\d{0,19}", params[0][1])):
        return ""
    return parsed._replace(query="variant="+params[0][1] if params else "").geturl()


def _shop_references(graph, product, offers, row, clock, pack, manufacturer, publishers):
    """Check the seller's separate AliExpress declarations on the selected product."""
    from ali_store_country import store_references
    from aliexpress_offers import _check_url

    # A parent page can list many Shopify options. Do not assign an AliExpress
    # offer to the selected option if the product's own SKU is ambiguous.
    all_offers = list(graph.related(product.get("offers")))
    skus = {exact_text(item.get("sku")) for item in (product, *all_offers) if item.get("sku")}
    if (product.get("hasVariant") or len(skus)>1 or "" in skus or
            row.get("sku") and str(row["sku"]) not in skus):
        return []
    if "?" in graph.page and _store_url(product.get("url"),graph.page) != graph.page:
        if not product.get("sku") or any(offer.get("sku") != product["sku"] for offer in offers):
            return []
    seller = exact_text(row.get("seller")).casefold()
    records = store_references(graph, product, clock, pack)
    if manufacturer:
        maker, supplier, _, countries = manufacturer
        records.extend(_ali_references(graph, product, maker, supplier, countries, clock, pack))
    sellers = {}
    for offer in all_offers:
        if target := _check_url(offer.get("url")):
            for node in graph.related(offer.get("seller")):
                label = exact_text(node.get("name") or node.get("legalName"))
                if label and origin_of(normalize(node.get("url"))) == origin_of(graph.page):
                    sellers[target, label] = node
    result = []
    for ref in records:
        name = ref.get("seller") or ref.get("manufacturer")
        if not name or seller and name.casefold() != seller:
            continue
        # Strong identity is required from the AliExpress offer itself as
        # well as the storefront. A link in a footer is insufficient.
        if not (ref.get("sellerDeclared") or ref.get("storeDeclared")):
            continue
        entity = sellers.get((ref["url"], name)) if ref.get("storeDeclared") else manufacturer[0]
        if not entity:
            continue
        if any(not _identified(graph, publisher, entity, name) for publisher in publishers):
            continue
        if any("seller" in offer and not _identified(graph, offer["seller"], entity, name) for offer in offers):
            continue
        result.append(ref)
    return result


def _page_records(name, row, page, html, *, ali_references=None):
    from product_prices import pack_size

    url = _store_url(page["url"])
    stamp = page.get("checkedAt")
    clock = boundary(stamp)
    if not clock or not url or any(INTERMEDIARY.search(text) for text in page.get("passages", [])):
        return [], []
    parser = Markup()
    parser.feed(html[:MAX_HTML])
    parser.close()
    graph = Records(parser, url, stamp)
    # Shopify commonly declares a parent canonical on all variant URLs. Only
    # the product or its offer can supply the variant binding.
    parent = url.partition("?")[0]
    if parser.canonical and _store_url(graph.canonical) not in {parent, url}:
        return [], []
    matches = []
    for product in graph.nodes:
        if (not types(product).intersection({"Product","ProductModel","IndividualProduct"})
                or id(product) in graph.listed or not _current(product, clock)):
            continue
        product_url = _store_url(product.get("url"), url)
        if product.get("url") and product_url not in {parent, url}:
            continue
        title = exact_text(product.get("name"))
        gtin = exact_text(product.get("gtin13") or product.get("gtin"))
        pack_fields = {exact_count(prop.get("value")) for prop in graph.related(product.get("additionalProperty"))
                       if human(prop.get("name")).casefold() in PACK_LABELS}
        if len(pack_fields)>1 or None in pack_fields or 0 in pack_fields:
            continue
        pack = pack_size(title, next(iter(pack_fields), None), name)
        if (not title or pack_fields and not pack or row.get("packQuantity") and row["packQuantity"] != pack
                or row.get("gtin") and gtin and str(row["gtin"]) != gtin
                or not matches_finished_product(name, title, {"quantity":pack, "gtin":gtin})):
            continue
        offers = [offer for offer in graph.related(product.get("offers"))
                  if (_store_url(offer["url"], url) == url if offer.get("url") else product_url == url)]
        if offers:
            matches.append((product, title, gtin, pack, offers))
    if len(matches) != 1:
        return [], []
    product, title, gtin, pack, offers = matches[0]
    manufacturer = _maker(graph, product)
    publishers = [site["publisher"] for site in graph.nodes if types(site).intersection({"WebSite","WebPage"})
                  and site.get("publisher") and origin_of(normalize(site.get("url"), url)) == origin_of(url)]
    if (ali_references is not None and "aliexpress." in html.lower()
            and (page.get("storefrontMarket") or ["US"])[0] == "US"):
        try:
            ali_references.extend(_shop_references(graph, product, offers, row, clock, pack, manufacturer, publishers))
        except (ValueError, LookupError, TypeError, RecursionError, ArithmeticError):
            pass  # An invalid cross-market declaration cannot suppress a valid local offer.
    if not manufacturer:
        return [], []
    maker, supplier, maker_url, countries = manufacturer
    if countries.get("manufacturerAddressCountry") != "CN" or countries.get("countryOfOrigin") != "CN":
        return [], []
    seller = exact_text(row.get("seller")).casefold()
    if seller and seller not in {human(maker.get(k)).casefold() for k in ("name", "legalName", "alternateName")}:
        return [], []
    if any(not _identified(graph, publisher, maker, supplier) for publisher in publishers):
        return [], []
    skus = {human(entry["sku"]) for entry in (product, *offers) if entry.get("sku")}
    if len(skus)>1 or row.get("sku") and skus and str(row["sku"]) not in skus:
        return [], []
    records = defaultdict(list)
    for offer in offers:
        if "seller" in offer:
            if not _identified(graph, offer["seller"], maker, supplier):
                continue
        elif not publishers:
            continue
        if offer.get("itemOffered") and list(graph.related(offer["itemOffered"])) != [product]:
            continue
        for price, currency, (low, high, unit) in _listed_price(graph, offer, clock):
            minimum, evidence = _minimum_order(graph, product, offer, unit)
            if minimum is False or minimum and high and high < minimum:
                continue
            # The marketplace price may represent a different tier. A conflicting
            # amount for the same single retail unit must never be a factory win.
            if (not low and not minimum and row.get("price") is not None
                    and row.get("currency", "USD") == currency and amount_key(row["price"]) != amount_key(price)):
                continue
            data = {"url":url, "title":title, "supplier":supplier, "manufacturerUrl":maker_url, **countries,
                    "manufacturerStatus":"manufacturer-declared", "country":"CN", "platform":"Shopify",
                    "sourceName":supplier+" · Shopify manufacturer storefront", "checkedAt":stamp,
                    "recordLocator":graph.loc[id(product)]+".manufacturer and .countryOfOrigin · "+graph.loc[id(offer)],
                    "price":price, "currency":currency, "unit":unit, "tierMinQuantity":low, "tierMaxQuantity":high,
                    "terms":"Manufacturer storefront asking price. Shipping, duty and tax are separate."}
            if evidence:
                data.update(minOrderQuantity=minimum, minOrderEvidence=evidence)
            if pack:
                data["packQuantity"] = pack
            if re.fullmatch(r"(?:\d{8}|\d{12,14})",gtin):
                data["gtin"] = gtin
            records[currency,unit,low,high].append(data)
    direct = [group[0] for group in records.values()
              if len({(item["price"], item.get("minOrderQuantity")) for item in group}) == 1]
    # Parent-level guides cannot establish pricing for a selected variant.
    guides = []
    if direct and parent == url:
        guides = [item for item in price_guides(name, page, html)
                  if item.get("manufacturerStatus") == "factory-owner-declared"
                  and item.get("supplier","").casefold() == supplier.casefold() and item.get("minOrderQuantity")]
    return direct, guides


def read_store(name, row, deadline, *, ali_references=None):
    """Read one eligible merchant page within the calling search's monotonic deadline."""
    if (not isinstance(row,dict) or not isinstance(name,str) or not name.strip()
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}
            or row.get("retailLinkStatus") in {"dead","blocked"}):
        return [], []
    try:
        url = _store_url(row.get("url"))
        seconds = min(4, deadline-time.monotonic())
        if not url or seconds < .2 or not matches_finished_product(name, row.get("title") or "", row):
            return [], []
        bodies = {}
        scan = scan_site(url, name, max_pages=1, max_seconds=seconds,
                         on_page=lambda final, body:bodies.update({final:body}))
        for page in scan["pages"]:
            if (page.get("kind") == "product" and not page.get("publicOfferPriceGated")
                    and _store_url(page["url"]) == url and page["url"] in bodies):
                return _page_records(name, row, page, bodies[page["url"]], ali_references=ali_references)
    except (SourceError, OSError, ValueError, KeyError, TypeError, RecursionError, http.client.HTTPException):
        pass
    return [], []


def read_store_with_refs(name, row, deadline):
    """Reuse the one approved page read without mixing direct prices and marketplace terms."""
    references = []
    records, guides = read_store(name, row, deadline, ali_references=references)
    return records, guides, references

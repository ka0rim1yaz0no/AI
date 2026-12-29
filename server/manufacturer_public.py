"""Read a manufacturer's own, product-specific public offer and keep its order tier."""
import re
from collections import defaultdict

from factory_delivery import published_delivery
from marketplace_directory import platform_for_url
from manufacturer_search import direct_product_url, matches_finished_product
from site_crawl import normalize, origin_of, scan_site
from site_products import (END_FIELDS, MAX_HTML, PACK_LABELS, START_FIELDS, Markup, Records,
                           amount_key, boundary, exact_count, exact_text, human, types, values)
from sources import SourceError


CHINA = {"cn", "chn", "china", "mainland china", "people's republic of china", "中国", "中华人民共和国"}
UNIT = {"c62":"unit", "h87":"piece", "ea":"each", "xbg":"bag", "xpk":"pack", "xct":"carton",
        "xbx":"box", "xst":"set", "set":"set", "kgm":"kg"}
NO_GENERAL_PRICE = {"eligibleCustomerType", "discountCode", "couponCode", "validForMemberTier",
                    "eligibleTransactionVolume", "billingDuration", "billingIncrement", "eligibleRegion",
                    "ineligibleRegion", "lowPrice", "highPrice", "minPrice", "maxPrice"}
PROMOTION = re.compile(r"\b(?:sample|call for price|members? only|first order|with (?:a )?coupon|subscription)\b", re.I)
ORDER_FLOOR_NAMES = {"minimum order quantity", "minimum order", "moq"}


def _identified(graph, node, maker, name):
    if isinstance(node, str) and node.casefold() == name.casefold():
        return True
    ref = node if isinstance(node, str) else node.get("@id") if isinstance(node, dict) else None
    if isinstance(node, dict) and node.get("url") and origin_of(normalize(node["url"],graph.page)) != origin_of(graph.page):
        return False
    if isinstance(ref, str) and maker.get("@id") and graph.identity(ref) == graph.identity(maker["@id"]):
        return True
    resolved = list(graph.related(node))
    if len(resolved) != 1 or len(values(node)) != 1:
        return False
    organization = resolved[0]
    if organization is maker:
        return True
    legal_name = human(organization.get("legalName") or organization.get("name"))
    url = organization.get("url")
    return (legal_name.casefold() == name.casefold()
            and (not url or origin_of(normalize(url, graph.page)) == origin_of(graph.page)))


def _maker(graph, product):
    declared = product.get("manufacturer")
    if len(values(declared)) != 1:
        return None
    named = list(graph.related(declared))
    if not named and isinstance(declared, str):
        label = declared.casefold()
        named = [node for node in graph.nodes if "Organization" in types(node) and node.get("url")
                 and label in {human(node.get(key)).casefold() for key in ("name", "legalName")}]
        if len(named) != 1:
            return None
    if not named:
        return None
    maker = named[0]
    # Many storefronts name their organization inline and publish the legal
    # identity and address once in a separate node with the same JSON-LD @id.
    if isinstance(maker.get("@id"), str):
        entities = graph.ids.get(graph.identity(maker["@id"]), [])
        records = [org for org in entities if org.get("url") and "Organization" in types(org)]
        if len({human(org["name"]).casefold() for org in entities if org.get("name")}) > 1 or len(records) > 1:
            return None
        if records:
            maker = records[0]
    name = exact_text(maker.get("legalName") or maker.get("name"))
    url = normalize(maker.get("url"))
    if not name or not url or origin_of(url) != origin_of(graph.page):
        return None
    countries = {human(c).casefold() for c in values(product.get("countryOfOrigin"))}
    addresses = {human(a["addressCountry"]).casefold() for a in graph.related(maker.get("address")) if "addressCountry" in a}
    if not (countries or addresses) or (countries | addresses) - CHINA:
        return None
    country_scope = {}
    if countries:
        country_scope["countryOfOrigin"] = "CN"
    if addresses:
        country_scope["manufacturerAddressCountry"] = "CN"
    return maker, name, url, country_scope


def _quantity(scope):
    if scope is None:
        return None, None, "listed unit"
    if not isinstance(scope, dict):
        return None
    lower = exact_count(scope.get("minValue", scope.get("value")))
    upper = exact_count(scope.get("maxValue", scope.get("value")))
    if (not lower or ("value" in scope and "minValue" in scope) or
            ("maxValue" in scope and upper is None) or (upper is not None and upper < lower)):
        return None
    code = exact_text(scope.get("unitCode")).lower()
    label = exact_text(scope.get("unitText")).lower() or UNIT.get(code)
    if not label or not re.fullmatch(r"[\w -]{1,32}", label):
        return None
    return lower, upper, label


def _current(record, clock):
    for key in (*START_FIELDS, *END_FIELDS):
        if key in record:
            end = key in END_FIELDS
            limit = boundary(record[key], end)
            if not limit or (clock > limit if end else clock < limit):
                return False
    return True


def _minimum_order(graph, product, offer, unit):
    declared = []
    for node in (product, offer):
        for field in ("minOrderQuantity", "minimumOrderQuantity"):
            if field in node:
                declared.append((exact_count(node[field]), graph.loc[id(node)] + "." + field))
        for prop in graph.related(node.get("additionalProperty")):
            if human(prop.get("name")).casefold() not in ORDER_FLOOR_NAMES:
                continue
            published_unit = exact_text(prop.get("unitText")).lower() or UNIT.get(exact_text(prop.get("unitCode")).lower())
            amount = exact_count(prop.get("value")) if not published_unit or published_unit == unit else None
            declared.append((amount, graph.loc[id(prop)] + ".value"))
    if not declared:
        return None, None
    quantity, locator = declared[0]
    if not quantity or quantity > 1_000_000 or any(amount != quantity for amount, _ in declared):
        return False, None
    return quantity, {"url":graph.page, "locator":locator, "checkedAt":graph.stamp}


def _listed_price(graph, offer, clock):
    if types(offer) != {"Offer"} or NO_GENERAL_PRICE.intersection(offer) or not _current(offer, clock):
        return
    availability = human(offer.get("availability")).rsplit("/", 1)[-1]
    if availability != "InStock" or PROMOTION.search(human(offer.get("name")) + " " + human(offer.get("description"))):
        return
    condition = human(offer.get("itemCondition")).rsplit("/", 1)[-1]
    business = human(offer.get("businessFunction")).rsplit("#",1)[-1].rsplit("/",1)[-1]
    if condition not in {"", "NewCondition"} or business not in {"", "Sell"}:
        return
    specs = list(graph.related(offer.get("priceSpecification")))
    if "priceSpecification" in offer and (not specs or len(specs) != len(values(offer["priceSpecification"]))):
        return
    for spec in specs or [{}]:
        if (NO_GENERAL_PRICE.intersection(spec) or not _current(spec, clock)
                or spec and types(spec) - {"UnitPriceSpecification", "PriceSpecification"}
                or "priceType" in spec or "priceType" in offer):
            continue
        if offer.get("eligibleQuantity") and spec.get("eligibleQuantity") != offer["eligibleQuantity"] and "eligibleQuantity" in spec:
            continue
        tier = _quantity(spec.get("eligibleQuantity", offer.get("eligibleQuantity")))
        if not tier:
            continue
        reference = spec.get("referenceQuantity", offer.get("referenceQuantity"))
        if reference is not None:
            ref = _quantity(reference)
            if not ref or ref[:2] != (1, 1) or tier[2] not in {"listed unit", ref[2]}:
                continue
            tier = (*tier[:2], ref[2])
        amounts = {amount_key(node["price"]) for node in (offer, spec) if "price" in node}
        currencies = {exact_text(node["priceCurrency"]) for node in (offer, spec) if "priceCurrency" in node}
        if len(amounts) != 1 or len(currencies) != 1:
            continue
        price, currency = amounts.pop(), currencies.pop()
        if price is not None and 0 < price <= 10**9 and re.fullmatch(r"[A-Z]{3}", currency):
            yield float(price), currency, tier


def _ali_references(graph, product, maker, supplier, country_scope, clock, pack):
    """Only the manufacturer can bind its own shop or seller offer to this product."""
    from aliexpress_offers import _check_url
    from ali_store_country import dispatch_fields, exclude_conflicts, mainland

    addresses = list(graph.related(maker.get("address")))
    if (country_scope.get("manufacturerAddressCountry") != "CN" or country_scope.get("countryOfOrigin") != "CN"
            or not graph.page.startswith("https://") or not _current(product,clock) or not _current(maker,clock)
            or not addresses or len(addresses) != len(values(maker.get("address")))
            or any(not _current(a,clock) or not mainland(a) for a in addresses)):
        return []
    shops = {match[1] for url in values(maker.get("sameAs"))
             if isinstance(url,str) and (match := re.fullmatch(
                 r"https://(?:www\.)?aliexpress\.(?:com|us)/store/([1-9]\d{0,20})/?",url))}
    records = []
    def add(url, locator, seller, offer=None):
        if not (item := _check_url(url)):
            return
        records.append({"url":item,"recordUrl":graph.page,"manufacturer":supplier,
                        "manufacturerUrl":normalize(maker["url"]), "title":exact_text(product.get("name")),
                        "recordLocator":graph.loc[id(product)]+".manufacturer, .countryOfOrigin, "+locator,
                        "sellerDeclared":seller,"shopIds":sorted(shops),"checkedAt":graph.stamp,
                        "packQuantity":pack, **country_scope,
                        **(dispatch_fields(graph,product,offer,clock,pack) if offer else {})})

    for offer in graph.related(product.get("offers")):
        if (not _current(offer,clock) or not _identified(graph,offer.get("seller"),maker,supplier)
                or offer.get("sku") and product.get("sku") and product["sku"]!=offer["sku"]
                or offer.get("itemOffered") and list(graph.related(offer["itemOffered"])) != [product]
                or human(offer.get("availability")).rsplit("/",1)[-1] not in ("","InStock")):
            continue
        add(offer.get("url"),graph.loc[id(offer)]+".seller and .url",True,offer)
    if shops:
        for url in values(product.get("sameAs")):
            add(url,"product.sameAs and manufacturer.sameAs",False)
    return exclude_conflicts(records)


def _selected_marketplace_sku(product, offer):
    """A listing ID alone must never select a marketplace variant."""
    from aliexpress_offers import _check_url
    from alibaba_delivery import _identity

    link = _check_url(offer.get("url"))
    if link and "?" in link:
        sku = link.partition("=")[2]
        return bool(re.fullmatch(r"[1-9][0-9]{10,20}",sku)) and all(
            "sku" not in obj or exact_text(obj["sku"]) == sku for obj in (product,offer))
    return bool(_identity(product,offer))


def _selected_listing(graph,product,name,title,pack):
    """Resolve only an explicit option on one selected, linked seller offer."""
    from manufacturer_search import matches_selection
    offers=list(graph.related(product.get("offers")))
    if len(offers)!=1 or product.get("hasVariant") or types(offers[0])!={"Offer"}:
        return None
    offer=offers[0]
    if not _selected_marketplace_sku(product,offer):
        return None
    options=[exact_text(n["variant"]) for n in (offer,product) if "variant" in n]
    options.extend(exact_text(prop.get("value")) for n in (offer,product)
                   for prop in graph.related(n.get("additionalProperty"))
                   if exact_text(prop.get("name")).casefold() in {"variant","selected variant","selected option",
                                                                  "alibaba variant","aliexpress variant"})
    if not options:
        options=[exact_text(offer.get("name"))]
    option=options[0]
    if (not option or not option.isprintable() or len(option)>280 or
            any(opt.casefold()!=option.casefold() for opt in options) or
            not matches_selection(name,title,option,{"quantity":pack})):
        return None
    return option


def _bind_marketplace_backlinks(graph):
    """Resolve standalone Offer.itemOffered links on this publisher's page.

    Keep the original objects and record locators. Only add the missing
    direction of a unique local relationship, never infer one from the SKU.
    """
    if not graph.offers_by_item:
        return
    roots = set()
    for root, location in graph.parser.roots:
        if "JSON-LD" not in location:
            continue
        for node in values(root):
            if isinstance(node, dict):
                roots.add(id(node))
                roots.update(id(entry) for entry in values(node.get("@graph")))
    for product in graph.nodes:
        if (id(product) not in roots or id(product) in graph.listed or id(product) in graph.grouped
                or "offers" in product or "hasVariant" in product or "isVariantOf" in product
                or types(product) not in ({"Product"}, {"ProductModel"}, {"IndividualProduct"})):
            continue
        links = graph.offers_by_item.get(id(product), ())
        if len(links) != 1:
            continue
        offer = links[0]
        if (id(offer) not in roots or id(offer) in graph.offered or id(offer) in graph.listed
                or types(offer) != {"Offer"} or "offers" in offer or not offer.get("seller")):
            continue
        refs = values(offer.get("itemOffered"))
        if len(refs) != 1:
            continue
        ref = refs[0]
        if isinstance(ref, dict) and set(ref) == {"@id"}:
            ref = ref["@id"]
        if not isinstance(ref, str) or not ref.strip():
            continue
        ident = graph.identity(ref)
        if (ident.partition("#")[0] != graph.page or len(graph.ids.get(ident, ())) != 1
                or graph.ids[ident][0] is not product):
            continue
        if "@id" in offer and (not isinstance(offer["@id"], str)
                              or len(graph.ids.get(graph.identity(offer["@id"]), ())) != 1):
            continue
        if _selected_marketplace_sku(product,offer):
            product["offers"] = offer


def _page_offers(name, page, html, checked, *, ali_references=None, market_offers=None):
    from product_prices import pack_size
    from manufacturer_search import excludes_product

    parser = Markup()
    parser.feed(html[:MAX_HTML])
    parser.close()
    graph = Records(parser, page, checked)
    clock = boundary(checked)
    if not clock or parser.canonical and normalize(graph.canonical) != page:
        return []
    _bind_marketplace_backlinks(graph)
    matching = []
    for product in graph.nodes:
        if not types(product).intersection({"Product", "ProductModel", "IndividualProduct"}) or id(product) in graph.listed:
            continue
        product_url = normalize(product.get("url"), page)
        if product.get("url") and product_url != page:
            continue
        title = exact_text(product.get("name"))
        if not title:
            continue
        pack_fields = {exact_count(prop.get("value")) for prop in graph.related(product.get("additionalProperty"))
                       if human(prop.get("name")).casefold() in PACK_LABELS}
        if len(pack_fields) > 1 or None in pack_fields or 0 in pack_fields:
            continue
        pack = pack_size(title, next(iter(pack_fields), None), name)
        if pack_fields and not pack:
            continue
        direct=matches_finished_product(name, title, {"quantity":pack, "gtin":product.get("gtin13") or product.get("gtin")})
        option=_selected_listing(graph,product,name,title,pack)
        if not direct and not option:
            continue
        matching.append((product, title, pack, direct, option))
    # Unselected variants and recommendation blocks cannot set this page's price.
    if len(matching) != 1:
        return []
    product, title, pack, direct, option = matching[0]
    offered = list(graph.related(product.get("offers")))
    if excludes_product(name,title,product.get("description"),*(o.get("description") for o in offered)):
        return []
    if (not product.get("url") and title.casefold() not in {value.casefold() for value, _ in parser.headings["h1"]}
            and not any(offer.get("url") and normalize(offer["url"], page) == page for offer in offered)):
        return []
    sku = exact_text(product.get("sku"))
    if not sku and len({human(o["sku"]) for o in offered if o.get("sku")}) > 1:
        return []
    def collect(rows):
        for ref in rows:
            if option and "?" in ref["url"]:
                ref["selectedVariant"]=option
            if direct or ref.get("selectedVariant"):
                ali_references.append(ref)

    if ali_references is not None:
        from ali_store_country import store_references
        collect(store_references(graph, product, clock, pack))
    manufacturer = _maker(graph, product)
    if not manufacturer:
        return []
    maker, supplier, maker_url, country_scope = manufacturer
    if any("alibaba.com/product-" in str(o.get("url","")).lower() for o in offered):
        from alibaba_delivery import remember_published
        remember_published(graph, product, maker, supplier, country_scope, pack, clock)
    if ali_references is not None:
        collect(_ali_references(graph,product,maker,supplier,country_scope,clock,pack))
    if not direct:
        # A marketplace variant is not the manufacturer's direct purchase price.
        return []
    current_site = [node for node in graph.nodes if types(node).intersection({"WebSite", "WebPage"})
                    and node.get("url") and origin_of(normalize(node["url"], page)) == origin_of(page)]
    source = f'{supplier} · manufacturer catalog'
    records = defaultdict(list)
    for offer in offered:
        market = None
        if offer.get("url") and normalize(offer["url"], page) != page:
            # A primary catalog may publish a seller-specific marketplace offer.
            # Read only the maker's statement. A listing link alone is never a price.
            if (market_offers is None or country_scope.get("manufacturerAddressCountry")!="CN"
                    or country_scope.get("countryOfOrigin")!="CN" or "seller" not in offer):
                continue
            from factory_markets import market_target
            market = market_target(offer["url"])
            if not market:
                continue
        if sku and offer.get("sku") and human(offer["sku"]) != sku:
            continue
        if offer.get("itemOffered") and list(graph.related(offer["itemOffered"])) != [product]:
            continue
        if "seller" in offer:
            owns = _identified(graph, offer["seller"], maker, supplier)
        else:
            owns = any(_identified(graph, site.get("publisher"), maker, supplier) for site in current_site)
        if not owns:
            continue
        for price, currency, (minimum, maximum, unit) in _listed_price(graph, offer, clock):
            floor, floor_evidence = _minimum_order(graph, product, offer, unit)
            if floor is False or floor and maximum and maximum < floor:
                continue
            delivery = None if market else published_delivery(graph, offer, clock, _current, order_unit=unit)
            row = {"title":title, "url":page, "supplier":supplier, "country":"CN", **country_scope, "manufacturerUrl":maker_url,
                   "price":price, "currency":currency, "unit":unit, "checkedAt":checked, "sourceName":source,
                   "recordLocator":graph.loc[id(product)] + ".manufacturer; " + graph.loc[id(offer)],
                   "terms":"Manufacturer-published item price. Delivery, tax and duty require separate evidence."}
            if delivery:
                row["deliveryOptions"] = delivery
                row["standardUnitOffer"] = minimum is None and floor is None
            if floor_evidence:
                row.update(minOrderQuantity=floor, minOrderEvidence=floor_evidence)
            gtin = exact_text(product.get("gtin13") or product.get("gtin"))
            if re.fullmatch(r"(?:\d{8}|\d{12,14})", gtin):
                row["gtin"] = gtin
            if minimum is not None:
                row["minQuantity"] = minimum
            if maximum is not None:
                row["maxQuantity"] = maximum
            if pack:
                row["packQuantity"] = pack
            if market:
                if not floor:
                    continue
                key, listing = market
                market_offers.append({**row, "marketKey":key, "marketplaceUrl":listing,
                    "manufacturerStatus":"manufacturer-declared", "tierMinQuantity":minimum,
                    "tierMaxQuantity":maximum,
                    "terms":"Price and minimum published by the manufacturer. Check the seller and variant on the linked marketplace."})
                continue
            records[currency, minimum, maximum, unit].append(row)
    same_prices = []
    for rows in records.values():
        if len({(r["price"],r.get("minOrderQuantity")) for r in rows}) != 1:
            continue
        row = rows[0]
        if any(offer.get("deliveryOptions") for offer in rows):
            row["deliveryOptions"] = [option for offer in rows for option in offer.get("deliveryOptions", [])]
            row["standardUnitOffer"] = row.get("minQuantity") is None and row.get("minOrderQuantity") is None
        same_prices.append(row)
    return same_prices


def read_offer(name, url, *, seconds):
    page = direct_product_url(url)
    if not isinstance(name, str) or not name.strip() or not page or platform_for_url(page) or seconds <= 0:
        return []
    bodies = {}
    try:
        scan = scan_site(page, name, max_pages=1, max_seconds=min(seconds, 6),
                         on_page=lambda final, html: bodies.update({final: html}))
        for record in scan["pages"]:
            final = record["url"]
            if record["kind"] == "product" and not record.get("publicOfferPriceGated") and final in bodies:
                return _page_offers(name, final, bodies[final], record["checkedAt"])
    except (SourceError, OSError, ValueError, RecursionError):
        pass
    return []

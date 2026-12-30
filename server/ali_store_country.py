"""Bind a priced AliExpress item to a primary record of the store's location."""
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from aliexpress_offers import _check_url, item_url
from site_crawl import normalize, origin_of
from site_products import END_FIELDS, PACK_LABELS, START_FIELDS, boundary, exact_count, exact_text, human, types, values


def mainland(address):
    from manufacturer_public import CHINA

    country = address.get("addressCountry")
    if isinstance(country, dict):
        country = country.get("name")
    area = " ".join(human(address.get(k)) for k in ("addressLocality","addressRegion","streetAddress","name"))
    return (exact_text(country).casefold() in (CHINA | {"china mainland","china (mainland)","中国大陆","中国内地"}) and
            not re.search(r"\b(?:hong[ -]*kong|maca[ou]|taiwan|hk|mo|tw)\b|香港|澳[門门]|[台臺][灣湾]", area, re.I))


def _nested_route(graph, product, offer, clock):
    """One unambiguous, selected AliExpress service. Never merge siblings."""
    from delivered_offers import BUYER_EXCEPTION, DDP, SELLER_PAID
    from factory_delivery import SALES_TAX_INCLUDED, _field, _postal_ranges, _shipping_scopes
    from manufacturer_public import _current

    target = _check_url(offer.get("url"))
    selected = urlsplit(target).query.partition("=")[2] if target else ""
    if not selected or len(values(offer.get("shippingDetails"))) != 1:
        return ()
    # Check cardinality before the generic reader filters invalid routes.
    # A stale condition or an unresolved exclusion must not disappear.
    chain = []
    parent = offer
    for field, kind in (("shippingDetails","OfferShippingDetails"), ("hasShippingService","ShippingService"),
                        ("shippingConditions","ShippingConditions")):
        nodes = list(graph.related(parent.get(field)))
        if len(values(parent.get(field))) != 1 or len(nodes) != 1 or types(nodes[0]) != {kind}:
            return ()
        parent = nodes[0]
        chain.append(parent)
    if len(list(_shipping_scopes(graph,offer,clock,_current))) != 1:
        return ()
    detail, service, condition = chain
    meta = {"@id","@type",*START_FIELDS,*END_FIELDS}
    common = meta | {"name","shippingLabel","shippingTerms","description","sku","shippingOrigin",
                     "shippingDestination","orderQuantity","numItems","eligibleQuantity","doesNotShip"}
    # Reject unknown qualifiers, extra fees and prices outside the single
    # shipping condition. The shared reader checks quantity and unit again.
    if (detail.keys()-common-{"hasShippingService"}
            or service.keys()-common-{"shippingConditions","fulfillmentType"}
            or condition.keys()-common-{"shippingRate","purchaseTax"}):
        return ()
    # The condition is the only source of delivery charges. A second set
    # of terms on the product, offer or price tier cannot silently lose.
    for node in (product,offer,*graph.related(offer.get("priceSpecification"))):
        if ({"shippingRate","shippingTerms","shippingOrigin","shippingDestination","purchaseTax",
             "duty","dutyIncluded","importCharges","importChargesIncluded","importDuty",
             "valueAddedTaxIncluded","handlingFee","orderQuantity","numItems"} & node.keys()
                or BUYER_EXCEPTION.search(human(node.get("description")))):
            return ()
    for node in (product,offer,*chain):
        code = exact_text(node.get("sku"))
        if re.fullmatch(r"[1-9][0-9]{10,20}",code) and code != selected:
            return ()
    names = set()
    for node in chain:
        if node.get("doesNotShip") not in (None,False):
            return ()
        for key in ("name","shippingLabel"):
            if key in node:
                label = exact_text(node[key])
                if not label or BUYER_EXCEPTION.search(label) or re.search(
                        r"[$%]|\b(?:if|over|minimum|members?|estimated|conditional|coupon|discount|promo|extra|only)\b",label,re.I):
                    return ()
                names.add(label.casefold())
        for key in ("orderQuantity","numItems","eligibleQuantity"):
            value = node.get(key)
            if isinstance(value,dict) and value.keys()-meta-{"value","minValue","maxValue","unitText","unitCode"}:
                return ()
    if len(names)>1:
        return ()
    terms, _ = _field(chain,"shippingTerms")
    description, _ = _field(chain,"description")
    if any("shippingTerms" in n or "description" in n for n in chain):
        text = exact_text(description)
        if not DDP.fullmatch(exact_text(terms)) or not SELLER_PAID.search(text) or BUYER_EXCEPTION.search(text):
            return ()
        if SALES_TAX_INCLUDED.search(text) and "purchaseTax" in condition:
            return ()
        if SALES_TAX_INCLUDED.sub("",SELLER_PAID.sub("",text)).strip(" .,;"):
            return ()
    for key in ("shippingRate","purchaseTax"):
        if key=="purchaseTax" and key not in condition:
            continue
        rate = condition.get(key)
        if (not isinstance(rate,dict) or rate.keys()-meta-{"currency","value"} or rate.get("currency")!="USD"
                or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?",exact_text(rate.get("value")))):
            return ()
    origin, _ = _field(chain,"shippingOrigin")
    region, _ = _field(chain,"shippingDestination")
    targets = list(graph.related(region))
    if (not isinstance(origin,dict) or len(values(region))!=1 or len(targets)!=1
            or targets[0].keys()-meta-{"addressCountry","postalCode","postalCodeRange","postalCodePrefix"}
            or not 1<=len(_postal_ranges(graph,region))<=8):
        return ()
    if "postalCodeRange" in targets[0]:
        raw = targets[0]["postalCodeRange"]
        ranges = list(graph.related(raw))
        if (len(values(raw))!=1 or len(ranges)!=1 or ranges[0].keys()-meta-{"postalCodeBegin","postalCodeEnd"}
                or not _current(ranges[0],clock)):
            return ()
    return chain


def _published(graph, product, offer, details, clock, pack):
    """A linked, selected AliExpress offer only. No price from a sibling or the shop itself."""
    from affiliate_price_search import RESTRICTED_PRICE
    from delivered_offers import DDP, SELLER_PAID
    from factory_delivery import published_delivery
    from manufacturer_public import PROMOTION, _current, _listed_price, _minimum_order

    link = _check_url(offer.get("url"))
    if not link or "?" not in link or len(details)>8:
        return []
    title = exact_text(product.get("name"))
    sellers = list(graph.related(offer.get("seller")))
    if len(sellers)!=1 or not title:
        return []
    supplier = exact_text(sellers[0].get("name") or sellers[0].get("legalName"))
    if not supplier:
        return []
    specs = list(graph.related(offer.get("priceSpecification")))
    if len(specs)>8:
        return []
    scopes = [product,offer,*sellers,*specs,*details]
    for node in [offer,*details,*sellers]:
        for field in ("shippingOrigin","shippingDestination","shippingRate","purchaseTax","eligibleQuantity",
                      "orderQuantity","numItems","address"):
            scopes.extend(graph.related(node.get(field)))
        for destination in graph.related(node.get("shippingDestination")):
            scopes.extend(graph.related(destination.get("postalCodeRange")))
    expiry = clock+timedelta(hours=1)
    possible_coverage = False
    for scope in scopes:
        label = " ".join(human(scope.get(k)) for k in ("name","description"))
        # A vague DDP claim cannot prove coverage, but it also cannot justify
        # charging duty again. Preserve that distinction for partial quotes.
        terms = " ".join((label,human(scope.get("shippingTerms")),human(scope.get("shippingLabel"))))
        if (DDP.search(terms) or SELLER_PAID.search(terms)
                or {"importChargesIncluded","importDuty","importCharges","duty","dutyIncluded"} & scope.keys()
                or re.search(r"\b(?:dut(?:y|ies)|tariffs?|customs|import (?:fees?|charges?))\b",terms,re.I)
                and re.search(r"\b(?:included|includes?|paid|prepaid|covered|inclusive|free)\b",terms,re.I)):
            possible_coverage = True
        if (not _current(scope,clock) or RESTRICTED_PRICE.search(label) or PROMOTION.search(label)
                or re.search(r"\b(?:promotions?|promo|coupon|new[- ]shopper|welcome deal|flash sale)\b",label,re.I)
                or {"promotion","newShopper","conditionalPrice","couponCode","discountCode",
                    "validForMemberTier","eligibleCustomerType","onePerShopper"} & scope.keys()):
            return []
        for key in END_FIELDS:
            if key in scope:
                expiry=min(expiry,boundary(scope[key],True))
    if expiry<=clock:
        return []
    prices = list(_listed_price(graph,offer,clock))
    if not prices or len(prices)>8 or any(curr!="USD" for _,curr,_ in prices):
        return []
    if specs and len(prices)!=len(specs):
        return []
    rows=[]
    for index,(price,currency,(minimum,maximum,unit)) in enumerate(prices):
        floor, evidence = _minimum_order(graph,product,offer,unit)
        if floor is False or floor and maximum and maximum<floor:
            continue
        delivery = published_delivery(graph,offer,clock,_current,order_unit=unit)
        if len(delivery)>8:
            return []
        valid = [opt for opt in delivery if opt.get("currency")=="USD" and
                 opt["quantity"]>=max(floor or 1,minimum or 1) and
                 (maximum is None or opt["quantity"]<=maximum)]
        if not valid:
            continue
        price_node = offer if "price" in offer else specs[index]
        rows.append({"url":graph.page,"marketplaceUrl":link,"title":title,"supplier":supplier,
                     "price":price,"currency":currency,"unit":unit,"packQuantity":pack,
                     "checkedAt":graph.stamp,"expiresAt":expiry.isoformat(),
                     "recordLocator":graph.loc[id(price_node)]+".price · "+graph.loc[id(offer)]+".url",
                     "minOrderQuantity":floor,"tierMinQuantity":minimum,"tierMaxQuantity":maximum,
                     "standardUnitOffer":minimum is None and floor is None,
                     "possibleDutyCoverage":possible_coverage,
                     "taxAbsent":not any("purchaseTax" in scope or "valueAddedTaxIncluded" in scope
                                         for scope in scopes),
                     **({"minOrderEvidence":evidence} if evidence else {}),"deliveryOptions":valid})
    return rows


def dispatch_fields(graph, product, offer, clock, pack):
    """Only the linked offer's own shipping origin can establish dispatch.

    https://schema.org/shippingOrigin is distinct from the destination, the
    seller's registered address and the product's manufacturing country.
    """
    from manufacturer_public import _current

    details = list(graph.related(offer.get("shippingDetails")))
    if (not details or types(offer) != {"Offer"} or not _current(product, clock)
            or product.get("hasVariant") or not graph.page.startswith("https://")):
        return {}
    if len(details) != len(values(offer["shippingDetails"])):
        return {"shipsFromCountry":"other"}
    # Other selection parameters would disappear when the public item URL is
    # normalized. They cannot safely establish an item-wide shipping origin.
    args = parse_qs(urlsplit(offer["url"]).query, keep_blank_values=True)
    if any(k.casefold() not in ("sku_id","skuid") for k in args):
        return {}
    nested = any("hasShippingService" in d for d in details)
    if nested:
        details = _nested_route(graph,product,offer,clock)
    if not any("shippingOrigin" in d for d in details):
        return {}
    sku = exact_text(product.get("sku") or offer.get("sku"))
    attributes = {}
    for scope in (product, offer, *details):
        if "sku" in scope and (not sku or exact_text(scope["sku"]) != sku):
            return {}
        for field in ("color", "size", "model", "mpn", "gtin", "gtin13", "gtin14"):
            if field in scope and scope[field] != attributes.setdefault(field,scope[field]):
                return {}
        counts = [exact_count(scope[k]) for k in ("packQuantity","packSize","unitsPerPack") if k in scope]
        counts.extend(exact_count(p.get("value")) for p in graph.related(scope.get("additionalProperty"))
                      if {human(p.get(k)).casefold() for k in ("name","propertyID")} & PACK_LABELS)
        if counts and (not pack or any(n != pack for n in counts)):
            return {}
    locator = None
    for detail in details:
        if ((not nested and types(detail) != {"OfferShippingDetails"}) or not _current(detail, clock)
                or detail.get("doesNotShip") not in (None, False, "false")
                or {"shippingSettingsLink","validForMemberTier"} & detail.keys()):
            return {}
        if "shippingDestination" in detail:
            targets = list(graph.related(detail["shippingDestination"]))
            if (not targets or len(targets) != len(values(detail["shippingDestination"]))
                    or any(not _current(t,clock) or human(t.get("addressCountry")).upper()
                           not in {"US","USA","UNITED STATES","UNITED STATES OF AMERICA"} for t in targets)):
                return {}
        if nested and "shippingOrigin" not in detail:
            continue
        origins = list(graph.related(detail.get("shippingOrigin")))
        if (not origins or len(origins) != len(values(detail.get("shippingOrigin")))
                or any(not _current(o,clock) or not o.get("addressCountry")
                       or types(o) - {"DefinedRegion","PostalAddress"} for o in origins)):
            return {}
        if any(not mainland(o) for o in origins):
            return {"shipsFromCountry":"other"}
        locator = graph.loc[id(detail)] + ".shippingOrigin · " + graph.loc[id(origins[0])] + ".addressCountry"
    prices = _published(graph,product,offer,details,clock,pack)
    if nested and not prices:
        return {}
    return {"shipsFromCountry":"CN", "dispatchEvidence":{"recordUrl":graph.page,
            "recordLocator":locator, "checkedAt":graph.stamp}, **({"publishedOffers":prices} if prices else {})}


def exclude_conflicts(records):
    # Multiple current offers can disagree even on the same product page.
    def selection(row):
        url = row["url"]
        return item_url(url), urlsplit(url).query.partition("=")[2]
    blocked = {selection(r) for r in records if r.get("shipsFromCountry") == "other"}
    for r in records:
        if r.get("shipsFromCountry") == "CN" and selection(r) in blocked:
            r["shipsFromCountry"] = "other"
            r.pop("dispatchEvidence",None)
            r.pop("publishedOffers",None)
    return records


def store_references(graph, product, clock, pack=None):
    """Read seller-owned catalog records, independently of factory identity."""
    from manufacturer_public import _current

    records = []
    if not graph.page.startswith("https://") or not _current(product, clock):
        return records
    makers = list(graph.related(product.get("manufacturer")))
    for offer in graph.related(product.get("offers")):
        url = _check_url(offer.get("url"))
        if (not url or types(offer) != {"Offer"} or not _current(offer, clock)
                or human(offer.get("availability")).rsplit("/",1)[-1] not in ("","InStock")
                or offer.get("sku") and product.get("sku") and offer["sku"] != product["sku"]
                or offer.get("itemOffered") and list(graph.related(offer["itemOffered"])) != [product]):
            continue
        sellers = list(graph.related(offer.get("seller")))
        if len(sellers) != 1 or len(values(offer.get("seller"))) != 1:
            continue
        seller = sellers[0]
        # Manufacturer evidence follows its own, stricter route.
        name = exact_text(seller.get("name") or seller.get("legalName"))
        if (not name or seller in makers or not types(seller).intersection({"Organization","Store","OnlineStore"})
                or not _current(seller, clock)
                or origin_of(normalize(seller.get("url"))) != origin_of(graph.page)):
            continue
        addresses = list(graph.related(seller.get("address")))
        if (len(addresses) != 1 or len(values(seller.get("address"))) != 1 or
                not _current(addresses[0],clock)):
            continue
        if not mainland(addresses[0]):
            # A foreign store can publish duty-paid terms for a China-origin
            # selection. Never register this as a mainland shop or factory.
            from ali_live_offers import _country
            address = addresses[0].get("addressCountry")
            country = _country(address.get("name") if isinstance(address,dict) else address)
            origin = product.get("countryOfOrigin")
            origin = origin.get("name") if isinstance(origin,dict) else origin
            selected = urlsplit(url).query.partition("=")[2]
            if (not country or country == "CN" or _country(origin) != "CN"
                    or not re.fullmatch(r"[1-9][0-9]{10,20}", selected)
                    or any(re.fullmatch(r"[1-9][0-9]{10,20}", exact_text(node.get("sku")))
                           and exact_text(node.get("sku")) != selected for node in (product,offer))
                    or any(key in offer and _country(offer[key]) != "CN"
                           for key in ("countryOfOrigin","originCountry"))):
                continue
            dispatch = dispatch_fields(graph,product,offer,clock,pack)
            if not dispatch.get("publishedOffers"):
                continue
            records.append({"url":url, "recordUrl":graph.page, "seller":name,
                            "sellerAddressCountry":country, "countryOfOrigin":"CN",
                            "comparisonStoreDeclared":True, "checkedAt":graph.stamp,
                            "title":exact_text(product.get("name")), "packQuantity":pack,
                            "recordLocator":graph.loc[id(offer)]+".seller and .url, "+
                                            graph.loc[id(addresses[0])]+".addressCountry",
                            **dispatch})
            continue
        shops = {match[1] for link in values(seller.get("sameAs")) if isinstance(link,str)
                 and (match := re.fullmatch(r"https://(?:www\.)?aliexpress\.(?:com|us)/store/([1-9]\d{0,20})/?",link))}
        records.append({"url":url, "recordUrl":graph.page, "seller":name, "sellerAddressCountry":"CN",
                        "storeDeclared":True, "shopIds":sorted(shops), "checkedAt":graph.stamp,
                        "title":exact_text(product.get("name")),
                        **({"packQuantity":pack} if pack else {}),
                        **dispatch_fields(graph, product, offer, clock, pack),
                        "recordLocator":graph.loc[id(offer)]+".url and .seller · "+
                                        graph.loc[id(addresses[0])]+".addressCountry"})
    return exclude_conflicts(records)


def lookup(row, references=()):
    """Accept only exact item/seller declarations or the same verified store ID.

    A store may sell multiple brands. An ID match establishes only the seller
    address, never manufacturing origin, product equivalence, price or tax.
    """
    url = _check_url(row.get("url"))
    if not url or row.get("sellerCountry") not in (None, "CN"):
        return None
    shop = str(row.get("shopId") or "")
    if shop and not re.fullmatch(r"[1-9]\d{0,20}", shop):
        return None
    seller = exact_text(row.get("seller"))
    found = {}
    for ref in (*references, row.get("manufacturerEvidence")):
        if not isinstance(ref,dict) or not (target := _check_url(ref.get("url"))):
            continue
        ids = ref.get("shopIds") or []
        if not isinstance(ids, list):
            continue
        exact = url == target or "?" not in target and item_url(url) == target
        same_store = bool(shop and shop in ids)
        if not (same_store or exact and (ref.get("sellerDeclared") or ref.get("storeDeclared"))):
            continue
        if exact and shop and ids and not same_store:
            return None
        merchant = exact_text(ref.get("seller") if ref.get("storeDeclared") else ref.get("manufacturer"))
        country = ref.get("sellerAddressCountry") if ref.get("storeDeclared") else ref.get("manufacturerAddressCountry")
        if country and country != "CN":
            return None
        if country != "CN" or not merchant:
            continue
        if not same_store and seller and merchant.casefold() != seller.casefold():
            return None
        source = normalize(ref.get("recordUrl"))
        locator = exact_text(ref.get("recordLocator"))
        if not source.startswith("https://") or not locator or not boundary(ref.get("checkedAt")):
            continue
        if same_store:
            locator += " · sameAs AliExpress store ID "+shop
        found[merchant.casefold()] = {
            "seller":seller or merchant, "country":"CN", "recordUrl":source, "recordLocator":locator,
            "checkedAt":ref["checkedAt"], "basis":"store-id" if same_store else "item-seller",
        }
    return next(iter(found.values())) if len(found)==1 else None

"""Build a current seller comparison from evidence already attached to a report."""
from collections import defaultdict
import re
import unicodedata
from urllib.parse import urlsplit

from delivered_offers import cash, current_offer
from resale_economics import BENCHMARK_NET, PRICE_PARITY_NET, PROJECTED_NET, available_delivered_orders
from site_products import amount_key, boundary


COMPETITOR = re.compile(
    r"^(?:(?:please|can you|could you)\s+)*(?:(?:(?:show|give|send|run|do|start|make|prepare)\s+(?:me\s+)?)?"
    r"(?:a |the |some )?(?:competitor|competitive)\s+(?:analysis|research|pricing|comparison)"
    r"|(?:who|what)\s+(?:are|is)\s+(?:(?:the|its|my|our)\s+)?(?:(?:top|main|direct)\s+)?"
    r"(?:competitors?|competing sellers)|(?:compare|find|check|identify|analy[sz]e)\s+(?:the |its )?"
    r"(?:(?:top|main|direct)\s+)?(?:competitors?|competing sellers))\b"
    r"(?:\s+(?:for|of|on|about|to)\s+(.+?))?[.!? ]*$", re.I,
)
PREVIOUS = re.compile(r"(?:this|that|it|my|our|the)(?:\s+(?:(?:previous|current|selected|last|same)\s+)?"
                      r"(?:product|item|model|listing|one))?|此前产品|这款(?:产品|商品)?", re.I)
CHINESE = re.compile(r"^(?:请)?(?:分析|查询|比较)(.+?)的(?:竞争对手|竞品|同类卖家)[。？！ ]*$"
                     r"|^(?:竞品分析|竞争对手分析)(?:[：:\s]+(.+?))?[。？！ ]*$")
MARKETS = {"US":("United States", "us", "usa", "united states", "美国"),
           "CN":("Mainland China", "cn", "china", "mainland china", "中国", "中国大陆"),
           "HK":("Hong Kong", "hk", "hong kong", "香港"), "JP":("Japan", "jp", "japan"),
           "GB":("United Kingdom", "gb", "uk", "united kingdom"), "CA":("Canada", "ca", "canada"),
           "AU":("Australia", "au", "australia"), "SG":("Singapore", "sg", "singapore"),
           "DE":("Germany", "de", "germany"), "FR":("France", "fr", "france"),
           "EU":("European Union", "eu", "european union"), "TW":("Taiwan", "tw", "taiwan")}
ASK_ROLES = {"merchant-retail-ask", "china-seller-ask", "us-source-retail-ask", "county-retail-ask"}
SHIPPING_ROLES = {"merchant-buyer-shipping", "exact-international-freight", "china-domestic-shipping", "alternate-seller-shipping-rate"}
UNVERIFIED = {"unverified", "conflicting", "disputed", "expired", "future", "stale", "historical", "outdated"}
MARKETPLACE_HOST = re.compile(r"(?:^|\.)(?:ebay|amazon|aliexpress|mercari|etsy|walmart|taobao|tmall|jd|made-in-china)\.", re.I)
CONDITION_NAMES = {"newcondition":"New", "new":"New", "brand new":"New", "usedcondition":"Used", "used":"Used",
                   "refurbishedcondition":"Refurbished", "refurbished":"Refurbished", "openboxcondition":"Open box",
                   "open box":"Open box", "like new":"Like new", "damagedcondition":"Damaged", "damaged":"Damaged"}


def text(value):
    return " ".join(str(value).split()) if isinstance(value, str) else ""


def key(value):
    return unicodedata.normalize("NFKC", text(value)).casefold()


def requested_product(query, prior_product=None):
    """Return None for other intents, an empty string for an unresolved competitor request."""
    if not isinstance(query, str) or len(query) > 280 or "\n" in query:
        return None
    match = COMPETITOR.fullmatch(query.strip()) or CHINESE.fullmatch(query.strip())
    if not match:
        return None
    subject = next((part for part in match.groups() if part), "").strip().removesuffix("?").strip()
    if subject and not PREVIOUS.fullmatch(subject):
        return subject
    if isinstance(prior_product, dict):
        prior_product = prior_product.get("name") or prior_product.get("title")
    return text(prior_product)


def exact_url(value):
    try:
        parts = urlsplit(text(value))
        if parts.scheme == "https" and parts.hostname and not parts.username and not parts.password and parts.path.strip("/"):
            return value
    except ValueError:
        pass
    return None


def market_of(row):
    names = {key(row.get(field)) for field in ("country", "marketCountry", "market") if row.get(field)}
    matches = [(code, aliases[0]) for code, aliases in MARKETS.items() if names.intersection(aliases[1:])]
    if len(matches) == 1:
        return matches[0]
    return None, "Market not published"


def condition_of(value):
    label = text(value)
    normal = key(label).rsplit("/", 1)[-1]
    if normal and normal != "n/a" and not re.search(r"\b(?:unknown|unspecified|unverified|not (?:stated|published|listed))\b", normal):
        return CONDITION_NAMES.get(normal, label)
    return None


def pack_of(value):
    raw = str(value or "")
    return int(raw) if re.fullmatch(r"[1-9]\d{0,5}", raw) else None


def marketplace_of(row, host):
    return text(row.get("marketplace")) or text(row.get("sourceName")) or host.removeprefix("www.")


def seller_of(row, host):
    seller = text(row.get("seller"))
    if seller and key(seller) not in {"unknown", "unverified", "n/a", "seller not published"}:
        return seller
    if not MARKETPLACE_HOST.search(host):
        return text(row.get("sourceName")) or host.removeprefix("www.")
    return None


def normalized_offer(row, checked):
    role = row.get("priceRole")
    alternate = role == "merchant-comparable-ask" and row.get("alternativeBundle") is True
    if (role not in ASK_ROLES and not alternate and
            (role != "ebay-browse-observation" or row.get("label") != "Asking price")):
        return None
    if (row.get("status") != "sourced" or (row.get("quality") or {}).get("status") in UNVERIFIED
            or row.get("disputed") or not current_offer(row, checked) or not text(row.get("recordLocator"))):
        return None
    url = exact_url(row.get("recordUrl"))
    amount = amount_key(row.get("amount"))
    currency, variant = text(row.get("currency")), text(row.get("variant"))
    if not url or amount is None or amount <= 0 or not re.fullmatch(r"[A-Z]{3}", currency) or not variant:
        return None
    host = urlsplit(url).hostname
    seller = seller_of(row, host)
    if not seller:
        return None
    country, market = market_of(row)
    return {"seller":seller, "marketplace":marketplace_of(row, host), "market":market, "country":country,
            "variant":variant, "condition":condition_of(row.get("condition")), "packQuantity":pack_of(row.get("packQuantity")),
            "currency":currency, "price":cash(currency, amount), "amount":str(amount), "shipping":None, "shippingAmount":None,
            "shippingDestination":None, "recordUrl":url, "recordLocator":row["recordLocator"],
            "checkedAt":row["checkedAt"], "observationDate":row.get("observationDate") or row["checkedAt"][:10],
            "availability":row.get("availabilityStatus"), "conditions":row.get("conditions"),
            "shippingOrigin":row.get("shippingOrigin"), "shipsFromCountry":row.get("shipsFromCountry"),
            "brand":row.get("brand"), "mpn":row.get("mpn"), "gtin":row.get("gtin"), "bundleKey":row.get("bundleKey"),
            "shippingRecordUrl":None, "shippingRecordLocator":None, "taxTreatment":row.get("taxTreatment"),
            "couponConditions":row.get("couponConditions"), "sku":row.get("sku"), "variantId":row.get("variantId"),
            "alternativeBundle":alternate, "shippingTerms":row.get("shippingTerms")}


def bind_shipping(offer, candidates, checked):
    if not offer["country"]:
        return
    matches = {}
    for row in candidates:
        if (row.get("status") != "sourced" or row.get("priceRole") not in SHIPPING_ROLES or not current_offer(row, checked)
                or (row.get("offerRecordUrl") or row.get("recordUrl")) != offer["recordUrl"]
                or row.get("currency") != offer["currency"] or market_of(row)[0] != offer["country"]
                or pack_of(row.get("quantity")) != 1 or not text(row.get("recordLocator"))
                or row.get("seller") and key(row["seller"]) != key(offer["seller"])):
            continue
        identifiers = {key(value) for value in (offer["variant"], offer.get("sku"), offer.get("variantId")) if value}
        locator = text(row.get("offerRecordLocator"))
        if key(row.get("variant")) not in identifiers or locator and offer["recordLocator"] not in {locator, locator + ".price"}:
            continue
        url, amount = exact_url(row.get("recordUrl")), amount_key(row.get("amount"))
        place = text(row.get("postalCode")) or text(row.get("destinationRegion")) or text(row.get("destinationPostalScope"))
        if url and amount is not None and place:
            matches[(amount, key(place))] = (amount, place, url, row)
    if len(matches) == 1:
        (amount, place, url, row), = matches.values()
        offer.update(shipping=cash(offer["currency"], amount), shippingAmount=str(amount), shippingDestination=place,
                     shippingRecordUrl=url, shippingRecordLocator=row["recordLocator"])
        for field in ("shippingOrigin", "shipsFromCountry"):
            if not offer[field] and row.get(field):
                offer[field] = row[field]


def bind_order_economics(offer, costs, profits, checked):
    from import_decision import exact_amount

    if offer["packQuantity"] != 1 or not offer["country"]:
        return
    candidates = [cost for cost in costs if cost.get("currency") == offer["currency"] and cost.get("country") == offer["country"]
                  and (cost.get("priceRole") == "alternate-domestic-delivered-price") == offer["alternativeBundle"]
                  and key(cost.get("bundleKey")) == key(offer["bundleKey"])
                  and key(cost.get("variant")) == key(offer["variant"])
                  and any((source.get("recordUrl"), source.get("recordLocator"), source.get("value")) ==
                          (offer["recordUrl"], offer["recordLocator"], offer["price"])
                          for source in cost["calculationInputs"])]
    if len(candidates) != 1:
        return
    cost = candidates[0]
    scoped = [(role, row) for role in (PROJECTED_NET, BENCHMARK_NET, PRICE_PARITY_NET) for row in profits
              if row.get("priceRole") == role and row.get("currency") == offer["currency"]
              and row.get("status") == "calculated" and row.get("calculationInputs")
              and exact_amount(row, checked)
              and (row.get("acquisitionRecordUrl"), row.get("acquisitionRecordLocator")) ==
              (cost["recordUrl"], cost["recordLocator"])]
    offer["landedRecord"] = cost
    if scoped and not offer["alternativeBundle"]:
        role, best = scoped[0]
        if len({row.get("amount") for kind, row in scoped if kind == role}) == 1:
            offer["netRecord"] = best


def comparison_key(row):
    variant, condition, quantity = key(row["variant"]), key(row["condition"]), row["packQuantity"]
    if not row["country"] or not condition or quantity is None:
        return None
    return (row["currency"], row["country"], variant, condition, quantity, key(row.get("bundleKey")),
            key(row.get("taxTreatment")), key(row.get("couponConditions")), row["alternativeBundle"])


def sales_scope(offers, disputed):
    if not offers:
        return "Conflicting listed prices need a fresh check at the original listing." if disputed else "No current seller offer was verified for this product."
    if len(offers) == 1:
        row = offers[0]
        return f"One current offer verified from {row['seller']} at {row['price']}. A seller ranking requires a second comparable offer."
    return "Compare the listed item prices within the same market, currency, condition and pack. Check destination shipping before setting a competing delivered price."


def listing_scope(offer):
    return (offer["recordUrl"], offer["recordLocator"], key(offer["seller"]), offer["country"], offer["currency"],
            key(offer["variant"]), key(offer["condition"]), offer["packQuantity"])


def comparison_groups(offers):
    by_scope = defaultdict(list)
    for row in offers:
        scope = comparison_key(row)
        by_scope[scope or ("unscoped", listing_scope(row))].append(row)
    groups = []
    for scope, members in by_scope.items():
        eligible = scope[0] != "unscoped" and len({key(row["seller"]) for row in members}) > 1
        # Matching labels alone can put generic items with different specifications in the same table.
        barcodes = {key(row.get("gtin")) for row in members}
        models = {(key(row.get("brand")), key(row.get("mpn"))) for row in members}
        model_match = len(models) == 1 and all(next(iter(models)))
        gtin_match = len(barcodes) == 1 and bool(next(iter(barcodes)))
        compatible = all(len({key(row[field]) for row in members if row.get(field)}) <= 1 for field in ("brand", "mpn", "gtin"))
        eligible = eligible and compatible and (model_match or gtin_match)
        first = members[0]
        listed = sorted(members, key=lambda row: (amount_key(row["amount"]), row["seller"].casefold())) if eligible else members
        best = None
        if eligible:
            cheapest = amount_key(listed[0]["amount"])
            leaders = {key(row["seller"]) for row in listed if amount_key(row["amount"]) == cheapest}
            if len(leaders) == 1:
                best = listed[0]
        comparison = ("Comparable published item prices. Destination shipping is listed separately." if eligible else
                      "Individual published offers. A shared market, variant, condition and pack are needed to rank sellers.")
        shipping_scopes = {key(row["shippingDestination"]) for row in listed}
        common_destination = first["shippingDestination"] if len(shipping_scopes) == 1 else None
        groups.append({**{name:first[name] for name in ("market", "currency", "variant", "condition", "packQuantity")},
                       "offers":listed, "bestOffer":best, "comparison":comparison, "shippingDestination":common_destination})
    return groups


def attach_competitor_analysis(report):
    """Attach current named-seller offers and a scoped item-price benchmark when supported."""
    checked = boundary(report.get("checkedAt"))
    if not checked:
        return report
    rows = [row for section in report.get("sections", []) for row in section.get("items", []) if isinstance(row, dict)]
    by_listing = defaultdict(dict)
    for row in rows:
        if offer := normalized_offer(row, checked):
            slot = by_listing[listing_scope(offer)]
            amount = amount_key(offer["amount"])
            prior = slot.get(amount)
            if not prior or boundary(offer["checkedAt"]) > boundary(prior["checkedAt"]):
                slot[amount] = offer
    disputed = [{"seller":next(iter(versions.values()))["seller"], "recordUrl":scope[0], "recordLocator":scope[1],
                 "amounts":[row["price"] for row in versions.values()]} for scope, versions in by_listing.items() if len(versions) > 1]
    offers = [next(iter(versions.values())) for versions in by_listing.values() if len(versions) == 1]
    if not offers and not disputed and not report.get("competitorRequested"):
        return report
    shipping = [row for row in rows if row.get("priceRole") in SHIPPING_ROLES]
    route = report.get("direction")
    costs = available_delivered_orders(rows, route, checked) if route in {"CN_US", "US_CN"} else []
    costs.extend(row for row in rows if row.get("priceRole") == "alternate-domestic-delivered-price" and
                 row.get("status") == "calculated" and row.get("calculationInputs") and current_offer(row, checked))
    profits = [row for row in rows if row.get("priceRole") in {PROJECTED_NET, BENCHMARK_NET, PRICE_PARITY_NET}]
    for row in offers:
        bind_shipping(row, shipping, checked)
        if report.get("economicInputs", {}).get("quantity") == 1:
            bind_order_economics(row, costs, profits, checked)
    groups = comparison_groups(offers)
    benchmarks = [group for group in groups if group["bestOffer"]]
    summary = sales_scope(offers, disputed)
    if len(benchmarks) == 1:
        best = benchmarks[0]["bestOffer"]
        summary = (f"{best['seller']} has the lowest verified item price for {best['variant']} in the comparable "
                   f"{best['market']} offers at {best['price']}. Confirm shipping to your destination before comparing delivered prices.")
    report["competitorAnalysis"] = {"subject":report.get("description") or report.get("title"), "asOf":report["checkedAt"],
                                    "sellerCount":len({key(offer["seller"]) for offer in offers}),
                                    "summary":summary, "currencyGroups":groups, "conflicts":disputed}
    return report

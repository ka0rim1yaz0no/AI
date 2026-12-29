"""Build a current seller comparison from evidence already attached to a report."""
from collections import defaultdict
import re
import unicodedata
from decimal import Decimal
from urllib.parse import urlsplit

from delivered_offers import cash, current_offer
from domestic_checkout_records import CHECKOUT_DELIVERED, LIVE_MODE
from open_prices import sku_key
from resale_economics import BENCHMARK_NET, PRICE_PARITY_NET, PROJECTED_NET, available_delivered_orders
from site_products import amount_key, boundary


COMPETITOR = re.compile(
    r"^(?:(?:please|can you|could you)\s+)*(?:(?:(?:show|give|send|run|do|start|make|prepare)\s+(?:me\s+)?)?"
    r"(?:a |the |some )?(?:competitor|competitive)\s+(?:analysis|research|pricing|comparison)"
    r"|(?:who|what)\s+(?:are|is)\s+(?:(?:the|its|my|our)\s+)?(?:(?:top|main|direct)\s+)?"
    r"(?:competitors?|competing sellers)|(?:compare|find|check|identify|analy[sz]e)\s+(?:the |its )?"
    r"(?:(?:top|main|direct)\s+)?(?:competitors?|competing sellers)"
    r"|(?:compare|show|find|check)\s+(?:(?:me|the)\s+)*(?:sellers|competing offers|"
    r"prices across (?:stores|sellers|retailers)))\b"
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
VARIANT_OPERATORS = {"without", "excluding", "except", "instead", "not", "no", "only", "separate", "sold", "or", "versus", "vs"}
VARIANT_FIELDS = ("color", "capacity", "size", "style", "material", "fit", "region", "mount", "edition", "modelYear")
IN_STOCK = {"reported-available", "in-stock", "in stock", "available"}
BACKORDER = {"backorder", "back-order", "preorder", "pre-order", "out-of-stock", "sold-out", "unavailable"}
TAX_LABEL = re.compile(r"\b(?:sales tax|use tax|domestic tax|local tax|VAT|GST)\b", re.I)
INCOMPLETE_TAX = re.compile(r"\b(?:unknown|unverified|unpublished|not included|before|excluded|pending|at checkout)\b", re.I)
NO_EXTRA_TAX = re.compile(r"^(?:included|zero|no (?:general )?(?:sales|use|local|domestic|transaction|VAT|GST)(?: or (?:sales|use|transaction))? tax)\b", re.I)
DASHES = str.maketrans("‐‑–—−", "-----")


def text(value):
    return " ".join(str(value).split()) if isinstance(value, str) else ""


def key(value):
    return unicodedata.normalize("NFKC", text(value)).casefold()


def variant_tokens(value):
    return re.findall(r"[^\W_]+(?:[./+#-][^\W_]+)*\+?|[+/#×]", key(value).translate(DASHES))


def variant_key(row):
    """Move identified brand and model tokens while preserving the order of variant details."""
    tokens = variant_tokens(row["variant"])
    if set(tokens) & VARIANT_OPERATORS:
        return tuple(tokens)
    prefix = []
    for field in ("brand", "mpn"):
        identity = variant_tokens(row.get(field))
        if not identity:
            continue
        indices = [index for index in range(len(tokens)) if tokens[index:index+len(identity)] == identity]
        if len(indices) == 1:
            index = indices[0]
            del tokens[index:index+len(identity)]
            prefix.extend(identity)
    return tuple(prefix + tokens)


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
            "couponConditions":row.get("couponConditions"), "appliedDiscount":row.get("appliedDiscount"),
            "sku":row.get("sku"), "variantId":row.get("variantId"),
            "alternativeBundle":alternate, "shippingTerms":row.get("shippingTerms"),
            "evidenceMode":row.get("evidenceMode"), "evidenceScope":row.get("evidenceScope"),
            "comparisonOnly":row.get("comparisonOnly"),
            "variantQualifiers":{field:key(str(row[field])) for field in VARIANT_FIELDS if row.get(field) is not None},
            "orderQuantity":pack_of(row["quantity"]) if row.get("quantity") is not None else 1,
            "itemPriceRank":None, "deliveredPriceRank":None}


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
    variant, condition, quantity = variant_key(row), key(row["condition"]), row["packQuantity"]
    # A valid GTIN identifies the listed trade item, even when the retailer does not publish its piece count.
    implicit_package = sku_key(text(row.get("gtin"))) if quantity is None else ""
    if not row["country"] or not variant or not condition or (quantity is None and not implicit_package) or row["orderQuantity"] is None:
        return None
    return (row["currency"], row["country"], variant, condition, quantity or implicit_package, key(row.get("bundleKey")),
            tuple(sorted(row["variantQualifiers"].items())), key(row.get("taxTreatment")),
            key(row.get("couponConditions")), row["alternativeBundle"], row["orderQuantity"])


def sales_scope(offers, disputed):
    if not offers:
        return "Conflicting listed prices need a fresh check at the original listing." if disputed else "No current seller offer was verified for this product."
    if len(offers) == 1:
        row = offers[0]
        return f"One current offer verified from {row['seller']} at {row['price']}. A seller ranking requires a second comparable offer."
    return "The available records leave a shared ranking unconfirmed. Each offer includes the price and terms from its original listing."


def listing_scope(offer):
    return (offer["recordUrl"], offer["recordLocator"], key(offer["seller"]), offer["country"], offer["currency"],
            key(offer["variantId"]) or variant_key(offer), key(offer["bundleKey"]), key(offer["condition"]), offer["packQuantity"])


def checkout_listing_key(offer):
    url = urlsplit(offer["recordUrl"])
    return (url.hostname.removeprefix("www."), url.path.rstrip("/"), offer["country"], offer["currency"],
            amount_key(offer["amount"]))


def unique_checkout_offers(offers):
    checkout_modes = {"reviewed-us-retail-quote", LIVE_MODE}
    checkout = defaultdict(list)
    for offer in offers:
        if offer["evidenceMode"] in checkout_modes:
            checkout[checkout_listing_key(offer)].append(offer)
    return [offer for offer in offers if offer["evidenceMode"] in checkout_modes or not any(
        other["condition"] == offer["condition"] and offer["packQuantity"] in {None, other["packQuantity"]}
        and shared_identity([offer, other]) for other in checkout.get(checkout_listing_key(offer), [])
    )]


def shared_identity(offers):
    barcodes = {sku_key(text(row.get("gtin"))) for row in offers}
    brands = {key(row.get("brand")) for row in offers}
    models = {key(row.get("mpn")).translate(DASHES) for row in offers}
    if any(len(values - {""}) > 1 for values in (barcodes, brands, models)):
        return False
    return bool("" not in barcodes or "" not in brands and "" not in models)


def has_identity(row):
    return bool(sku_key(text(row.get("gtin"))) or key(row.get("brand")) and key(row.get("mpn")))


def rank_rows(offers, amount, field):
    sellers = {}
    for offer in sorted(offers, key=lambda row: (amount(row), key(row["seller"]), row["recordUrl"], row["recordLocator"])):
        sellers.setdefault(key(offer["seller"]), offer)
    ranked = list(sellers.values())
    if len(ranked) < 2:
        return None, None, len(ranked)
    prior = None
    for index, offer in enumerate(ranked, 1):
        value = amount(offer)
        if value != prior:
            rank, prior = index, value
        offer[field] = rank
    best = ranked[0] if ranked[1][field] > 1 else None
    spread = cash(ranked[0]["currency"], amount(ranked[-1]) - amount(ranked[0]))
    return best, spread, len(ranked)


def tax_scope(evidence, currency):
    tax_rows = {(key(row.get("label")), text(row.get("value"))) for row in evidence if TAX_LABEL.search(text(row.get("label")))}
    if not tax_rows or len({label for label, _ in tax_rows}) != len(tax_rows) or any(INCOMPLETE_TAX.search(value) for _, value in tax_rows):
        return None, None
    bases, amounts = [], []
    for label, value in sorted(tax_rows):
        if NO_EXTRA_TAX.match(value):
            amounts.append(Decimal("0"))
            bases.append((label, key(value)))
        elif value.startswith(currency + " ") and (amount := amount_key(value[len(currency) + 1:])) is not None and amount >= 0:
            amounts.append(amount)
            bases.append((label, "applied"))
    return (tuple(bases), sum(amounts)) if len(amounts) == len(tax_rows) else (None, None)


def delivery_scope(offer):
    cost = offer.get("landedRecord") or {}
    postal = key(cost.get("postalCode"))
    total = amount_key(cost.get("amount"))
    if not postal or key(offer.get("shippingDestination")) != postal or not total or offer["orderQuantity"] != 1:
        return None
    evidence = [row for row in cost.get("calculationInputs", []) if row.get("status") == "sourced"
                and exact_url(row.get("recordUrl")) and text(row.get("recordLocator"))]
    if not any((r["recordUrl"], r["recordLocator"], r.get("value")) == (offer.get("shippingRecordUrl"),
               offer.get("shippingRecordLocator"), offer.get("shipping")) for r in evidence):
        return None
    local_taxes, tax_amount = tax_scope(evidence, offer["currency"])
    tax_treatment = key(cost.get("taxTreatment"))
    freight = amount_key(offer.get("shippingAmount"))
    if (not local_taxes or freight is None or INCOMPLETE_TAX.search(tax_treatment)
            or total != amount_key(offer["amount"]) + freight + tax_amount):
        return None
    return (postal, cost.get("priceRole"), tax_treatment, local_taxes)


def compare_delivery(offers):
    scopes = defaultdict(list)
    for row in offers:
        if scope := delivery_scope(row):
            scopes[scope].append(row)
    comparable = [(scope, rows) for scope, rows in scopes.items() if len({key(row["seller"]) for row in rows}) > 1]
    if len(comparable) != 1:
        reason = ("Multiple delivered-price groups use different destinations or tax terms." if comparable else
                  "A delivered-price ranking needs complete costs from two sellers for the same destination and tax terms.")
        return None, None, 0, reason, None
    _, rows = comparable[0]
    best, spread, count = rank_rows(rows, lambda row: amount_key(row["landedRecord"]["amount"]), "deliveredPriceRank")
    return best, spread, count, "Delivered prices include the published freight and comparable tax treatment.", rows[0]["shippingDestination"]


def comparison_groups(offers):
    by_scope = defaultdict(list)
    for row in offers:
        scope = comparison_key(row)
        by_scope[scope or ("unscoped", listing_scope(row))].append(row)
    groups = []
    for scope, members in by_scope.items():
        first = members[0]
        candidates = [row for row in members if has_identity(row) and key(row["availability"]) not in BACKORDER]
        available = [row for row in candidates if key(row["availability"]) in IN_STOCK]
        scoped_stock = len({key(row["seller"]) for row in available}) >= 2
        rankable = available if scoped_stock else candidates
        eligible = scope[0] != "unscoped" and bool(rankable) and shared_identity(rankable)
        best, item_spread, ranked_count = rank_rows(rankable, lambda row: amount_key(row["amount"]), "itemPriceRank") if eligible else (None, None, 0)
        best_delivered, delivery_spread, delivery_count, delivery_notes, delivery_destination = compare_delivery(rankable if eligible else [])
        if ranked_count >= 2:
            comparison = ("Comparable in-stock item prices." if scoped_stock else
                          "Comparable published item prices. Some sellers did not publish availability.")
        else:
            comparison = "A seller ranking needs two independently priced offers for the same verified variant, market, condition and pack."
        listed = sorted(members, key=lambda row: (row["deliveredPriceRank"] is None, row["deliveredPriceRank"] or 0,
                                                  row["itemPriceRank"] is None, row["itemPriceRank"] or 0,
                                                  amount_key(row["amount"]), key(row["seller"]))) if ranked_count >= 2 else members
        shipping_scopes = {key(row["shippingDestination"]) for row in listed}
        common_destination = first["shippingDestination"] if len(shipping_scopes) == 1 else None
        groups.append({**{name:first[name] for name in ("market", "currency", "variant", "condition", "packQuantity")},
                       "offers":listed, "bestOffer":best, "comparison":comparison,
                       "offerCount":len(members), "sellerCount":len({key(row["seller"]) for row in members}),
                       "itemPriceSpread":item_spread, "bestDeliveredOffer":best_delivered, "deliveryComparison":delivery_notes,
                       "deliveredPriceSpread":delivery_spread, "deliveredSellerCount":delivery_count,
                       "shippingDestination":delivery_destination or common_destination})
    return sorted(groups, key=lambda group: (group["deliveredSellerCount"] < 2,
                  not any(row.get("landedRecord") for row in group["offers"]),
                  not any(row["itemPriceRank"] for row in group["offers"])))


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
    offers = unique_checkout_offers([next(iter(versions.values())) for versions in by_listing.values() if len(versions) == 1])
    if not offers and not disputed and not (report.get("competitorRequested") or report.get("productOverview")):
        return report
    shipping = [row for row in rows if row.get("priceRole") in SHIPPING_ROLES]
    route = report.get("direction")
    costs = available_delivered_orders(rows, route, checked) if route in {"CN_US", "US_CN"} else []
    costs.extend(row for row in rows if row.get("priceRole") in {"alternate-domestic-delivered-price", CHECKOUT_DELIVERED} and
                 row.get("status") == "calculated" and row.get("calculationInputs") and current_offer(row, checked))
    profits = [row for row in rows if row.get("priceRole") in {PROJECTED_NET, BENCHMARK_NET, PRICE_PARITY_NET}]
    for row in offers:
        bind_shipping(row, shipping, checked)
        if report.get("economicInputs", {}).get("quantity") == 1:
            bind_order_economics(row, costs, profits, checked)
    groups = comparison_groups(offers)
    benchmarks = [group for group in groups if group["bestOffer"]]
    delivered_benchmarks = [group for group in groups if group["deliveredSellerCount"] >= 2]
    retail_totals = [offer for offer in offers if (offer.get("landedRecord") or {}).get("priceRole") == CHECKOUT_DELIVERED]
    summary = sales_scope(offers, disputed)
    if len(delivered_benchmarks) == 1:
        group = delivered_benchmarks[0]
        best = group["bestDeliveredOffer"]
        destination = group["shippingDestination"]
        if best:
            summary = (f"{best['seller']} has the lowest verified delivered price among {group['deliveredSellerCount']} comparable "
                       f"sellers at {best['landedRecord']['value']} to ZIP {destination}.")
            promotions = [offer for offer in offers if offer.get("couponConditions") and offer.get("landedRecord")
                          and offer.get("shippingDestination") == destination and offer["currency"] == best["currency"]
                          and variant_key(offer) == variant_key(best) and shared_identity([offer, best])
                          and amount_key(offer["landedRecord"]["amount"]) < amount_key(best["landedRecord"]["amount"])]
            if len(promotions) == 1:
                promo = promotions[0]
                summary += f" {promo['seller']} quoted {promo['landedRecord']['value']} with its separate promotion."
        else:
            tied = [offer for offer in group["offers"] if offer["deliveredPriceRank"] == 1]
            names = ", ".join(offer["seller"] for offer in tied)
            summary = f"{names} tie for the lowest verified delivered price at {tied[0]['landedRecord']['value']} to ZIP {destination}."
    elif len(delivered_benchmarks) > 1:
        summary = f"Compare verified delivered prices within each of the {len(delivered_benchmarks)} ranked variants."
    elif len(retail_totals) == 1:
        offer = retail_totals[0]
        summary = (f"{offer['seller']} quoted {offer['landedRecord']['value']} delivered to ZIP {offer['shippingDestination']}. "
                   "A delivered-price ranking needs a second complete quote for the same variant.")
    elif retail_totals:
        summary = "Verified delivered prices are listed by exact variant. Match the model, size and condition before comparing sellers."
    elif len(benchmarks) == 1:
        best = benchmarks[0]["bestOffer"]
        summary = (f"{best['seller']} has the lowest verified item price for {best['variant']} in the comparable "
                   f"{best['market']} offers at {best['price']}.")
    report["competitorAnalysis"] = {"subject":report.get("description") or report.get("title"), "asOf":report["checkedAt"],
                                    "sellerCount":len({key(offer["seller"]) for offer in offers}),
                                    "summary":summary, "currencyGroups":groups, "conflicts":disputed}
    return report

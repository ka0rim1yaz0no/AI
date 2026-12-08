"""Category-level sourcing ideas, retaining the evidence and scope of each choice."""
import re
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache

from product_grounding import catalog_index, normalized, result
from category_records import check_candidate_profit, named_candidates
from retail_taxonomy import entries_by_id
from sources import now


# The saved catalog identities retain the date of their original source check.
BAG_CHECK = "2026-12-08"
SHOP = "https://shop.beelle.cn/products/"
BAG_MODELS = {
    "B-455": ("nylon commuter laptop backpack",
              "A commuter backpack is a useful first comparison because you can match the laptop sleeve, fabric and bag dimensions across sellers.",
              "Check the supported laptop size and packed carton dimensions before estimating returns or freight."),
    "B-76": ("woven bento crossbody bag",
             "The zip-top shoulder bag gives you a small-format alternative to the backpack. Compare woven PU construction and carrying options.",
             "Check the lining before marketing it as insulated. The page shows conflicting color and SKU information."),
    "B-171": ("white canvas braided-chain tote bag",
              "This cotton tote gives you an everyday shopper to compare with the backpack and crossbody. Match the white variant, dimensions and handle design.",
              "Check carton dimensions and handle construction before pricing a shipment."),
    "B-440": ("anti-theft travel backpack",
              "The travel backpack gives you a second backpack to compare by access design, material and packed weight.",
              "Check which compartments offer restricted access before using an anti-theft claim."),
}
BAG_CATEGORIES = {
    "bags": ("B-455", "B-76", "B-171"), "backpacks": ("B-455", "B-440"), "handbags": ("B-76", "B-171"),
    "tote bags": ("B-171",), "crossbody bags": ("B-76",), "laptop bags": ("B-455",),
}

# Point to individual taxonomy lines. These identify a type and cannot establish a seller or margin.
PICKS = {
    "kitchen": (("hg-11-8-48-2", "Compare the number of spoons, markings and material per set."),
                ("hg-11-8-31-2", "Match the blade style, handle and packaging before comparing prices."),
                ("hg-11-3-11", "Match capacity, lid design and leak testing for each variant.")),
    "electronics": (("el-7-8-3-4", "Compare supported laptop size, load capacity and folded dimensions."),
                    ("el-7-8-8", "Compare mat size, backing and thickness."),
                    ("el-7-6-7", "Compare the fastening mechanism, tie length and units per pack.")),
    "pets": (("ap-2-12", "Compare mat dimensions, material and cleaning instructions."),
             ("ap-2-43", "Match dispenser size, attachment and any included refill rolls."),
             ("ap-2-17", "Match size range, closure type and straps before comparing resale offers.")),
    "stationery": (("os-3-16", "Compare closure type and capacity."),
                   ("os-4-9-9-6", "Match page count, paper weight and binding per notebook."),
                   ("os-3-10", "Compare compartment sizes and parcel dimensions.")),
    "garden": (("hg-3-7-6", "Match cells per tray and packed dimensions."),
               ("hg-12-6-7", "Compare capacity and the shipping volume."),
               ("hg-12-6-6-2", "Match the spout connection and spray pattern.")),
    "home": (("hg-10-9-19", "Check sheets per roll and number of refills."),
             ("hg-10-16-1-6-2", "Match shelf capacity and flat-pack carton size."),
             ("hg-10-16-9-3", "Compare mounting method, rated load and units per pack.")),
    "sports": (("sg-2-6", "Match resistance range, material and pieces per set."),
               ("sg-4-14-1-3-2", "Compare material, speed grade and tube count.")),
    "fashion": (("aa-7-6", "Compare length, material and pairs per pack."),
                ("aa-1-18-3", "Match fabric composition, size and pairs per pack."),
                ("aa-5-5", "Compare construction and the number of compartments.")),
    "tools": (("ha-15-42-4", "Match roller width, nap and included hardware."),
              ("ha-15-26", "Match mirror diameter and handle reach."),
              ("ae-2-1-4-6-11", "Match tape length and unit markings.")),
    "baby": (("bt-10-10", "Compare fabric, dimensions and pieces per pack."),
             ("bt-9-4-1", "Check material, folded dimensions and applicable safety requirements.")),
}

ALIASES = {
    "bags": ("bag", "bags", "bags and luggage", "箱包", "包袋"),
    "backpacks": ("backpack", "backpacks", "rucksacks", "背包", "双肩包"),
    "handbags": ("handbag", "handbags", "purses", "手提包", "女包"),
    "tote bags": ("tote", "totes", "tote bag", "tote bags", "canvas tote", "托特包"),
    "crossbody bags": ("crossbody", "crossbody bag", "crossbody bags", "斜挎包"),
    "laptop bags": ("laptop bag", "laptop bags", "laptop backpack", "laptop backpacks", "commuter backpack", "电脑包"),
    "kitchen": ("kitchen", "kitchenware", "kitchen supplies", "kitchen utensils", "厨房用品", "厨具"),
    "electronics": ("electronics", "consumer electronics", "电子产品"),
    "pets": ("pets", "pet supplies", "pet products", "宠物用品"),
    "stationery": ("stationery", "office supplies", "文具", "办公用品"),
    "garden": ("garden", "gardening", "garden supplies", "园艺"),
    "home": ("home", "home goods", "household goods", "家居用品"),
    "sports": ("sports", "sporting goods", "fitness", "体育用品", "运动用品"),
    "fashion": ("fashion", "clothing", "apparel", "服装"),
    "tools": ("tools", "hardware", "工具", "五金"),
    "baby": ("baby", "baby products", "婴儿用品"),
}
MORE_FAMILIES = {
    "beauty": ("hb-3", "beauty products", "美妆"),
    "toys": ("tg-5", "toys", "玩具"),
    "automotive": ("vp-1", "automotive", "汽车用品"),
    "appliances": ("hg-9", "appliances", "家电"),
    "food": ("fb-2", "food", "食品"),
}
for _label, (_, en, zh) in MORE_FAMILIES.items():
    ALIASES[_label] = tuple({_label, en, zh})
ALIASES_BY_LENGTH = sorted(((label, alias) for label, aliases in ALIASES.items() for alias in aliases),
                           key=lambda entry: len(entry[1]), reverse=True)

EXCLUDE = re.compile(r"\b(?:top\s*\d*|trending|rank\w*|best[- ]sell\w*|most[- ](?:bought|sold)|today|newest|latest|released?|ebay|taobao|tmall|jd|amazon|duty|tax|freight|shipping|sew|repair)\b|热销|排名|销量|最新|关税|怎么做")
REQUEST_WORDS = frozenset("a the an is it its what's what which are would will be you u i we my me us can could please show tell give suggest suggestion recommend recommendation recommendations propose pick shortlist list idea ideas something some one first good best better most promising opportunities worth investing investment invest in into on to for of with from and or products product goods items item type types start business stock sell selling sales resell reselling resale import importing as at category categories sector looking considering consider should choose buy source sourcing china mainland usa america united states chinese american dollars dollar cny rmb usd budget have under up profitable profitability profit margin target percent market options find that that's do make money more like much return how quantity order units pieces positive net highest only verified supported each per".split())
INTENT = re.compile(r"\b(?:suggest|recommend\w*|shortlist|ideas?|list|worth|invest\w*|which|what|sell\w*|resell\w*|import\w*|source|sourcing|options|promising|profitable)\b|值得|投资|推荐|选品|进口|卖什么")
TABLE_SUFFIX = re.compile(r"\s+(?:first\s+)?before\s+(?:(?:giving|showing|displaying)\s+(?:me\s+)?)?(?:(?:the|a)\s+)?(?:(?:data|cost)\s+)?table[.?!]*$")
TABLE_REQUEST = re.compile(r"(?:\s*[,;]\s*|\s+)(?:and\s+(?:then\s+)?|then\s+)(?:show|give|open|display)\s+(?:me\s+)?(?:(?:the|a)\s+)?(?:(?:data|cost)\s+)?table[.?!]*$")
UPDATE_ORDER = re.compile(
    r"^(?:actually[, ]+)?(?:(?:my|the|our|new)\s+)?(?:budget|order quantity|quantity|target margin)\b"
    r"(?:\s+(?:is|now|of|at|under|up to|at most))*\s*[:=]?\s*(?:(?:usd|cny|rmb|us\$|[$¥])\s*)?\d[\d,.]*"
    r"\s*(?:usd|cny|rmb|dollars?|yuan|units?|pieces?|%)?[.?! ]*$"
)
PICK_WORD = re.compile(r"\b(?:suggest|suggestion|recommend|recommendation|recommendations|propose|pick|shortlist|ideas?)\b")
PRODUCT_WORD = re.compile(r"\b(?:products?|items?|goods|something)\b")
PROFIT_FOLLOWUP = re.compile(
    r"^(?:(?:and|please)\s+)*(?:"
    r"(?:the\s+)?(?:suggest(?:ed)?|recommended) (?:product|item) (?:should|must|has to|needs to) be profitable(?: as well| too)?"
    r"|(?:suggest|recommend|choose|pick|find)(?: me)? (?:a |the |an )?(?:most )?profitable (?:one|one of (?:these|those|them)|option)"
    r"|which (?:one|of (?:these|those|them))(?: of (?:these|those|them))? (?:is (?:the )?(?:most )?profitable|makes? (?:the )?(?:most|highest) profit|meets? (?:my|the) target margin)"
    r"|(?:can|could|would) (?:i|we) make (?:a )?profit selling the (?:one|product|item) you (?:recommended|suggested))"
    r"[.!? ]*$", re.I)
NET_MINIMUM = re.compile(r"\b(?:at least|minimum(?: of)?)\s+(?P<currency>usd|cny|us\$|\$)\s*(?P<amount>\d{1,9}(?:\.\d{1,2})?)\s*"
                         r"(?:in )?(?:net )?profit\s+(?:per (?:item|unit)|each)\b", re.I)
BARE_MARGIN = re.compile(r"\b(?:at least|minimum(?: of)?|with)\s*(?:an?\s+)?(\d{1,3}(?:\.\d+)?)\s*%\s+(?:net |profit )?margin\b", re.I)
SALE_CHANNEL_SUFFIX = re.compile(r"\s+(?:on|via|through|using)\s+(?:the\s+)?(?:ebay|amazon|mercari|etsy|walmart|shopify)(?:\.com)?[.?! ]*$", re.I)
STRICT_PROFIT = re.compile(r"\b(?:only(?: (?:show|recommend|suggest|list))?(?: me)? (?:the )?profitable|profitable (?:products|items|options) only)\b", re.I)
OPEN_TRADE_QUERY = re.compile(r"\b(?:what|which|give me|show me)\b.*\b(?:import(?:ing)?|resell(?:ing)?|invest(?:ing)?|sell(?:ing)?)\b")
REFERENCED_PRODUCT = re.compile(r"\b(?:my|our|this|that|the same|selected|first)\s+(?:product|item)\b|\bfrom the shortlist\b")
ZH_DISCOURSE = re.compile(r"有哪些|哪几款|哪种|哪些|哪个|有没有|值得|投资|推荐|选品|产品|商品|品类|类目|类别|种类|进口|出口|销售|适合|美国|中国|从|到|请问|请|你|我|给|帮|做|的|有什么|有什么|什么|吗|呢|卖|可以|考虑|几个|几款")
# Only product types in these known catalog branches are expanded from free text.
# A brand, model, material requirement or unrelated phrase left in the query prevents a match.
CATALOG_BRANCHES = ("hg-1", "hg-11-2", "hg-11-3", "hg-11-8", "hg-11-10", "hg-10-16", "hg-12-6",
                    "ap-2-2-5", "ap-2-3-7", "el-7-8", "os-3", "tg-4", "sg-4-2", "ha-15-63")
PICK_CONTEXT = REQUEST_WORDS | {"between", "across", "compare", "comparing", "both", "categories", "departments"}
PER_ITEM = re.compile(r"\b(?:(?:an? )?(?:per[- ]item |unit )?price cap (?:of )?)?(?P<bound>under|below|less than|at most|up to|no more than)\s+"
                      r"(?P<currency>usd|cny|rmb|us\$|cn¥|\$)\s*(?P<amount>\d{1,9}(?:\.\d{1,2})?)"
                      r"\s*(?:each|apiece|per (?:item|piece|unit)|/unit)\b", re.I)
COMPARE_PRICES = re.compile(r"^(?:please\s+)?(?:(?:which|what)(?:\s+(?:of (?:these|those|them)|one|option|item|product|bag|is|has|the|are|these|those|among|them))*"
                            r"\s+(?:cheapest|least expensive|lowest (?:asking )?price)|(?:pick|show me|choose)\s+the\s+(?:cheaper|cheapest|least expensive)(?:\s+(?:one|option|item))?)[?!. ]*$", re.I)
WEEKLY_CHANGE = re.compile(r"^(?:(?:have|did|were|are|how (?:have|did)|which of|compare)\s+(?:(?:these|those|the|their|any|of|them|asking|product|item|prices?|ones?|options?)\s+){0,8}"
                           r"(?:chang\w*|drop\w*|fall\w*|ris\w*|increas\w*|decreas\w*|cheap\w*|differ\w*|compar\w*)(?:\s+in price)?"
                           r"|compare\s+(?:these|those|their|the)\s+(?:asking\s+)?prices)\s+(?:(?:to|from|since|over|with|against)\s+)?"
                           r"(?:last week|(?:a|one) week ago|(?:the )?past week|7 days ago)[?!. ]*$", re.I)


def category_for(query):
    raw = normalized(query)
    raw = NET_MINIMUM.sub("", raw)
    raw = BARE_MARGIN.sub("", raw)
    raw = re.sub(r"\bhigh[- ]margin\b", "profitable", raw)
    if PICK_WORD.search(raw) or re.search(r"\bprofitable\b", raw):
        raw = SALE_CHANNEL_SUFFIX.sub("", raw)
    if len(raw) > 275 or EXCLUDE.search(raw) or re.fullmatch(r"(?:what(?:'s| is)|what are|define|explain)\s+(?:a |an |the )?[\w -]+[?!.]*", raw) and not re.search(r"\b(?:worth|sell|invest|good|promising|import|options|ideas)\w*\b", raw):
        return None
    raw = PER_ITEM.sub("", TABLE_SUFFIX.sub("", TABLE_REQUEST.sub("", raw)))
    raw = re.sub(r"(?<!\w)(?:us\$|usd|cny|rmb|[$¥])\s*\d[\d,.]*|\b\d+(?:\.\d+)?\s*%", " ", raw)
    raw = re.sub(r"\b\d+\s+(?=units?\b|pieces?\b)|\bquantity\s*[:=]?\s*\d+\b", " ", raw)
    clean = " ".join(re.findall(r"[\w']+", raw))
    if INTENT.search(clean) or re.search(r"\bcompare\b", clean):
        parts = re.split(r"\b(?:and|or|versus|vs)\b|与|和", clean)
        if 2 <= len(parts) <= 3:
            scopes = [single_scope(part.strip(), requested=True) for part in parts]
            if all(scopes) and len(set(scopes)) == len(scopes):
                return " + ".join(scopes)
    if label := single_scope(clean, requested=bool(INTENT.search(clean) or re.match(r"^(?:please\s+)?(?:show|give) me\b", clean))):
        return label
    if all(word in REQUEST_WORDS for word in clean.split()) and not REFERENCED_PRODUCT.search(clean):
        product_scope = PRODUCT_WORD.search(clean)
        trade_scope = product_scope or re.search(r"\b(?:what to|(?:should|can|could|would) (?:i|we))\b", clean)
        if ((PICK_WORD.search(clean) or re.search(r"\b(?:find|show|give).*\bprofitable\b", clean)) and product_scope
                or OPEN_TRADE_QUERY.search(clean) and trade_scope):
            return "general"
    return None


def single_scope(clean, *, requested):
    for label, alias in ALIASES_BY_LENGTH:
        pattern = re.escape(alias)
        if alias.isascii():
            pattern = r"(?<!\w)" + pattern + r"(?!\w)"
        if not (match := re.search(pattern, clean)):
            continue
        remainder = (clean[:match.start()] + " " + clean[match.end():]).strip()
        if not remainder or remainder in ("category", "the category", "品类", "类目", "类别"):
            return label
        residual = ZH_DISCOURSE.sub("", remainder).split()
        if requested and all(word in PICK_CONTEXT for word in residual):
            return label
    if requested:
        words = clean.split()
        index = catalog_index()
        for size in range(min(6, len(words)), 0, -1):
            for start in range(len(words) - size + 1):
                entry = index.get(" ".join(words[start:start+size]))
                if (entry and any(entry["id"] == root or entry["id"].startswith(root + "-") for root in CATALOG_BRANCHES)
                        and all(word in PICK_CONTEXT for word in words[:start] + words[start+size:])):
                    return "taxonomy:" + entry["id"]
    return None


def bag_seller(model):
    name, reason, caution = BAG_MODELS[model]
    address = SHOP + "beelle-" + model.lower() + "/"
    locator = f"BEELLE {model} single-piece product page"
    sku = {"B-171": "B-171-WHT", "B-440": "B-440-GRY"}.get(model, model)
    return {"name": f"BEELLE {model} {name}", "kind": "record", "brand": "BEELLE",
            "sku": sku, "recordUrl": address, "recordLocator": locator, "productUrl": address,
            "checkedAt": BAG_CHECK, "reason": reason, "caution": caution, "sourceName": "BEELLE"}


def refresh_seller_offers(candidates, direction, stamp, *, refresh=False):
    from beelle_offers import eligible_beelle_subject, lookup_beelle_shortlist

    names = [row["name"] for row in candidates if eligible_beelle_subject(row["name"], direction)]
    options = {"refresh": True} if refresh else {}
    offers = lookup_beelle_shortlist(names, direction, as_of=stamp, **options) if names else {}
    for choice in candidates:
        rows = offers.get(choice["name"], {}).get("rows", [])
        for key, role in (("observedPrice", "merchant-retail-ask"), ("dispatchTerms", "merchant-dispatch-terms"),
                          ("minimumOrder", "merchant-minimum-order")):
            if match := next((row for row in rows if row.get("priceRole") == role and row.get("status") == "sourced"), None):
                choice[key] = match
    return list({(attempt.get("url"), attempt.get("status")): attempt
                 for offer in offers.values() for attempt in offer.get("attempts", [])}.values())


def recommend(candidates, fields, destination):
    from product_investment import decimal

    priced = [(index, row["observedPrice"]) for index, row in enumerate(candidates) if row.get("observedPrice")]
    budget = fields.get("budget", {})
    limit = decimal(budget.get("amount"))
    quantity = fields.get("quantity", {"amount": "1"})
    guidance = f"Check delivered cost, matching completed sales in {destination}, and selling fees before ordering."
    one_unit = decimal(quantity.get("amount")) == 1
    delivered = [(index, row["deliveredCost"]) for index, row in enumerate(candidates)
                 if row.get("deliveredCost") and one_unit]
    if limit is None and delivered:
        return delivered[0][0], f"Compare the published one-unit delivered cost with completed sales in {destination} and selling expenses.", False
    if limit is None:
        return (priced[0][0] if priced else 0), guidance, False
    for index, delivery in delivered:
        if delivery.get("currency") == budget.get("currency") and (amount := decimal(delivery.get("amount"))) is not None and amount <= limit:
            return index, f"The published delivered cost leaves {budget['currency']} {limit - amount:,.2f} before local sales tax and selling costs.", False
    comparable = [(index, amount) for index, price in priced if price.get("currency") == budget.get("currency")
                  and (amount := decimal(price.get("amount"))) is not None and price.get("quantity") == 1 and price.get("packQuantity", 1) == 1
                  and not candidates[index].get("deliveredCost")]
    if not one_unit or not comparable and not delivered:
        return (priced[0][0] if priced else 0), "The offers checked don’t establish a price for the requested quantity and budget currency. " + guidance, False
    currency = budget["currency"]
    if fit := next(((index, amount) for index, amount in comparable if amount <= limit), None):
        index, amount = fit
        return index, f"The one-piece asking price leaves {currency} {limit - amount:,.2f} for freight, import charges, and other costs. {guidance}", False
    if comparable:
        index, amount = min(comparable, key=lambda option: option[1])
        return index, f"The cheapest goods-only price checked exceeds your one-unit budget by {currency} {amount - limit:,.2f} before freight and import charges.", True
    for index, delivery in delivered:
        if delivery.get("currency") == currency and (amount := decimal(delivery.get("amount"))) is not None:
            return index, f"The published delivered cost exceeds your one-unit budget by {currency} {amount - limit:,.2f} before local sales tax.", True
    return 0, "The published offer is in a different currency than your budget. " + guidance, False


def us_bags():
    us_models = (
        ("IKEA FRAKTA large blue shopping bag", "206.111.08",
         "https://www.ikea.com/us/en/p/frakta-shopping-bag-large-blue-20611108/",
         "The large folding shopper gives you a reference for a reusable bag. Match the exact article number, size and material."),
        ("tomtoc Navigator-T24 5L black sling bag", "T24S1D1",
         "https://www.tomtoc.com/products/navigator-t24-sling-bag-5-l",
         "This tablet sling gives you an exact capacity and model for comparing destination listings."),
    )
    return [{"name": name, "kind": "record", "sku": sku, "recordUrl": url, "productUrl": url, "checkedAt": BAG_CHECK,
             "recordLocator": f"Manufacturer product record {sku}", "reason": reason,
             "caution": "US retail reference. Confirm US dispatch, delivery to mainland China and resale terms for the order."}
            for name, sku, url, reason in us_models]


def taxonomy_candidate(entry, reason):
    return {"name": entry["label"], "kind": "taxonomy identity", "recordUrl": entry["url"],
            "recordLocator": entry["id"], "sourceName": "Shopify Product Taxonomy", "checkedAt": entry["checkedAt"],
            "reason": reason, "caution": "Product type to source. Match a seller's exact model and pack before estimating margin."}


@lru_cache(maxsize=8)
def family_types(root):
    # Take one specific leaf from each of three different branches.
    entries = entries_by_id()
    parents = {key.rpartition("-")[0] for key in entries}
    branches = {}
    for key, entry in entries.items():
        if key.startswith(root + "-") and key not in parents:
            child = key[len(root) + 1:].partition("-")[0]
            branches.setdefault(child, entry)
        if len(branches) == 3:
            break
    return list(branches.values())


def scope_choices(label, direction):
    if label == "general":
        # Start from an identified listing. The others are specific sourcing types from different departments.
        candidates = [bag_seller("B-455")] if direction == "CN_US" else us_bags()[:1]
        entries = entries_by_id()
        for department in ("kitchen", "tools"):
            key, reason = PICKS[department][0]
            if key in entries:
                candidates.append(taxonomy_candidate(entries[key], reason))
    elif label in BAG_CATEGORIES:
        if direction == "CN_US":
            candidates = [bag_seller(model) for model in BAG_CATEGORIES[label]]
        elif label == "bags":
            candidates = us_bags()
        elif label == "crossbody bags":
            candidates = us_bags()[1:]
        else:
            entries = catalog_index()
            # A retail reference must fit both the requested direction and the bag subtype.
            family = entries.get(label)
            if family is None:
                return []
            options = family_types(family["id"]) or [family]
            candidates = [taxonomy_candidate(entry, "Compare capacity, outer material and packed dimensions.") for entry in options]
    elif label in PICKS:
        entries = entries_by_id()
        candidates = [taxonomy_candidate(entries[key], reason) for key, reason in PICKS[label] if key in entries]
    elif label.startswith("taxonomy:"):
        key = label.partition(":")[2]
        if key not in entries_by_id():
            return []
        entries = family_types(key) or [entries_by_id()[key]]
        reasons = {k: reason for choices in PICKS.values() for k, reason in choices}
        candidates = [taxonomy_candidate(entry, reasons.get(entry["id"], f"Match the exact model, package count and dimensions for {entry['label'].lower()}.")) for entry in entries]
    elif label in MORE_FAMILIES:
        options = family_types(MORE_FAMILIES[label][0])
        candidates = [taxonomy_candidate(entry, "Compare the exact model, material, pack size and delivery terms.") for entry in options]
    else:
        return []
    return candidates


def scope_name(label):
    if label.startswith("taxonomy:"):
        return entries_by_id()[label.partition(":")[2]]["label"]
    return label.capitalize()


def shortlist_prices(candidates, currency=None):
    from product_investment import decimal

    prices = []
    for i, candidate in enumerate(candidates):
        offer = candidate.get("observedPrice") or {}
        if (offer.get("status") == "sourced" and offer.get("currency") and offer.get("quantity") == 1 and offer.get("packQuantity", 1) == 1
                and (not currency or offer["currency"] == currency)):
            value = decimal(offer.get("amount"))
            if value is not None:
                prices.append((value, i, offer))
    return prices


def dated_changes(current, previous, stamp):
    """Compare a saved record from seven days ago with a fresh, same-basis seller observation."""
    today = date.fromisoformat(stamp[:10])
    start = (today - timedelta(days=7)).isoformat()
    def key(row):
        return tuple(row.get(field) for field in ("recordUrl", "recordLocator", "currency", "unit", "variant", "sku",
                                                   "quantity", "country", "offerBasis", "purchaseVariantVerified"))
    def on_day(row, day):
        return (row.get("observationDate") == day and (row.get("checkedAt") or "")[:10] == day
                and row.get("recordUrl") and row.get("recordLocator"))
    saved = {key(row): (value, row) for value, _, row in shortlist_prices(previous) if on_day(row, start)}
    lines, comparisons = [], []
    for value, i, row in shortlist_prices(current):
        original = saved.get(key(row))
        if original is None or not on_day(row, today.isoformat()):
            continue
        before, old_record = original
        difference = value - before
        movement = "was unchanged"
        if difference:
            movement = ("rose" if difference > 0 else "fell") + f" by {row['currency']} {abs(difference):,.2f}"
        lines.append(f"{current[i]['name']} {movement} ({row['currency']} {before:,.2f} to {value:,.2f}).")
        comparisons.append({"label": f"{current[i]['name']} · change in published asking price", "value": f"{row['currency']} {difference:+,.2f}",
                            "status": "calculated", "currency": row["currency"], "unit": "per item", "periodStart": start,
                            "periodEnd": today.isoformat(), "recordUrl": row["recordUrl"], "recordLocator": row["recordLocator"],
                            "source": row["recordUrl"], "checkedAt": stamp, "calculationInputs": [old_record, row],
                            "conditions": "Current single-piece seller ask minus the same listing's saved ask seven days earlier."})
    if lines:
        return f"Matched seller asking prices for {start} and {today.isoformat()}. " + " ".join(lines), comparisons
    return (f"A seven-day price change needs two matching seller observations. The saved shortlist and this check do not supply a comparable pair for {start} and {today.isoformat()}.", [])


def analyze(payload, previous=None):
    from product_investment import analyze as estimate_product, destination_for, field_matches, marketplace_channel

    query = payload.get("query", "")
    clean = normalized(query)
    label = category_for(query)
    prior = previous or {}
    saved = prior.get("categoryShortlist") or {}
    context = prior.get("investmentContext") or {}
    chat_direction = payload.get("direction") or "CN_US"
    linked = bool(saved.get("category")) and context.get("chatDirection") == chat_direction
    cheapest = linked and COMPARE_PRICES.fullmatch(clean)
    weekly = linked and WEEKLY_CHANGE.fullmatch(clean)
    profit_request = PROFIT_FOLLOWUP.fullmatch(clean)
    profit_followup = linked and profit_request
    carry = label is None and linked and (UPDATE_ORDER.fullmatch(clean) or cheapest or weekly or profit_followup)
    if carry:
        label = saved["category"]
    elif label is None and profit_request and re.search(r"\b(?:suggest(?:ed)?|recommend(?:ed)?|choose|pick|find)\b.*\b(?:profitable|profit)\b", clean):
        label = "general"
    if label is None:
        return None
    strict = bool(STRICT_PROFIT.search(clean) or carry and saved.get("strictProfit"))
    cap = PER_ITEM.search(clean)
    minimum = saved.get("minimumProfit") if carry else None
    if match := NET_MINIMUM.search(clean):
        minimum = {"amount": match["amount"], "currency": "CNY" if match["currency"].casefold() == "cny" else "USD"}
    scenario = BARE_MARGIN.sub(r"target margin \1%", PER_ITEM.sub("", NET_MINIMUM.sub("", query)))
    changes = {key: value for key, value in field_matches(scenario).items() if key in ("quantity", "budget", "target", "sellingPrice")}
    if carry and not (changes or cheapest or weekly or profit_followup):
        return None
    stamp = now()
    destination = destination_for(query, context.get("destination") if carry else "China" if chat_direction == "US_CN" else "USA")
    direction = "US_CN" if destination == "China" else "CN_US"
    channel = marketplace_channel(query) or (context.get("channel") if carry and direction == prior.get("direction") else None)
    scopes = label.split(" + ")
    refresh = bool(payload.get("_freshSources") or profit_followup)
    if len(scopes) == 1:
        candidates = scope_choices(label, direction)
    else:
        # Present one comparable idea for each requested department, in the order the buyer asked.
        candidates = []
        for scope in scopes:
            choices = named_candidates(scope, direction, as_of=stamp, order_text=query) or scope_choices(scope, direction)
            if choices:
                candidates.append(choices[0])
    if not candidates:
        return None
    if label == "general" and direction == "CN_US":
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=1) as pool:
            offer = pool.submit(named_candidates, label, direction, as_of=stamp, order_text=query)
            attempts = refresh_seller_offers(candidates, direction, stamp, refresh=refresh)
            if records := offer.result():
                candidates = [*records, *candidates[:2]]
    else:
        attempts = refresh_seller_offers(candidates, direction, stamp, refresh=refresh)
        if len(scopes) == 1:
            candidates = [*named_candidates(label, direction, as_of=stamp, order_text=query), *candidates]
    fields = {**(context.get("fields", {}) if carry and direction == prior.get("direction") else {}), **changes}
    comparison, comparison_rows = "", []
    if cheapest or weekly or profit_followup:
        previous_choices = prior.get("productCandidates", [])
        names = {c.get("name") for c in previous_choices}
        candidates = [c for c in candidates if c["name"] in names]
        if not candidates:
            return None
    lead_index, guidance, over_budget = recommend(candidates, fields, destination)
    if weekly:
        comparison, comparison_rows = dated_changes(candidates, previous_choices, stamp)
    elif cheapest:
        prices = shortlist_prices(candidates)
        if len(prices) >= 2 and len({row["currency"] for _, _, row in prices}) == 1:
            amount, lead_index, row = min(prices, key=lambda item: item[0])
            comparison = f"Lowest of {len(prices)} comparable one-piece asking prices checked is {row['currency']} {amount:,.2f}. International delivery and resale costs are separate."
            _, guidance, over_budget = recommend([candidates[lead_index]], fields, destination)
        else:
            comparison = "Comparing the lowest asking price requires at least two current one-piece offers in the same currency."
    unit_cap = saved.get("unitPriceCap") if carry else None
    if cap:
        unit_cap = {"amount": cap["amount"], "currency": "CNY" if cap["currency"].lower() in ("cny", "rmb", "cn¥") else "USD",
                    "exclusive": cap["bound"].lower() in ("under", "below", "less than")}
    within_cap = set(range(len(candidates)))
    if unit_cap:
        prices = shortlist_prices(candidates, unit_cap["currency"])
        limit = Decimal(unit_cap["amount"])
        matches = [(amount, i) for amount, i, _ in prices if amount < limit or amount == limit and not unit_cap["exclusive"]]
        within_cap = {i for _, i in matches}
        bound = "below" if unit_cap["exclusive"] else "at or below"
        if matches:
            lead_index = lead_index if lead_index in within_cap else min(matches)[1]
            _, guidance, over_budget = recommend([candidates[lead_index]], fields, destination)
            guidance = f"The seller's single-piece asking price is {bound} your {unit_cap['currency']} {limit:,.2f} per-item cap. " + guidance
        elif prices:
            _, lead_index, _ = min(prices, key=lambda item: item[0])
            over_budget = True
            guidance = f"None of the checked one-piece asking prices is {bound} your {unit_cap['currency']} {limit:,.2f} per-item cap."
        else:
            guidance = f"Checking your {unit_cap['currency']} {limit:,.2f} per-item cap requires a matching single-piece offer in that currency. " + guidance
    check_candidate_profit(candidates, payload, prior, stamp, fields, destination, channel)
    verified = []
    for index, candidate in enumerate(candidates):
        screen = candidate["profitScreen"]
        if (screen["status"] != "supported-positive" or index not in within_cap or
                (cheapest or weekly) and index != lead_index):
            continue
        if minimum and (screen.get("currency") != minimum["currency"] or Decimal(screen["amount"]) < Decimal(minimum["amount"])):
            continue
        verified.append((Decimal(screen["marginPercent"]), Decimal(screen["amount"]), index))
    recommended_index = None
    if verified:
        _, _, recommended_index = max(verified)
        lead_index = recommended_index
        profit_summary = "This product shows positive modeled profit after the documented costs, using a matching completed sale."
        guidance = "Check that the documented costs and resale terms still apply to the order you would place."
        over_budget = False
    else:
        profit_summary = "No product on this shortlist has enough evidence to recommend on profit."
        if any(candidate["profitScreen"]["status"] in {"supported-nonpositive", "below-target", "over-budget"}
               for candidate in candidates):
            profit_summary = "The documented scenarios did not meet the profit or budget requirements."
        if minimum:
            profit_summary = f"The records checked did not establish {minimum['currency']} {Decimal(minimum['amount']):,.2f} net profit per item for any shortlisted product."
        if not any(candidate.get("profitScreen", {}).get("figures") for candidate in candidates):
            guidance = guidance.replace("before ordering.", "to assess profit.")
    if comparison:
        guidance = comparison + " " + guidance
    featured = candidates[lead_index]
    opening = "The profit-screened recommendation is" if recommended_index is not None else "A product to investigate is"
    if over_budget:
        opening = "The closest priced option is"
    answer = (profit_summary if strict and recommended_index is None else
              f"{opening} {featured['name']}. {featured['reason']} {profit_summary} {guidance}")
    next_step = featured["profitScreen"].get("blocker") or "Open a candidate to see the costs and resale evidence."
    name = "Products to investigate" if label == "general" else " and ".join(scope_name(scope) for scope in scopes) + " to investigate"
    sections = [{"title": "Seven-day seller asking price comparison", "items": comparison_rows}] if comparison_rows else []
    report = result({**payload, "direction": direction}, name, answer, sections, stamp, next_step)
    report.update(categoryShortlist={"label": name, "category": label, "recommendedIndex": recommended_index, "featuredIndex": lead_index,
                                     "strictProfit": strict, "qualifiedIndices": [index for _, _, index in sorted(verified, reverse=True)],
                                     "profitSummary": profit_summary, "guidance": guidance, "hasComparison": bool(comparison), "overBudget": over_budget,
                                     "sourceAttempts": attempts}, productCandidates=candidates,
                  investmentContext={"candidates": candidates, "selected": None, "destination": destination,
                                     "goal": "profit", "chatDirection": chat_direction, "channel": channel, "fields": fields})
    report["sources"] = [{"url": c["recordUrl"], "title": c.get("sourceName", c["name"]) + " · " + c["recordLocator"],
                          "recordLocator": c["recordLocator"], "checkedAt": c["checkedAt"], "evidenceRole": "record" if c["kind"] == "record" else "guidance"}
                         for c in candidates]
    seen = {(r["url"], r["recordLocator"], r["checkedAt"]) for r in report["sources"]}
    for candidate in candidates:
        delivery = candidate.get("internationalDelivery") or {}
        total = candidate.get("deliveredCost") or candidate.get("beforeDutySubtotal") or {}
        for evidence in [delivery, *total.get("calculationInputs", [])]:
            key = (evidence.get("recordUrl"), evidence.get("recordLocator"), evidence.get("checkedAt"))
            if all(key) and key not in seen:
                seen.add(key)
                report["sources"].append({"url": key[0], "title": evidence.get("label") or key[1], "evidenceRole": "record",
                                          "recordLocator": key[1], "checkedAt": key[2]})
    if unit_cap:
        report["categoryShortlist"]["unitPriceCap"] = unit_cap
    if minimum:
        report["categoryShortlist"]["minimumProfit"] = minimum
    if TABLE_REQUEST.search(normalized(query)) and (not strict or recommended_index is not None):
        # Apply the same explicit selection path as the recommendation button.
        estimate = estimate_product({**payload, "query": f"Estimate import cost and profit for item {lead_index + 1} from the shortlist to {destination}."}, report)
        if estimate and (overview := estimate.get("productOverview")):
            estimate["query"] = query
            overview["assessment"] = f"{featured['reason']} {profit_summary} {overview['assessment']}"
            return estimate
    return report

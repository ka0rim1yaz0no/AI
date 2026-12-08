"""Category-level sourcing ideas, retaining the evidence and scope of each choice."""
import re
from functools import lru_cache

from product_grounding import catalog_index, normalized, result
from retail_taxonomy import entries_by_id
from sources import now


# Each record was opened on this date. Rebuilding a report must never re-date an ask.
BAG_CHECK = "2026-12-08"
SHOP = "https://shop.beelle.cn/products/"
BAG_MODELS = {
    "B-455": ("nylon commuter laptop backpack", 18,
              "A commuter backpack is a useful first comparison because you can match the laptop sleeve, fabric and bag dimensions across sellers.",
              "Check the supported laptop size and packed carton dimensions before estimating returns or freight."),
    "B-76": ("woven bento crossbody bag", 19,
             "The zip-top shoulder bag gives you a small-format alternative to the backpack. Compare woven PU construction and carrying options.",
             "Check the lining before marketing it as insulated. The page shows conflicting color and SKU information."),
    "B-171": ("white canvas braided-chain tote bag", 26,
              "This cotton tote gives you an everyday shopper to compare with the backpack and crossbody. Match the white variant, dimensions and handle design.",
              "Check carton dimensions and handle construction before pricing a shipment."),
    "B-440": ("anti-theft travel backpack", 15,
              "The travel backpack gives you a second backpack to compare by access design, material and packed weight.",
              "Check which compartments offer restricted access before using an anti-theft claim."),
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
    "kitchen": ("kitchen", "kitchenware", "kitchen supplies", "厨房用品", "厨具"),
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

EXCLUDE = re.compile(r"\b(?:top\s*\d*|trending|rank\w*|best[- ]sell\w*|most[- ](?:bought|sold)|today|newest|latest|released?|ebay|taobao|tmall|jd|amazon|duty|tax|freight|shipping|sew|repair)\b|热销|排名|销量|最新|关税|怎么做")
REQUEST_WORDS = frozenset("a the an is it its what's what which are would will be you u i we my me us can could please show tell give suggest suggestion recommend recommendation recommendations propose pick shortlist list idea ideas something some one first good best better most promising opportunities worth investing investment invest in into on to for of with from and or products product goods items item type types start business stock sell selling sales resell reselling resale import importing as at category categories sector looking considering consider should choose buy source sourcing china mainland usa america united states chinese american dollars dollar cny rmb usd budget have under up profitable profit margin target percent market options find that that's do make money more like much return how quantity order units pieces".split())
INTENT = re.compile(r"\b(?:suggest|recommend\w*|shortlist|ideas?|list|worth|invest\w*|which|what|sell\w*|resell\w*|import\w*|source|sourcing|options|promising)\b|值得|投资|推荐|选品|进口|卖什么")
TABLE_SUFFIX = re.compile(r"\s+(?:first\s+)?before\s+(?:(?:giving|showing|displaying)\s+(?:me\s+)?)?(?:(?:the|a)\s+)?(?:(?:data|cost)\s+)?table[.?!]*$")
TABLE_REQUEST = re.compile(r"(?:\s*[,;]\s*|\s+)(?:and\s+(?:then\s+)?|then\s+)(?:show|give|open|display)\s+(?:me\s+)?(?:(?:the|a)\s+)?(?:(?:data|cost)\s+)?table[.?!]*$")
PICK_WORD = re.compile(r"\b(?:suggest|suggestion|recommend|recommendation|recommendations|propose|pick|shortlist|ideas?)\b")
PRODUCT_WORD = re.compile(r"\b(?:products?|items?|goods|something)\b")
OPEN_TRADE_QUERY = re.compile(r"\b(?:what|which|give me|show me)\b.*\b(?:import(?:ing)?|resell(?:ing)?|invest(?:ing)?|sell(?:ing)?)\b")
REFERENCED_PRODUCT = re.compile(r"\b(?:my|our|this|that|the same|selected|first)\s+(?:product|item)\b|\bfrom the shortlist\b")
ZH_DISCOURSE = re.compile(r"有哪些|哪几款|哪种|哪些|哪个|有没有|值得|投资|推荐|选品|产品|商品|品类|类目|类别|种类|进口|出口|销售|适合|美国|中国|从|到|请问|请|你|我|给|帮|做|的|有什么|有什么|什么|吗|呢|卖|可以|考虑|几个|几款")


def category_for(query):
    raw = normalized(query)
    if len(raw) > 275 or EXCLUDE.search(raw) or re.fullmatch(r"(?:what(?:'s| is)|what are|define|explain)\s+(?:a |an |the )?[\w -]+[?!.]*", raw) and not re.search(r"\b(?:worth|sell|invest|good|promising|import|options|ideas)\w*\b", raw):
        return None
    raw = TABLE_SUFFIX.sub("", TABLE_REQUEST.sub("", raw))
    raw = re.sub(r"(?<!\w)(?:us\$|usd|cny|rmb|[$¥])\s*\d[\d,.]*|\b\d+(?:\.\d+)?\s*%", " ", raw)
    raw = re.sub(r"\b\d+\s+(?=units?\b|pieces?\b)|\bquantity\s*[:=]?\s*\d+\b", " ", raw)
    clean = " ".join(re.findall(r"[\w']+", raw))
    for label, aliases in ALIASES.items():
        for alias in sorted(aliases, key=len, reverse=True):
            pattern = re.escape(alias)
            if alias.isascii():
                pattern = r"(?<!\w)" + pattern + r"(?!\w)"
            if not (match := re.search(pattern, clean)):
                continue
            remainder = (clean[:match.start()] + " " + clean[match.end():]).strip()
            if not remainder or remainder in ("category", "the category", "品类", "类目", "类别"):
                return label
            residual = ZH_DISCOURSE.sub("", remainder).split()
            if INTENT.search(clean) and all(word in REQUEST_WORDS for word in residual):
                return label
    if all(word in REQUEST_WORDS for word in clean.split()) and not REFERENCED_PRODUCT.search(clean):
        product_scope = PRODUCT_WORD.search(clean)
        trade_scope = product_scope or re.search(r"\b(?:what to|(?:should|can|could|would) (?:i|we))\b", clean)
        if (PICK_WORD.search(clean) and product_scope) or (OPEN_TRADE_QUERY.search(clean) and trade_scope):
            return "general"
    return None


def bag_seller(model, stamp):
    name, amount, reason, caution = BAG_MODELS[model]
    address = SHOP + "beelle-" + model.lower() + "/"
    locator = f"BEELLE {model} single-piece product page"
    sku = {"B-171": "B-171-WHT", "B-440": "B-440-GRY"}.get(model, model)
    row = {"name": f"BEELLE {model} {name}", "kind": "record", "brand": "BEELLE",
           "sku": sku, "recordUrl": address, "recordLocator": locator, "productUrl": address,
           "checkedAt": BAG_CHECK, "reason": reason, "caution": caution, "sourceName": "BEELLE"}
    if stamp[:10] == BAG_CHECK:
        row["observedPrice"] = {"value": f"USD {amount} per piece", "currency": "USD", "unit": "piece",
                                "quantity": 1, "country": "China", "recordUrl": address, "recordLocator": locator,
                                "observationDate": BAG_CHECK, "checkedAt": BAG_CHECK, "sourceName": "BEELLE",
                                "variant": sku, "conditions": "Retail asking price, dispatch from Guangzhou. Freight and import charges are additional."}
    return row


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


def analyze(payload):
    from product_investment import analyze as estimate_product, destination_for, field_matches

    query = payload.get("query", "")
    label = category_for(query)
    if label is None:
        return None
    stamp = now()
    chat_direction = payload.get("direction") or "CN_US"
    destination = destination_for(query, "China" if chat_direction == "US_CN" else "USA")
    direction = "US_CN" if destination == "China" else "CN_US"
    if label == "general":
        # Start from an identified listing. The others are specific sourcing types from different departments.
        candidates = [bag_seller("B-455", stamp)] if direction == "CN_US" else us_bags()[:1]
        entries = entries_by_id()
        for department in ("kitchen", "tools"):
            key, reason = PICKS[department][0]
            if key in entries:
                candidates.append(taxonomy_candidate(entries[key], reason))
    elif label in ("bags", "backpacks", "handbags"):
        models = {"bags": ("B-455", "B-76", "B-171"), "backpacks": ("B-455", "B-440"), "handbags": ("B-76", "B-171")}
        if direction == "CN_US":
            candidates = [bag_seller(model, stamp) for model in models[label]]
        elif label == "bags":
            candidates = us_bags()
        else:
            entries = catalog_index()
            # A retail reference must fit both the requested direction and the bag subtype.
            family = entries.get(label)
            if family is None:
                return None
            options = family_types(family["id"]) or [family]
            candidates = [taxonomy_candidate(entry, "Compare capacity, outer material and packed dimensions.") for entry in options]
    elif label in PICKS:
        entries = entries_by_id()
        candidates = [taxonomy_candidate(entries[key], reason) for key, reason in PICKS[label] if key in entries]
    else:
        options = family_types(MORE_FAMILIES[label][0])
        candidates = [taxonomy_candidate(entry, "Compare the exact model, material, pack size and delivery terms.") for entry in options]
    if not candidates:
        return None
    recommended = candidates[0]
    guidance = f"Check delivered cost against matching completed sales in {destination} and selling fees before ordering."
    answer = f"Start with {recommended['name']}. {recommended['reason']} {guidance}"
    next_step = "Select a candidate to check delivered cost, completed sales and potential margin for its exact variant."
    name = "Products to investigate" if label == "general" else label.capitalize() + " to investigate"
    report = result({**payload, "direction": direction}, name, answer, [], stamp, next_step)
    fields = {key: value for key, value in field_matches(query).items() if key in ("quantity", "budget", "target")}
    report.update(categoryShortlist={"label": name, "recommendedIndex": 0, "guidance": guidance}, productCandidates=candidates,
                  investmentContext={"candidates": candidates, "selected": None, "destination": destination,
                                     "goal": "profit", "chatDirection": chat_direction, "fields": fields})
    report["sources"] = [{"url": c["recordUrl"], "title": c.get("sourceName", c["name"]) + " · " + c["recordLocator"],
                          "recordLocator": c["recordLocator"], "checkedAt": c["checkedAt"], "evidenceRole": "record" if c["kind"] == "record" else "guidance"}
                         for c in candidates]
    if TABLE_REQUEST.search(normalized(query)):
        # Apply the same explicit selection path as the recommendation button.
        estimate = estimate_product({**payload, "query": f"Estimate import cost and profit for item 1 from the shortlist to {destination}."}, report)
        if estimate and (overview := estimate.get("productOverview")):
            estimate["query"] = query
            if overview["assessment"] != recommended["reason"]:
                overview["assessment"] = f"{recommended['reason']} {overview['assessment']}"
            return estimate
    return report

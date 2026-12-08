"""Keep the buyer's category and marketplace attached to each physical-product lookup."""
import re
import unicodedata

from product_grounding import catalog_index
from retail_taxonomy import belongs, family_ids


MARKETS = {"taobao": "Taobao", "tmall": "Tmall", "jd": "JD"}
MARKET_TERMS = {
    "taobao": ("taobao", "淘宝"), "tmall": ("tmall", "天猫"), "jd": ("jd.com", "jd", "jingdong", "京东"),
}
# Local CLDR region names prevent an explicitly foreign market from falling
# through to the default China retail search. A location preposition lets a
# shopper still search for products such as turkey or a Panama hat.
REGIONS = (
    "ascension island|andorra|united arab emirates|afghanistan|antigua & barbuda|anguilla|albania|armenia|curaçao|angola|antarctica|argentina|american samoa|"
    "austria|australia|aruba|åland islands|azerbaijan|bosnia & herzegovina|barbados|bangladesh|belgium|burkina faso|bulgaria|bahrain|burundi|"
    "benin|st. barthélemy|bermuda|brunei|bolivia|caribbean netherlands|brazil|bahamas|bhutan|myanmar (burma)|bouvet island|botswana|belarus|"
    "belize|canada|cocos (keeling) islands|congo - kinshasa|central african republic|congo - brazzaville|switzerland|côte d’ivoire|cook islands|chile|cameroon|colombia|clipperton island|"
    "sark|costa rica|serbia|cuba|cape verde|curaçao|christmas island|cyprus|czechia|germany|germany|diego garcia|djibouti|"
    "denmark|dominica|dominican republic|benin|algeria|ceuta & melilla|ecuador|estonia|egypt|western sahara|eritrea|spain|ethiopia|"
    "eurozone|finland|fiji|falkland islands (islas malvinas)|micronesia|faroe islands|france|france|gabon|united kingdom|grenada|georgia|french guiana|"
    "guernsey|ghana|gibraltar|greenland|gambia|guinea|guadeloupe|equatorial guinea|greece|south georgia & south sandwich islands|guatemala|guam|guinea-bissau|"
    "guyana|hong kong|heard & mcdonald islands|honduras|croatia|haiti|hungary|burkina faso|canary islands|indonesia|ireland|israel|isle of man|"
    "india|british indian ocean territory|iraq|iran|iceland|italy|jersey|jamaica|jordan|japan|kenya|kyrgyzstan|cambodia|"
    "kiribati|comoros|st. kitts & nevis|north korea|south korea|kuwait|cayman islands|kazakhstan|laos|lebanon|st. lucia|liechtenstein|sri lanka|"
    "liberia|lesotho|lithuania|luxembourg|latvia|libya|morocco|monaco|moldova|montenegro|st. martin|madagascar|marshall islands|"
    "north macedonia|mali|myanmar (burma)|mongolia|macao|northern mariana islands|martinique|mauritania|montserrat|malta|mauritius|maldives|malawi|"
    "mexico|malaysia|mozambique|namibia|new caledonia|niger|norfolk island|nigeria|vanuatu|nicaragua|netherlands|norway|nepal|"
    "nauru|niue|new zealand|oman|panama|peru|french polynesia|papua new guinea|philippines|pakistan|poland|st. pierre & miquelon|pitcairn islands|"
    "puerto rico|palestine|portugal|palau|paraguay|qatar|outlying oceania|réunion|zimbabwe|romania|serbia|russia|rwanda|"
    "saudi arabia|solomon islands|seychelles|sudan|sweden|singapore|st. helena|slovenia|svalbard & jan mayen|slovakia|sierra leone|san marino|senegal|"
    "somalia|suriname|south sudan|são tomé & príncipe|russia|el salvador|sint maarten|syria|eswatini|tristan da cunha|turks & caicos islands|chad|french southern territories|"
    "togo|thailand|tajikistan|tokelau|timor-leste|turkmenistan|tunisia|tonga|timor-leste|türkiye|trinidad & tobago|tuvalu|taiwan|"
    "tanzania|ukraine|uganda|united kingdom|u.s. outlying islands|united states|uruguay|uzbekistan|vatican city|st. vincent & grenadines|vietnam|venezuela|british virgin islands|"
    "u.s. virgin islands|vietnam|vanuatu|wallis & futuna|samoa|kosovo|yemen|yemen|mayotte|serbia|south africa|zambia|congo - kinshasa|"
    "zimbabwe|"
    "usa|us|uk|britain|america|south korea|worldwide|europe|global"
).split("|")
FOREIGN_LOCATION = re.compile(r"\b(?:in|across|for|from|within)\s+(?:the\s+)?(?:" +
                              "|".join(re.escape(name) for name in sorted(REGIONS,key=len,reverse=True)) +
                              r")(?![\w])", re.I)
# These describe broad departments. A narrower phrase must match its own chart or an actual item.
DEPARTMENTS = {
    "beauty": ("beauty", "personal care", "美妆", "个护"),
    "home": ("home", "homeware", "household", "household goods", "居家日用", "家居", "日用品"),
    "fashion": ("fashion", "apparel", "clothing", "服装", "服饰"),
    "food": ("food", "grocery", "groceries", "食品", "美食"),
    "electronics": ("electronics", "consumer electronics", "tech", "gadgets", "数码", "电子产品"),
    "sports": ("sport", "sports", "sporting goods", "sports equipment", "outdoors", "sports and outdoors", "outdoor sports", "户外运动", "运动", "体育用品"),
    "baby": ("baby", "baby products", "maternity and baby", "母婴", "婴儿用品"),
    "pets": ("pets", "pet", "pet supplies", "pet products", "宠物", "宠物用品"),
    "toys": ("toys", "toy", "玩具"), "automotive": ("automotive", "auto", "car accessories", "汽车用品", "车品"),
    "appliances": ("appliance", "appliances", "home appliances", "家电", "家用电器"),
    "tools": ("tools", "hardware", "工具"), "stationery": ("stationery", "office supplies", "文具", "办公用品"),
    "books": ("books", "book", "图书", "书籍"), "garden": ("garden", "gardening", "园艺"),
}
DEPARTMENT_NAMES = {alias: key for key, names in DEPARTMENTS.items() for alias in (key, *names)}
# Only whole product families can be included in a parent department.
CHILDREN = {
    "home": ("pool loungers", "shopping baskets", "decorative signs", "end-of-bed benches", "home textiles", "home furnishings","household cleaning supplies"),
    "fashion": ("women's clothing", "women’s clothing", "men's clothing", "men’s clothing", "footwear", "shoes", "underwear", "bags", "accessories"),
    "beauty": ("skincare", "cosmetics", "makeup", "beauty and personal care"),
    "food": ("food and drinks","packaged food and drinks","fresh food"),
    "baby": ("baby goods",), "automotive": ("car curtains","automotive supplies"),
    "electronics": ("smartphones", "smartwatches", "headphones", "laptops"),
    "sports": ("skating equipment",),
}
EN_FILLER = re.compile(
    r"\b(?:what(?:['’]s|s)?|which|is|are|was|the|this|these|those|a|an|in|for|on|from|of|as|"
    r"at|to|by|me|my|your|that|they|out|please|just|only|give|show|find|check|look|search|tell|list|see|about|"
    r"how|many|can|could|you|i|we|should|want|need|do|with|now|right|today|latest|currently|current|"
    r"popular|trending|trends?|selling|sellers?|bestsellers?|best|hot|hottest|most|bought|sold|purchased|"
    r"ranked|ranks?|rankings?|sales|fastest|rising|reviewed|reviews?|repeat|purchases?|top|number|one|no|"
    r"physical|tangible|import(?:able|ing)?|actually|goods|items?|products?|marketplaces?|markets?|"
    r"categories|category|china|chinese|across|all|every|different|other|various|any|overall|"
    r"nationally|nationwide|literally|major|instead|try|again|times?|dates?|data|signals?|through|their|each|"
    r"section|department|departments|really|sell|sells)\b", re.I)
ZH_FILLER = re.compile("有哪些|有什么|是什么|哪个|哪些|什么|今天|今日|最新的?|目前|现在|中国|国内|在|请问|"
                       "帮我|给我|看看|换成|换个|只看|那就|那么|爆款|畅销榜|销量榜|排行榜|排行|趋势|热门|"
                       "畅销|热销|最火|推荐|第一名|第一|商品|产品|类目|类别|品类|实物|进口|所有|各个|全部|最|的|呢")
FOLLOW = re.compile(r"^(?:what about|how about|only|show me|try|and\b|just\b|what of|那|换|只看|看看)", re.I)
COMMERCE = re.compile(r"\b(?:(?:flying|moving|walking) off (?:the )?shelves|selling (?:well|fast(?:est)?|out|the most)|"
                      r"moving fastest|(?:highest|biggest|most) (?:unit )?sales|in (?:high |hot )?demand|hot sellers?|blowing up|going viral|(?:buyers?|people) (?:are )?buying(?: the most)?)\b|"
                      r"爆卖|卖爆|抢购|卖得最好|卖得最快", re.I)
NEGATIVE = re.compile(r"(?:\b(?:except(?: for)?|excluding|exclude|without|skip|leave out|other than|anything but|(?:but )?not(?! (?:just|only|limited to)\b)|no more|no)\s+(?!\.?\d)|不含|排除|不包括|不要)"
                      r"([^.!?;。？！；]+?)(?=\s+(?:but |and )(?:also )?(?:include|show|keep|give)\b|[.!?;。？！；]|$)", re.I)
QUALIFIER = re.compile(r"\b(?:and |also )?(?:show(?:ing)?|give|include|with|tell me|along with)\s+(?:(?:me|the|their|its|latest|current|exact|supporting)\s+)*"
                       r"(?:sales|ranks?|ranking|dates?|period|evidence|sources?|why|where|data)\b.*$", re.I)
PROOF_FOLLOWUP = re.compile(r"^(?:yes|ok(?:ay)?|great|do it|prove (?:it|that)|go on|give examples|are you sure|really|"
                            r"show (?:me )?(?:proof|why|how)|can you (?:confirm|verify)|is (?:this|that) true)\b",re.I)
OTHER_TOPIC = re.compile(r"\b(?:why|explain|profit|margin|costs?|budget|hello|thanks?|compare|calculate|supplier|freight|"
                         r"does|did|would|will|price|translate|where|evidence|sources?|recap|answer|summary|summarize|how (?!about)|"
                         r"tariff|duty|legal|permit|instead of|can i import|is it|tell me more|what is it)\b|运费|利润|预算|为什么|证据|谢谢", re.I)


def normal(value):
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).casefold().replace("’", "'").split())


def matches(text, word):
    if re.search(r"[\u3400-\u9fff]", word):
        return word in text
    return bool(re.search(r"(?<![\w])" + re.escape(word) + r"(?![\w])", text))


def labels_of(query):
    text = normal(query)
    if text in DEPARTMENT_NAMES or text in catalog_index():
        return [text]
    text = re.sub(r"\b(today|china|marketplace|market)'s\b", r"\1", text)
    text = re.sub(r"\b(?:as a (?:product|trade) analyst|(?:with|and) (?:all (?:the )?|complete |full |accurate )?(?:details|information|info)(?: for each(?: one| item| product)?)?|"
                  r"(?:make|give|show|build|provide) (?:me )?(?:a |the )?(?:complete |full )?(?:list|shortlist)(?: of)?|"
                  r"per category|(?:when|where) available|not just one|(?:more|several|multiple|different|distinct) (?:items|products)|what else|more options)\b"," ",text)
    text = re.sub(r"\bnot (?:limited to|just|only)\s+[^,;.!?]+", " ", text)
    text = QUALIFIER.sub("", text)
    text = COMMERCE.sub(" ",text)
    text = re.sub(r"\bare (?:people|buyers|shoppers) buying\b|\b(?:anything|have|has)\b"," ",text)
    text = re.sub(r"\b(?:off the shelves|doing well|across the board|across the marketplaces|at the moment|right now|all kinds of|"
                  r"a (?:list|mix|range|variety) of|people(?: are)? buying|focus(?:ing)? on|include|but(?: also)?|buy|moving|market|non-phone)\b", " ", text)
    text = re.sub(r"\bsporting goods\b","sports",text)
    text = re.sub(r"\b(?:along with|including|and (?:show|give|include|tell)) (?:the |its |their )?(?:latest |current )?(?:sales|rank|date|period|evidence|source).*?$", "", text)
    for names in MARKET_TERMS.values():
        for name in names:
            text = text.replace(name, " ") if not name.isascii() else re.sub(r"\b"+re.escape(name)+r"\b", " ", text)
    text = re.sub(r"\b(?:last (?:week|month|year)|this (?:week|month|year)|two hours|top[ -]?selling|best[ -]?selling|(?:top|number|no\.?)\s*\d+)\b|#\s*\d+\b", " ", text)
    text = EN_FILLER.sub(" ", text)
    text = ZH_FILLER.sub("", text)
    text = re.sub(r"[?!？。！:“”\"‘#]", " ", text)
    # Keep a compound category intact when the taxonomy actually recognizes it.
    compact = normal(text.strip(" .,&-"))
    compact = re.sub(r"^(?:and |or )|(?: and| or)$", "", compact)
    if compact in DEPARTMENT_NAMES or compact in catalog_index():
        return [compact]
    compound=compact.replace(" and "," & ")
    if compound in catalog_index():
        return [compound]
    phrases = []
    parts = re.split(r"\s*(?:,|、|，|&|\band\b|\bor\b|以及|和|与|及)\s*", compact)
    # In a coordinated noun phrase the first word can describe the same item.
    # Requiring the complete phrase prevents a colour, size or brand becoming
    # an independent category whose unrelated winners enter the report.
    if len(parts)>1 and not re.search(r"[,、，]",compact) and any(
        part not in catalog_index() and part not in DEPARTMENT_NAMES for part in parts if part
    ):
        parts=[compact]
    for part in parts:
        label = normal(part.strip(" .:/-'’"))
        if label and label not in phrases:
            phrases.append(label)
    return phrases


def terms_for(label):
    entry = catalog_index().get(label)
    family = DEPARTMENT_NAMES.get(label)
    return list(dict.fromkeys([label] + ([family] if family else []) + ([normal(entry["label"]), normal(entry["zh"])] if entry else [])))


def unsupported_area(q):
    if FOREIGN_LOCATION.search(q):
        return True
    # A city or region isn't a product category. Nationwide boards can't
    # establish a local ranking. Allow recognized categories in the same slot.
    for match in re.finditer(r"\b(?:trending|popular|selling|sellers?|products?|items?)\s+in\s+(?:the\s+)?([^,?.!;]+)",q):
        place=re.split(r"\s+\b(?:today|this|right now|on|for|as of|across|excluding)\b",match[1])[0].strip()
        if not place or re.match(r"^(china|chinese|demand|stock|(?:all|different|every|each|multiple|several|various|any) categor(?:y|ies))\b",place):
            continue
        department = re.sub(r"\s+(?:category|department)$", "", place)
        if department in DEPARTMENT_NAMES or department in catalog_index() or any(department in names for names in CHILDREN.values()):
            continue
        return True
    return False


def excluded_row(row, labels):
    from cn_affiliate_boards import match_terms
    from retail_taxonomy import title_in_family
    title = normal(row.get("product"))
    for label in labels:
        if exact_board(row,label):
            return True
        terms = match_terms(terms_for(label))
        if any(matches(title,t) or matches(normal(row.get("sourceCategory")),t) for t in terms):
            return True
        if any(title_in_family(title,family_ids(t)) for t in terms):
            return True
        if any(t in ("phone","phones","smartphone","smartphones","手机") for t in terms) and re.search(r"iphone|智能手机|手机",title):
            return True
    return False


def exact_board(spec, label):
    terms = terms_for(label)
    category = normal(spec["category"])
    names = {category, normal(spec.get("categoryLabel")), *(normal(a) for a in spec.get("equivalentTerms", ()))}
    # Discovery aliases can include members of a department. "Snacks" in the
    # food board's keywords is insufficient to classify its winning SKU as a snack.
    if category.endswith("s") and not category.endswith(("ss", "ies")):
        names.add(category[:-1])
    if any(term in names for term in terms):
        # An alias of a combined board (e.g. both electronics and appliances)
        # cannot turn that board's overall winner into a winner for either department.
        return not re.search(r"\band\b|及|与|和|数码家电|文娱车品", category) or category in terms
    family = DEPARTMENT_NAMES.get(label)
    if family and (DEPARTMENT_NAMES.get(category) == family or category in CHILDREN.get(family, ())):
        return True
    board = catalog_index().get(category)
    return bool(board and belongs(board["id"],family_ids(family or label)))


def market_of(row):
    outlet = normal(row.get("retailer") or row.get("marketplace"))
    if row.get("platform") in MARKETS.values():
        return row["platform"]
    if outlet in {"天猫超市", "天猫精选", "天猫国际", "tmall supermarket"}:
        return "Tmall"
    if outlet in {"京东自营", "京东商城", "jd retail"}:
        return "JD"
    return next((MARKETS[key] for key, aliases in MARKET_TERMS.items() if outlet in aliases), None)


def department_label(row):
    name=row.get("department") or row["category"]
    label=normal(name)
    for group,aliases in {
        "Beauty & personal care":("beauty","beauty and personal care","skincare","cosmetics"),
        "Clothing & accessories":("fashion","clothing","underwear"),
        "Food & drink":("food","packaged food and drinks","fresh food"),
        "Home & household":("home","household goods","household cleaning supplies","household","homeware"),
        "Baby & toddler":("baby goods","baby products","baby"),
        "Electronics & appliances":("electronics and appliances",),
    }.items():
        if label in aliases:return group
    return name[:1].upper()+name[1:]


def board_markets(spec):
    if spec.get("digital"):
        return set()
    if spec["platform"] in MARKETS.values():
        return {spec["platform"]}
    return {MARKETS[name] for name in MARKETS if any(normal(m) in MARKET_TERMS[name] for m in spec.get("merchantPlatforms", ()))}


def parse(query, prior, has_trend, has_candidate, charts):
    q = normal(query)
    presentation=bool(prior and re.search(r"\b(?:make|give|show|provide) (?:me )?(?:a |the )?(?:full |complete )?(?:list|shortlist)|more (?:options|products)|different categor(?:y|ies)",q))
    if not has_trend and (OTHER_TOPIC.search(q) or PROOF_FOLLOWUP.search(q) or (len(q.split()) > 12 and not presentation) or not q):
        return None
    include = NEGATIVE.sub(" ",q)
    negatives = []
    omit_markets = set()
    for clause in NEGATIVE.finditer(q):
        excluded = clause[1]
        omit_markets.update(k for k,aliases in MARKET_TERMS.items() if any(matches(excluded,x) for x in aliases))
        negatives.extend(labels_of(excluded))
    named = [k for k, aliases in MARKET_TERMS.items() if any(matches(include, x) for x in aliases)]
    labels = [] if has_candidate else labels_of(include)
    reset = bool(re.search(r"\b(?:all|every|different) categor(?:y|ies)|全部品类|所有类目",q))
    if not has_trend:
        standalone = all(label in DEPARTMENT_NAMES or (label in catalog_index() and (label.endswith("s") or not label.isascii())) or
                         any(exact_board(spec, label) for spec, _ in charts) for label in labels)
        if not (prior and (reset or presentation or FOLLOW.search(q) or named or (labels and len(q.split()) <= 6))) and not (labels and standalone):
            return None
    carry = bool(prior and (not has_trend or FOLLOW.search(q)))
    same_category = carry and not labels and not reset
    platforms = named or (prior.get("platforms") if carry else None) or list(MARKETS)
    return {"retailScope": True, "physicalOnly": True, "platforms": [p for p in platforms if p not in omit_markets],
            "excludedCategories": list(dict.fromkeys(negatives or (prior.get("excludedCategories",[]) if carry and not reset else []))),
            "categories": (prior.get("categories") or []) if same_category else labels, "chartIds": []}

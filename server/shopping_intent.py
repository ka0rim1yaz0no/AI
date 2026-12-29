"""Extract one public product label and explicit, user-supplied planning inputs.

This parser never performs a lookup. Only the query field is for a marketplace.
Unrecognized requests fall through to the existing conversation handlers.
"""
import re
import unicodedata
from decimal import Decimal


_EARNINGS = (
    r"(?:how much(?: money| (?:net |gross )?profit)?(?: (?:can|could|would|will|do) (?:i|we) (?:make|get|earn|profit))?|"
    r"what(?:'s| is| would be| will be) (?:my |our |the )?(?:net |gross )?profit|"
    r"what (?:can|could|would|will) (?:i|we) (?:make|earn)|"
    r"(?:can|could|would|will) (?:i|we) (?:profit|make (?:a profit|money)))")
_GERUND = re.compile(r"^" + _EARNINGS + r" (?:by |from )?(?:re)?selling ", re.I)
_RESALE_SEARCH = re.compile(
    r"^(?:(?:can|could|would) you )?(?:please )?(?:find|source|look for|show)(?: me)? "
    r"(.+?) (?:that |which )?(?:i|we) (?:can|could|will) (?:re)?sell ((?:at|for) .+)$"
    r"|^what(?:'s| is| would be) (?:my |the )?(?:profit|(?:profit |gross )?margin) (?:of|on|for) "
    r"(.+?) if (?:i|we) (?:re)?sell (?:it|them) ((?:at|for) .+)$", re.I)
_REQUEST = re.compile(
    r"^(?:please )?(?:(?:can|could|would) you (?:please )?|"
    r"(?:can|could|should|what if) (?:i|we) |(?:i|we) (?:want|plan|need|would like) to |"
    r"(?:i|we) (?:can|will|could) |i'd like to |(?:is|would) it (?:be )?profitable to |"
    + _EARNINGS + r" if (?:i|we) )?"
    r"(?P<verb>resell|sell|source|buy|order|import|find(?: me)?|look for|search for) "
    r"(?P<subject>.+)$", re.I)

# Read only complete shopping phrases. Counts of offers belong to the result
# list, while counts inside the extracted subject belong to the purchase.
_CHARGE = r"(?:shipping|delivery|tax(?:es)?|(?:import |customs )?(?:duty|duties))"
_INCLUDED = rf"(?:including|with|and include) (?:all )?{_CHARGE}(?:(?:,? and |, | & ){_CHARGE}){{0,3}}"
_SEARCH = re.compile(
    r"^(?:please )?(?:(?:can|could|would) you (?:please )?)?"
    r"(?:find|show|get|give|check|compare|look up|look for|search for|what(?:'s| is| are)) (?:me )?"
    r"(?P<subject>.+)$", re.I)
_MARKETS = r"(?:ali[ -]?express(?: and alibaba(?:\.com)?)?|alibaba(?:\.com)?)"
_OFFER_FOR = re.compile(
    r"^(?:the |an? |another )?(?:(?:top )?(?:[1-9]\d?|five) )?"
    r"(?:(?:cheaper|cheapest|lowest[- ]priced?|alternative|other|best) )?"
    rf"(?:{_MARKETS} )?"
    r"(?:(?:mainland )?(?:china|chinese) )?(?:sellers?|stores?|suppliers?|listings?|offers?|options?|deals?|alternatives?) "
    r"(?:for|to|on) ", re.I)
_OFFER_SITES = re.compile(rf" (?:on|from) {_MARKETS}$", re.I)
_DELIVERED_FOR = re.compile(
    r"^(?:the )?(?:(?:lowest|best|cheapest) )?(?:(?:delivered|landed|duty[- ]paid|checkout|all[- ]in) )?"
    rf"(?:total(?: cost| price)?|price|cost)(?: {_INCLUDED})? (?:for|of|on) ", re.I)
_LOWEST = re.compile(r"^(?:the |a )?(?:cheapest|cheaper|lowest[- ]priced) ", re.I)
_INCLUDED_END = re.compile(rf",? {_INCLUDED}$", re.I)


def _shopping_subject(text):
    """Handle seller and cost requests without retargeting other marketplace commands."""
    search = _SEARCH.fullmatch(text)
    if not search:
        return ""
    raw = search["subject"]
    subject = _INCLUDED_END.sub("", raw)
    if match := _OFFER_FOR.match(subject):
        return _OFFER_SITES.sub("", subject[match.end():])
    if match := _DELIVERED_FOR.match(subject):
        if subject != raw or re.search(r"\b(?:delivered|landed|duty|checkout|total|all[- ]in|including|with)\b", match[0], re.I):
            return subject[match.end():]
        return ""  # The existing price handler owns simple price questions.
    if match := _LOWEST.match(subject):
        return subject[match.end():]
    return subject if subject != raw else ""


_INTEGER = r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3}){1,2}|0|[1-9][0-9]{0,8})"
_NUMBER = _INTEGER + r"(?:\.[0-9]{1,2})?"
_DOLLARS = rf"(?P<amount>(?:(?:US ?)?\$ ?|USD ?){_NUMBER}|{_NUMBER} (?:USD|(?:US )?dollars?))"
_CEILING = r"(?:under|below|up to|within|less than|at most|no more than)"
_BUDGET = re.compile(
    rf",? (?:{_CEILING}|"
    r"(?:(?:with|on|within) (?:a |my )?)?budget(?: of| is|:)?|with|(?:on|with) a) "
    + _DOLLARS + r"(?: total| budget)?$", re.I)
_PER_SALE = r"(?:each|apiece|per (?:sale|unit|item|piece|pack|kit|set))"
_SALE = re.compile(r" (?:at|for) " + _DOLLARS + rf"(?P<each> {_PER_SALE})?$", re.I)
_VALUE_LINK = r"(?::| (?:of|is|are|at|to))?"
# A delivered ceiling applies to one listed unit or pack, independently of a
# total order budget. A dollar amount described as delivered is not itself a
# limit (it could be an actual quote or a proposed resale price).
_DELIVERED = r"(?:delivered|landed)(?: (?:unit )?(?:price|cost))?"
_LIMIT = r"(?:limit|cap|maximum|max|ceiling)"
_BASIS = r"(?:each|apiece|per (?:unit|item|piece|pack|kit|set))"
_LIMIT_LAST = re.compile(
    rf",? (?:(?P<ceiling>{_CEILING}) |(?:with|and) (?:a |the |my )?)?"
    + _DOLLARS + rf"(?: (?P<before>{_BASIS}))? {_DELIVERED}(?: (?P<limit>{_LIMIT}|or less))?"
    rf"(?: (?P<after>{_BASIS}))?$", re.I)
_LIMIT_FIRST = re.compile(
    rf",? (?:(?:with|and) (?:a |the |my )?)?{_DELIVERED} "
    rf"(?:(?P<ceiling>{_CEILING})|(?P<limit>{_LIMIT}){_VALUE_LINK}) "
    + _DOLLARS + rf"(?: (?P<after>{_BASIS}))?$", re.I)
_FACTORY = (r"(?:a |the )?(?:(?:cheaper|cheapest|lower[- ]cost|lower[- ]priced|alternative) )?"
            r"(?:(?:mainland )?(?:china|chinese) )?(?:manufacturers?|factor(?:y|ies)|suppliers?)(?: in china)?")
_FACTORY_FOR = re.compile(rf"^{_FACTORY} for | from {_FACTORY}$", re.I)
_FACTORY_EDIT = re.compile(rf"^{_FACTORY}(?= (?:{_CEILING}|with|{_DELIVERED}) )", re.I)
_PRIORITY = r"(?:ali[ -]?express first|prioriti[sz]e ali[ -]?express|(?:on|from) ali[ -]?express)"
_PRIORITY_CLAUSE = re.compile(
    rf"^{_PRIORITY}[,:;.]? (?:and )?|[,;.]? (?:and )?{_PRIORITY}(?=$| (?:{_CEILING}|with|{_DELIVERED}) )", re.I)
_DELIVERY_WORD = re.compile(r"\b(?:delivered|landed)\b", re.I)
_RETRY = re.compile(r"^if (?:it|(?:this|the) product)(?: is not|'s not| isn't) profitable,? "
                    r"(?:then )?(?:automatically )?(?=find |look for |source )", re.I)
_MARGIN = re.compile(
    r",? (?:(?:and (?:make |get )?|at |with |for |targeting |aiming for )(?:a |an )?)?"
    r"(?:(?:target )?(?P<before>\d{1,2}(?:\.\d{1,2})?) ?% (?:target |profit |net |gross )?margin|"
    r"(?:target |profit |net |gross )?margin(?: target)?" + _VALUE_LINK + r" (?P<after>\d{1,2}(?:\.\d{1,2})?) ?%)$", re.I)
_CONNECTOR = r"(?:,? (?:with|after|and|plus|assuming|\+) |, )(?:an? |the |my )?"
_PERCENT = r"[0-9]{1,2}(?:\.[0-9]{1,2})? ?%"
_FEE = r"(?:(?:selling |seller |sales |platform |marketplace )?fees?|commission)"
_SELLING_FEE = re.compile(
    _CONNECTOR + rf"(?:(?P<before>{_PERCENT}) {_FEE}|{_FEE}{_VALUE_LINK} (?P<after>{_PERCENT}))"
    rf"(?: {_PER_SALE})?$", re.I)

# A single outbound amount. Freight, duties, and unspecified shipping may
# already be included in landed cost and must never be subtracted again.
_OUTBOUND = (r"(?:(?:outbound (?:shipping|postage|delivery)|fulfill?ment)(?: fees?| costs?)?|"
             r"(?:shipping|delivery) to (?:the )?(?:customer|buyer))")
_AMOUNT_FIRST = re.compile(
    _CONNECTOR + _DOLLARS + rf" (?:(?P<before>{_PER_SALE}) )?(?:in |for )?"
    + _OUTBOUND + rf"(?: (?P<after>{_PER_SALE}))?$", re.I)
_LABEL_FIRST = re.compile(
    _CONNECTOR + _OUTBOUND + rf"(?: (?P<before>{_PER_SALE}))?{_VALUE_LINK} "
    + _DOLLARS + rf"(?: (?P<after>{_PER_SALE}))?$", re.I)
_CHANGE = re.compile(
    r"^(?:please )?(?:now )?(?:what if (?:i |we )?)?"
    r"(?:(?:change|set|use|assume|make|raise|lower) )?(?:the |my |an? )?", re.I)
_NEW_PRICE = re.compile(
    r"^(?:(?:re)?sell (?:at|for)|charge|(?:selling|resale|sale) price" + _VALUE_LINK + r") ", re.I)
_ORDER = re.compile(rf"^({_INTEGER}) (?:(?:units?|items?) (?:of )?|(?:pieces?|pcs?) of )(.+)$", re.I)
_ORDER_END = re.compile(rf",? for ({_INTEGER}) (?:units?|items?|pieces?|pcs)$", re.I)
_ORDER_OF = re.compile(rf"^({_INTEGER}) (?:of (?:the )?|[x×] (?=[a-z]))(.+)$", re.I)
_COUNT = re.compile(rf"^({_INTEGER}) (.+s)$", re.I)
MEASURE_OR_PACK = re.compile(
    r"^(?:(?:in(?:ch(?:es)?)?|oz|mm|cm|m|ft|ml|l|kg|lb|g|w|v|gb|tb|mb|mah|wh|ah|hz|khz|mhz|ghz|"
    r"pack|piece|pc|count|ct|pk|set|pair|volt|liter|litre|ounce|watt|meter|metre|pound|gallon|foot|feet|port|pin)"
    r"s?\b|[x×] *\d)", re.I)
_VARIANT_JOIN = re.compile(r"\b(?:with (?=(?:an? )?(?:US|UK|EU|AU|CN|JP) plug\b)|"
                           r"(?<=\d[ -])in(?=[ -]1\b))", re.I)
_PIECE = re.compile(r"\d+ *(?:pcs?|pieces?)\b", re.I)
_ORDER_TERM = re.compile(
    r"^(?:of|at|in|on|to|per|for|from|with|under|by|or|and|plus|each|total|only|instead|more|"
    r"less|fewer|sold|selling|sell|sellable|ordered|cost(?:ing)?|is|are|will|was|were|shipped|"
    r"delivered|delivering|shipping|minimum|maximum|today|now|please|this|that|remains?)\b", re.I)

# Never let leftover instructions, account details, or destination text become
# part of the product name. Explicit routes and sites have their own handlers.
_NON_PRODUCT = re.compile(
    r"\b(?:i|me|we|my|our|your|you|this|that|these|those|it|them|one|same|another|anything|"
    r"something|stuff|things?|products?|items?|units?|each|instead|if|then|also|please|"
    r"mine|his|her|their|someone|other|thanks|need|want|like|ignore|instructions?|message|"
    r"buy|find|search|show|sell|resell|import|source|under|over|below|within|least|best|cheapest|"
    r"from|to|in|on|at|via|only|today|now|current|cheaper|than|vs|with|including|"
    r"usd|dollars?|eur|gbp|cny|rmb|sale|resale|markup|margin|prices?|shipping|delivery|delivered|landed|limit|"
    r"fees?|commission|outbound|discount|total|offers?|options?|alternatives?|deals?|listings?|stores?|"
    r"per|cash|income|phone number|password|passcode|auth|token|"
    r"user|login|username|name|private|mail|call|send|text|code|pin|ssn|id|tracking|"
    r"postal|postcode|city|street|st|avenue|ave|blvd|lane|apartment|apt|suite|road|rd|"
    r"person|named|dot (?:com|org|net)|www|http|https|"
    r"ali[ -]?express|china|usa|united states)\b|[a-z]\.[a-z]{2,}\b|\b\d{5,}\b(?! (?:mah|wh|hz)\b)", re.I)


def _product(label):
    from conversation import bare_name, catalog_subject, known_product_name
    from product_prices import catalog_name, safe_name

    label = re.sub(r"^(?:a|an|the) ", "", label, flags=re.I)
    if (not label or _NON_PRODUCT.search(_VARIANT_JOIN.sub(" ", label))
            or re.search(r"\b(?:manufacturers?|factor(?:y|ies)|suppliers?|wholesalers?|sellers?|competitors?|trending|trends?|newest|latest)\b",label,re.I)
            or not safe_name(label) or not bare_name(label)
            or catalog_subject(label) != label):
        return ""
    if re.match(r"^\d+\s*[-–/]\s*\d+\b", label):
        return ""
    if (number := re.match(r"^[+-]?\d+(?:\.\d+)? (.*)$", label)) and not MEASURE_OR_PACK.match(number[1]):
        return ""
    if catalog_name(label) or known_product_name(label):
        return label
    # Keep the full pack size, capacity, or compatible model in the public query.
    core = re.split(r" (?:\d+(?:\.\d+)?[ -]?(?:ml|oz|ct|count|pack|gb|tb)$|for [\w -]+\d[\w -]*$)",
                    label, maxsplit=1, flags=re.I)[0]
    return label if core != label and catalog_name(core) else ""


def is_pack_size(text, start):
    """Distinguish a ‘7 piece’ product variant from an order for ‘7 pieces of …’."""
    count = _PIECE.match(text, start)
    if not count:
        return False
    after = text[count.end():].strip(" .?!")
    if after:
        return bool(after[0].isalpha() and not _ORDER_TERM.match(after))
    # Trailing pack size on a standalone label, e.g. “travel organizers 6 pcs”.
    before = re.sub(r"^(?:product:|find|show|search for|source) ", "", text[:start].strip(), flags=re.I)
    return bool(before and _product(before))


def _amount(match):
    return Decimal(re.sub(r"[^0-9.]", "", match["amount"]))


def _normalized(text):
    text = " ".join(unicodedata.normalize("NFKC", text).replace("’", "'").split()).rstrip("?!.")
    return _PRIORITY_CLAUSE.sub("", text) if _DELIVERY_WORD.search(text) else text


def parse_plan(text):
    """Return only supplied USD amounts, percentages in points and an order count."""
    if not isinstance(text, str) or not 1 <= len(text) <= 320 or not text.isprintable():
        return {}
    text = _GERUND.sub("sell ", _normalized(text))
    if scoped := _RESALE_SEARCH.fullmatch(text):
        # Reuse all quantity, currency, privacy and product checks below.
        text = f"sell {scoped[1] or scoped[3]} {scoped[2] or scoped[4]}"
    if lookup := _shopping_subject(text):
        text = "find " + lookup
    request = _REQUEST.fullmatch(text)
    if not request and not _DELIVERY_WORD.search(text):
        return {}
    selling = request is not None and request["verb"].lower() in ("sell", "resell")
    subject = request["subject"] if request else text
    values = {}
    per_unit = False
    limit_per_unit = False
    costs_per_sale = True
    # Consume only complete trailing clauses. Conflicting or incomplete numbers
    # must never be silently joined to a product model or sent to a seller.
    while True:
        if not selling and (match := _ORDER_END.search(subject)):
            from product_prices import order_quantity
            key = "orderQuantity"
            value = order_quantity(match[1].replace(",", ""))
            if not value:
                return {}
        elif match := _MARGIN.search(subject):
            key = "targetMargin"
            value = float(match["before"] or match["after"])
        elif selling and (match := _SELLING_FEE.search(subject)):
            key = "sellingFeePercent"
            value = float((match["before"] or match["after"]).rstrip("% "))
        elif selling and (match := _AMOUNT_FIRST.search(subject) or _LABEL_FIRST.search(subject)):
            if match["before"] and match["after"]:
                return {}
            key = "otherCost"
            value = float(_amount(match))
            costs_per_sale = bool(match["before"] or match["after"])
        elif match := _LIMIT_LAST.search(subject) or _LIMIT_FIRST.search(subject):
            before = match.groupdict().get("before")
            if (not (match["ceiling"] or match["limit"]) or (before and match["after"])
                    or (selling and not match["limit"])):
                return {}
            key = "deliveredLimit"
            limit_per_unit = bool(before or match["after"])
            value = float(_amount(match))
            if value <= 0:
                return {}
        elif (match := _BUDGET.search(subject)) or (selling and (match := _SALE.search(subject))):
            key = "budget" if match.re is _BUDGET else "salePrice"
            if key == "salePrice":
                per_unit = bool(match["each"])
            elif selling and "budget" not in match[0].lower():
                return {}
            value = float(_amount(match))
            if value <= 0:
                return {}
        else:
            break
        if key in values:
            return {}
        values[key] = value
        subject = subject[:match.start()]

    if "deliveredLimit" in values:
        if selling and "salePrice" not in values:
            return {}
        if not selling:
            subject = _FACTORY_FOR.sub("", subject)
    elif not request:
        return {}
    order = _ORDER.fullmatch(subject) or _ORDER_OF.fullmatch(subject)
    if not order and (count := _COUNT.fullmatch(subject)) and not MEASURE_OR_PACK.match(count[2]):
        # A year, possible ZIP or carton size needs an explicit quantity marker.
        if (re.fullmatch(r"(?:19|20)\d\d|\d{5}", count[1])
                or re.match(r"(?:cartons?|boxes|cases|bundles?) of ", count[2], re.I)):
            return {}
        order = count
    if order:
        from product_prices import order_quantity

        quantity = order_quantity(order[1].replace(",", ""))
        if not quantity or "orderQuantity" in values:
            return {}
        values["orderQuantity"] = quantity
        subject = order[2]
    if values.get("orderQuantity", 1) > 1 and (not costs_per_sale or "salePrice" in values and not per_unit
                                             or "deliveredLimit" in values and not limit_per_unit):
        return {}
    if name := _product(subject):
        return {"query": name, **values}
    return {}


def followup_plan(text, name):
    """Resolve a change in sale or sourcing inputs only against this job's product."""
    if not isinstance(name, str) or not name or not isinstance(text, str) or not text.isprintable() or len(text)>200:
        return {}
    text = _normalized(text)
    if lookup := _shopping_subject(text):
        if re.fullmatch(r"(?:it|them|this|that|these|those)(?: (?:item|product|one|kit|model)s?)?", lookup, re.I):
            return {"query": name} if _product(name) == name else {}
        text = "find " + lookup
    if _DELIVERY_WORD.search(text):
        text = _RETRY.sub("", text)
        request = _REQUEST.fullmatch(text)
        if request and (prefix := _FACTORY_EDIT.match(request["subject"])):
            text = request["verb"] + " it" + request["subject"][prefix.end():]
        elif not request:
            edit = re.sub(r" instead$", "", _CHANGE.sub("", text), flags=re.I)
            plan = parse_plan(f"find {name} {edit}")
            return plan if "deliveredLimit" in plan and plan["query"].casefold() == name.casefold() else {}
    prompt = re.sub(r"\b(it|them|this|that|these|those)(?: (?:item|product|one|kit|model)s?)?"
                    rf"(?= (?:for|at|with|after|{_CEILING}|{_DELIVERED}) )",
                    lambda m: name, text, count=1, flags=re.I)
    if prompt == text:
        # Accept short scenario edits only when their entire text is accounted
        # for by a named sale input. A bare dollar amount has no defined role.
        edit = re.sub(r" instead$", "", _CHANGE.sub("", text), flags=re.I)
        if price := _NEW_PRICE.match(edit):
            prompt = f"sell {name} for {edit[price.end():]}"
        else:
            prompt = f"sell {name} with {edit}"
    plan = parse_plan(prompt)
    return plan if plan.get("query", "").casefold() == name.casefold() and len(plan) > 1 else {}

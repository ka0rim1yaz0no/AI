"""Current U.S. listing-price comparisons. Only the query is saved with a report."""
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError as FutureTimeout
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import lru_cache
import http.client
import json
import os
import re
from statistics import median
from urllib.parse import urlsplit
import threading
import time
import unicodedata

import aliexpress_offers
from catalog_scope import (connector_terms, merchant_check, option_conflict, phone_case_search, same_seller_variant,
                           storefront_currency_html, storefront_variant, uncertain_new_condition, us_storefront_url)
from domestic_delivery_lookup import normalized
from evidence_prices import CATALOG_BRAND, MODEL_CODE, catalog_phrase
from open_prices import sku_key
from product_grounding import catalog_index
from sources import SourceError, local_json, now
from tradelane_identity import different_item
from tradelane_openai import safe_url


NAMES = {"aliexpress": "AliExpress", "shopify": "Shopify", "amazon": "Amazon", "ebay": "eBay",
         "tiktok": "TikTok Shop", "walmart": "Walmart", "etsy": "Etsy"}
POOL = ThreadPoolExecutor(max_workers=18, thread_name_prefix="price-source")
LINK_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="retail-link")
SALE_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="sale-evidence")
MARKET_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="market-compare")
SEARCH_SLOTS = threading.BoundedSemaphore(3)
LOCK = threading.Lock()
SUPPLIER_CACHE = OrderedDict()
ACTIVE_SUPPLIER = {}
TIMEOUT = 9.0
LINK_TIMEOUT = 8.0
PRICE_PREFIX = re.compile(
    r"^(?:please\s+)?(?:how much (?:is|are)|how much (?:does|do)\s+|(?:what(?:'s| is)\s+)?(?:the\s+)?"
    r"(?:(?:current|lowest|cheapest|best|selling|supplier)\s+)*(?:prices?|offers?)\s+(?:of|for|on)|"
    r"(?:find|check|show|compare|search)\s+(?:me\s+)?(?:the\s+)?(?:(?:current|lowest|cheapest|best)\s+)*"
    r"(?:prices?|offers?)\s+(?:of|for))\s*", re.I)
PACK = re.compile(r"\b(?:([1-9]\d{0,4})\s*[- ]?\s*(?:pcs?|pieces?|counts?|ct|pk|packs?)\b|"
                  r"(?:pack|set|box|case|lot)\s+of\s+([1-9]\d{0,4})\b)", re.I)
_SMALL_COUNTS = {word:str(i) for i,word in enumerate(
    "two three four five six seven eight nine ten eleven twelve".split(),2)}
_WORD_COUNT = re.compile(r"\b(?:"+"|".join(_SMALL_COUNTS)+r")\b(?=[ -]+(?:pieces?|packs?|pcs|counts?)\b)",re.I)


def numeric_pack_label(value):
    """A seller may write 'seven-piece' in a selector under a '7 pcs' title."""
    return _WORD_COUNT.sub(lambda m:_SMALL_COUNTS[m[0].lower()],value)


ACCESSORIES = {"holder", "strap", "bag", "case", "cover", "sleeve", "adapter", "connector", "clip",
               "replacement", "dispenser", "refill box", "empty box", "container", "pouch", "protector",
               "accessory", "attachment", "remote", "bracket", "mount", "controller", "pattern", "template",
               "storage box", "organizer box", "carrying case", "replacement tip", "protective shell",
               "replacement part", "refill cartridge", "decal", "repair part", "stencil", "display stand"}
COMPONENT_TAIL = re.compile(
    r"\s+(?:lid|handle|cap|sleeve|towel|tip|nozzle|ear ?tip|charger|filter|stand|organizer|warmer|heater|repair kit|"
    r"refill|protector|skin|sticker|mold|insert|rack|hook|wall mount|spare part|spare|spout|replacement|"
    r"zipper pull|cleaning spray|cleaning brush)s?\b", re.I)
STOP_WORDS = {"a", "the", "and", "of", "for", "with", "by", "to", "new"}
FACTORY_QUERY = re.compile(
    r"^(?:please\s+)?(?:(?:find|check|show|compare|search(?:\s+for)?|look\s+for|give|how much is|what is)\b.{0,60}?"
    r"|(?:the )?(?:(?:best|cheapest|lowest|Chinese|China|direct) )*)"
    r"\b(?:manufacturers?|factor(?:y|ies)|wholesale\s+suppliers?)(?:[- ]direct)?(?:\s+(?:unit )?(?:prices?|pricing|offers?))?"
    r"\s+(?:in China\s+)?(?:for|of|on|that make)\s+(.+)$", re.I)
FACTORY_TRAILER = re.compile(
    r"^(?:(?:find|compare|show|get|check|give|look for)(?: me)? (?:the )?(?:(?:best|cheapest|lowest price) )?)?"
    r"(.+?)\s+(?:directly )?(?:(?:from|by) (?:the |a )?)?(?:(?:original|Chinese|China|direct) )?"
    r"(?:manufacturers?|factor(?:y|ies))(?:[- ]direct)?(?: (?:prices?|pricing|offers?))?(?: in China)?$", re.I)
ORDER_SUFFIX = re.compile(r"\s+(?:for|at|of)\s+(\d[\d,]*)\s+(?:units?|pieces?|packs?|bags?|boxes?|sets?|cartons?)$", re.I)
FACTORY_FOLLOWUP = re.compile(
    r"^(?:please\s+)?(?:find|check|show|compare|look for|give me)\b[^?!.]{0,65}"
    r"\b(?:manufacturers?|factor(?:y|ies)|wholesale suppliers?)"
    r"(?:\s+(?:for|of)\s+(?:it|this|that|(?:this|that|the) product))?[?!. ]*$", re.I)


@lru_cache(maxsize=1)
def public_product_labels():
    # Repeated category labels can be useful search terms even if a single
    # taxonomy ID would be ambiguous. Do not pick a translation in that case.
    return frozenset(label.casefold() for item in catalog_index().values()
                     if not item["id"].startswith(("se-","so-"))
                     for label in (item["label"],item["zh"]) if label and len(label)<=100)


def public_product_label(name):
    return ((" " in name or re.search(r"[\u3400-\u9fff]",name)) and
            name.casefold() in public_product_labels())


def catalog_input(raw):
    """Normalize one product label, without stripping addresses or matching a whole conversation."""
    if not isinstance(raw, str) or len(raw)>380 or re.search(r"[\r\n@=$€¥]|://", raw):
        return raw
    text = unicodedata.normalize("NFKC", raw).strip().rstrip("?!？！ ").strip('“”"')
    if text.casefold() in public_product_labels():
        return text
    # Distinguish a comma grouping thousands from a decimal in a measurement.
    unit = r"(?:mm|cm|kg|ml|oz|m|in|mah|gb|tb|w|v|l|ft|g)\b"
    text = re.sub(r"(?<=\d),(?=\d{3}\s*"+unit+r")", "", text, flags=re.I)
    text = re.sub(r"(?<=\d),(?=\d{1,2}\s*"+unit+r")", ".", text, flags=re.I)
    if not re.search(r"\b(?:shipping|delivery|freight|dut(?:y|ies)|tax(?:es)?|budget|margin|profit|competitors?|prioriti[sz]e|compare|suppliers?)\b", text, re.I):
        text = re.sub(r"(?<!\d),\s*|,\s+(?!\d{3}\b)", " ", text)
    site = r"(?:www\.)?alibaba(?:\.com)?"
    text = re.sub(r"\s+(?:from|on|via|at)\s+" + site + r"\.?$", "", text, flags=re.I)
    text = re.sub(r"^(?:(?:search|check|find on|look on)\s+)?" + site + r"(?:\s+for\s+|\s*:\s*|\s+)", "", text, flags=re.I)
    return " ".join(text.split())


def private_label(name):
    # A complete, locally indexed category has no user-provided address
    # or account data. Never extend this exception to prefixes or substrings.
    if name.casefold() in public_product_labels():
        return False
    # USB 3.0 flash drive is a product specification. Keep genuine street
    # numbers intact for the address check, including "123 Flash Drive".
    name = re.sub(r"\bUSB\s+\d\.\d(?=\s+(?:flash|thumb|external hard) drive\b)","USB",name,flags=re.I)
    # ZIP is also a product word. Only allow the noun, never a destination or identifier.
    return re.search(r"\b(?:zip(?![ -]?(?:ties?|locks?|bags?|pouches?|fasteners?|tops?|folders?|hoodies?|up)\b)"
                     r"|postal code|postcode|passcode|account|tracking number|apt|apartment|password|address|invoice|"
                     r"api[ _-]?key|token|secret|user(?:name)?|login|email|customer|phone number|street|blvd|ssn|alibaba)\b"
                     r"|\b\d{5}-\d{4}\b|\b\d{1,6}\s+[\w .-]{1,40}\s+(?:street|road|drive|avenue|lane|st|rd|ave|dr|ln|way)\b"
                     r"|\b(?:www\.|https?://)|\.(?:com|net|org)\b", name, re.I)


def safe_name(raw):
    if not isinstance(raw, str) or len(raw) > 250 or "\n" in raw or "\r" in raw:
        return ""
    name = catalog_input(raw)
    if private_label(name):
        return ""
    if sku_key(name) or catalog_phrase(name, max_chars=125, max_words=16) or public_product_label(name):
        return name
    return ""


def price_subject(query):
    if not isinstance(query, str) or not (prefix := PRICE_PREFIX.match(query)):
        return ""
    name = query[prefix.end():].strip().rstrip("?.! ")
    name = re.sub(r"\s+cost$", "", name, flags=re.I)
    if re.search(r"\b(?:shipping|delivery|delivered|margin|spend|postage|order|import|landed|owe|aliexpress|tiktok)\b", name, re.I):
        return ""
    from conversation import catalog_subject
    candidate = catalog_subject(name)
    return candidate if re.sub(r"^(?:a|an|the)\s+", "", name, flags=re.I) == candidate else ""


def manufacturer_subject(query):
    from shopping_intent import MEASURE_OR_PACK

    if not isinstance(query, str) or len(query)>320 or re.search(r"[\r\n@=$€¥]",query):
        return "", None
    text = query.strip().rstrip("?.! ")
    if re.search(r"\b(?:made[ -]in[ -]china|password|address|email|my order|account|invoice|history)\b", text, re.I):
        return "", None
    text = re.sub(r"\s+", " ", re.sub(r"\b(?:(?:on|via|from|at) )?ali[ -]?express\b(?: first)?"," ",text,flags=re.I)).strip()
    match = (FACTORY_QUERY.fullmatch(text) or FACTORY_TRAILER.fullmatch(text)
             or re.fullmatch(r"factory[- ]direct\s+(.+)",text,re.I))
    if not match:
        return "", None
    name = re.sub(r"\s+in (?:mainland )?China$", "",match[1].strip(),flags=re.I)
    quantity = None
    if size := ORDER_SUFFIX.search(name):
        quantity = order_quantity(size[1].replace(",", ""))
        name = name[:size.start()]
    elif size := re.fullmatch(r"(\d[\d,]*)\s+(?:units?|pieces?|items?)\s+of\s+(.+)", name, re.I):
        quantity = order_quantity(size[1].replace(",", ""))
        name = size[2]
    elif (size := re.fullmatch(r"(\d[\d,]*)\s+([a-z][a-z -]+s)",name,re.I)) and (
            not MEASURE_OR_PACK.match(size[2])
            and catalog_name(size[2])):
        quantity = order_quantity(size[1].replace(",", ""))
        name = size[2]
    if (re.fullmatch(r"(?:it|one|this|that|the|these|them|a|an|all products|(?:this|that|the|same) (?:item|product|one))",name,re.I)
            or re.search(r"\b(?:find|how|which|what|who|show|cheapest|lowest|best|me|help|please|check|from|compare|for it|to me)\b",name,re.I)):
        return "", None
    return safe_name(re.sub(r"^(?:a|an|the)\s+", "", name, flags=re.I)), quantity


def manufacturer_followup(query):
    return bool(FACTORY_FOLLOWUP.fullmatch(query.strip()) or re.fullmatch(
        r"(?:(?:find|show|check|compare)(?: me)? (?:the )?)?(?:lowest |cheapest )?"
        r"(?:factory|manufacturer)(?:[- ]direct)? (?:prices?|offers?|pricing)"
        r"(?: for (?:it|this|that|(?:the|that|this|same) (?:item|product)))?[?.! ]*",query.strip(),re.I))


def order_quantity(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    return int(amount) if amount.is_finite() and 1 <= amount <= 1_000_000 and amount == amount.to_integral_value() else None


def search_details(name, direction, supplier_only=False, quantity=None, destination=None):
    result = {"query":name, "supplierOnly":supplier_only}
    if direction == "US_CN":
        result["direction"] = direction
    if quantity is not None:
        result["orderQuantity"] = quantity
    if direction != "US_CN" and not supplier_only and isinstance(destination, str) and destination.strip():
        result["deliveryDestination"] = destination.strip()[:80]
    return result


PLAN_FIELDS = ("salePrice", "targetMargin", "budget", "sellingFeePercent", "otherCost", "deliveredLimit")


def attach_search(report, query, previous=None):
    """Enrich only single-product reports. An explicit source/period keeps its scope."""
    if report.get("suppressDiscovery"):
        return
    focus = report.get("productQueryScope")
    if focus and (focus.get("metric") != "price" or focus.get("scope") != "seller markets checked"):
        return
    state = report.get("investmentContext") or {}
    choices = state.get("candidates") or []
    selected = state.get("selected")
    item = choices[selected] if type(selected) is int and 0 <= selected < len(choices) else {}
    factory_name, quantity = manufacturer_subject(query)
    from shopping_intent import parse_plan, followup_plan
    from delivery_scope import named_delivery_prompt
    stripped, address = named_delivery_prompt(query, report.get("direction", "CN_US"))
    stripped = catalog_input(stripped)
    from conversation import sourcing_plan
    source = sourcing_plan(stripped)
    name = safe_name(item.get("name"))
    followup = followup_plan(stripped, name)
    if source == {"query":""} and name:
        followup = {"query":name}
    plan = parse_plan(stripped) or followup or source
    if followup and previous and previous.get("direction")==report.get("direction"):
        earlier = previous.get("priceSearch") or {}
        if earlier.get("query","").casefold()==followup["query"].casefold():
            # Assumptions belong to one user's same-product follow-up. A new
            # search, including one for the same product, starts a fresh plan.
            carried = {k:earlier[k] for k in (*PLAN_FIELDS,"orderQuantity") if k in earlier and k not in plan}
            plan = {**carried,**plan}
            if carried:
                report["carriedPlanFields"] = list(carried)
    if plan:
        quantity = plan.get("orderQuantity") or quantity
    name = name or price_subject(stripped) or factory_name or safe_name((plan or {}).get("query"))
    if (not name and not choices and not focus and not report.get("sourceScope")
            and not any(report.get(k) for k in ("productReports","productOverview","trendRoundup","launchResearch","categoryShortlist"))
            and not (report.get("marketplace") or {}).get("categoryRanking")
            and not ((report.get("productEvidence") or {}).get("aliexpress") or {}).get("storefrontOnly")):
        # Retain the same safe early lookup on the saved turn when the answer has no product state.
        early = initial_search({"query":query, "direction":report.get("direction", "CN_US")})
        if early:
            report["priceSearch"] = early
        return
    if not name and report.get("productOverview"):
        name = safe_name(report.get("title"))
    if name:
        from tradelane_research import ALIEXPRESS_ONLY
        only = report.get("sourceScope") == "aliexpress-only" or bool(ALIEXPRESS_ONLY.search(query))
        quantity = order_quantity((report.get("economicInputs") or {}).get("quantity")) if state.get("quantityAssumed") is False and not quantity else quantity
        destination = address or state.get("deliveryDestination")
        report["priceSearch"] = search_details(name, report.get("direction"), only, quantity, destination)
        if plan and plan["query"].casefold() == name.casefold():
            report["priceSearch"].update({k:plan[k] for k in PLAN_FIELDS if k in plan})
        if photo := state.get("photoIdentification") or item.get("photoIdentification"):
            report["priceSearch"]["photoBasis"] = photo.get("searchBasis") or "visual category"


def words(value):
    value = re.sub(r"\bmake[ -]up\b", "makeup", str(value), flags=re.I)
    values = normalized(value).split()
    def singular(word):
        if word.endswith("ies") and len(word) > 4:
            return word[:-3] + "y"
        if word.endswith(("ches", "shes", "xes")):
            return word[:-2]
        if len(word) >= 4 and word.endswith("s") and not word.endswith(("ss", "us")):
            return word[:-1]
        return word
    return {singular(w) for w in values if w not in STOP_WORDS}


@lru_cache(maxsize=1)
def catalog_words():
    return set().union(*(words(entry["label"]) for entry in catalog_index().values()))


@lru_cache(maxsize=1)
def category_nouns():
    # Include nouns shared by multiple categories. Such words are valid search
    # terms even when a unique taxonomy number cannot be assigned to them.
    return {word for label in public_product_labels() for word in words(label.split()[-1])
            if len(word)>=3 and word.isalpha()}


def catalog_compound(noun):
    """Recognize joined catalog words without adding a product-specific alias."""
    vocab = catalog_words()
    return any(part.isascii() and part.isalpha() and
               any(part[:i] in vocab and part[i:] in vocab for i in range(3, len(part)-2))
               for part in words(noun))


def catalog_variant(name):
    """Recognize short model codes and measurements without dropping any search terms."""
    parts = name.split()
    if not 2 <= len(parts) <= 8 or not name.replace("×","x").isascii() or not re.search(r"\d",name):
        return False
    if re.search(r"\b(?:what|where|why|who|when|how|can|could|help|tell|give|is|are|do|does|"
                 r"this|that|my|his|her|their|we|you|it|those|these|user|street|apt|unit|"
                 r"passcode|token|tracking|receipt|payment|phone number|id|code|pin|login)\b",name,re.I):
        return False
    codes = re.findall(r"\b(?:[a-z]{1,6}-?\d[a-z]{0,4}|\d{1,3}[x×]\d{1,3}|\d{1,3}[a-z]{1,3})\b",name,re.I)
    if len(codes) >= 2 and re.fullmatch(r"[A-Za-z][\w-]{1,25}",parts[0]):
        return True
    if not codes and not re.search(r"\b\d{1,2}[- ]in[- ]1\b",name,re.I):
        return False
    noun = parts[-2] if parts[-1] in codes else parts[-1]
    return len(noun)>=3 and noun.isalpha() and (words(noun)<=catalog_words() or catalog_compound(noun))


def catalog_name(name):
    tokens = words(name)
    if not safe_name(name):
        return False
    if name.casefold() in catalog_index() or MODEL_CODE.search(name) or public_product_label(name) or catalog_variant(name):
        return True
    if re.search(r"\b(?:what|why|where|how|can|tell|could|please|will|need|want|you|my|is|does|are|do|we|i|from|this|that|it|order|code|tracking|id|latest|newest|trending|best|recommend|research|show|find|search|check)\b",name,re.I):
        return False
    if re.search(r"\bto\b",name,re.I):
        from ali_seller_search import safe_catalog_label
        return safe_catalog_label(name)
    if (CATALOG_BRAND.match(name) or re.search(r"\b[A-Z][a-z]{2,}[A-Z][a-z]+\b",name)) and 2<=len(name.split())<=6:
        return True
    if re.fullmatch(r"[\u3400-\u9fff]{2,15}", name) and any(name[i:] in catalog_index() for i in range(1,len(name)-1)):
        return True
    # Recognize a catalog noun before trailing attributes, keeping the entire requested variant.
    stem = re.sub(r"(?:\s+(?:[2-9]\d?[- ]in[- ]1|xx?s|xx?l|xxxl|small|medium|large|black|white|red|blue|green|"
                  r"yellow|gray|grey|purple|orange|pink|brown|beige|gold|silver|clear|\d+(?:\.\d+)?\s?(?:mm|cm|m|kg|ml|l|oz|ft|gb|tb|w|v)))+$",
                  "",PACK.sub(" ",name).strip(),flags=re.I)
    if stem and stem != name and catalog_name(stem):
        return True
    if re.fullmatch(r"[A-Z]{2,8} [A-Za-z][\w-]{1,25} \d{1,3}(?: (?:Pro|Max|Mini|Ultra|Plus)){0,2}",name):
        return True
    if re.fullmatch(r"[A-Z]{1,6}\d[A-Z](?: [a-zA-Z]{2,14}){0,2}|[A-Z]{2,6}\d(?: [a-zA-Z]{2,10}){0,2}",name):
        return True
    if len(tokens) < 2:
        plural = re.sub(r"mouse$","mice",name.casefold())
        if plural!=name.casefold() and plural in category_nouns():
            return True
        return len(name.split()) == 1 and (catalog_compound(name) or name.casefold()+"s" in catalog_index()
                                         or bool(tokens & category_nouns()))
    # Allow an unfamiliar brand plus a catalog noun without registering that brand.
    noun = name.rsplit(" ", 1)[-1].casefold()
    return (tokens <= catalog_words() or noun in catalog_index() or noun + "s" in catalog_index()
            or noun + "es" in catalog_index()
            or len(name.split()) <= 5 and len(noun) >= 4 and (words(noun) <= catalog_words() or catalog_compound(noun))
            and not re.search(r"\b(?:what|who|why|how|when|where|could|would|can|help|tell|give|explain|is|does|are|do|need|want|"
                              r"his|her|their|this|that|my|our|i|we|you|your|to|from|it|those|these)\b", name, re.I))


def initial_search(payload):
    """Start the price panel while the longer trade report is still researching the product."""
    if payload.get("image"):
        return None
    query = payload["query"].strip()
    from delivery_scope import named_delivery_prompt
    from conversation import bare_name, catalog_subject, standalone_product_name, market_price_subject, sourcing_plan
    from tradelane_research import ALIEXPRESS_ONLY

    stripped, destination = named_delivery_prompt(query, payload.get("direction", "CN_US"))
    stripped = catalog_input(stripped)
    if stripped.casefold() in public_product_labels():
        return search_details(stripped, payload.get("direction"), destination=destination)
    from shopping_intent import is_pack_size, parse_plan
    source = sourcing_plan(stripped)
    if source is not None and not source.get("query"):
        return None
    if plan := parse_plan(stripped) or source:
        if not safe_name(plan.get("query")):
            return None
        details = search_details(plan["query"], payload.get("direction"), bool(ALIEXPRESS_ONLY.search(query)),
                                 plan.get("orderQuantity"), destination)
        return {**details, **{k:plan[k] for k in PLAN_FIELDS if k in plan}}
    if (factory := manufacturer_subject(stripped))[0]:
        return search_details(factory[0], payload.get("direction"), bool(ALIEXPRESS_ONLY.search(query)), quantity=factory[1], destination=destination)
    if name := market_price_subject(stripped) or price_subject(stripped):
        if private_label(name):
            return None
        orders = re.finditer(r"\b(?:for\s+(\d[\d,]*)\s+(?:units?|pieces?|items?)|(\d[\d,]*)\s+units?\s+of)\b", query, re.I)
        order = next((m for m in orders if not m[1] or not is_pack_size(query, m.start(1))), None)
        quantity = order_quantity((order[1] or order[2]).replace(",", "")) if order else None
        return search_details(name, payload.get("direction"), bool(ALIEXPRESS_ONLY.search(query)), quantity, destination)
    # Never send free-form, address or follow-up text as the initial search term.
    if re.search(r"\b(?:find|compare|please|check|show|account|order|email|address|aliexpress|cheapest|lowest|my|me|this|that|competitors?|newest|trending|latest)\b", stripped, re.I):
        return None
    name = safe_name(stripped)
    if (name and bare_name(name) and catalog_subject(name) == name and
            (catalog_name(name) or standalone_product_name(name))):
        return search_details(name, payload.get("direction"), destination=destination)
    return None


_CATALOG_EDITION = re.compile(
    r"(?<![a-z0-9])(?:ii|iii|iv|vi|vii|viii|ix|dsp|usb[ -]?(?:type[ -]?)?[abc]|type[ -]?c|"
    r"[a-z]{1,10}-?\d+[a-z0-9-]*|\d+[a-z][a-z0-9-]*)(?![a-z0-9])", re.I | re.ASCII)


def edition_tokens(text):
    """Keep printed model, revision and connector identifiers through translation."""
    return {re.sub(r"[- ]", "", token.lower()) for token in _CATALOG_EDITION.findall(text)}


def english_query(query):
    from conversation import TABLE_BRAND

    query = re.sub(r"\bmake[ -]up\b", "makeup", query, flags=re.I)
    if phone_case := phone_case_search(query):
        return phone_case
    exact = catalog_index().get(query.casefold())
    if exact and not query.isascii() and exact["zh"] == query:
        return exact["label"], "Translated using the bilingual product taxonomy."
    if sku_key(query) or query.isascii() and (MODEL_CODE.search(query) or edition_tokens(query) or catalog_variant(query) or words(query) <= catalog_words()
            or CATALOG_BRAND.match(query) or TABLE_BRAND.match(query) or (catalog_name(query) and re.search(r"[0-9]|[a-z][A-Z]",query))
            or catalog_compound(query.rsplit(" ",1)[-1])
            or words(PACK.sub(" ", query)) <= catalog_words()):
        return query, ""
    if os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"1", "yes", "true"}:
        model = os.getenv("AISSISTLY_CHAT_MODEL") or os.getenv("AISSISTLY_VISION_MODEL") or "gemma3:4b"
        if "cloud" not in model.lower() and re.fullmatch(r"[\w.-]+(?::[\w.-]+)?", model):
            try:
                url = os.getenv("AISSISTLY_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
                answer = local_json(url + "/api/chat", {"model": model, "stream": False, "think": False,
                    "format": "json", "options": {"temperature": 0, "num_predict": 70},
                    "messages": [{"role": "system", "content": "Translate a catalog name to English. Return JSON "
                        "{\"english\":\"...\"}. Copy English names exactly. Preserve brand, model, size and quantity. "
                        "Do not add attributes, alternatives or offers."}, {"role": "user", "content": query}]},
                    timeout=6, slot_wait=.25)
                english = safe_name(json.loads(answer["message"]["content"])["english"])
                if (english and english.isascii() and re.findall(r"\d+", english) == re.findall(r"\d+", query)
                        and edition_tokens(query) <= edition_tokens(english)):
                    return english, "Translated by the local model." if english.casefold() != query.casefold() else ""
            except (SourceError, ValueError, TypeError, KeyError):
                pass
    return query, "Searched the original wording; local translation was unavailable." if not query.isascii() else ""


def pack_size(title, supplied=None, query=""):
    title=numeric_pack_label(title)
    # Decimals, model versions and thousands separators are not pack counts.
    # "Bluetooth 5.3 Earbuds" must never be priced as a three-piece set.
    title = re.sub(r"\b\d+(?:[.,]\d+)+\b", " ", title)
    counts = {int(a or b) for a, b in PACK.findall(title)}
    # Publishers often count the named product directly, e.g. "30 wipes".
    nouns = [re.escape(word) for word in re.findall(r"[a-z]{3,}", query.casefold())
             if word.endswith("s") and not word.endswith(("us","ss")) and word not in {"sets","kits","packs"}]
    if nouns:
        units = "|".join(nouns)
        counts.update(int(n) for n in re.findall(r"(?<![\d.,])\b([1-9]\d{0,4})\s+(?:" + units + r")\b", title, re.I))
    if type(supplied) is int and 1 <= supplied < 100000:
        counts.add(supplied)
    # An offer with selectable quantities or nested packs has no single piece count.
    count_unit = "(?:" + "|".join([r"pcs?", "pieces?", "counts?", "ct", "pk", "packs?", *nouns]) + ")"
    alternatives = (r"\b\d+(?:\s*[- ]?" + count_unit + r")?\s*(?:[/~×x–—-]|to|or)\s*"
                    r"\d+\s*[- ]?" + count_unit + r"\b")
    if (len(counts) != 1 or re.search(alternatives, title, re.I)
            or re.search(r"\b\d+\s*(?:packs?|boxes|sets?)\s+(?:of|x)\s*\d+\b", title, re.I)):
        return None
    return counts.pop()


def count_basis(title, quantity):
    """Pack counts are not the same as counts of the pieces in each pack."""
    if not quantity:
        return None
    title=numeric_pack_label(title)
    if re.search(r"\b\d+\s*[- ]?\s*(?:pk|packs?)\b", title, re.I):
        return "pack"
    if (re.search(r"\b(?:kit|bundle)\b", title, re.I) or
            re.search(r"\blego\b", title, re.I) and re.search(r"\b\d+\s*[- ]?(?:pcs|pieces?)\b", title, re.I)):
        return "component"
    return "piece"


# A space between a measurement and its unit varies across suppliers.
# Keep the two attached for exact checks before ordinary token matching,
# which discards decimal points and punctuation.
_SPEC_UNIT = r"(?:[kmgt]b|mah|wh|ml|cl|fl\s*oz|oz|kg|mg|mm|cm|inch(?:es)?|in|[lgwv])"
_SPEC = re.compile(r"\b(\d+(?:\.\d+)?)[ -]*("+_SPEC_UNIT+r")\b",re.I)
_SIZE_NUMBER = re.compile(r"\b(size|us|uk|eu|jp)(?:\s+size)?[ :#-]*(\d+(?:\.\d+)?)\b",re.I)
_CHOICE_SEPARATOR = r"\s*(?:/|~|–|—|,|\bor\b|\bto\b|\band\b|-)\s*"
# Check overlapping pairs in longer lists such as "Phone 15 128GB/256GB/512GB".
_SPEC_CHOICE = re.compile(r"(?=\b(\d+(?:\.\d+)?)(?:[ -]*("+_SPEC_UNIT+r")\b)?"
                          r"("+_CHOICE_SEPARATOR+r"|\s+)"
                          r"(\d+(?:\.\d+)?)[ -]*("+_SPEC_UNIT+r")\b)",re.I)


def _spec_unit(unit):
    unit = unit.replace(" ","").casefold()
    return "in" if unit.startswith("inch") else unit


def _specifications_match(query,title):
    sizes = _SIZE_NUMBER.findall(query)
    if sizes:
        wanted = {(kind.lower(),Decimal(value)) for kind,value in sizes}
        kinds = {kind for kind,_ in wanted}
        listed = {(kind.lower(),Decimal(value)) for kind,value in _SIZE_NUMBER.findall(title) if kind.lower() in kinds}
        if wanted != listed:
            return False
        for size in _SIZE_NUMBER.finditer(title):
            if size[1].lower() in kinds and re.match(_CHOICE_SEPARATOR+r"\d",title[size.end():],re.I):
                return False
    specs = {(Decimal(n),_spec_unit(unit)) for n,unit in _SPEC.findall(query)}
    if not specs:
        return True
    listed = {(Decimal(n),_spec_unit(unit)) for n,unit in _SPEC.findall(title)}
    if not specs <= listed:
        return False
    # A shared range or set of options doesn't establish which capacity
    # the price covers. A RAM + storage specification has distinct roles.
    for choice in _SPEC_CHOICE.finditer(title):
        a,left,separator,b,right = choice.groups()
        unit = _spec_unit(right)
        if not left and separator.strip() in {"",","}:
            continue  # A preceding model number, as in "Phone 15, 256 GB".
        if not separator.strip() and unit not in {"gb","tb"}:
            continue
        left_unit = _spec_unit(left) if left else unit
        storage = {left_unit,unit} <= {"gb","tb"}
        if (left_unit==unit or storage) and (Decimal(a),left_unit)!=(Decimal(b),unit):
            if storage and left and re.match(r"\s*RAM\b",title[choice.end(5):],re.I):
                continue
            pair = {(Decimal(a),left_unit),(Decimal(b),unit)}
            if specs & pair and not pair <= specs:
                return False
    if extra := re.search(r"\b(?:expandable|expand(?:s|ed)?|supports?)\s+(?:up\s+)?to\b",title,re.I):
        base = title[:extra.start()]
        if not {s for s in specs if s[1] in {"gb","tb"}} <= {(Decimal(n),_spec_unit(u)) for n,u in _SPEC.findall(base)}:
            return False
    return True


def product_tokens(value):
    # Punctuation in a model number varies across publishers. Require the entire code.
    value = re.sub(r"\b(\d{1,3})\s*[x×]\s*(\d{1,3})\b", r"\1x\2", value, flags=re.I)
    value = re.sub(r"\bgrey\b", "gray", value, flags=re.I)
    value = _SPEC.sub(lambda m:m[1]+" "+_spec_unit(m[2]),value)
    text = re.sub(r"\b([a-z]{1,10})-(?=\d{2,}[a-z0-9]*\b)", r"\1", value, flags=re.I)
    return words(text)


COMPATIBILITY = re.compile(r"\s+(?:compatible\s+with|(?:designed|made|suitable|replacement|intended)\s+for|"
                           r"works?\s+with|fits?|for)\s+", re.I)
DOCUMENTATION = re.compile(
    r"\b(?:(?:user(?:'s)?|owner(?:'s)?|instruction|service|maintenance|installation|repair|operating)"
    r"[- ]+(?:guides?|manuals?|handbooks?)|quick[- ]start guides?|guides? (?:for|to)|e-?books?|"
    r"training courses?|pdf (?:downloads?|manuals?)|cheat sheets?|manual only)\b",re.I)
EXTRA_BUNDLE = re.compile(r"\b(?:combos?|bundles?)\b|\s+\+\s+[^·,|]{1,48}\bkits?\b",re.I)
PACKING_CUBE = re.compile(r"\bpacking\s+cubes?\b", re.I)
KEYBOARD_PART = re.compile(
    r"\b(?:key[ -]?caps?|switch(?:es| puller| tester| opener)|cables?|wrist rests?|palm rests?|"
    r"cleaning (?:brush|tools?|kits?)|pcbs?|shells?|pullers?|dust cloths?|fidgets?|clickers?|"
    r"stabili[sz]ers?|dampeners?|replacement keys?|key sets?|desk mats?|switch pads?|receivers?)\b", re.I)
_SPARE_TAIL = re.compile(
    r"\b(?:coaster|shoe[ -]?lace|insole|ear[ -]?pad|ear[ -]?cushion|charging dock|charging cradle|"
    r"protective film|screen guard|drill[ ,·:/-]+(?:bit|batter(?:y|ies)|blade)|saw blade|"
    r"printer[ ,·:/-]+(?:filament|bed|resin)|mug straw)s?\b",re.I)
_DEVICE_PART = re.compile(r"\b(?:tempered glass|screen guard|protective film|charging dock|charging cradle|"
                          r"battery door|battery pack|repair tool|dummy unit)s?\b",re.I)
_PLUG_TYPE = re.compile(r"\b(us|usa|au|eu|uk|cn)[ -]?plugs?\b",re.I)
_HUE = r"\b(?:red|yellow|orange|green|blue|purple|pink|black|white|gr[ea]y|brown|beige|teal|navy)\b"
_SUBJECT = (r"\s+(?:(?:tea|coffee|wine)(?!\s+(?:mugs?|cups?|glasses?|makers?|grinders?)\b)|"
            r"pepper|rice|sugar|chocolate|beans?|garlic|"
            r"onions?|juice|oil|gold|silver|light|ink|paint|switch(?:es)?)\b")
_COLOR = re.compile(_HUE+r"(?!\s*&|"+_SUBJECT+r")", re.I)
_COLOR_SUBJECT = re.compile(_HUE+_SUBJECT, re.I)


def storage_synonyms(query, title):
    """An organizer bag can be the product itself, or an accessory sold for it."""
    if not PACKING_CUBE.search(query):
        return False
    main = COMPATIBILITY.split(title, maxsplit=1)[0]
    return bool(PACKING_CUBE.search(main) and not re.search(
        r"\b(?:backpacks?|suitcases?|handbags?|tote bags?|vacuum bags?|zipper pulls?|inserts?|carrying cases?)\b", main, re.I))


def main_object_matches(query, title, wanted):
    """A mention of the target in a compatibility clause doesn't make it the item for sale."""
    main = COMPATIBILITY.split(title, maxsplit=1)[0]
    # A component sold separately can repeat the exact name of the whole
    # device. Leave explicitly requested components and identified models alone.
    primary = re.split(r"\s+(?:with|includes?|including|\+)\s+|\s*·\s*",main,maxsplit=1,flags=re.I)[0]
    if not MODEL_CODE.search(query) and not re.search(r"\b(?:modules?|units?|boards?|components?)\b",query,re.I):
        if re.search(r"\b(?:modules?|circuit boards?|pcbs?|components?)\b",primary,re.I):
            return False
        if re.fullmatch(r"\s*[a-z]+s?\s+unit\s*",primary,re.I) and len(wanted)==1:
            return False
    if main != title:
        query_main = COMPATIBILITY.split(PACK.sub(" ", query), maxsplit=1)[0]
        parts = [w for w in normalized(query_main).split() if w not in STOP_WORDS and w.isalpha()]
        # For "phone case for iPhone", the main object is the case; "towel for yoga mat" sells a towel.
        if parts and not words(parts[-1]) <= words(main) and not wanted <= words(main):
            return False
    only = re.search(r"(?:^|[,;:·(])\s*([\w -]{1,45}?)\s+only\b", title, re.I)
    if only and not words(only[1]).intersection(wanted) and not re.search(r"\bonly\b", query, re.I):
        return False
    return True


def same_subject(query, title, wanted):
    """Keep qualifiers attached to the item, rather than a secondary use or unrelated accessory."""
    query_words = re.findall(r"[a-z]{3,}", PACK.sub(" ",query).lower())
    main = re.split(r"\s+(?:with|includes?|including|plus|comes with)\s+",title,maxsplit=1,flags=re.I)[0]
    # Treat "green tea" as the product. A green box cannot establish that
    # identity. A separately selected color must also have a single price.
    if _COLOR_SUBJECT.search(query):
        phrases = {normalized(s) for s in _COLOR_SUBJECT.findall(title)}
        if any(normalized(s) not in phrases for s in _COLOR_SUBJECT.findall(query)):
            return False
    if _COLOR.search(query):
        def colors(label):
            label = COMPATIBILITY.split(label, maxsplit=1)[0]
            label = re.split(r"\s+(?:with|includes?|including|comes with)\s+",label,maxsplit=1,flags=re.I)[0]
            return {s.casefold().replace("grey","gray") for s in _COLOR.findall(label)}
        if colors(query) != colors(title):
            return False
    if _PLUG_TYPE.search(query):
        def plugs(value):
            return {p.lower().replace("usa","us") for p in _PLUG_TYPE.findall(value)}
        if (plugs(query)!=plugs(title)
                or re.search(r"\b(?:us|usa|au|eu|uk|cn)\s*/\s*(?:us|usa|au|eu|uk|cn)[ -]?plugs?\b",title,re.I)
                or re.search(r"\b(?:no|without|not)\s+(?:us|usa|au|eu|uk|cn)[ -]?plug\b",title,re.I)):
            return False
    for part in _SPARE_TAIL.finditer(main):
        # For "printer filament" the word "printer" is also in the query.
        if not words(part[0]) <= wanted and wanted <= product_tokens(main[:part.end()]):
            return False
    if (_DEVICE_PART.search(main) and not _DEVICE_PART.search(query) and
            (MODEL_CODE.search(query) or wanted & {"keyboard","earbud","phone","iphone","tablet","smartwatch"})):
        return False
    if (wanted & {"iphone","phone","smartphone","tablet"} and not wanted & {"lcd","screen","display"}
            and re.search(r"\b(?:lcd|screen|display)\s*(?:only|assembly|panel|repair)?\s*$",main,re.I)):
        return False
    if DOCUMENTATION.search(main) and not DOCUMENTATION.search(query) and not wanted.intersection(
            {"guide", "manual", "handbook", "book"}):
        return False
    # A kit or bundled variant can have a different lowest price than the standalone device.
    if (EXTRA_BUNDLE.search(title) and not wanted.intersection({"combo","bundle","kit","set"})
            and not re.search(r"\bwith\b|\s\+\s",query,re.I)):
        return False
    if main != title and not re.search(r"\b(?:with|including|plus)\b",query,re.I):
        required = wanted - {"kit","set","bundle"}
        if _PLUG_TYPE.search(query) and _PLUG_TYPE.search(title):
            required -= words(_PLUG_TYPE.search(query)[0])
        primary = product_tokens(main)
        if "iphone" in primary or "smartphone" in primary:
            primary.update(("phone","mobile"))
        if "phone" in primary:
            primary.add("mobile")
        if not required <= primary:
            return False
    # A secondary material, intended use or other item mentioned in the title
    # cannot by itself establish what the offer actually contains.
    if re.search(r"\b(?:style|shaped|inspired|lookalike|imitation)\b", title, re.I):
        literal = re.sub(r"\b\w+[- ](?:style|shaped|inspired|lookalike|imitation)\b", " ", title, flags=re.I)
        if not wanted <= product_tokens(literal) and wanted <= product_tokens(title):
            return False
    if len(query_words) >= 2 and not MODEL_CODE.search(query):
        # Require a compact product phrase in a long, keyword-stuffed title.
        # Allow a few intervening attributes, but not two unrelated clauses.
        # A connector size may appear at the very end of an otherwise
        # exact title. Numeric specifications have already been checked.
        tokens = normalized(_SPEC.sub(" ",main)).split()
        nearby = product_tokens(_SPEC.sub(" ",PACK.sub(" ",query)))
        if len(tokens) >= 12 and nearby and nearby <= words(main):
            width = len(query_words) + 3
            if not any(nearby <= words(" ".join(tokens[i:i+width])) for i in range(len(tokens)-width+1)):
                return False
        # A competing catalog noun before the requested phrase can indicate
        # a different article advertised for the same use.
        category = catalog_index()
        positions = [i for i,word in enumerate(tokens) if words(word) & wanted]
        if positions and len(tokens)>=10 and not wanted & {"case","cover"} and not storage_synonyms(query, title):
            other = [w for w in tokens[:positions[0]] if w in category
                     and category[w]["label"].lower() == w+"s" and len(w)>3]
            if other and (main.lower().count(other[0])>1
                          or any(len(w)>=5 and tokens.count(w)>1 for w in tokens[:positions[0]])):
                return False
    # "A/B" or "A-B" is a choice of variants. The starting price may be for
    # the other model or just a component. Keep those out of exact-model results.
    single_digit = re.findall(r"\b[a-z]{1,4}\d\b",query,re.I)
    for model in MODEL_CODE.findall(query)+single_digit:
        model = re.sub(r"^([a-z]{1,10})(?=\d)",r"\1-",model,flags=re.I)
        code = re.escape(model).replace(r"\-",r"[- ]?")
        # A different edition can have a different price even when its model
        # code is identical. Never drop modifiers just to get a cheaper hit.
        series = re.compile(r"(?<!\w)" + code + r"\b((?:[ (-]+(?:max|pro|plus|mini|ultra|lite|fe|se|v\d+)\b){0,2})", re.I)
        expected = series.search(query)
        if expected and (editions := series.findall(title)):
            if {normalized(version) for version in editions} != {normalized(expected[1])}:
                return False
        if (re.search(r"(?<!\w)" + code + r"(?:\s*/\s*(?!(?:US|USA|UK|EU|AU|CN)[ -]plug\b)[\da-z]+|-[a-z]\b|\s+or\s+[\w-]*\d)", title, re.I)
                or re.search(r"\b[\w-]*\d[\w-]*\s*/\s*" + code + r"\b", title, re.I)):
            return False
        if (re.search(r"\b" + code + r"\b", COMPATIBILITY.split(query, maxsplit=1)[0], re.I)
                and not re.search(r"\b" + code + r"\b", COMPATIBILITY.split(title, maxsplit=1)[0], re.I)):
            return False
    # Some sellers prefix a compatible device model to an installation tool.
    # The kit is for installing inserts, not the device bearing the model number.
    if (("kit" in wanted or MODEL_CODE.search(query)) and not wanted & {"nut", "insertion", "insert"}
            and re.search(r"\b(?:nuts?[- ]+(?:insert(?:ion)?|embedding|installation|pressing)|"
                          r"(?:embedded|hot[- ]melt|heat[- ]set)[- ]nuts?)[- ](?:kit|set|tools?|tips?|heads?)\b",title,re.I)):
        return False
    if "kit" in wanted and not re.search(r"\b(?:insert|accessory|conversion|repair|upgrade|mounting)\s+kit\b",query,re.I):
        if (re.search(r"\b(?:insert|accessory|conversion|upgrade|mounting)\s+kit\b",title,re.I)
                or "nut" not in wanted and re.search(r"\b(?:heat|threaded|insert)[- ]nuts?\s+kit\b",title,re.I)
                or "insert" not in wanted and re.search(r"\b(?:heat[- ]set|threaded) inserts?\b",title,re.I)):
            return False
    # Examples include a kettle filter, a mat towel and a replacement phone stand.
    for tail in COMPONENT_TAIL.finditer(COMPATIBILITY.split(main,maxsplit=1)[0]):
        if tail[0].strip().lower().rstrip('s') == 'organizer' and storage_synonyms(query, title):
            continue
        if wanted <= product_tokens(main[:tail.start()]) and not words(tail[0]) <= wanted:
            return False
    if len(query_words) > 1 and query_words[-1] not in {"set","kit","pack","bundle","pro","max"}:
        head = query_words[-1]
        noun = re.escape(head[:-1] if head.endswith("s") else head)
        first = re.search(r"\b" + noun + r"s?\b",main,re.I)
        if first:
            before = words(main[:first.start()])
            # Ignore promotional keyword tails for other applications. A one-word
            # head such as "case for …" can legitimately precede its device.
            tail = main[first.end():]
            if (before - STOP_WORDS and not (wanted - words(head)) & before
                    and (re.search(r"\b(?:for|also|use|and|or)\b|[;,]", tail, re.I)
                         or not (wanted - words(head)) & words(" ".join(tail.split()[:2])))
                    and not wanted.intersection({"phone","mobile","case","cover"})):
                return False
    return True


def _selected_kit(query, title):
    """Match an exact selected submodel bundled with tools, preserving the original display title."""
    models = MODEL_CODE.findall(query)
    if len(models) != 1 or not re.search(r"\bkit\b", query, re.I):
        return title
    # Sellers sometimes enumerate the kit contents instead of naming it a kit.
    core, *parts = re.split(r"\s+with\s+", title, maxsplit=1, flags=re.I)
    if (parts and re.search(r"\b"+re.escape(models[0])+r"\b",core,re.I)
            and not re.search(r"\b(?:for|replacement|only|tips?|bits?|nuts?|parts?|adapter|kit|accessories)\b",core,re.I)
            and re.search(r"\b(?:iron|drill|camera|meter|driver|analyzer|scope|recorder)\b",core,re.I)
            and re.fullmatch(r"(?:[\w-]+ ){0,3}cable (?:&|and|\+) (?:storage |carrying )?(?:bag|case)",parts[0],re.I)):
        return core + " kit with " + parts[0]
    base, separator, option = title.partition(" · ")
    if (not separator
            or not re.search(r"\b\d+\s+(?:tips?|bits?|blades?) with (?:bag|case|toolbox)\b", option, re.I)
            or re.search(r"\b(?:for|replacement|tips?|bits?|blades?|adapters?|nuts?|parts?)\b", base, re.I)):
        return title
    if not re.fullmatch(r".+\d[a-z]", models[0], re.I):
        return title
    model = models[0]
    if ([code.lower() for code in MODEL_CODE.findall(option)] != [model.lower()]
            or re.search(r"\b" + re.escape(model) + r"\s*[/\-]", option, re.I)):
        return title
    family = re.compile(r"\b" + re.escape(model[:-1]) + r"\b", re.I)
    if not family.search(base):
        return title
    main, *extras = re.split(r"\s+with\s+", family.sub(model, base), maxsplit=1, flags=re.I)
    return main + " kit with " + " ".join([*extras, option])


def matches(query, title, row=None):
    if row and row.get("url") and any(c.isdigit() for c in query):
        from domestic_checkout_records import catalog_label
        query = catalog_label(query, row["url"], title)
    if option_conflict(query, title, (row or {}).get("selectedOption")) or different_item(query, title):
        return False
    if uncertain_new_condition(title,(row or {}).get("seller")) and not uncertain_new_condition(query):
        return False
    if (gtin := sku_key(query)):
        return gtin == sku_key((row or {}).get("gtin") or "")
    if re.search(r"\b(?:usb[ -]?(?:type[ -]?)?c|type[ -]?c)\b",query,re.I):
        query, title = connector_terms(query), connector_terms(title)
    query,title=numeric_pack_label(query),numeric_pack_label(title)
    # Preserve an edition suffix before punctuation normalization drops it.
    query = re.sub(r"\b([a-z]+-?\d+)\+(?!\w)",r"\1 plus",query,flags=re.I)
    title = re.sub(r"\b([a-z]+-?\d+)\+(?!\w)",r"\1 plus",title,flags=re.I)
    title = _selected_kit(query, title)
    if any(c.isdigit() for c in query) and not _specifications_match(query,title):
        return False
    wanted = product_tokens(PACK.sub(" ", query))
    if ("keyboard" in wanted or ("keyboard" in words(title) and MODEL_CODE.search(query))) and not KEYBOARD_PART.search(query):
        primary = re.split(r"\s+(?:with|includes?|including|\+)\s+",title,maxsplit=1,flags=re.I)[0]
        if KEYBOARD_PART.search(primary):
            # A keyboard can advertise its installed keycaps or switches. Require evidence
            # of the complete device before accepting either of those as specifications.
            part = KEYBOARD_PART.search(primary)
            if (not re.fullmatch(r"key[ -]?caps?|switches",part[0],re.I)
                    or not re.search(r"\bkeyboard\b",primary[:part.start()],re.I)
                    or not re.search(r"\b(?:wired|wireless|bluetooth|usb|tri[- ]mode|(?:[456789]\d|10\d)[- ]?keys?)\b",
                                     primary[:part.start()],re.I)
                    or re.search(r"\b(?:only|replacement|profile|switch puller|tester|set of)\b",primary,re.I)):
                return False
        if re.search(r"\b(?:keyboard switch|keyboard kit|keyboard parts|key switch)\b",primary,re.I) and "kit" not in wanted:
            return False
    if re.search(r"\bkeyboards?\b",query,re.I) and not re.search(r"\b(?:bare[ -]?bones?|kit|cases?|keycaps?|switches|parts?)\b",query,re.I):
        if re.search(r"\b(?:bare[ -]?bones?|without switches|keycaps? only|case only|switches only)\b",title,re.I):
            return False
        # A parenthesized enclosure color on a selected keyboard is not a separate keyboard case.
        if re.search(r"\bkeyboard\s*·",title,re.I):
            title = re.sub(r"\((?:smoky |matte |glossy )?(?:black|white|blue|red|pink|green|grey|gray|silver) case\)$",
                           "",title,flags=re.I)
    listed = product_tokens(title)
    if ("kit" in wanted and "set" in listed and MODEL_CODE.search(query) and
            not re.search(r"\b(?:tips?|bits?|heads?|parts?|accessories|tools? only)\s+set\b", title, re.I)):
        listed.add("kit")
    if "iphone" in listed or "smartphone" in listed:
        listed.update(("phone", "mobile"))
    if "phone" in listed:
        listed.add("mobile")
    # Keep numbered revisions separate for the items and for accessories sold for them.
    # Use the queried series, not a list of device brands. Ignore dimensions and counts.
    label = PACK.sub(" ",query)
    for series in re.finditer(r"\b([a-z]{3,})\s+(\d{1,4})\b", label, re.I):
        if series[1].casefold() in STOP_WORDS or re.match(
                r"\s*(?:oz|ml|mm|inch|cm|kg|gb|tb|lb|ft|inches|watt|liter|metre)s?\b",label[series.end():],re.I):
            continue
        fit = re.compile(r"\b" + re.escape(series[1]) + r"\s*" + series[2] +
                         r"\b((?:[ (-]+(?:pro|max|mini|plus|ultra|lite|se|fe)\b){0,2})", re.I)
        if (expected := fit.search(query)) and (variants := fit.findall(title)):
            if {normalized(v) for v in variants} != {normalized(expected[1])}:
                return False
            if re.search(fit.pattern+r"\s*(?:/|\bor\b)\s*(?:pro|max|mini|plus|ultra|lite|se|fe|\d{1,4})\b",title,re.I):
                return False
    if not wanted or not wanted <= listed:
        return False
    if not main_object_matches(query, title, wanted) or not same_subject(query, title, wanted):
        return False
    requested_pack = pack_size(query, query=query)
    main_title = re.split(r"\s+(?:with|includes?|including|\+)\s+", title, maxsplit=1, flags=re.I)[0]
    if requested_pack and pack_size(title, (row or {}).get("quantity"), query) != requested_pack:
        return False
    if requested_pack and count_basis(query, requested_pack) != count_basis(title, requested_pack) and PACK.search(title):
        return False
    main_words = words(main_title)
    # A holder/case for the requested object is a different purchase.
    requested_objects = wanted | ({"case", "cover"} if wanted.intersection({"case", "cover"}) else set())
    if storage_synonyms(query, title):
        requested_objects.update({"bag", "pouch", "container"})
    # A descriptor placed before the actual requested noun is allowed, but a
    # separate item sold to hold it still fails the compatibility check.
    if "case" in wanted and re.search(r"\bbag\s+\w+\s+case\b",main_title,re.I):
        requested_objects.add("bag")
    if any(words(accessory) <= main_words and not words(accessory) <= requested_objects for accessory in ACCESSORIES):
        return False
    if (re.search(r"\b(?:renewed|reconditioned|second[ -]?hand|like new|used condition|gently used)\b|"
                  r"^(?:used|preloved)\b|\bused\s*$",title,re.I)
            and not re.search(r"\b(?:renewed|reconditioned|second[ -]?hand|used|preloved)\b",query,re.I)):
        return False
    return not re.search(r"\b(?:for parts|parts only|digital download|empty packaging|open[ -]box|pre[ -]owned|refurbished|"
                         r"box only|packaging only|not included|sold out|out of stock|imperfect|factory seconds?|"
                         r"scratch and dent|as[- ]is|blemished|damaged(?!\s+(?:hair|skin|nails?))|for repair only|display model)\b", title, re.I)


def money(value, precision=".01"):
    return float(value.quantize(Decimal(precision), rounding=ROUND_HALF_UP))


def listings(query, raw, checked):
    distinct = {}
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if len(title)>600:
            continue
        url = item.get("url")
        category = item.get("categoryEvidence")
        if category and not matches(query,title,item) and matches(query,category["category"]):
            title = category["category"] + " · " + title
        if not safe_url(url) or not url.startswith("https://") or not matches(query, title, item):
            continue
        try:
            price = Decimal(str(item.get("price")))
        except InvalidOperation:
            continue
        if not price.is_finite() or not 0 < price <= 10**9 or item.get("currency", "USD") != "USD":
            continue
        quantity = pack_size(title, item.get("quantity"), query)
        basis = count_basis(title, quantity)
        image = item.get("image")
        row = {"title": title, "url": url, "price": money(price), "checkedAt": item.get("checkedAt") or checked,
               "packQuantity": quantity, "countBasis":basis,
               "unitPrice": money(price / quantity, ".0001") if quantity and basis != "component" else None,
               "imageUrl": image if safe_url(image) and image.startswith("https://") else None,
               **{key: item[key] for key in ("rating", "recentSales", "recentSalesPeriod", "seller", "gtin", "brand", "mpn", "condition", "usedPrice",
                    "sourceMethod", "priceBasis", "expiresAt", "sku", "shopId", "quantitySource", "recordLocator","categoryEvidence",
                    "bundleKey", "color", "capacity", "size", "style", "material", "fit", "region", "mount", "edition",
                    "modelYear", "sizeSystem", "sizeAudience", "width", "selectedOption")
                  if item.get(key) is not None}}
        if row["price"]<=0:
            continue
        shipping = item.get("shippingEstimate")
        if (type(shipping) in (int,float) and 0 <= shipping <= 10**7 and
                re.fullmatch(r"\d{5}", str(item.get("shippingPostalCode"))) and item.get("shippingLocator")):
            row.update(shippingEstimate=shipping, shippingPostalCode=item["shippingPostalCode"],
                       shippingService=item.get("shippingService"), shippingLocator=item["shippingLocator"],
                       priceWithShipping=money(price + Decimal(str(shipping))))
        key = item.get("listingId") or url
        if key not in distinct or row["price"] < distinct[key]["price"]:
            distinct[key] = row
    return sorted(distinct.values(), key=lambda r: (r["price"], r["title"], r["url"]))


def comparable(a, b):
    """A shared search term alone cannot establish the same sellable package."""
    if a.get("comparisonOnly") or b.get("comparisonOnly"):
        return False
    if a.get("packQuantity") != b.get("packQuantity") or a.get("countBasis") != b.get("countBasis"):
        return False
    if (a.get("condition") or "new").casefold() != (b.get("condition") or "new").casefold():
        return False
    code = sku_key(a.get("gtin") or "")
    for field in ("brand", "mpn"):
        if a.get(field) and b.get(field) and normalized(a[field]) != normalized(b[field]):
            return False
    if code or sku_key(b.get("gtin") or ""):
        return bool(code and code == sku_key(b.get("gtin") or ""))
    identity = normalized(a["title"])
    if identity != normalized(b["title"]) or not a.get("packQuantity"):
        return False
    # Pack counts and specifications such as 30pc, 12oz, 5000mAh, 4K and USB3 are not model IDs.
    label = normalized(PACK.sub(" ", a["title"]))
    label = re.sub(r"\b(?:usb|hdmi|wifi|ip|rgb|smd|[a-d])\d+\w*\b", "", label)
    model = bool(re.search(r"\b[a-z]+\d+[a-z0-9]*\b", label))
    return model or bool(a.get("brand") and normalized(a["brand"]) == normalized(b.get("brand")))


def source_url(source, query):
    if source == "aliexpress":
        return aliexpress_offers.search_url(query, "CN_US")
    from competitor_price_search import competitor_search_url
    return competitor_search_url(source, query)


def _store_price(url, variant_id, cents, policy, fetch, evidence):
    """Compare prices only within a known currency and a single seller variant."""
    def product(link):
        return json.loads(fetch(link.partition("?")[0].rstrip("/") + ".js", json_data=True,
                                json_media_types=("application/javascript","text/javascript")))

    doc = product(url)
    check = merchant_check(doc, variant_id, cents)
    if check["orderabilityIssue"] or check["sellerAmount"] is None or check["reasonCode"] == "currency-conflict":
        evidence["retailCheckReason"] = check["reasonCode"]
        return check["issue"] or "unconfirmed"
    # Product.js uses the visitor's presentment currency. The HTML belonging
    # to this exact seller URL can identify it without touching a checkout.
    page = fetch(url)
    check = merchant_check(doc, variant_id, cents, storefront_currency=storefront_currency_html(page))
    if check["reasonCode"] == "currency-differs":
        evidence.update(sellerCurrency=check["sellerCurrency"], sellerAmount=check["sellerAmount"],
                        retailCheckReason="Seller shows " + check["sellerCurrency"] + ". The USD catalog price is unconfirmed.")
        us_url = us_storefront_url(url, page)
        if not us_url or not policy.allows(us_url) or not policy.allows(us_url.partition("?")[0]+".js"):
            return "currency-mismatch"
        # No inferred exchange rate or URL. Retain the foreign observation
        # if the seller does not publish a comparable American price.
        try:
            if storefront_currency_html(fetch(us_url)) != "USD":
                return "currency-mismatch"
            local = product(us_url)
        except (SourceError, OSError, ValueError, RecursionError, http.client.HTTPException):
            return "currency-mismatch"
        if not same_seller_variant(doc, local, variant_id):
            return "variant-unconfirmed"
        check = merchant_check(local, variant_id, cents, storefront_currency="USD")
        evidence.update(sellerUrl=us_url)
    evidence.update(sellerCurrency=check["sellerCurrency"], sellerAmount=check["sellerAmount"])
    if check["issue"] and (check["reasonCode"] != "amount-differs" or check["orderabilityIssue"]):
        evidence.update(retailCheckReason=check["reasonCode"], priceConflict=check["priceConflict"])
        return check["issue"]
    if check["sellerCurrency"] != "USD":
        evidence["retailCheckReason"] = "The seller's currency could not be verified."
        return "unconfirmed"
    evidence["retailCheckReason"] = "The seller confirmed the selected variant and USD price."
    if check["reasonCode"] == "amount-differs":
        evidence.update(priceBasis="seller-variant-ask", catalogPrice=money(Decimal(cents)/100),
                        retailCheckReason="The seller's current USD price supersedes the catalog amount.")
    return "responded"


def retail_link_status(url, deadline, price=None, *, evidence=None):
    """Observe a public product URL without following redirects or opening checkout."""
    from sources import SourceHTTPError, read_public
    from site_crawl import BOT, Robots, pace
    from competitor_price_search import _direct_listing

    if not _direct_listing(url) or time.monotonic() >= deadline:
        return "unconfirmed"
    origin = "https://" + urlsplit(url).netloc
    agent = "Agent/" + BOT.upper()
    try:
        pace(origin, .4, deadline)
        _, text = read_public(origin+"/robots.txt", redirects=0, until=deadline, limit=200_000, user_agent=agent)
        if not re.search(r"^\s*User-agent\s*:", text, re.I|re.M):
            return "unconfirmed"
        policy = Robots(text)
        if not policy.allows(url):
            if evidence is not None:
                evidence["retailCheckReason"] = "The seller's crawl policy restricts this listing."
            return "blocked"
        def fetch(link, **kwargs):
            pace(origin, max(.4, policy.delay), deadline)
            return read_public(link, redirects=0, until=deadline, user_agent=agent, **kwargs)[1]
        if price is not None and (variant_id := storefront_variant(url)):
            record_url=origin+urlsplit(url).path.rstrip("/")+".js"
            if not policy.allows(record_url):
                if evidence is not None:
                    evidence["retailCheckReason"] = "The seller's crawl policy restricts variant records."
                return "blocked"
            return _store_price(url, variant_id, round(price*100), policy, fetch,
                                evidence if evidence is not None else {})
        try:
            code = fetch(url, head_only=True)
        except SourceHTTPError as error:
            code = error.status
        if code in (404,410):
            return "dead"
        if code in (401,403,429,451):
            return "blocked"
        return "responded" if code == 200 else "unconfirmed"
    except SourceHTTPError as error:
        if evidence is not None:
            evidence["retailCheckReason"] = f"Seller check returned HTTP {error.status}."
        return "blocked" if error.status in (401,403,429,451) else "unconfirmed"
    except (SourceError, OSError, ValueError, RecursionError, http.client.HTTPException):
        return "unconfirmed"


def check_retail_leaders(rows, deadline):
    """Check the item, shipping leader and one other seller under a shared time limit."""
    deals = [r for r in rows if r.get("priceBasis") == "deal-reference"]
    if deals:
        regular = check_retail_leaders([r for r in rows if r.get("priceBasis") != "deal-reference"], deadline)
        ads = [dict(r, comparisonOnly=True, retailLinkStatus="unconfirmed",
                    retailCheckReason="Deal listing. Check eligibility and the final price at the destination store.")
               for r in deals]
        return sorted([*regular,*ads],key=lambda r:(r["price"],r["url"]))
    if not rows or deadline-time.monotonic() < .8:
        return rows
    deadline = min(deadline, time.monotonic()+6)
    quoted = [row for row in rows if row.get("priceWithShipping") is not None]
    first = min(quoted,key=lambda row:row["priceWithShipping"]) if quoted else rows[0]
    sellers = {}
    for row in (rows[0], first, *rows):
        sellers.setdefault(urlsplit(row["url"]).hostname, row)
        if len(sellers) >= 3:
            break
    tasks, details = {}, {}
    for row in sellers.values():
        url=row["url"]
        params={"price":row["price"],"evidence":details.setdefault(url,{})} if storefront_variant(url) else {}
        tasks[url]=LINK_POOL.submit(retail_link_status,url,deadline,**params)
    statuses = {}
    for url,task in tasks.items():
        try:
            statuses[url] = task.result(timeout=max(0, deadline-time.monotonic()))
        except FutureTimeout:
            task.cancel()
            details.pop(url, None)
            statuses[url] = "unconfirmed"
    checked = now()
    # Only one URL per host was probed. Another unchecked offer on an
    # inaccessible host must not silently replace its failed price leader.
    inaccessible = {urlsplit(url).hostname for url, status in statuses.items()
                    if status in {"blocked", "unconfirmed"}}
    for row in rows:
        if urlsplit(row["url"]).hostname in inaccessible:
            statuses.setdefault(row["url"], "unconfirmed")
    checked_rows = []
    for row in rows:
        url = row["url"]
        status = statuses.get(url)
        if status == "dead":
            continue
        if status:
            row = {**row, **details.get(url, {}), "retailLinkStatus":status, "linkCheckedAt":checked}
            if status == "responded" and row.get("sellerUrl"):
                row.update(catalogUrl=url, url=row["sellerUrl"])
            if status == "responded" and row.get("priceBasis") == "seller-variant-ask":
                # A shipping threshold, service or discount can depend on the
                # old item total. Recompute per-unit figures but never reuse freight.
                row.update(price=row["sellerAmount"], checkedAt=checked)
                for key in ("shippingEstimate","shippingPostalCode","shippingLocator","shippingService","priceWithShipping"):
                    row.pop(key, None)
                if row.get("packQuantity") and row.get("countBasis") != "component":
                    row["unitPrice"] = money(Decimal(str(row["price"])) / row["packQuantity"], ".0001")
        checked_rows.append(row)
    return sorted(checked_rows, key=lambda r:(r["price"],r["url"]))


def fetch_source(source, query, postal_code="97201"):
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        raw = {"status": "blocked", "reason": "Live price lookups are disabled in offline mode."}
    elif source == "aliexpress":
        from affiliate_price_search import search_aliexpress
        raw = search_aliexpress(query, timeout=TIMEOUT)
    else:
        from competitor_price_search import search_competitor, lower_catalog_prices
        options = {"postal_code": postal_code} if source == "shopify" and postal_code != "97201" else {}
        deadline = time.monotonic()+TIMEOUT
        raw = search_competitor(source, query, timeout=TIMEOUT, **options)
        if source == "shopify":
            raw = lower_catalog_prices(raw, query, postal_code, deadline-.35)
    checked = raw.get("checkedAt") or now()
    rows = listings(query, raw.get("rows", []), checked)
    status, reason = raw["status"], raw.get("reason", "")
    if source == "aliexpress" and status == "key missing":
        reason = "The AliExpress Affiliate price connection is not active."
    if status == "results" and not rows:
        status, reason = "no match", "No returned USD listing matched the product and requested pack."
    meta = {}
    if source == "shopify" and raw.get("source") == source:
        meta["_checkRetail"]=True
    if raw.get("catalogScope") == "US-market":
        meta["catalogScope"] = "US-market"
    if raw.get("partial") or reason.startswith("Partial sample"):
        meta["partial"] = True
    if source == "aliexpress" and not rows and os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"1","yes","true"}:
        from affiliate_export import search_export
        if exported := search_export(query):
            backup = listings(query, exported["rows"], exported["checkedAt"])
            if backup:
                meta = {"feed":"export", "apiStatus":status, "apiCheckedAt":checked, "expiresAt":exported.get("expiresAt")}
                rows, checked, status = backup, exported["checkedAt"], "results"
                reason = "Published promotional prices from a dated US Ad Center export. Eligibility can vary at checkout."
    return {"name": NAMES[source], "status": status, "reason": reason, "listings": rows,
            "searchUrl": raw.get("searchUrl") or source_url(source, query), "checkedAt": checked, "cached": False, **meta}


def source_result(source, query, refresh, postal_code="97201"):
    if source != "aliexpress":
        return fetch_source(source, query, postal_code)
    key = query.casefold()
    with LOCK:
        if refresh:
            SUPPLIER_CACHE.pop(key, None)
        elif (hit := SUPPLIER_CACHE.get(key)) and time.monotonic() < hit[0]:
            return {**hit[1], "cached": True}
        pending = ACTIVE_SUPPLIER.get(key) if not refresh else None
        if pending is None:
            request = Future()
            ACTIVE_SUPPLIER[key] = request
    if pending is not None:
        return pending.result(timeout=TIMEOUT)
    try:
        result = fetch_source(source, query)
        with LOCK:
            # A slower earlier request must never overwrite an explicit refresh.
            if (ACTIVE_SUPPLIER.get(key) is request and result["status"] == "results"
                    and not result.get("partial") and result.get("feed") != "export"):
                SUPPLIER_CACHE[key] = (time.monotonic() + 600, result)
                SUPPLIER_CACHE.move_to_end(key)
                if len(SUPPLIER_CACHE) > 128:
                    SUPPLIER_CACHE.popitem(last=False)
        request.set_result(result)
        return result
    except Exception as error:
        request.set_exception(error)
        raise
    finally:
        with LOCK:
            if ACTIVE_SUPPLIER.get(key) is request:
                ACTIVE_SUPPLIER.pop(key)


def seller_key(row):
    seller = normalized(row.get("seller"))
    return seller or (urlsplit(row["url"]).hostname or "").removeprefix("www.")


def competitor_summary(source, supplier):
    # Keep the source's evidence gap separate from all price and margin calculations.
    rows = [row for row in source["listings"] if row.get("retailLinkStatus") in (None,"responded")]
    excluded = len(source["listings"])-len(rows)
    if excluded:
        reason = ("Some catalog offers could not be confirmed against the store variant, availability or amount."
                  if rows else "The store checks could not confirm any returned offer. Check the selected variant directly.")
        source = {**source,"status":source["status"] if rows else "no match","reason":reason,
                  "partial":True,"excludedCount":excluded}
        # An access restriction does not erase the catalog observation. Never
        # restore it to the ranked rows or carry shipping into the reference.
        if source["name"] == "Shopify":
            references = [{**{key:r[key] for key in ("title","url","price","seller","checkedAt","retailLinkStatus",
                                                      "sellerAmount","sellerCurrency","retailCheckReason","linkCheckedAt",
                                                      "packQuantity","countBasis","unitPrice","selectedOption","condition")
                               if key in r}, "comparisonOnly":True,
                           "priceBasis":"deal-reference" if r.get("priceBasis")=="deal-reference" else "catalog-listed-ask"}
                          for r in source["listings"] if r.get("retailLinkStatus") in {"blocked","unconfirmed","currency-mismatch"}
                          and not r.get("priceConflict") and storefront_variant(r["url"])]
            if references:
                source["catalogReferences"] = references
    if source["name"] == "Shopify" and any(r.get("comparisonOnly") for r in rows):
        note = "Some asking prices are catalog only. Confirm the option, currency and availability with the store."
        source = {**source, "partial":True, "reason":" ".join(filter(None, (source.get("reason"), note)))}
    if supplier is None:
        rows = [dict(row, supplierSearchUrl=retail_supplier_search(row)) for row in rows]
    prices = [Decimal(str(row["price"])) for row in rows]
    similar = [Decimal(str(row["price"])) for row in rows if supplier and comparable(supplier, row)]
    matched_median = median(similar) if similar else None
    return {**source, "listings": rows, "count": len(prices),
            "sellerCount":len({seller_key(row) for row in rows if row.get("seller") or source["name"]=="Shopify"}),
            "lowest": money(min(prices)) if prices else None,
            "median": money(median(prices)) if prices else None, "gapCount": len(similar),
            "priceGapMedian": money(matched_median) if similar else None,
            "priceGap": money(matched_median - Decimal(str(supplier["price"]))) if similar else None,
            "priceGapBasis": (("Matched listing median minus the lowest documented manufacturer price on AliExpress"
                               if supplier.get("manufacturerEvidence") else
                               "Matched listing median minus the lowest AliExpress marketplace price") if similar else "")}


def market_analysis(supplier, competitors, postal_code, default_destination):
    """Rank each price basis independently. Unknown shipping never wins a delivered comparison."""
    offers = supplier["listings"]
    sample = [(source["name"], row) for source in competitors if source["status"] == "results"
              for row in source["listings"]]
    quoted = [(market, row) for market, row in sample if postal_code and
              row.get("shippingPostalCode") == postal_code and row.get("priceWithShipping") is not None]
    comparable_count = sum(source["gapCount"] for source in competitors)
    # The question "what was advertised?" includes blocked stores. The
    # answer is display-only and must never feed quote, freight or margin math.
    advertised = [(source["name"], row) for source in competitors
                  for row in [*source["listings"], *source.get("catalogReferences", [])]
                  if row.get("currency", "USD") == "USD" and row.get("price", 0) > 0
                  and not row.get("priceConflict") and not row.get("disputed")
                  and row.get("retailLinkStatus") in (None,"responded","blocked","unconfirmed","currency-mismatch")]
    confirmed = [(name, row) for name, row in advertised
                 if row.get("retailLinkStatus") == "responded" and not row.get("comparisonOnly")
                 and row.get("sellerCurrency") == "USD" and row.get("sellerAmount") == row["price"]]
    def cheapest(pairs, key):
        if not pairs:
            return None
        market, row = min(pairs, key=lambda pair:(pair[1][key],pair[1]["price"],pair[1]["url"]))
        return {"marketplace":market, **row}
    return {
        "supplierOfferCount":supplier.get("matchedCount",len(offers)),
        "competitorOfferCount":len(sample), "quotedOfferCount":len(quoted),
        "postalCode":postal_code, "defaultDestination":default_destination,
        "comparableCount":comparable_count,
        "lowestAdvertised":cheapest(advertised,"price"),
        "lowestAdvertisedPerPiece":cheapest([(market,row) for market,row in advertised
                                              if row.get("countBasis")=="piece" and row.get("unitPrice")], "unitPrice"),
        "lowestConfirmedItem":cheapest(confirmed,"price"),
        "lowestItem":cheapest(sample,"price"),
        "lowestWithShipping":cheapest(quoted,"priceWithShipping"),
        "lowestPerPiece":cheapest([(market,row) for market,row in sample if row.get("countBasis")=="piece"
                                    and row.get("unitPrice")], "unitPrice"),
    }


def retail_supplier_search(offer):
    """Give the buyer a storefront search for the retailer's public product identity."""
    title = str(offer.get("title") or "").strip()
    brand = str(offer.get("brand") or "").strip()
    if brand and not words(brand) <= words(title):
        title = f"{brand} {title}"
    if any(marker in title for marker in ("@", "://", "\n", "\r")):
        return None
    title = re.sub(r'(?<=\d)["″]', " inch ", title)
    tokens = re.sub(r"[,·:;|]+", " ", title).split()[:11]
    while tokens and len(" ".join(tokens)) > 85:
        tokens.pop()
    phrase = " ".join(tokens)
    return aliexpress_offers.search_url(phrase, "CN_US") if catalog_phrase(phrase) else None


def fallback_links(query, refresh):
    from affiliate_export import recent_links
    if links := recent_links(query):
        return links
    return aliexpress_offers.indexed_item_leads(query, refresh)[:5]


def check_supplier_rows(rows, refresh, deadline):
    urls = list(dict.fromkeys(r["url"] for r in rows if r.get("url")))[:8]
    checks = aliexpress_offers.check_item_links(
        urls, refresh=refresh, timeout=min(3, max(0, deadline-time.monotonic())))
    # Several listings on the same host can exhaust the first paced batch.
    # Only revisit skipped URLs. Never retry a denial, redirect or HTTP error.
    pending = [url for url, row in checks.items() if row.get("linkStatus") == "unconfirmed" and row.get("linkSkipped")
               and not row.get("linkCheckedAt") and not row.get("linkHttpStatus")]
    left = deadline-time.monotonic()
    if pending and left >= 1.0:
        try:
            checks.update(aliexpress_offers.check_item_links(pending, timeout=min(3, left-.1)))
        except (SourceError, OSError, ValueError, http.client.HTTPException):
            pass  # Keep the first observations when the follow-up times out.
    return checks


def maker_record(offer, records):
    """Require an exact manufacturer-seller link. Titles and store names are not identifiers."""
    item = aliexpress_offers.item_url(offer["url"])
    if not item:
        return None
    matching = []
    for ref in records:
        if (ref.get("countryOfOrigin") != "CN" or ref.get("manufacturerAddressCountry") != "CN"
                or aliexpress_offers.item_url(ref["url"]) != item):
            continue
        if "?" in ref["url"] and offer["url"]!=ref["url"]:
            continue
        shops, shop = ref.get("shopIds", []), offer.get("shopId")
        if shops and shop and shop not in shops:
            return None
        if not ref.get("sellerDeclared") and not (shop and shop in shops):
            continue
        if ref.get("packQuantity") and offer.get("packQuantity")!=ref["packQuantity"]:
            continue
        matching.append(ref)
    if len({r["manufacturer"].casefold() for r in matching}) != 1:
        return None
    return matching[0]


def apply_supplier_checks(source, checks, records):
    from ali_store_country import lookup
    # Work with copies. The cached API records are shared across independent searches.
    def available(row):
        return checks.get(row["url"],{}).get("linkStatus") not in {"invalid","dead"}
    candidates = []
    for row in source["listings"]:
        if not available(row):
            continue
        location = lookup(row, records)
        candidates.append({**row,"storeLocation":location} if location else row)
    links = [row for row in source["links"] if available(row)]
    evidence = []
    for row in candidates:
        if checks.get(row["url"],{}).get("linkStatus")!="responded":
            continue
        if ref := maker_record(row,records):
            evidence.append({**row,"manufacturerEvidence":ref})
    # Keep normal asking prices for comparison without promoting any as maker prices.
    source.update(listings=candidates[:5], chinaListings=[r for r in candidates if r.get("storeLocation")][:5],
                  matchedCount=len(candidates), links=links,
                  linkChecks=checks, manufacturerListings=evidence[:5],
                  manufacturerSearch=True, manufacturerCount=len(evidence))
    if source["status"]=="results" and not candidates:
        source.update(status="no match",reason="The returned item links were invalid or no longer available.")


def completed_source(source, task, query, deadline):
    try:
        return task.result(timeout=max(0, deadline - time.monotonic()))
    except FutureTimeout:
        task.cancel()
        reason = "The source exceeded the lookup time limit."
    except Exception:
        reason = "The source could not complete this lookup."
    return {"name": NAMES[source], "status": "error", "reason": reason, "checkedAt": now(),
            "searchUrl": source_url(source, query), "listings": [], "cached": False}


_FACTORY_SLOTS = threading.BoundedSemaphore(2)
_FACTORY_PENDING = {}


def factory_alternatives(query, *, quantity=None, destination=None, refresh=False):
    """Expand a completed marketplace lookup without sending commercial terms to a search provider."""
    from factory_delivery import destination_zip
    from manufacturer_search import search_alternatives

    name = safe_name(query)
    if not name or re.search(r"[$%@]|\b(?:margin|budget|delivered limit|cheapest|please|zip code|find me)\b", name, re.I):
        raise ValueError("Use the product name alone for manufacturer comparisons.")
    # A background factory pass should never occupy the slots reserved for
    # new product requests. Share only the identical public supplier query.
    postal = destination_zip(destination)
    key = name.casefold(), quantity or 1, postal, refresh
    from chat_history import Problem
    with LOCK:
        pending = _FACTORY_PENDING.get(key)
        if pending is None:
            if not _FACTORY_SLOTS.acquire(blocking=False):
                raise Problem(429, "Manufacturer searches are busy. Retry in a moment.", retry_after=3)
            request = Future()
            _FACTORY_PENDING[key] = request
    if pending is not None:
        try:
            return pending.result(timeout=15)
        except FutureTimeout as exc:
            raise Problem(429, "Manufacturer search is still running.", retry_after=2) from exc
    try:
        term, _ = english_query(name)
        extra = search_alternatives(term, quantity=quantity or 1, postal_code=postal, refresh=refresh)
        if extra.get("marketCatalog"):
            # Apply the same seller identity and price-tier checks as the
            # primary lookup, without re-querying retail marketplaces.
            from factory_markets import finish
            extra = finish(term, extra, [], {}, quantity or 1, time.monotonic())
            extra.pop("marketChecks", None)
        request.set_result(extra)
        return extra
    except Exception as exc:
        request.set_exception(exc)
        raise
    finally:
        with LOCK:
            _FACTORY_PENDING.pop(key, None)
            _FACTORY_SLOTS.release()


def _schedule_recheck(output):
    """Unattended active views re-read the sources, including searches with no live quote."""
    from site_products import boundary
    supplier=output["supplier"]
    clock=boundary(now())
    # Handle observations which expired while the rest of the search was running.
    current=[]
    previous=supplier.get("lastObservedOffers",[])[:]
    for row in supplier.get("storefrontOffers",()):
        end=boundary(row.get("expiresAt"))
        if end and end>clock:
            current.append(row)
        elif end and end>clock-timedelta(hours=23):
            previous.append(row)
    if "storefrontOffers" in supplier:
        supplier["storefrontOffers"]=current
        if (boundary(supplier.get("expiresAt")) or clock)<=clock:
            remaining=[row["expiresAt"] for row in [*current,*supplier["listings"]]
                       if (boundary(row.get("expiresAt")) or clock)>clock]
            supplier.pop("expiresAt",None)
            if remaining:
                supplier["expiresAt"]=min(remaining,key=boundary)
    if previous:
        supplier["lastObservedOffers"]=previous[:10]
        if not current and not supplier.get("listings"):
            supplier["refreshStatus"]="expired"
    ends=[boundary(supplier.get("expiresAt")),boundary(output.get("customs",{}).get("quote",{}).get("expiresAt"))]
    ends.append(boundary(output.get("customs",{}).get("tracked",{}).get("expiresAt")))
    ends.extend(boundary(r.get("expiresAt")) for r in supplier.get("liveOptions",()))
    ends.extend(boundary(r.get("expiresAt")) for r in supplier.get("variantChecks",()))
    ends.extend(boundary(r.get("expiresAt")) for r in supplier.get("unavailableOptions",()))
    ends.extend(boundary(r.get("expiresAt")) for r in output.get("alibaba",{}).get("offers",()))
    extra=[r for group in supplier.get("alternativeSellers",{}).get("groups",())
           for r in [*group["offers"],group.get("original")] if r]
    for row in [*current,*extra,*supplier.get("listings",()),*output.get("chinaStores",{}).get("listings",()),
                *supplier.get("chinaSourcing",{}).get("offers",())]:
        ends.append(boundary(row.get("expiresAt")))
        for key in ("taxEvidence","dutyEvidence"):
            stamp=boundary((row.get(key) or {}).get("checkedAt"))
            if stamp:
                ends.append(stamp+timedelta(days=1))
    # Keep an active view within the affiliate cache horizon. The free public
    # trackers are re-read hourly, not redated when no new reading is returned.
    if supplier["listings"] and supplier.get("feed")!="export":
        stamp=boundary(supplier.get("checkedAt"))
        ends.append((stamp or clock)+timedelta(minutes=10))
    for field in ("listingPriceChecks","optionRecords","priceReferences","skuChecks","regularLeads"):
        for row in supplier.get(field,()):
            stamp=boundary(row.get("checkedAt"))
            if stamp:
                ends.append(stamp+timedelta(hours=1))
    fallback=clock+timedelta(minutes=15 if supplier["status"] in ("timeout","error") or previous else 60)
    if previous:
        # Once the observation retention window ends, drop its amounts even
        # if the next catalog read would otherwise happen later.
        ends.extend(stamp+timedelta(days=1) for row in previous if (stamp:=boundary(row.get("checkedAt"))))
    output["nextRefreshAt"]=min([fallback]+[end for end in ends if end and end>clock]).isoformat()


def search_prices(query, *, refresh=False, supplier_only=False, direction="CN_US", quantity=None, destination=None,
                  automatic=False):
    from conversation import market_price_subject
    from delivery_scope import named_delivery_prompt
    from factory_delivery import destination_zip
    from tradelane_research import ALIEXPRESS_ONLY
    if not isinstance(query, str):
        raise ValueError("Enter a product name.")
    stripped, place = named_delivery_prompt(query, direction)
    stripped = catalog_input(stripped)
    destination = destination or place
    from shopping_intent import parse_plan
    plan = parse_plan(stripped)
    name = (stripped if stripped.casefold() in public_product_labels() else
            plan.get("query") or market_price_subject(stripped) or price_subject(stripped) or safe_name(stripped))
    quantity = quantity or plan.get("orderQuantity")
    if name and (private_label(name) or re.search(r"\b(?:cheapest|please|aliexpress|find me|compare|customer|tracking number|competitor analysis)\b", name, re.I)):
        name = ""
    if not name:
        raise ValueError("Enter a short product name or model for the price search.")
    supplier_only = supplier_only or bool(ALIEXPRESS_ONLY.search(query))
    if not SEARCH_SLOTS.acquire(blocking=False):
        from chat_history import Problem
        raise Problem(429, "Three live price comparisons are running. Retry in a moment.", retry_after=2)
    try:
        term, note = english_query(name)
        customs_task = route_policy_task = None
        if direction=="CN_US" and os.getenv("AISSISTLY_OFFLINE","").lower() not in {"true","yes","1"}:
            import us_customs
            customs_task = us_customs.start()
            if (quantity or 1) == 1:
                import ali_route_policy
                route_policy_task = ali_route_policy.start()
        sources = ["aliexpress"] if supplier_only else list(NAMES)
        postal_code = destination_zip(destination) if direction=="CN_US" and not supplier_only else None
        deadline = time.monotonic() + TIMEOUT + .5
        tasks = {"aliexpress":POOL.submit(source_result, "aliexpress", term, refresh, postal_code)}
        wholesale = None
        wholesale_prices = None
        if direction == "CN_US" and not supplier_only:
            import alibaba_search, alibaba_prices
            wholesale = alibaba_search.start(term, refresh=refresh, deadline=deadline)
            if wholesale:
                wholesale_prices = alibaba_prices.start(term,quantity or 1,refresh=refresh,automatic=automatic,
                                                        discovery=wholesale)
        tasks.update({source: POOL.submit(source_result, source, term, refresh, postal_code)
                      for source in sources if source != "aliexpress"})
        factories = None
        reseller = None
        discovery = None
        web_refs = []
        found = {}
        sales = None
        market = None
        if not supplier_only and direction == "CN_US":
            from factory_delivery import summarize_delivery
            from manufacturer_search import search_manufacturers
            from tradelane_shipping import lookup_openelab

            factories = POOL.submit(search_manufacturers, term, quantity=quantity, refresh=refresh, postal_code=postal_code)
            if os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"true","yes","1"}:
                from discovered_offers import search_web
                from free_sold import lookup_free_sales
                from postal_rates import local_postage_options
                sales = SALE_POOL.submit(lookup_free_sales, term, direction, refresh=refresh)
                postage = SALE_POOL.submit(local_postage_options) if quantity in (None, 1) and postal_code == "97201" else None
                discovery = POOL.submit(search_web, term, deadline, refresh=refresh, ali_references=web_refs)
                if not automatic:
                    # A single on-demand lookup supplies both marketplaces. Never send
                    # the chat, image, ZIP or seller identity to the search service.
                    from ali_seller_search import search_market
                    market=MARKET_POOL.submit(search_market,term,deadline+2)
            if postal_code == "97201" and quantity in (None, 1):
                reseller = POOL.submit(lookup_openelab, term, postal_code, 1, deadline)
        import ali_reference_prices
        anchors=[]
        online=direction=="CN_US" and os.getenv("AISSISTLY_OFFLINE","").lower() not in {"true","yes","1"}
        if online:
            # Only identity hints are retained. Every item price, freight
            # amount and buyer condition comes from the current lookup.
            from affiliate_export import option_directory
            anchors=option_directory(term)
        # General catalog and competitor searches stay out of AliExpress-only requests.
        catalog_tasks = []
        ali_ads = None
        if factories is not None:
            catalog_tasks = ali_reference_prices.start(term,deadline+2,refresh,anchors=anchors,market=market)
        elif online and supplier_only:
            import ali_live_lookup
            catalog_tasks = ali_reference_prices.start_ali_only(term,deadline+2,anchors=anchors,
                                                                 automatic=automatic,refresh=refresh)
            if not automatic and not ali_live_lookup._key():
                # Run the public listing check alongside the SKU reader. Keep
                # it separate from market, which also enables other platforms.
                from ali_seller_search import search_market
                ali_ads=MARKET_POOL.submit(search_market,term,deadline+2,ali_only=True)
        # A slow Affiliate response must not consume the independent SKU
        # readers' deadline before they can reopen the previous sellers.
        supplier = completed_source("aliexpress", tasks.pop("aliexpress"), term, deadline)
        supplier = {**supplier, "links": [], "variantQuery":term,
                    "lowestPriceSearchUrl":aliexpress_offers.search_url(term, "CN_US", lowest_first=True)}
        if supplier_only:
            supplier["supplierOnly"]=True
        if online:
            supplier["lookupMode"]="automatic"
        import factory_markets
        import china_stores
        if factories is not None and "shopify" in tasks:
            tasks["shopify"] = china_stores.expand(tasks["shopify"], term, postal_code, deadline)
        store_check = china_stores.start(tasks.get("shopify"), postal_code, deadline+3) if factories is not None else None
        fallback = None
        if factories is not None and not supplier["listings"]:
            fallback = factory_markets.start(term, deadline+3, refresh)
        primary_links = supplier["listings"]
        link_task = POOL.submit(check_supplier_rows,primary_links,refresh,deadline) if primary_links else None
        lead_task = None
        if not primary_links and os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"1", "true", "yes"}:
            # Discover names while the independent competitor searches are still in flight.
            lead_deadline = time.monotonic() + LINK_TIMEOUT
            lead_task = POOL.submit(fallback_links, term, refresh)
        if lead_task is not None:
            try:
                supplier["links"] = lead_task.result(timeout=max(0, min(lead_deadline, deadline) - time.monotonic()))
                supplier["linkStatus"] = "results" if supplier["links"] else "no indexed links"
                if supplier["links"]:
                    link_task = POOL.submit(check_supplier_rows,supplier["links"],refresh,deadline)
            except FutureTimeout:
                lead_task.cancel()
                supplier["linkStatus"] = "timeout"
            except (SourceError, OSError, ValueError, http.client.HTTPException):
                supplier["linkStatus"] = "error"
        results = [completed_source(source, task, term, deadline) for source, task in tasks.items()]
        # Expansion can change both the lowest item and the shipping leader.
        # Check those final variants while other publisher lookups finish.
        store_tasks=[(s,POOL.submit(check_retail_leaders,s["listings"],deadline+3.5))
                     for s in results if s.pop("_checkRetail",False) and s.get("listings")]
        checks = {}
        if link_task is not None:
            try:
                checks = link_task.result(timeout=max(0,deadline-time.monotonic()))
            except (FutureTimeout, SourceError, OSError, ValueError, http.client.HTTPException):
                link_task.cancel()
        output = {"query": name, "translatedQuery": term, "translationNote": note, "checkedAt": now(),
                "cached": supplier["cached"], "currency": "USD", "market": "US", "supplier": supplier}
        if factories is not None:
            try:
                output["manufacturers"] = factories.result(timeout=max(0, deadline-time.monotonic()))
            except (FutureTimeout, SourceError, OSError, ValueError, http.client.HTTPException):
                from marketplace_directory import supplier_search_url

                factories.cancel()
                output["manufacturers"] = {"status":"unavailable","offers":[],"leads":[],"checkedAt":now(),
                                           "searchUrl":supplier_search_url(term),"orderQuantity":quantity,
                                           "delivery":summarize_delivery([], postal_code, quantity, at_minimum=quantity is None)}
            factory = output["manufacturers"]
            if reseller is not None and not (factory.get("delivery") or {}).get("matches"):
                try:
                    alternatives = reseller.result(timeout=max(0, deadline-time.monotonic()))
                    if alternatives:
                        output["manufacturers"] = {**factory, "resellerOffers":alternatives}
                except (FutureTimeout, SourceError, OSError, ValueError, http.client.HTTPException):
                    reseller.cancel()
        references = output.get("manufacturers",{}).get("aliexpressReferences",[])
        if references:
            # A manufacturer may be outside the first page of cheap marketplace results.
            known = {row["url"] for row in supplier["listings"]+supplier["links"]}
            for ref in references:
                if ref.get("sellerDeclared") and ref["url"] not in known and len(supplier["links"])<8:
                    supplier["links"].append({"url":ref["url"],"title":ref["title"],"makerReference":ref})
                    known.add(ref["url"])
            extra = [r for r in supplier["listings"]+supplier["links"] if r["url"] not in checks
                     and any(aliexpress_offers.item_url(ref["url"])==aliexpress_offers.item_url(r["url"]) for ref in references)]
            if extra:
                checks.update(check_supplier_rows(extra, refresh, deadline))
        # The price board shows five sellers. A complete, higher-priced SKU
        # outside this display limit must still participate in delivery checks.
        all_listings = supplier["listings"]
        apply_supplier_checks(supplier, checks, references)
        if supplier.get("storefrontOffers"):
            supplier["storefrontOffers"] = [r for r in supplier["storefrontOffers"]
                if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
        # The primary manufacturer pass also uses the public search pool.
        # Collect it first, then overlap the follow-up with SKU verification.
        # Starting both at once can starve the independent seller queries.
        early_catalog = None
        index_enabled = bool(os.getenv("AISSISTLY_SEARXNG_URL","").strip())
        if (market is not None and index_enabled and postal_code and not automatic
                and not references and not any(supplier.get(k) for k in ("listings","liveOptions","storefrontOffers"))):
            early_catalog = POOL.submit(factory_alternatives, name, quantity=quantity or 1,
                                        destination=destination, refresh=refresh)
        competing=None
        if catalog_tasks:
            # Give linked item IDs time to resolve while the other sources are still running.
            attempted=ali_reference_prices.finish(supplier, catalog_tasks, term, deadline+2.5, refresh)
            if market is not None and postal_code and any(supplier.get(k) for k in
                    ("liveOptions","variantChecks","unavailableOptions","ddpSearch")):
                from ali_live_lookup import start_others
                # Leave the parent enough time to collect completed seller
                # records and then look up the duties for their exact SKUs.
                competing=start_others(term,supplier,market,quantity,min(deadline+10,time.monotonic()+9),
                                       attempted=attempted)
            # These are internal de-duplication keys for this lookup only.
            supplier.pop("_detailVisited",None)
            supplier.pop("_detailMerchants",None)
            output["checkedAt"] = now()
        # A disabled or exhausted detail feed must not hide public ads.
        # Never merge competitor records or use a listing ad to price a SKU.
        if (supplier_only and online and not automatic and (ali_ads or supplier.get("optionCheck")=="free-limit")
                and not any(supplier.get(k) for k in ("listings","liveOptions","storefrontOffers"))):
            from ali_seller_search import search_market
            from price_comparison import merge_market
            try:
                ads=(ali_ads.result(timeout=max(0,deadline+2.5-time.monotonic())) if ali_ads
                     else search_market(term,deadline+2.5,ali_only=True))
            except (FutureTimeout,SourceError,OSError,RuntimeError,ValueError,http.client.HTTPException):
                if ali_ads:
                    ali_ads.cancel()
                ads={}
            if ads.get("items"):
                merge_market(term,supplier,[],{"items":ads["items"]},anchors,deadline+3,refresh)
                output["checkedAt"]=now()
        if market is not None:
            from price_comparison import merge_market
            try:
                found=market.result(timeout=max(0,deadline+2.5-time.monotonic()))
            except (FutureTimeout,SourceError,OSError,RuntimeError,ValueError,http.client.HTTPException):
                market.cancel()
                found={}
            if found:
                merge_market(term,supplier,results,found,[*anchors,*supplier.get("liveOptions",())],deadline+3,refresh)
        for shop,task in store_tasks:
            try:
                shop["listings"]=task.result(timeout=max(0,deadline+3.6-time.monotonic()))
                if not shop["listings"]:
                    shop.update(status="no match",reason="The checked storefront pages were unavailable.")
            except FutureTimeout:
                task.cancel()
                shop.update(partial=True,reason="Catalog prices only. Store verification timed out.")
            # An unchecked catalog amount or a successful HEAD alone is
            # insufficient to infer a price gap for this exact seller SKU.
            shop["listings"] = [
                r if r.get("retailLinkStatus") == "responded" and storefront_variant(r["url"])
                else dict(r, comparisonOnly=True) for r in shop["listings"]]
        best = next(iter(supplier["manufacturerListings"] or supplier["listings"]), None)
        output["competitors"] = [competitor_summary(row,best) for row in results]
        if factories is not None and not supplier["manufacturerListings"]:
            # A store name or a low retail price does not establish a factory.
            # Share this result between chat, photos and Product Analyst.
            finish_by = min(deadline+3.5, time.monotonic()+4.8)
            if fallback is None:
                fallback = factory_markets.start(term, finish_by, refresh)
            output["manufacturers"] = factory_markets.finish(
                term, output["manufacturers"], output["competitors"], fallback, quantity, finish_by)
            output["checkedAt"] = now()
        if not supplier_only:
            output["analysis"] = market_analysis(supplier, output["competitors"], postal_code,
                                                 bool(postal_code and not destination))
            if factories is not None:
                output["chinaStores"] = china_stores.finish(output, store_check, quantity, deadline+3.5)
                output["checkedAt"] = now()
        if discovery is not None:
            # A search hit is only a lead. Display priced merchant pages separately
            # as they may lack evidence for the seller's location or US shipping.
            try:
                web = discovery.result(timeout=max(0,deadline-time.monotonic()))
            except Exception:
                discovery.cancel()
                web = []
                web_refs = []
            seen = {row["url"].split("?")[0].rstrip("/") for market in [supplier, *output["competitors"]]
                    for row in market["listings"]}
            output["webOffers"] = [r for r in listings(term, web, now()) if r["url"].split("?")[0].rstrip("/") not in seen]
            output["checkedAt"] = now()
        if not supplier_only:
            # Resolve comparisons by the actual selected package, never by a
            # category-wide median or resemblance between prices.
            candidates = supplier["listings"] + supplier.get("priceReferences", [])
            candidates += (output.get("chinaStores") or {}).get("listings", [])
            # Never annotate listings in the shared supplier cache with
            # matches that belong to a different destination or search.
            output["retailMatches"] = {}
            for row in candidates:
                matches_in_market = [other for market in output["competitors"] for other in market["listings"]
                                     if other["url"] != row["url"] and comparable(row, other)]
                if matches_in_market:
                    output["retailMatches"][row["url"]] = min(matches_in_market, key=lambda other:other["price"])["url"]
        if direction=="CN_US":
            from ali_sourcing import classify, expand_delivery
            references = [*output.get("manufacturers",{}).get("aliexpressReferences",()), *web_refs]
            scope = destination_zip(destination)
            if customs_task is not None:
                us_customs.prepare_state_rule(output,scope,references)
            full_source = {**supplier, "listings":all_listings}
            supplier["chinaSourcing"] = classify(full_source, references, scope, quantity)
            more_market = market is not None and (found.get("items") or supplier.get("optionRecords") or index_enabled or competing)
            has_quote = any(row.get("total") for row in supplier["chinaSourcing"]["offers"])
            recheck_ids = (not supplier_only and index_enabled
                           and (supplier.get("skuChecks") or (automatic or has_quote) and
                                (supplier.get("liveOptions") or supplier.get("variantChecks")))
                           and os.getenv("AISSISTLY_OFFLINE","").lower() not in {"true","yes","1"})
            if scope and ((more_market and not has_quote) or recheck_ids or competing):
                # Only the interactive pass can expand into new factory searches.
                extra = None
                if more_market and not has_quote:
                    extra = early_catalog or POOL.submit(factory_alternatives, name, quantity=quantity or 1,
                                        destination=destination, refresh=refresh)
                review_end=min(deadline+14,time.monotonic()+12) if competing else min(deadline+11,time.monotonic()+8.4)
                expand_delivery(output,term,scope,quantity,all_listings,references,market,extra,
                                review_end,refresh,competing=competing)
                output["checkedAt"]=now()
            if catalog_tasks:
                # Persist public identifiers only after the additional sellers
                # have been merged. A new page or server can recheck them too.
                ali_reference_prices.remember_leads(term,supplier)
        supplier.pop("_catalogStores",None)
        if wholesale:
            output["alibaba"] = alibaba_search.finish(wholesale, term, output.get("manufacturers"), deadline=deadline)
        if sales is not None:
            from sale_evidence import sales_for_offers
            try:
                archive = sales.result(timeout=max(0, deadline-time.monotonic()))
            except Exception:
                sales.cancel()
                archive = {"rows":[], "attempts":[{"status":"unavailable","reason":"Sales lookup interrupted."}]}
            rate = None
            if postage and postage.done() and not postage.cancelled() and not postage.exception():
                rate = postage.result()
            output["resaleEvidence"] = sales_for_offers(output, archive, quantity, rate)
        if direction=="CN_US" and os.getenv("AISSISTLY_OFFLINE","").lower() not in {"true","yes","1"}:
            if not supplier_only:
                import ali_regular
                ali_regular.compare(supplier,term,postal_code,quantity)
            from ali_description_terms import bind_delivery
            bind_delivery(supplier,scope,quantity if quantity is not None else 1,now())
            us_customs.finish(output,customs_task,scope,quantity)
            if route_policy_task:
                ali_route_policy.attach(supplier, route_policy_task)
        if wholesale_prices:
            try:
                alibaba_prices.finish(wholesale_prices,output,term,postal_code,quantity or 1,customs_task)
            except Exception:
                # A failed supplemental price feed must not discard other marketplaces.
                output["alibaba"]["pricingStatus"]="interrupted"
            if postal_code and output["alibaba"].get("offers"):
                from alibaba_delivery import attach_published
                try:
                    attach_published(output,term,postal_code,quantity or 1,min(deadline+16,time.monotonic()+3.6))
                except (ValueError,TypeError,KeyError,ArithmeticError,OSError,RuntimeError,SourceError,http.client.HTTPException):
                    output["alibaba"]["publishedChecks"]={"status":"interrupted"}
        if wholesale and online and postal_code and not output["alibaba"].get("offers"):
            from alibaba_delivery import attach_catalog
            try:
                attach_catalog(output,term,postal_code,quantity or 1,min(deadline+16,time.monotonic()+3.6),
                               automatic=automatic)
            except (ValueError,TypeError,KeyError,ArithmeticError,OSError,RuntimeError,SourceError,http.client.HTTPException):
                output["alibaba"]["publishedChecks"]={"status":"interrupted"}
        if direction=="CN_US" and os.getenv("AISSISTLY_OFFLINE","").lower() not in {"true","yes","1"}:
            _schedule_recheck(output)
        return output
    finally:
        SEARCH_SLOTS.release()

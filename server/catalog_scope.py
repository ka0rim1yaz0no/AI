"""Narrow exclusions shared by catalog search and merchant verification."""
import re
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urlsplit


_GRADE = re.compile(
    r"(?:^|[-|·,/:(]\s*)(?:condition\s*[:=-]?\s*)?(?:very good|excellent|good|fair|acceptable|pristine|"
    r"grade\s*[abc][-+]?|like new|used(?:\s*[-–]\s*(?:good|acceptable|very good))?)(?:\s+condition)?\s*(?:$|[-|·,/;)])"
    r"|\b(?:refurbished|remanufactured|reconditioned|renewed|pre[ -]?owned|second[ -]?hand|open[ -]?box|"
    r"defective|non[ -]?functional|not working|for (?:parts|repair) only|parts only|pre[ -]?order)\b", re.I)
_MODEL = re.compile(r"(?<![a-z0-9])([a-z]{1,8})-?(\d{2,6})([a-z]?)(?![a-z0-9])", re.I|re.ASCII)
_AUDIO = re.compile(r"\b(?:earphones?|earbuds?|headphones?|iems?|in[- ]ear|[ivx]{2,4})\b", re.I)
_USB_C = re.compile(r"\b(?:usb[\s-]*(?:type[\s-]*)?c|type[\s-]*c)\b", re.I)
_ANALOG = re.compile(r"\b3\.5\s*mm\b", re.I)
_PHONE_MODEL = r"iPhone\s*\d{1,2}(?:\s+(?:Pro(?: Max)?|Plus|Mini))?"
_FINISH = re.compile(r"\b(?:black|white|silver|gold|gray|grey|blue|red|green|purple|pink|yellow|natural titanium)\b", re.I)
_DUAL_DRIVE = re.compile(r"\b(?:dual[ -]+(?:usb|drive|connector|interface)|micro[ -]?usb|usb[ -]?micro)\b", re.I)
_EXTREME_EDITION = re.compile(r"\bextreme(?:[\s-]*(pro|plus))?\b", re.I)


def phone_case_search(query):
    """The device's storage capacity does not change the dimensions of its case."""
    match = re.fullmatch(rf"(?:苹果\s*)?({_PHONE_MODEL})(?:\s+(\d{{1,4}}\s*(?:GB|TB)))?\s*(?:手机壳|保护壳)",
                         query, re.I)
    if match:
        note = "按手机型号查找保护壳。" + (f"{match[2]} 是手机存储容量，未用作保护壳规格。" if match[2] else "")
        return match[1] + " case", note
    return None


def restricted_catalog_price(title, description):
    """Exclude amounts requiring a coupon, subscription or introductory offer."""
    from affiliate_price_search import RESTRICTED_PRICE
    if isinstance(description,dict):
        description = description.get("plain")
    text = " ".join(unescape(re.sub(r"<[^>]*>", " ", str(description or "")[:4000])).split())
    return bool(RESTRICTED_PRICE.search(title + " " + text) or re.search(
        r"\b(?:clip (?:the |a )?coupon|(?:pay|price|checkout|only|with)\b.{0,120}\bsubscribe (?:&|and) save|"
        r"(?:use|apply|enter) (?:the )?(?:coupon |promo |discount )?code\b.{0,48}\b(?:off|checkout|discount))\b",
        text, re.I))


def deal_listing(host):
    # This feed also publishes third-party promotions, not direct store quotes.
    return (host or "").removeprefix("www.") == "pzdeals.com"


def uncertain_new_condition(label, seller="", description=""):
    """A new-item search filter can still return cosmetically graded devices."""
    if _GRADE.search(label):
        return True
    # These feeds have marked used or defective options as new. Require an
    # explicit grade when a direct variant check is unavailable.
    mixed_grades = {"simplecellbulk", "worldtogo", "justpressplayonline"}
    if re.sub(r"[^a-z]", "", str(seller).lower()) in mixed_grades and not re.search(
            r"(?:^|[·|,/:])\s*(?:brand[ -])?new\s*(?:$|[·|,/])|\b(?:brand new|new sealed)\b", label, re.I):
        return True
    if re.search(r"\b(?:refurbished|pre[ -]?owned|certified renewed|back market)\b", str(seller), re.I):
        return True
    return bool(re.search(
        r"\b(?:this|our|each|every|certified)\s+(?:is (?:a )?)?(?:professionally )?"
        r"(?:refurbished|pre[ -]?owned|renewed)\b|\bcondition\s*:\s*(?:used|refurbished|very good|excellent|defective|not working)\b",
        str(description)[:1200], re.I))


def _different_product(query, title, option):
    # A numbered set is often the compatibility target for a kit or display.
    if re.search(r"\blego\b", query, re.I):
        accessory = r"\b(?:light(?:ing)? kits?|led lights?|display (?:cases?|stands?)|instructions? only)\b"
        primary = re.split(r"\s+(?:with|includes?|\+)\s+", title, maxsplit=1, flags=re.I)[0]
        if re.search(accessory, primary, re.I) and not re.search(accessory, query, re.I):
            return True
    # "Pro Controller for Nintendo Switch" describes compatibility. A search
    # for Nintendo's own Pro Controller also pins the console generation.
    requested = re.search(r"\bnintendo\s+switch\s*(2?)\s+(?:official\s+)?pro\s+controller\b", query, re.I)
    if requested:
        description = title + " " + option
        if (re.search(r"\b(?:for|compatible with)\s+(?:the\s+)?nintendo\s+switch\b", title, re.I)
                and not re.search(r"\b(?:official|oem)\b", title, re.I)):
            return True
        if (re.search(r"\bswitch\s*1?\s*[/&]\s*2\b|\bjoy[ -]?con\b", title, re.I)
                or bool(re.search(r"\bswitch\s*2\b", title, re.I)) != bool(requested[1])):
            return True
        if re.search(r"\b(?:loose|game only|controller only)\b|\(GO\)", description, re.I):
            return True
    return False


def option_conflict(query, title, option=""):
    """A seller can mention sibling models in the headline for a single option."""
    option = str(option or "")
    if _different_product(query, title, option):
        return True
    def codes(text):
        return {(p.lower(), n, suffix.lower()) for p,n,suffix in _MODEL.findall(text)}
    requested = codes(query)
    if requested:
        selected, advertised = codes(option), codes(title)
        for code in requested:
            prefix, digits, suffix = code
            if prefix in {"usb", "ip", "pcs", "pack", "gb", "rgb", "hdmi"}:
                continue
            def family(labels):
                # A generic family label (HS-02) can accompany a selected HS-02A.
                return {x for x in labels if x[0] == prefix and len(x[1]) == len(digits)
                        and not (suffix and x[1] == digits and not x[2])}
            variants = family(selected) or family(advertised)
            if variants and not variants <= requested:
                return True
    full = title + " " + option
    if device := re.search(_PHONE_MODEL+r"\b", query, re.I):
        requested_model = re.sub(r"\s+", "", device[0]).lower()
        if any(re.sub(r"\s+", "", model).lower() != requested_model
               for model in re.findall(_PHONE_MODEL+r"\b", full, re.I)):
            return True
        if not re.search(r"\b(?:cases?|covers?|protector|cable|charger)\b|手机壳|保护壳", query, re.I):
            # The selected option can contradict the advertised phone finish.
            # Exclude appended option labels from the headline comparison.
            headline, sep, appended = title.partition("·")
            selected = option or (appended if sep else "")
            if selected and headline.endswith(selected):
                headline = headline[:-len(selected)]
            def finishes(text):
                return {x.lower().replace("grey", "gray") for x in _FINISH.findall(text)}
            advertised, chosen, wanted = finishes(headline), finishes(selected), finishes(query)
            if advertised and chosen and advertised.isdisjoint(chosen):
                return True
            if wanted and (chosen or advertised) and wanted.isdisjoint(chosen or advertised):
                return True
    if (re.search(r"\bsandisk\b.*\bultra\b", query, re.I) and _DUAL_DRIVE.search(full)
            and not _DUAL_DRIVE.search(query) and not re.search(r"\bultra\s+dual\b", query, re.I)):
        return True
    if re.search(r"\bsandisk\b", query, re.I) and _EXTREME_EDITION.search(query):
        # A capacity-only selection cannot disambiguate Extreme and Extreme Pro.
        # Prefer a bound edition option when a seller lists both lines together.
        wanted = set(_EXTREME_EDITION.findall(query.casefold()))
        editions = set(_EXTREME_EDITION.findall(option.casefold()) or _EXTREME_EDITION.findall(title.casefold()))
        if editions and not editions <= wanted:
            return True
    # Some series have named submodels that otherwise pass all numeric
    # capacity, generation and color checks for the base item.
    for family, editions in ((r"\bsandisk\b.*\bultra\b",r"\bultra\s+(flair|fit|lux[e]?|shift|dual)\b"),
                             (r"\bair force 1\b",r"\b(premium|platform|shadow|craft|react)\b")):
        if re.search(family,query,re.I) and set(re.findall(editions,full.lower())) - set(re.findall(editions,query.lower())):
            return True
    if _AUDIO.search(query+" "+full):
        if _ANALOG.search(query) and _USB_C.search(full) and not _ANALOG.search(option):
            return True
        if _USB_C.search(query) and _ANALOG.search(full) and not _USB_C.search(option):
            return True
        if re.search(r"\bdsp\b", full, re.I) and not re.search(r"\bdsp\b",query,re.I) and not _USB_C.search(query):
            return True
    if re.search(r"\b(?:kit|set)\b",query,re.I) and not re.search(r"\b(?:nut|insert|insertion)\b",query,re.I):
        if re.search(r"\b(?:heat[ -]?(?:set|insert)|threaded|embedded|insert)[ -]+nuts?\b",full,re.I):
            return True
    return False


def connector_terms(label):
    return _USB_C.sub("USB C",label)


def storefront_product_path(path):
    """Accept encoded product handles, never encoded delimiters or path traversal."""
    if not isinstance(path, str) or not path.isascii() or len(path) > 1500:
        return False
    handle = re.fullmatch(r"/(?:en-us/)?(?:collections/[\w-]+/)?products/([\w%-]+)/?", path, re.ASCII)
    if not handle:
        return False
    try:
        decoded = unquote(handle[1], errors="strict")
    except UnicodeError:
        return False
    return bool(re.fullmatch(r"[\w™®©-]+", decoded))


def _variant_selector(url):
    """None indicates an invalid URL. An empty string denotes no selector."""
    if (not isinstance(url, str) or len(url) > 2000 or not url.startswith("https://")
            or re.search(r"[\x00-\x20\\#\x7f]|%(?![0-9A-Fa-f]{2})", url)):
        return None
    try:
        parts = urlsplit(url)
        if (not parts.hostname or parts.username is not None or parts.port not in (None, 443)
                or not storefront_product_path(parts.path) or ";" in parts.query):
            return None
        entries = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=40, errors="strict")
    except ValueError:
        return None
    selectors = [(k, v) for k, v in entries if k.strip().casefold().split("[")[0] == "variant"]
    if not selectors:
        return ""
    if (len(selectors) != 1 or selectors[0][0] != "variant"
            or not re.fullmatch(r"[1-9][0-9]{0,19}", selectors[0][1])):
        return None
    return selectors[0][1]


def storefront_variant(url):
    return _variant_selector(url) or None


def bind_storefront_variant(url, variant_id):
    """Bind a seller-matched product link to its catalog ID, without replacing a selector."""
    if not re.fullmatch(r"[1-9][0-9]{0,19}", str(variant_id)):
        return None
    selector = _variant_selector(url)
    if selector == str(variant_id):
        return url
    if selector != "":
        return None
    bound = url + ("&" if "?" in url else "?") + "variant=" + str(variant_id)
    return bound if storefront_variant(bound) == str(variant_id) else None


class _CurrencyScripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.inline = False
        self.currencies = set()

    def handle_starttag(self, tag, attrs):
        self.inline = tag == "script" and "src" not in dict(attrs)

    def handle_endtag(self, tag):
        self.inline = False

    def handle_data(self, data):
        if self.inline:
            self.currencies.update(re.findall(
                r'''(?:^|[;\n])\s*(?:window\.)?Shopify\.currency\s*=\s*\{\s*["']active["']\s*:\s*["']([A-Z]{3})["']''',
                data))


def storefront_currency_html(text):
    """Read only the storefront's explicit active currency, never prices in recommendations."""
    if not isinstance(text, str):
        return None
    parser = _CurrencyScripts()
    parser.feed(text)
    parser.close()
    return next(iter(parser.currencies)) if len(parser.currencies) == 1 else None


def _orderability_issue(document, variant):
    label = f"{document.get('title', '')} · {variant.get('title', '')}"
    # Some stores publish the grade only as a tag. An explicit selection
    # still takes precedence over tags describing multiple options.
    tags = document.get("tags", [])
    if isinstance(tags,str):
        tags = tags.split(",")
    if isinstance(tags,list) and not re.fullmatch(r"(?:brand[ -])?new(?: sealed)?",str(variant.get("title","")),re.I):
        for tag in tags[:250]:
            if isinstance(tag,str) and re.fullmatch(
                    r"(?:condition\s*[:=_-]\s*)?(?:used|pre[ -]?owned|refurbished|renewed|open[ -]?box|"
                    r"defective|game only(?: cartridge)?|loose|for parts)(?:\s*[-–/].*)?",tag.strip(),re.I):
                return "condition-unconfirmed"
    if uncertain_new_condition(label, document.get("vendor"), document.get("description")):
        return "condition-unconfirmed"
    if variant.get("available") is False:
        return "out-of-stock"
    if variant.get("requires_selling_plan") is True:
        return "subscription-required"
    if variant.get("requires_shipping") is False:
        return "not-shippable"
    rule = variant.get("quantity_rule")
    if rule is not None and (not isinstance(rule, dict) or rule.get("min", 1) != 1
                             or rule.get("max") == 0 or rule.get("increment", 1) != 1):
        return "quantity-restricted"
    if variant.get("available") is not True:
        return "availability-unconfirmed"
    return None


def merchant_check(document, variant_id, expected_cents, *, storefront_currency=None):
    """Describe an exact variant without reinterpreting its local amount as US dollars."""
    check = {"variantId": str(variant_id), "issue": "unconfirmed", "reasonCode": "invalid-record",
             "sellerCurrency": None, "sellerAmount": None, "orderabilityIssue": None, "priceConflict": False}
    if not isinstance(document, dict) or not isinstance(document.get("variants"), list):
        return check
    matches = [v for v in document["variants"][:250] if isinstance(v, dict)
               and type(v.get("id")) is int and str(v["id"]) == str(variant_id)]
    if len(matches) != 1:
        return {**check, "issue": "variant-unconfirmed", "reasonCode": "variant-unconfirmed"}
    variant = matches[0]
    order = _orderability_issue(document, variant)
    currencies = {str(code).strip().upper() for code in
                  (document.get("currency"), variant.get("currency"), storefront_currency) if code is not None}
    currency = next(iter(currencies)) if len(currencies) == 1 else None
    if not re.fullmatch("[A-Z]{3}", currency or ""):
        currency = None
    cents = variant.get("price")
    valid_price = type(cents) is int and 0 < cents <= 10**11
    check.update(orderabilityIssue=order, sellerCurrency=currency, sellerAmount=cents / 100 if valid_price else None)
    if currencies and not currency:
        check.update(issue="amount-unconfirmed", reasonCode="currency-conflict", priceConflict=True)
    elif not valid_price:
        check.update(reasonCode="invalid-price")
    elif currency and currency != "USD":
        check.update(issue="amount-unconfirmed", reasonCode="currency-differs")
    elif cents != expected_cents:
        check.update(issue="amount-unconfirmed", reasonCode="amount-differs" if currency else "currency-unconfirmed",
                     priceConflict=True)
    else:
        check.update(issue=None, reasonCode="amount-matched")
    if order:
        issue = {"condition-unconfirmed": "condition-unconfirmed", "availability-unconfirmed": "unconfirmed"}
        check.update(issue=issue.get(order, "unavailable"))
        if check["reasonCode"] == "amount-matched":
            check["reasonCode"] = order
    return check


def merchant_issue(document, variant_id, expected_cents):
    return merchant_check(document, variant_id, expected_cents)["issue"]


class _USAlternates(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = set()

    def handle_starttag(self, tag, attrs):
        if tag != "link":
            return
        attributes = dict(attrs)
        if ("alternate" in (attributes.get("rel") or "").casefold().split()
                and (attributes.get("hreflang") or "").casefold() == "en-us"):
            self.links.add(attributes.get("href"))


def us_storefront_url(url, html):
    """Use only the same store's explicitly linked US edition of this product."""
    variant_id = storefront_variant(url)
    if not variant_id or not isinstance(html, str):
        return None
    parts = urlsplit(url)
    if not parts.path.startswith("/products/"):
        return None
    parser = _USAlternates()
    parser.feed(re.split(r"</head\s*>", html, maxsplit=1, flags=re.I)[0])
    parser.close()
    path = "/en-us" + parts.path.rstrip("/")
    candidate = "https://" + parts.netloc + path
    if len(parser.links) == 1 and next(iter(parser.links)) in (candidate, path):
        return bind_storefront_variant(candidate, variant_id)
    return None


def same_seller_variant(original_doc, local_doc, variant_id):
    """Do not carry a price between locales on a title or a position alone."""
    def sku(doc):
        variants = doc.get("variants") if isinstance(doc, dict) else None
        if not isinstance(variants, list):
            return None
        matches = [v.get("sku") for v in variants[:250] if isinstance(v, dict)
                   and type(v.get("id")) is int and str(v["id"]) == str(variant_id)]
        if len(matches) == 1 and isinstance(matches[0], str):
            return matches[0].strip()
    original = sku(original_doc)
    return bool(original and original == sku(local_doc))

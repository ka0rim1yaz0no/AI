"""Read one public wholesale variant with an explicit China-market price tier."""

import re
import time
from decimal import Decimal
from urllib.parse import urlsplit

from china_retail import fields, plain
from delivered_offers import cash
from product_grounding import catalog_index, normalized
from site_crawl import Robots, pace
from sources import SourceError, SourceHTTPError, clipped, discover, now, read_public


ORIGIN = "https://www.chinagoods.com"
SOURCE = "Chinagoods"
PATH = re.compile(r"/store/goodsdetail/(\d{4,20})")
REQUEST = re.compile(r"(?:make[ -]*up(?:\s+(?:remover|removal|removing|cleansing))?\s+(?:wet\s+)?(?:wipes?|towelettes?)|卸妆湿巾)", re.I)
PACK = re.compile(r"(?<!\d)([1-9]\d{0,2})\s*片")
TITLE = r'<h1\b[^>]*\bclass="product__title-box[^\"]*"[^>]*>(.*?)</h1>'
PRICE = r'\bclass="mulit-price-section"[^>]*>(.*?)<div\b[^>]*\bclass="item freight"'
ORIGIN_PATTERN = r'\bclass="item freight"[^>]*>(.*?)<div\b[^>]*\bclass="item supply"'
SUPPLY_PATTERN = r'\bclass="item supply"[^>]*>(.*?)<div\b[^>]*\bclass="item deal"'
SELLER = r'<a\b[^>]*\bhref="/store/\d+"[^>]*\bclass="shop__link ellipsis"[^>]*>(.*?)</a>'
ROLE_CELL = (r'<div\b[^>]*\bclass="cell flex"[^>]*>\s*<p\b[^>]*\bclass="cell_title"[^>]*>'
             r'\s*经销模式[：:]?\s*</p>\s*<p\b[^>]*\bclass="cell_content"[^>]*>(.*?)</p>\s*</div>')
MERCHANT_ROLES = {
    "自有工厂": ("factory-owner-declared", "seller-declared factory owner"),
    "生产加工": ("factory-owner-declared", "seller-declared manufacturing business"),
    "经销批发": ("reseller-declared", "seller-declared wholesale distributor"),
}
PROVINCE = re.compile(r"(?:北京|天津|上海|重庆|河北|山西|内蒙古|辽宁|吉林|黑龙江|江苏|浙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|广西|海南|四川|贵州|云南|西藏|陕西|甘肃|青海|宁夏|新疆)")
# A verified catalog address can be reopened when the public search index has no
# product links for this term. Current stock, price and MOQ always come from the page.
WIPE_CATALOG = ORIGIN + "/store/goodsdetail/767683"


def request_count(name):
    request = re.fullmatch(r"(?:(\d{1,3})(?:\s*(?:count|ct|pcs|片))?\s+)?(" + REQUEST.pattern +
                           r")(?:\s+(\d{1,3})(?:\s*(?:count|ct|pcs|片))?)?", name.strip(), re.I)
    if request is None or request[1] and request[3]:
        return None
    return int(request[1] or request[3] or 0)


def listing_url(url):
    try:
        record = urlsplit(url)
        return (record.scheme == "https" and record.netloc == "www.chinagoods.com"
                and not record.query and not record.fragment and PATH.fullmatch(record.path) is not None)
    except ValueError:
        return False


def merchant_role(html, seller):
    """The directory's merchant profile describes the business, not the particular SKU."""
    declarations = []
    for header in re.findall(r'<header\b[^>]*>(.*?)</header\s*>', html, re.I | re.S):
        if set(fields(SELLER, header)) != {seller}:
            continue
        for profile in re.findall(r'\bclass="shop__info-dialog"[^>]*>(.*?)\bclass="container__right"', header, re.S):
            left = re.split(r'\bclass="shop__info-container"[^>]*>', profile, flags=re.I)
            if len(left) == 2:
                declarations.extend(fields(ROLE_CELL, left[1]))
    distinct = set(declarations)
    if len(distinct) == 1:
        value = distinct.pop()
        if value in MERCHANT_ROLES:
            return *MERCHANT_ROLES[value], value
    return "factory-unconfirmed", "wholesale seller", None


def category_suffix(name):
    """Return a local bilingual category at the end of the name, retaining the qualifiers."""
    words = normalized(name).split()
    if not words or not name.isascii():
        return "", ""
    index = catalog_index()
    for offset in range(len(words)):
        suffix = " ".join(words[offset:])
        if (entry := index.get(suffix)) and entry["zh"] and entry["zh"] != suffix:
            return suffix, entry["zh"]
    return "", ""


def listed_tier(block, quantity):
    """Bind each price to the limits printed in its own price cell."""
    parts = re.split(r'<div\b[^>]*\bclass="priceItem"[^>]*>', block, flags=re.I)
    if len(parts) > 1 and plain(parts[0]):
        return None
    tiers = []
    pattern = (r"[¥￥]\s*(\d{1,7}(?:\.\d{1,4})?)\s*"
               r"(?:≥\s*([1-9]\d{0,7})|([1-9]\d{0,7})\s*[-~–—至]\s*([1-9]\d{0,7}))")
    for part in (parts[1:] if len(parts) > 1 else parts):
        match = re.fullmatch(pattern, plain(part))
        if not match:
            return None
        low, high = int(match[2] or match[3]), int(match[4]) if match[4] else None
        amount = Decimal(match[1])
        if amount <= 0 or high is not None and high < low:
            return None
        tiers.append((low, high, amount))
    tiers.sort(key=lambda tier: tier[0])
    for i in range(len(tiers) - 1):
        low, high, amount = tiers[i]
        next_low = tiers[i + 1][0]
        if low == next_low or high is not None and high >= next_low:
            return None
        tiers[i] = (low, next_low - 1 if high is None else high, amount)
    minimum = tiers[0][0]
    target = max(minimum, quantity or minimum)
    return next(((minimum, low, high, amount) for low, high, amount in tiers
                 if low <= target and (high is None or target <= high)), None)


def product_identity(name, title):
    wanted = request_count(name)
    if wanted is not None:
        counts = {int(value) for value in PACK.findall(title)}
        if (len(counts) != 1 or wanted and counts != {wanted} or "卸妆湿巾" not in title
                or re.search(r"补充装|空盒|收纳盒|干湿两用|样品|组合|套装", title)):
            return None
        units = counts.pop()
        return f"{units}-count makeup remover wipes · {title}", f"{units}-wipe pack", units
    from product_prices import matches, pack_size

    literal = normalized(name)
    suffix, translated = category_suffix(name)
    target = translated or literal
    # In Chinese titles the target may be embedded in the name of a case or a
    # production machine. Keep brand/model/attribute tokens in English queries.
    if any(word in title and word not in target and word not in literal
           for word in ("适用于", "适配", "生产线", "制造机", "保护壳", "保护套", "替换件", "收纳盒", "配件", "样品")):
        return None
    cjk_match = bool(not literal.isascii() and literal in normalized(title))
    comparable_title = title.replace(translated, f" {suffix} ") if translated else title
    if not cjk_match and not (literal.isascii() and matches(name, comparable_title)):
        return None
    counts = {int(value) for value in re.findall(r"(?<!\d)([1-9]\d{0,3})\s*(?:片|件|支|个|只|枚|双)装", title)}
    if english_count := pack_size(title):
        counts.add(english_count)
    if len(counts) > 1:
        return None
    units = next(iter(counts), None)
    return title, f"{units}-count pack" if units else "listing unit", units


def catalog_record(html, url, name, checked, *, quantity=None):
    if not listing_url(url) or not name or quantity is not None and (type(quantity) is not int or quantity < 1):
        return None
    titles, sellers = fields(TITLE, html), list(dict.fromkeys(fields(SELLER, html)))
    prices = re.findall(PRICE, html, re.I | re.S)
    dispatch, supply = fields(ORIGIN_PATTERN, html), fields(SUPPLY_PATTERN, html)
    codes = fields(r'商品货号(?:<!---->)*[：:]\s*</span>\s*<span[^>]*>(\d{8,25})</span>', html)
    if any(len(values) != 1 for values in (titles, sellers, prices, dispatch, supply, codes)):
        return None
    title, seller = titles[0], sellers[0]
    identity, tier = product_identity(name, title), listed_tier(prices[0], quantity)
    if not identity or not tier or not seller:
        return None
    address = re.fullmatch(r"物流\s+(.{2,45}?)\s+至\s+(.{2,45}?)\s+快递\s*[:：].*", dispatch[0])
    variant = re.search(r'\bclass="sku-list"[^>]*>(.{1,1800}?)<div\b[^>]*\bclass="column-num"', html, re.S)
    stock = re.fullmatch(r"默认规格 库存([1-9]\d*)件", plain(variant[1])) if variant else None
    if (not address or not stock or not PROVINCE.match(address[1]) or not PROVINCE.match(address[2])
            or supply[0] != "货源 现货"
            or len(re.findall(r'\bclass="(?:sku-item|default-item)"', variant[1])) != 2):
        return None
    minimum, low, high, price = tier
    if int(stock[1]) < max(minimum, quantity or 0):
        return None
    variant_title, sales_unit, units = identity
    limits = f"{low}–{high}" if high is not None else f"{low}+"
    role, supplier_type, declaration = merchant_role(html, seller)
    role_evidence = ({"supplierRoleEvidence":{"field":"经销模式", "value":declaration, "scope":"merchant",
                       "seller":seller, "recordUrl":url, "checkedAt":checked}} if declaration else {})
    role_note = f" Merchant profile lists {supplier_type} (经销模式: {declaration})." if declaration else ""
    return {"label":"Published China wholesale item price", "value":cash("CNY",price), "amount":str(price),
            "priceRole":"china-wholesale-listing", "status":"sourced", "sourceName":SOURCE, "seller":seller,
            "sellerCountry":"CN", "country":"CN", "market":"Mainland China domestic wholesale", "shippingOrigin":address[1],
            "currency":"CNY", "unit":f"CNY per {sales_unit}", "salesUnit":sales_unit, "packQuantity":units,
            "minOrderQuantity":minimum, "tierMinQuantity":low, "tierMaxQuantity":high,
            "meetsRequestedQuantity":quantity >= minimum if quantity is not None else None,
            "supplierType":supplier_type, "manufacturerStatus":role, **role_evidence,
            "title":title, "condition":"new", "variant":variant_title, "sku":codes[0], "matchedSubject":name,
            "recordUrl":url, "source":url, "recordLocator":f"SKU {codes[0]} · default variant · price and minimum order",
            "checkedAt":checked, "observationDate":checked[:10], "availabilityStatus":"reported-available",
            "useForCost":False, "displayOnly":True,
            "conditions":f"Merchant quotes per {sales_unit}, with a minimum of {minimum} and a published price tier for {limits} sale units. "
                         "The listing names a mainland delivery destination. "
                         f"U.S. delivery, import charges and completed sales were not established.{role_note}"}


def lookup_catalog(name, request_deadline, *, quantity=None):
    if (not isinstance(name, str) or not 2 <= len(name.strip()) <= 150 or
            quantity is not None and (type(quantity) is not int or quantity < 1)):
        return [], []
    wanted = request_count(name)
    deadline = min(time.monotonic() + 8, request_deadline)
    checks, rows = [], []
    try:
        robots_url = ORIGIN + "/robots.txt"
        _, rules = read_public(robots_url, redirects=0, until=deadline, limit=60_000)
        if not re.search(r"(?im)^\s*user-agent\s*:", rules):
            raise SourceError("The publisher's public crawl policy could not be read.")
        robots = Robots(rules)
    except (SourceError, OSError, ValueError) as exc:
        return [], [{"sourceName":SOURCE,"url":ORIGIN,"status":"unavailable","checkedAt":now(),"reason":clipped(exc,180)}]
    known_urls = [WIPE_CATALOG] if wanted in (0, 25) else []
    search_deadline = min(deadline, time.monotonic() + 2) if known_urls else deadline
    urls = []
    try:
        if wanted is not None:
            term = f"卸妆湿巾 {wanted}片" if wanted else "卸妆湿巾"
        else:
            term = catalog_index().get(normalized(name), {}).get("zh") or name
        urls = discover(f"site:chinagoods.com/store/goodsdetail/ {term}", "zh-CN", limit=2,
                        accept=listing_url, until=search_deadline)
        suffix, zh = category_suffix(name)
        if not urls and suffix and suffix != normalized(name) and time.monotonic() < search_deadline:
            bilingual = normalized(name).removesuffix(suffix) + zh
            urls = discover(f"site:chinagoods.com/store/goodsdetail/ {bilingual}", "zh-CN", limit=2,
                            accept=listing_url, until=search_deadline)
    except (SourceError, OSError, ValueError) as exc:
        checks.append({"sourceName":SOURCE,"url":ORIGIN,"status":"unavailable","checkedAt":now(),"reason":clipped(exc,180)})
    urls = known_urls + urls
    for url in dict.fromkeys(candidate for candidate in urls if listing_url(candidate)):
        try:
            if not robots.allows(url):
                raise SourceError("The publisher's crawl policy excludes the product page.")
            pace(ORIGIN, max(1,robots.delay), deadline)
            final, html = read_public(url, redirects=0, until=deadline, limit=700_000)
            if final != url:
                raise SourceError("The publisher redirected away from the product listing.")
            checked = now()
            if row := catalog_record(html, url, name, checked, quantity=quantity):
                rows.append(row)
            checks.append({"sourceName":SOURCE,"url":url,"status":"confirmed" if row else "opened-no-match",
                           "checkedAt":checked,"reason":"Matched the listed variant, CNY tier and minimum for China domestic delivery."
                           if row else "The source did not confirm a single matching stocked variant, pack and price tier."})
        except (SourceError, OSError, ValueError) as exc:
            status = "blocked" if isinstance(exc, SourceHTTPError) and exc.status in (401,403,429) else "unavailable"
            checks.append({"sourceName":SOURCE,"url":url,"status":status,"checkedAt":now(),"reason":clipped(exc,180)})
    return rows, checks


def makeup_wipes(name, request_deadline):
    return lookup_catalog(name, request_deadline) if request_count(name) is not None else ([], [])

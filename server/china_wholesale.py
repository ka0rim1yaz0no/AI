"""Read one public wholesale variant with an explicit China-market price tier."""

import re
import time
from decimal import Decimal
from urllib.parse import urlsplit

from china_retail import fields, plain
from delivered_offers import cash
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


def catalog_record(html, url, name, checked):
    wanted = request_count(name)
    if wanted is None or not listing_url(url):
        return None
    titles, sellers = fields(TITLE, html), list(dict.fromkeys(fields(SELLER, html)))
    prices, dispatch, supply = fields(PRICE, html), fields(ORIGIN_PATTERN, html), fields(SUPPLY_PATTERN, html)
    codes = fields(r'商品货号(?:<!---->)*[：:]\s*</span>\s*<span[^>]*>(\d{8,25})</span>', html)
    if any(len(values) != 1 for values in (titles, sellers, prices, dispatch, supply, codes)):
        return None
    title, seller = titles[0], sellers[0]
    count = {int(value) for value in PACK.findall(title)}
    if (not re.search(r"卸妆湿巾", title) or re.search(r"补充装|空盒|收纳盒|干湿两用|样品|组合|套装", title)
            or len(count) != 1 or wanted and count != {wanted} or not seller):
        return None
    rate = re.fullmatch(r"[¥￥]\s*(\d{1,6}(?:\.\d{1,2})?)\s*≥\s*([1-9]\d{0,5})", prices[0])
    address = re.fullmatch(r"物流\s+(.{2,45}?)\s+至\s+(.{2,45}?)\s+快递\s*[:：].*", dispatch[0])
    variant = re.search(r'\bclass="sku-list"[^>]*>(.{1,1800}?)<div\b[^>]*\bclass="column-num"', html, re.S)
    if (not rate or not address or not variant or not PROVINCE.match(address[1]) or not PROVINCE.match(address[2])
            or supply[0] != "货源 现货" or not re.fullmatch(r"默认规格 库存[1-9]\d*件", plain(variant[1]))
            or len(re.findall(r'\bclass="(?:sku-item|default-item)"', variant[1])) != 2):
        return None
    units, minimum, price = count.pop(), int(rate[2]), Decimal(rate[1])
    if price <= 0:
        return None
    return {"label":"Published China wholesale pack price", "value":cash("CNY",price), "amount":str(price),
            "priceRole":"china-wholesale-listing", "status":"sourced", "sourceName":SOURCE, "seller":seller,
            "sellerCountry":"CN", "country":"CN", "market":"Mainland China domestic wholesale", "shippingOrigin":address[1],
            "currency":"CNY", "unit":f"CNY per {units}-wipe pack", "packQuantity":units, "minOrderQuantity":minimum,
            "condition":"new", "variant":f"{units}-count makeup remover wipes · {title}", "sku":codes[0], "matchedSubject":name,
            "recordUrl":url, "source":url, "recordLocator":f"SKU {codes[0]} · default variant · price and minimum order",
            "checkedAt":checked, "observationDate":checked[:10], "availabilityStatus":"reported-available",
            "useForCost":False, "displayOnly":True,
            "conditions":f"Merchant lists {units} wipes per pack, a minimum of {minimum} {'pack' if minimum == 1 else 'packs'}, and a mainland delivery destination. "
                         "U.S. delivery, import charges and completed sales were not established."}


def makeup_wipes(name, request_deadline):
    wanted = request_count(name)
    if wanted is None:
        return [], []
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
    urls = [WIPE_CATALOG] if wanted in (0, 25) else []
    if not urls:
        try:
            urls = discover(f"site:chinagoods.com 卸妆湿巾 {wanted}片", "zh-CN", limit=2, accept=listing_url)
        except (SourceError, OSError, ValueError) as exc:
            return [], [{"sourceName":SOURCE,"url":ORIGIN,"status":"unavailable","checkedAt":now(),"reason":clipped(exc,180)}]
    for url in dict.fromkeys(candidate for candidate in urls if listing_url(candidate)):
        try:
            if not robots.allows(url):
                raise SourceError("The publisher's crawl policy excludes the product page.")
            pace(ORIGIN, max(1,robots.delay), deadline)
            final, html = read_public(url, redirects=0, until=deadline, limit=700_000)
            if final != url:
                raise SourceError("The publisher redirected away from the product listing.")
            checked = now()
            if row := catalog_record(html, url, name, checked):
                rows.append(row)
            checks.append({"sourceName":SOURCE,"url":url,"status":"confirmed" if row else "opened-no-match",
                           "checkedAt":checked,"reason":"Matched the listed variant, CNY tier and minimum for China domestic delivery."
                           if row else "The source did not confirm a single matching stocked variant, pack and price tier."})
        except (SourceError, OSError, ValueError) as exc:
            status = "blocked" if isinstance(exc, SourceHTTPError) and exc.status in (401,403,429) else "unavailable"
            checks.append({"sourceName":SOURCE,"url":url,"status":status,"checkedAt":now(),"reason":clipped(exc,180)})
    return rows, checks

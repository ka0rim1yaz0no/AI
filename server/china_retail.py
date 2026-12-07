"""Read exact mainland listings and domestic delivery terms on Shanghai9."""

from decimal import Decimal
from html import unescape
import re
import time
import unicodedata
from urllib.parse import urlsplit

from site_crawl import Robots, pace
from sources import SourceError, now, read_public


HOSTS = {"www.shanghai9.com", "m.shanghai9.com"}
MOBILE = "https://m.shanghai9.com"
DELIVERY = MOBILE + "/en_m/payment-delivery/"
PATH = re.compile(r"/(?:en|cn|en_m|cn_m)/(?P<slug>[a-z0-9]+(?:-[a-z0-9]+)*\.html)")
SIZE = re.compile(r"(\d{1,4}(?:\.\d{1,3})?)\s*(ml|l|毫升|升)", re.I)
BOTTLE_SUFFIX = re.compile(r"(?:^|\s|\()" + SIZE.pattern + r"\)?$", re.I)
CNY = re.compile(r"(?:CN[¥￥]|[¥￥])\s*(\d{1,7}(?:,\d{3})*\.\d{2})")
STORE = "Shanghai9"


def accepts(url):
    try:
        candidate = urlsplit(url)
        return (candidate.scheme == "https" and candidate.netloc in HOSTS and not candidate.query
                and not candidate.fragment and PATH.fullmatch(candidate.path) is not None)
    except (ValueError, TypeError, AttributeError):
        return False


def plain(fragment):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", fragment or "")).split())


def fields(pattern, html):
    return [plain(value) for value in re.findall(pattern, html, re.I | re.S)]


def title_key(value):
    return " ".join(re.findall(r"[\w]+", unicodedata.normalize("NFKC", value).casefold()))


def milliliters(match):
    return Decimal(match[1]) * (1000 if match[2].lower() in ("l", "升") else 1)


def exact_offer(html, url, subject):
    canonicals = fields(r'<link\b[^>]*\brel=["\']canonical["\'][^>]*\bhref=["\']([^"\']+)["\']', html)
    forms = re.findall(r'<form\b[^>]*\bid=["\']product_addtocart_form["\'][^>]*>(.*?)</form\s*>', html, re.I | re.S)
    if canonicals != [url] or len(forms) != 1:
        return None
    form = re.sub(r"<script\b[^>]*>.*?</script\s*>", "", forms[0], flags=re.I | re.S)
    names = fields(r"<h1\b[^>]*>(.*?)</h1\s*>", form)
    ids = fields(r'<input\b[^>]*\bname=["\']product["\'][^>]*\bvalue=["\'](\d{1,10})["\']', form)
    stock = fields(r'<p\b[^>]*\bclass=["\'][^"\']*\bavailability\s+in-stock\b[^"\']*["\'][^>]*>.*?<span\b[^>]*>(.*?)</span\s*>\s*</p\s*>', form)
    specs = re.findall(r'<table\b[^>]*\bid=["\']product-attribute-specs-table["\'][^>]*>(.*?)</table\s*>', html, re.I | re.S)
    sizes = fields(r"<tr\b[^>]*>\s*<th\b[^>]*>\s*(?:Size|大小|容量)\s*</th\s*>\s*<td\b[^>]*>(.*?)</td\s*>", specs[0]) if len(specs) == 1 else []
    if len(names) != 1 or len(ids) != 1 or stock not in (["In stock"], ["有库存"]) or len(sizes) != 1:
        return None
    title, product_id, size = names[0], ids[0], sizes[0]
    published_size = SIZE.fullmatch(size)
    if not title or not published_size:
        return None
    if subject not in (url, ""):
        title_size = BOTTLE_SUFFIX.search(title)
        if title_size and milliliters(title_size) != milliliters(published_size):
            return None
        comparison = title[:title_size.start()].strip(" ,-") if title_size else title
        requested_size = BOTTLE_SUFFIX.search(subject)
        name = subject[:requested_size.start()].strip(" ,-") if requested_size else subject
        if title_key(name) != title_key(comparison) or (requested_size and milliliters(requested_size) != milliliters(published_size)):
            return None
    prices = fields(r'<span\b[^>]*\bid=["\']product-price-' + product_id + r'["\'][^>]*>(.*?)</span\s*>', form)
    price = CNY.fullmatch(prices[0]) if len(prices) == 1 else None
    if not price or (amount := Decimal(price[1].replace(",", ""))) <= 0:
        return None
    return title, product_id, size, amount


def domestic_rate(html, amount):
    """Match the downtown Shanghai order-value tiers in the retailer's table."""
    tables = re.findall(r"<table\b[^>]*>(.*?)</table\s*>", html, re.I | re.S)
    for table in tables:
        if not re.search(r"\bShipping Time Shipping Fee\b", plain(table)):
            continue
        matching = []
        for line in re.findall(r"<tr\b[^>]*>(.*?)</tr\s*>", table, re.I | re.S):
            cells = fields(r"<t[dh]\b[^>]*>(.*?)</t[dh]\s*>", line)
            if not cells:
                continue
            tier = re.fullmatch(r"Shanghai Downtown Area Order Value ([<≥])\s*(\d{1,6})", cells[0])
            if tier:
                matching.append((tier[1], Decimal(tier[2]), cells))
        lower = [row for row in matching if row[0] == "<"]
        upper = [row for row in matching if row[0] == "≥"]
        if len(lower) != 1 or len(upper) != 1 or lower[0][1] != upper[0][1]:
            continue
        cutoff = lower[0][1]
        if amount >= cutoff and "FREE" in upper[0][2]:
            return Decimal(0), f"at least CNY {cutoff}"
        rates = [cell for cell in lower[0][2][1:] if re.fullmatch(r"\d{1,5}(?:\.\d{2})?", cell)]
        if amount < cutoff and len(rates) == 1:
            return Decimal(rates[0]), f"under CNY {cutoff}"
    return None


def observations(url, subject):
    """Return the available exact variant and an optional China-only delivery scenario."""
    if not accepts(url):
        return []
    name = str(subject.get("name") or "") if isinstance(subject, dict) else str(subject or "")
    if not name:
        return []
    slug = PATH.fullmatch(urlsplit(url).path)["slug"]
    locale = "cn_m" if re.search(r"[\u3400-\u9fff]", name) else "en_m"
    source = f"{MOBILE}/{locale}/{slug}"
    deadline = time.monotonic() + 9
    robots_url = MOBILE + "/robots.txt"
    final, rules = read_public(robots_url, redirects=0, limit=60_000, until=deadline)
    if final != robots_url or not re.search(r"(?im)^\s*user-agent\s*:", rules):
        raise SourceError("The China retailer's public crawl policy was unavailable.")
    policy = Robots(rules)

    def read(target):
        if not policy.allows(target):
            raise SourceError("The China retailer's crawl policy disallows that page.")
        pace(MOBILE, policy.delay, deadline)
        final, page = read_public(target, redirects=0, limit=500_000, until=deadline)
        if final != target:
            raise SourceError("The China retailer redirected away from the exact record.")
        return page

    offer = exact_offer(read(source), source, source if name == url else name)
    if not offer:
        return []
    delivery = read(DELIVERY)
    policy_text = plain(delivery)
    if not re.search(r"most major cities China-wide", policy_text, re.I) or not re.search(r"China bank accounts in RMB only", policy_text, re.I):
        raise SourceError("The mainland China seller market could not be confirmed on the retailer's policy.")
    title, product_id, size, amount = offer
    stamp = now()
    variant = title if BOTTLE_SUFFIX.search(title) else f"{title} ({size})"
    price = {
        "label": "Mainland China retail asking price", "value": f"CNY {amount:,.2f}", "amount": str(amount),
        "source": source, "recordUrl": source,
        "recordLocator": f"Product {product_id} · product-price-{product_id} · Size and stock",
        "sourceName": STORE, "seller": STORE, "country": "CN", "market": "mainland China",
        "marketRecordUrl": DELIVERY, "currency": "CNY", "variant": variant, "sku": product_id,
        "unit": "listed bottle", "packSize": size, "checkedAt": stamp, "observationDate": stamp[:10],
        "status": "sourced", "availabilityStatus": "reported-available", "priceRole": "merchant-retail-ask",
        "useForCost": False, "displayOnly": True, "actionablePrice": False,
        "conditions": "Available retail listing for domestic delivery in mainland China. The listed amount excludes delivery and does not establish a wholesale price, export eligibility, manufacturing origin or international freight.",
    }
    rows = [price]
    if rate := domestic_rate(delivery, amount):
        fee, tier = rate
        rows.append({
            **price, "label": "Downtown Shanghai domestic delivery", "value": f"CNY {fee:,.2f}", "amount": str(fee),
            "source": DELIVERY, "recordUrl": DELIVERY, "recordLocator": f"Shipping Rates · Shanghai Downtown Area · order {tier}",
            "unit": "per domestic order", "market": "downtown Shanghai, mainland China", "quantity": 1,
            "priceRole": "china-domestic-shipping", "conditions": f"Retailer rate for the downtown Shanghai delivery zone on an order {tier}. Uses one listed {size} bottle as the comparison order. Other destinations and international delivery are separate.",
        })
    return rows

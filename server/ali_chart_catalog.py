"""Dated, secondary AliExpress price observations from ChartBuy public pages.

Follow the English category, brand and product directories and their product links.
The query stays local. Never request a search URL, API, or affiliate redirect.
Country-level shipping metadata stays separate from destination checkout,
seller location, duty and sales evidence.
"""
from collections import OrderedDict
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal
from email.utils import parsedate_to_datetime
import json
import math
import os
import re
import threading
import time

from affiliate_price_search import RESTRICTED_PRICE
from marketplace_directory import record_restriction
from site_crawl import Robots, ShopPage, WALL, pace
from site_products import Markup, types, values
from sources import SourceHTTPError, now, read_public


BASE = "https://www.chartbuy.com"
DIRECTORY = "/sitemaps/en-hubs.xml"
INDEX = "/sitemap.xml"
PAGE = re.compile(r"/sitemaps/en-products-[1-9]\d?\.xml")
ROBOTS = "/robots.txt"
HUB = re.compile(r"/(?:brands/[a-z0-9-]{1,80}|categories/[a-z0-9-]{1,80}(?:/[a-z0-9-]{1,80})?)")
ITEM = re.compile(r"/products/([a-z0-9-]{1,160})-(100[0-9]{12,15})-([1-9][0-9]{10,20})")
_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="chart-catalog")
_LOCK = threading.RLock()
_CACHE = OrderedDict()
_PENDING = {}
_PAUSED_UNTIL = 0.0

# Expand navigation vocabulary only. Prices must still match the original query.
_CATEGORIES = {
    "luggage-travel-organizers": "packing suitcase luggage-cubes",
    "cookware-tumblers": "mug cup bottle flask pan skillet lunchbox",
    "skincare-makeup": "cosmetics wipes lipstick mascara moisturizer",
    "meters-soldering": "multimeter oscilloscope solder thermometer tester",
    "keyboards-mice": "mouse keycap keypad",
    "earphones-headphones": "earbud headset iem",
    "phones-cases": "smartphone iphone",
    "gan-chargers": "charging",
    "shoes": "footwear trainer",
    "boards-sensors-modules": "microcontroller arduino raspberry pcb",
    "coffee-espresso": "grinder brewer",
    "smartwatch-wearables": "fitness-tracker",
    "power-tools": "drill screwdriver saw",
    "cctv-ip-cameras": "webcam",
    "hair-styling-grooming": "comb trimmer shaver razor hairdryer",
    "running-casual-sneakers": "trainer sneaker footwear",
    "crossbody-tote-handbags": "purse handbag",
    "pet-garden-decor": "dog cat pet ornament",
    "home-organization": "shelving storage bin hanger",
    "led-strips-smart-bulbs": "led bulb strip",
    "gamepads-handhelds": "console gamepad controller joystick",
    "desk-file-organizers": "folder binder",
    "figures-plush-collectibles": "plushie figurine stuffed animal",
    "camera-photo": "lens tripod gimbal",
    "personal-care": "toothbrush irrigator",
}


def _hubs(query, paths):
    from product_prices import words

    wanted = words(query)
    head = words(query.split()[-1])
    ranked = []
    for path in paths:
        leaf = path.rsplit("/", 1)[1]
        label = words(leaf)
        if path.startswith("/brands/"):
            score = 20 if label and label <= wanted else 0
        else:
            relevant = label | words(_CATEGORIES.get(leaf, ""))
            score = 3 * len(wanted & relevant) + 4 * len(head & relevant)
            if score and path.count("/") == 3:
                score += 1
        if score:
            ranked.append((score, path))
    # When the noun matches, avoid another department sharing only an adjective.
    cutoff = 6 if any(7 <= score < 20 for score, _ in ranked) else 1
    return [path for score, path in sorted(ranked, reverse=True)[:2] if score >= cutoff]


def _price_date(value, checked):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:T.{5,31})?", value):
        return None
    try:
        at = datetime.fromisoformat(checked.replace("Z", "+00:00"))
        start = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not start.tzinfo:
            if len(value) != 10:
                return None
            start = start.replace(tzinfo=timezone.utc)
        start = start.astimezone(timezone.utc)
        if start <= at and (at.date() - start.date()).days <= 14:
            return start.date().isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    return None


class _DirectoryPage(ShopPage):
    """Prices within one listing card are queue hints, never output data."""
    def __init__(self):
        super().__init__()
        self.hints = {}
        self._start = None
        self._amount = None

    def handle_starttag(self, tag, attrs):
        super().handle_starttag(tag, attrs)
        if tag == "article" and not self.hidden:
            self._start, self._amount = len(self.links), None

    def handle_data(self, data):
        super().handle_data(data)
        if self._start is not None and not self.hidden and self._amount is None:
            if price := re.fullmatch(r"\$([0-9]{1,8}(?:\.[0-9]{1,2})?)", data.strip()):
                self._amount = float(price[1])

    def handle_endtag(self, tag):
        super().handle_endtag(tag)
        if tag == "article" and self._start is not None:
            paths = {link["url"] for link in self.links[self._start:] if ITEM.fullmatch(link["url"])}
            if len(paths) == 1 and self._amount:
                self.hints[paths.pop()] = self._amount
            self._start = None


class _OfferPage(ShopPage):
    def flush(self):
        # ShopPage normally discards short lines and moves headings to a
        # separate list. Preserve boundaries, not loose navigation prices.
        text=" ".join(" ".join(self.words).split())
        if len(self.passages)<55 and text.casefold() in {"similar products","related products"}:
            self.passages.append(text)
        super().flush()


def _offer_header(page):
    # The number of navigation links changes. Stop at the end of the offer
    # rather than including another option, a chart or a tariff calculator.
    price_seen=False
    for text in page.passages[:40]:
        if (re.search(r"Similar Products|Related Products|All-Time Low\s*\(",text,re.I)
                or price_seen and re.search(r"View Deal on AliExpress|90-Day Price Proof|Tariff Calculator",text,re.I)):
            break
        price_seen |= bool(re.match(r"^\$\d+(?:\.\d{1,2})?(?: Reference List Price|$)",text))
        yield text


def _tracked_terms(product, page, row):
    """Keep dated tracker metadata for the exact SKU. Never infer a ZIP quote.

    An unlabelled price, a welcome price, or a comparison/list price cannot
    stand in for the returning-member price. Check the visible terms against
    the same in-stock JSON-LD product, SKU, currency, price and date.
    """
    offer = product["offers"]
    if (str(product.get("sku","")) != row["sku"] or not row.get("store")
            or offer.get("itemCondition") != "https://schema.org/NewCondition"
            or any(offer.get(k) for k in ("eligibleCustomerType", "eligibleTransactionVolume",
                                          "priceSpecification", "eligibleRegion", "ineligibleRegion"))
            or not offer.get("priceValidUntil")):
        return {}
    passages = list(_offer_header(page))
    # Only the publisher's known checkout disclaimer is innocuous. A new
    # qualifier such as "with coupon" must not become a regular price.
    labels = [i for i,text in enumerate(passages) if re.fullmatch(
        r'\*?\s*Regular returning-member price(?:\s*\(logged-out 1-time "Welcome Deal", '
        r'SKU option, or live FX may show lower/different checkout prices\))?\.?',text,re.I)]
    if len(labels)!=1 or not 0<labels[0]<len(passages)-1:
        return {}
    i = labels[0]
    amount = re.fullmatch(r"\$([0-9]{1,8}(?:\.\d{1,2})?)(?: Reference List Price\s*:\s*\$[0-9]{1,8}(?:\.\d{1,2})?)?",
                          passages[i-1])
    day = re.fullmatch(r"Data updated\s*:\s*(\d{4}-\d{2}-\d{2})",passages[i+1])
    if not amount or float(amount[1])!=row["price"] or not day or day[1]!=row["priceDate"]:
        return {}
    fields = {"trackedRegular":True, "trackedAt":offer["validFrom"], "trackedUntil":offer["priceValidUntil"]}
    details = offer.get("shippingDetails")
    if (not isinstance(details,dict) or details.get("@type")!="OfferShippingDetails"
            or set(details)-{"@type","shippingRate","shippingDestination","deliveryTime"}
            or details.get("shippingDestination")!={"@type":"DefinedRegion","addressCountry":"US"}):
        return fields
    rate = details.get("shippingRate")
    if (isinstance(rate,dict) and set(rate)=={"@type","value","currency"}
            and rate["@type"]=="MonetaryAmount" and rate["currency"]=="USD"
            and re.fullmatch(r"[0-9]{1,8}(?:\.\d{1,2})?",str(rate["value"]))):
        fields.update(countryShipping=float(rate["value"]), shippingCountry="US")
    return fields


def _coupon_scenario(body,page,row):
    """Cross-check a visible US coupon with its SKU's published schedule.

    The tracker can say 'Applied' before the event starts. Never update the
    base price or compute freight, duties or profit from this conditional lead.
    """
    visible=[m for text in _offer_header(page) if (m:=re.fullmatch(
        r"Final Est\. Price:\s*\$(\d{1,8}\.\d{2})\s*\(\s*with code ([A-Z0-9_-]{3,28})\s*\)",text))]
    if len(visible)!=1:
        return
    price,code=visible[0].groups()
    # Decode data only. Do not execute any script or follow an affiliate URL.
    options=[]
    for script in re.finditer(r'<script\b[^>]*>\s*self\.__next_f\.push\((\[1,.*?\])\)\s*;?\s*</script>',
                              body, re.S):
        data=script[1]
        if len(data)>160000 or 'bestPromo' not in data:
            continue
        try:
            block=json.loads(data)[1]
            if not isinstance(block,str):
                continue
            record=json.loads(block.partition(":")[2])
            if not isinstance(record,list) or len(record)!=4 or not isinstance(record[3],dict):
                continue
            fields=record[3]
        except (ValueError,RecursionError,IndexError):
            continue
        if (fields.get("marketplace")=="aliexpress" and fields.get("productId")==row["listingId"]
                and fields.get("skuId")==row["sku"]):
            options.append(fields)
    if len(options)!=1:
        return
    fields=options[0]
    promo=fields.get("bestPromo")
    if (fields.get("currentPriceUsd")!=row["price"] or fields.get("isOutOfStock") is not False
            or fields.get("storeCoupon") or fields.get("activeReplacement")
            or not isinstance(promo,dict) or promo.get("code")!=code or promo.get("countries")!="US"
            or promo.get("isActive") is not True or RESTRICTED_PRICE.search(str(promo.get("campaignName","")))
            or any(not re.fullmatch(r"\d{1,8}\.\d{2}",str(promo.get(k))) for k in ("minSpendUsd","discountUsd"))):
        return
    minimum,discount=Decimal(str(promo["minSpendUsd"])),Decimal(str(promo["discountUsd"]))
    base=Decimal(str(row["price"]))
    if not (0<minimum<=base and 0<discount<base and base-discount==Decimal(price)):
        return
    try:
        start,end,checked=(datetime.fromisoformat(t.replace("Z","+00:00")) for t in (
            promo["startsAt"].removeprefix("$D"),promo["expiresAt"].removeprefix("$D"),row["checkedAt"]))
        if (not all(d.tzinfo for d in (start,end,checked)) or start>=end or end<=checked or
                start>checked+timedelta(days=14) or start.date()>date.fromisoformat(row["_tracked"]["trackedUntil"])):
            return
    except (KeyError,AttributeError,ValueError,TypeError,OverflowError):
        return
    return {"sku":row["sku"],"listingId":row["listingId"],"code":code,"minimum":float(minimum),
            "discount":float(discount),"itemPrice":float(price),"startsAt":start.isoformat(),
            "expiresAt":end.isoformat(),"country":"US","currency":"USD"}


def _selected_option(product, page):
    """Explicit selected option for this SKU, never an inferred model from the title.

    Return None for contradictory labels, empty text for no selection. Product
    markup here was already bound to the exact path, price, seller and SKU.
    """
    properties = product.get("additionalProperty", [])
    if isinstance(properties, dict):
        properties = [properties]
    labels = []
    if isinstance(properties, list):
        for prop in properties:
            if (isinstance(prop, dict) and prop.get("@type") == "PropertyValue"
                    and str(prop.get("name")).casefold() in {"selected option", "selected variant", "sku option"}):
                labels.append(prop.get("value"))
    for text in _offer_header(page):
        if match := re.fullmatch(r"SKU\s*:?\s*([0-9]{11,21})\s*[·|]\s*Selected (?:option|variant)\s*:\s*(.+)", text, re.I):
            if match[1] == str(product["sku"]):
                labels.append(match[2])
    if any(not isinstance(v, str) or not v.isprintable() or not 1 <= len(v.strip()) <= 280
           or RESTRICTED_PRICE.search(v) for v in labels):
        return None
    choices = {" ".join(v.casefold().split()) for v in labels}
    if len(choices) > 1:
        return None
    return " ".join(labels[0].split()) if labels else ""


def _product(path, body, page, checked):
    """Bind one regular tracker price to the same page, item and variant."""
    match = ITEM.fullmatch(path)
    parser = Markup()
    parser.feed(body)
    parser.close()
    products = [value for root, _ in parser.roots for value in values(root)
                if isinstance(value, dict) and types(value) == {"Product"} and value.get("url") == BASE + path]
    if len(products) != 1 or any(url != BASE + path for url,_ in parser.canonical):
        return None
    product = products[0]
    offer = product.get("offers")
    title = product.get("name")
    if (not match or not isinstance(title, str) or not 2 <= len(title.strip()) <= 400
            or RESTRICTED_PRICE.search(title)
            or str(product.get("sku", match[3])) != match[3]
            or not isinstance(offer, dict) or types(offer) != {"Offer"}
            or offer.get("url") != BASE + path or offer.get("priceCurrency") != "USD"
            or offer.get("availability") != "https://schema.org/InStock"
            or any(offer.get(k) for k in ("validForMemberTier", "couponCode", "eligibleQuantity", "discountCode"))
            or not isinstance(offer.get("seller"), dict) or offer["seller"].get("name") != "AliExpress"):
        return None
    day = _price_date(offer.get("validFrom"), checked)
    price = str(offer.get("price"))
    if not day or not re.fullmatch(r"[0-9]{1,8}(?:\.[0-9]{1,2})?", price) or float(price) <= 0:
        return None
    if "priceValidUntil" in offer:
        try:
            if date.fromisoformat(str(offer["priceValidUntil"])) < date.fromisoformat(checked[:10]):
                return None
        except ValueError:
            return None
    row = {"listingId": match[2], "title": " ".join(title.split()), "sku": match[3],
           "url": "https://www.aliexpress.com/item/" + match[2] + ".html",
           "referenceUrl": BASE + path, "sourceMethod": "ChartBuy", "price": float(price),
           "currency": "USD", "checkedAt": checked, "priceDate": day}
    stores=set()
    for text in _offer_header(page):
        store = re.search(r"\bChartBuy .{1,60}\bAliExpress ([^·<>]{2,90}) · ", text)
        if not store:
            # A standalone badge identifies the shop only. It says nothing
            # about its origin, the selected option or shipping terms.
            store = re.fullmatch(
                r"([^·<>]{2,90}) · (?:[A-D]-Tier High-Volume Verified|"
                r"Verified Marketplace Seller|Check Recent Photo Reviews)", text)
        if store and store[1].strip():
            stores.add(store[1].strip())
    if len(stores)==1:
        row["store"]=stores.pop()
    # Kept private until an explicit selection or crosswalk binds the SKU.
    if terms := _tracked_terms(product,page,row):
        terms["_option"] = _selected_option(product, page)
        row["_tracked"] = terms
        if scenario:=_coupon_scenario(body,page,row):
            terms["couponScenario"]=scenario
    return row


def _retry_delay(value):
    if re.fullmatch(r"[0-9]{1,8}", str(value)):
        return int(value)
    try:
        return parsedate_to_datetime(str(value)).timestamp() - time.time()
    except (ValueError, OverflowError, OSError):
        return 300


def _read(path, policy, deadline):
    global _PAUSED_UNTIL
    url = BASE + path
    if record_restriction(url) or not (path in (ROBOTS, DIRECTORY, INDEX) or PAGE.fullmatch(path)
                                       or HUB.fullmatch(path) or ITEM.fullmatch(path)):
        return None
    pace(BASE, policy.delay if policy else .15, deadline)
    if time.monotonic() < _PAUSED_UNTIL:
        return None
    try:
        limit = 64_000 if path == ROBOTS else 3_200_000 if PAGE.fullmatch(path) else 1_200_000
        final, body = read_public(url, redirects=0, until=min(deadline, time.monotonic() + 4),
                                  limit=limit, socket_timeout=3)
    except SourceHTTPError as exc:
        if exc.status in (401, 403, 429, 503):
            delay = _retry_delay(exc.retry_after)
            with _LOCK:
                _PAUSED_UNTIL = max(_PAUSED_UNTIL, time.monotonic() + max(60, delay))
                if exc.status in (429,503) and ITEM.fullmatch(path):
                    return _recent_observation(path)
        return None
    if final != url or WALL.search(body[:3000]):
        return None
    if path == ROBOTS:
        if not re.search(r"(?im)^\s*user-agent\s*:", body) or "<html" in body.lower():
            return None
        rules = Robots(body)
        rules.product_index = bool(re.search(r"(?im)^sitemap:\s*https://www\.chartbuy\.com/sitemap\.xml\s*$", body))
        return rules
    if path == INDEX or PAGE.fullmatch(path):
        pattern = PAGE if path == INDEX else ITEM
        paths = dict.fromkeys(p for p in re.findall(r"<loc>https://www\.chartbuy\.com(/[^<]{1,222})</loc>", body)
                              if pattern.fullmatch(p))
        # Public paths only. Neither the sitemap timestamp nor the slug is evidence of price.
        return tuple(paths)[:12 if path == INDEX else 10000]
    if path == DIRECTORY:
        return tuple(dict.fromkeys(p for p in re.findall(
            r"<loc>https://www\.chartbuy\.com(/[^<]{1,180})</loc>", body) if HUB.fullmatch(p)))[:400]
    page = _DirectoryPage() if HUB.fullmatch(path) else _OfferPage()
    page.feed(body)
    page.close()
    if page.password or page.robots & {"noindex", "none"} or WALL.search(page.title):
        return None
    if ITEM.fullmatch(path):
        return _product(path, body, page, now())
    if "nofollow" in page.robots:
        return None
    labels = {}
    for link in page.links:
        target, text = link["url"], link["text"]
        if ITEM.fullmatch(target) and len(text) > len(labels.get(target, "")):
            labels[target] = text
    return tuple((target, label, page.hints.get(target, math.inf))
                 for target, label in labels.items())[:100]


def _recent_observation(path):
    """Only a currently valid public comparison survives a temporary pause."""
    expires, row, _ = _CACHE.get(path, (0,None,0))
    if (expires>time.monotonic() and isinstance(row,dict)
            and row.get("_tracked",{}).get("trackedRegular")):
        return {**row,"recheckDeferred":True}
    return None


def _complete(path, future):
    with _LOCK:
        _PENDING.pop(path, None)
        if future.cancelled() or future.exception():
            return
        result = future.result()
        if isinstance(result,dict) and result.get("recheckDeferred"):
            return  # Never extend the lifetime of an earlier observation.
        ttl = 60 if not result else 900 if path == ROBOTS else 43200 if PAGE.fullmatch(path) or path == INDEX else 3600
        clock = time.monotonic()
        _CACHE[path] = (clock + ttl, result, clock)
        _CACHE.move_to_end(path)
        while len(_CACHE) > 160:
            # Keep the shared path indexes through bursts of unrelated item checks.
            oldest = next(p for p in _CACHE if not PAGE.fullmatch(p) and p != INDEX)
            del _CACHE[oldest]


def _load(paths, deadline, refresh_after, policy=None):
    """Share in-flight public-page reads across users. Cache no user queries."""
    results, pending = {}, {}
    queue = [p for p in paths if not policy or policy.allows(BASE + p)]
    while queue or pending:
        # A single user cannot fill the queue. Other searches can join an
        # in-flight request even if all available readers are busy.
        with _LOCK:
            for path in queue.copy():
                expiry, cached, observed = _CACHE.get(path, (0, None, 0))
                clock = time.monotonic()
                # A previous read may share a coarse clock tick with Refresh.
                if observed > refresh_after and expiry > clock:
                    results[path] = cached
                elif path in _PENDING:
                    pending[_PENDING[path]] = path
                elif _PAUSED_UNTIL>clock and ITEM.fullmatch(path):
                    results[path] = _recent_observation(path)
                elif len(pending) < 3 and len(_PENDING) < 12 and _PAUSED_UNTIL <= clock < deadline:
                    task = _POOL.submit(_read, path, policy, deadline)
                    _PENDING[path] = task
                    pending[task] = path
                    task.add_done_callback(lambda f, key=path: _complete(key, f))
                else:
                    continue
                queue.remove(path)
        if not pending:
            break
        done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
        if not done:
            break
        for task in done:
            path = pending.pop(task)
            if not task.cancelled() and not task.exception():
                results[path] = task.result()
    return results


def _deeper_candidates(query, wanted, policy, until, existing):
    """Fill sparse brand pages from the published sitemap without submitting user text."""
    from product_prices import MODEL_CODE, product_tokens

    if not getattr(policy, "product_index", False) or not policy.allows(BASE + "/products/"):
        return []
    required = wanted - {"kit", "set", "bundle"} if MODEL_CODE.search(query) else wanted
    # Cheap prefix check before normalizing a path. Punctuation can split model numbers.
    keys = re.findall(r"[a-z]{3,}", " ".join(sorted(required)))
    if not keys:
        return []
    key = max(keys, key=len)
    if key.endswith("y"):
        key = key[:-1]
    if key == "makeup":
        key = "make"
    maps = _load([INDEX], until, 0, policy).get(INDEX) or ()
    pages = _load(maps, until, 0, policy)
    candidates = []
    for page in maps:
        for path in pages.get(page) or ():
            if key not in path[10:] or path in existing:
                continue
            if time.monotonic() >= until:
                break
            slug = ITEM.fullmatch(path)[1]
            tokens = product_tokens(slug)
            if not required <= tokens:
                continue
            # Prioritize the named item over compatibility parts. Always read the record.
            parts = bool((tokens - required) & {"replacement", "accessory", "spare", "tip", "insert", "case"})
            candidates.append((parts, not wanted <= tokens, len(tokens - required), path))
            if len(candidates) >= 100:
                break
        if len(candidates) >= 100 or time.monotonic() >= until:
            break
    return [entry[-1] for entry in sorted(candidates)]


def _sku_anchors(anchors):
    """Keep observed, unambiguous US / global / SKU bindings only."""
    if not isinstance(anchors,(tuple,list)):
        return {}
    valid={}
    for row in anchors[:20]:
        if not isinstance(row,dict) or any(
                not isinstance(row.get(k),str) or not 1<=len(row[k].strip())<=400 or not row[k].isprintable()
                for k in ("url","globalUrl","sku","variant","title","store")):
            continue
        item=re.fullmatch(r"https://www\.aliexpress\.com/item/(100[0-9]{12,15})\.html",row["globalUrl"])
        if (not item or (row["url"]!=row["globalUrl"] and not re.fullmatch(r"https://www\.aliexpress\.us/item/[1-9][0-9]{7,21}\.html",row["url"]))
                or not re.fullmatch(r"[1-9][0-9]{10,20}",row["sku"])):
            continue
        key=(item[1],row["sku"])
        lead={k:row[k] for k in ("url","globalUrl","variant","title","store")}
        if valid.setdefault(key,lead)!=lead:
            valid[key]=None
    return {key:value for key,value in valid.items() if value}


def _distinct_items_first(paths, limit):
    """Spend the existing page budget on different listings before sibling SKUs."""
    seen, first, siblings = set(), [], []
    for path in paths:
        item = ITEM.fullmatch(path)[2]
        if item in seen:
            siblings.append(path)
        else:
            seen.add(item)
            first.append(path)
            if len(first) == limit:
                return first
    return first + siblings[:limit-len(first)]


def lookup_skus(anchors, deadline, refresh=False):
    """Reopen the exact indexed variant, never the listing's cheapest sibling.

    Only public paths already in the publisher directory are requested.
    A historic anchor supplies identifiers, not checkout data or a price.
    """
    start=time.monotonic()
    if (os.getenv("AISSISTLY_OFFLINE","").lower() in {"yes","true","1"}
            or not math.isfinite(deadline) or start>=deadline):
        return []
    leads=_sku_anchors(anchors)
    if not leads:
        return []
    until=min(deadline,start+8)
    discovery_until=until-min(1.4,(until-start)/3)
    policy=_load([ROBOTS],discovery_until,0).get(ROBOTS)
    if not policy or not policy.allows(BASE+"/products/"):
        return []
    def matching(paths):
        for path in paths:
            if (path.rsplit("-",1)[-1] in skus and (match:=ITEM.fullmatch(path))
                    and (match[2],match[3]) in leads and policy.allows(BASE+path)):
                found.setdefault((match[2],match[3]),set()).add(path)

    skus={sku for _,sku in leads}
    found={}
    if getattr(policy,"product_index",False):
        maps=_load([INDEX],discovery_until,0,policy).get(INDEX) or ()
        for paths in _load(maps,discovery_until,0,policy).values():
            matching(paths or ())
            if time.monotonic()>=until:
                return []
    # A missing sibling must not spend the time needed to reopen a known SKU.
    # Reserve a full socket timeout for that item before exploring more hubs.
    hubs_until=min(discovery_until,until-3) if found else discovery_until
    if len(found)<len(leads) and time.monotonic()<hubs_until:
        directory=_load([DIRECTORY],hubs_until,0,policy).get(DIRECTORY) or ()
        hubs=dict.fromkeys(path for key,lead in leads.items() if key not in found
                           for path in _hubs(lead["title"],directory))
        for links in _load(list(hubs)[:3],hubs_until,0,policy).values():
            matching(path for path,_,_ in links or ())
    # Multiple different slugs for the same pair could be a repurposed listing.
    targets={next(iter(paths)):key for key,paths in found.items() if len(paths)==1}
    records=_load(_distinct_items_first(targets,10),until,start if refresh else 0,policy)
    rows=[]
    def identity(text):
        return "".join(re.findall(r"\w+",text.casefold()))
    for path,row in records.items():
        pair=targets[path]
        lead=leads[pair]
        if (not row or (row["listingId"],row["sku"])!=pair or row["url"]!=lead["globalUrl"]
                or not _price_date(row["priceDate"],now())
                or not identity(lead["title"]) or not identity(lead["store"])
                or identity(row["title"])!=identity(lead["title"])
                or identity(row.get("store",""))!=identity(lead["store"])):
            continue
        clean = {k:v for k,v in row.items() if k!="_tracked"}
        terms = row.get("_tracked", {})
        selected = terms.get("_option", "")
        if selected is None or selected and identity(selected) != identity(lead["variant"]):
            continue
        rows.append({**clean,**{k:v for k,v in terms.items() if k != "_option"},
                     "url":lead["url"],"globalUrl":lead["globalUrl"],
                     "variant":lead["variant"],"comparisonOnly":True})
    return sorted(rows,key=lambda row:(row["price"],row["listingId"],row["sku"]))


def search_catalog(query, deadline, refresh=False):
    """Return dated price references only, never delivered offers."""
    if (not isinstance(query, str) or not query.strip() or len(query) > 180
            or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"yes", "true", "1"}
            or not math.isfinite(deadline) or deadline <= time.monotonic()):
        return []
    from product_prices import PACK, matches, product_tokens

    start = time.monotonic()
    until = min(deadline - .15, start + 8)
    refresh_after = start if refresh else 0
    policy = _load([ROBOTS], until, refresh_after).get(ROBOTS)
    if not policy:
        return []
    directory = _load([DIRECTORY], until, refresh_after, policy).get(DIRECTORY) or ()
    hubs = _load(_hubs(query, directory), until, refresh_after, policy)
    wanted = product_tokens(PACK.sub(" ", query))
    candidates = {}
    for links in hubs.values():
        for path, label, hint in links or ():
            slug = ITEM.fullmatch(path)[1]
            # Slugs can be truncated and display titles can carry the pack
            # size in a different format. Only the individual record counts.
            if matches(query, label):
                rank = 0
            elif wanted and wanted <= product_tokens(label + " " + slug):
                rank = 1
            else:
                continue
            score = (rank, hint, path)
            candidates[path] = min(score, candidates.get(path, score))
    ranked = sorted(candidates, key=candidates.get)
    if len({ITEM.fullmatch(path)[2] for path in ranked}) < 5 and until > time.monotonic() + 1.5:
        # Reserve time to validate each result, even on the first cold index read.
        ranked.extend(_deeper_candidates(query, wanted, policy, until - 1.4, candidates))
    selected = _distinct_items_first(ranked, 6)
    records = _load(selected, until, refresh_after, policy)
    rows = {}
    for row in records.values():
        if row and _price_date(row["priceDate"], now()) and matches(query, row["title"], row):
            previous = rows.get(row["listingId"])
            if previous is None or row["price"] < previous["price"]:
                rows[row["listingId"]] = {k:v for k,v in row.items() if k!="_tracked"}
    return sorted(rows.values(), key=lambda r: (r["price"], r["listingId"]))[:5]


def _seller_terms(term):
    """Relax a missing model suffix for discovery only. Never swap one suffix for another."""
    from ali_variant_tables import option_search_term
    from product_prices import MODEL_CODE

    query = option_search_term(term)
    if not MODEL_CODE.search(query):
        return [term]
    query = re.sub(r"\b(?:kit|bundle|set)\b", "", query, flags=re.I).strip()
    code = MODEL_CODE.search(query)
    if code and re.fullmatch(r"[a-z]+-?\d{2,}[a-z]", code[0], re.I):
        return [query, query[:code.end()-1] + query[code.end():]]
    return [query]


def _seller_identity(store):
    return "".join(re.findall(r"[^\W_]+", store.casefold()))


_ACCESSORIES = {"replacement", "accessory", "spare", "tip", "insert", "nut", "head", "case", "adapter", "cable"}


def _seller_paths(queries, wanted, policy, search_until, items, skus, *, preferred=(), bundle=False):
    """Bounded local search over the public directories. A hint changes read order only."""
    from product_prices import product_tokens

    candidates = {}
    seen = {}
    def queue(path, label="", hint=math.inf):
        match = ITEM.fullmatch(path)
        if (not match or match[2] in items or match[3] in skus or not policy.allows(BASE+path)):
            return
        tokens = product_tokens(match[1] + " " + label)
        for rank, required in enumerate(wanted):
            if required <= tokens and not (tokens - required) & _ACCESSORIES:
                seen.setdefault((match[2], match[3]), set()).add(path)
                not_kit = bundle and not tokens & {"kit", "set", "bundle"}
                candidates.setdefault(path, (match[2] not in preferred, rank, not_kit, hint, len(tokens-required), path))
                break

    def hubs():
        directory = _load([DIRECTORY], search_until, 0, policy).get(DIRECTORY) or ()
        for links in _load(_hubs(queries[0], directory), search_until, 0, policy).values():
            for path, label, hint in links or ():
                queue(path, label, hint)

    # Prefer indexed paths for named models. A generic brand's first page
    # often has no related listings and can waste the cold-start budget.
    indexed = getattr(policy, "product_index", False)
    if not indexed or not bundle:
        hubs()
    if indexed and time.monotonic() < search_until:
        maps = _load([INDEX], search_until, 0, policy).get(INDEX) or ()
        pages = _load(maps, search_until, 0, policy)
        key = max(wanted[-1], key=lambda s: (any(c.isdigit() for c in s), len(s), s))
        for page in maps:
            for path in pages.get(page) or ():
                if len(candidates) >= 100 or time.monotonic() >= search_until:
                    break
                if key in path[10:].replace("-", "") and path not in candidates:
                    queue(path)
        if bundle and not candidates and time.monotonic() < search_until:
            hubs()
    ambiguous = {path for choices in seen.values() if len(choices)>1 for path in choices}
    return _distinct_items_first(sorted(candidates.keys()-ambiguous, key=candidates.get), 12)


def _lookup_regular(term, deadline, refresh, listing_ids, options, *, possible, family_out=None):
    from ali_variant_tables import option_match
    from product_prices import MODEL_CODE, PACK, matches, product_tokens

    start = time.monotonic()
    if (not isinstance(term, str) or not term.strip() or len(term)>180
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"yes","true","1"}
            or not math.isfinite(deadline) or start>=deadline):
        return []
    queries = list(dict.fromkeys([term.strip(), *_seller_terms(term)]))
    wanted = [product_tokens(PACK.sub(" ", q)) for q in queries]
    if not all(wanted):
        return []
    until = min(deadline, start+9)
    anchors = _sku_anchors(options)
    # Crosswalk rows are identifier-only. No amount or shipping term ever
    # comes from a previous selection, and no conversion between ID formats
    # is assumed. Keep the same strict title/store checks as lookup_skus.
    rows = []
    search_until = until-min(3, (until-start)*.4)
    if anchors and not possible:
        # Even a cold or missing historical SKU must leave time to discover
        # other sellers, then reopen their records under the original deadline.
        anchor_until = start + (search_until-start)*.75
        for row in lookup_skus(options, anchor_until, refresh):
            if (row.get("trackedRegular") and option_match(term, row["title"], row["variant"])
                    and row["trackedUntil"] >= now()[:10]):
                rows.append(row)
    if time.monotonic() >= search_until:
        return rows
    policy = _load([ROBOTS], search_until, 0).get(ROBOTS)
    if not policy or not policy.allows(BASE+"/products/"):
        return rows
    prefer = {n for n in listing_ids if isinstance(n,str) and re.fullmatch(r"100\d{12,15}",n)} \
        if isinstance(listing_ids,(tuple,list,set,frozenset)) and len(listing_ids)<=100 else set()
    code = MODEL_CODE.search(term)
    bundle = re.fullmatch(r"([a-z]+-?\d+[a-z]?)-([a-z0-9]+)", code[0], re.I) if code else None
    selected = _seller_paths(queries, wanted, policy, search_until, set(), {sku for _,sku in anchors},
                             preferred=prefer, bundle=bool(bundle))
    records = _load(selected, until, start if refresh else 0, policy)
    checked = now()
    for path, row in records.items():
        if not row or not _price_date(row["priceDate"],checked):
            continue
        terms = row.get("_tracked", {})
        variant = terms.get("_option")
        if (not terms.get("trackedRegular") or terms.get("trackedUntil","") < checked[:10]
                or variant is None or (variant and possible) or (not variant and not possible and family_out is None)
                or not _seller_identity(row.get("store",""))):
            continue
        title = row["title"]
        if bundle and any(m[0].casefold().replace("-", "") != code[0].casefold().replace("-", "")
                          for m in MODEL_CODE.finditer(title)
                          if m[0].casefold().startswith(bundle[1].casefold()+"-")):
            continue
        if not any(matches(q,title,row) and not (product_tokens(title)-tokens) & _ACCESSORIES
                   for q,tokens in zip(queries,wanted)):
            continue
        if variant and not option_match(term,title,variant):
            continue
        clean = {k:v for k,v in row.items() if k!="_tracked"}
        clean.update({k:v for k,v in terms.items() if k!="_option"})
        clean.update(globalUrl=row["url"], comparisonOnly=True)
        if not variant:
            clean["matchScope"] = "family"
            if not possible:
                # A price for an unnamed SKU may be useful for discovery only.
                # Never expose these rows to the option or landed-cost ranker.
                family_out.append(clean)
                continue
        else:
            clean.update(variant=variant, variantSource="ChartBuy")
        rows.append(clean)
    return sorted(rows, key=lambda row:(row["price"],row["listingId"],row["sku"]))


def lookup_regular(term, deadline, refresh=False, *, listing_ids=(), options=(), family_out=None):
    """Exact regular observations from selected SKU labels or validated identity mappings."""
    return _lookup_regular(term, deadline, refresh, listing_ids, options, possible=False, family_out=family_out)


def lookup_regular_candidates(term, deadline, refresh=False, *, listing_ids=(), options=()):
    """Unbound regular observations for comparison only. Never send these to skuChecks."""
    return _lookup_regular(term, deadline, refresh, listing_ids, options, possible=True)


def alternative_sellers(term, anchors, deadline, refresh=False):
    """Discover independent seller leads, not exact option prices or checkout totals."""
    from product_prices import MODEL_CODE, PACK, matches, product_tokens

    start = time.monotonic()
    if (not isinstance(term, str) or not term.strip() or len(term) > 180
            or not isinstance(anchors, (list, tuple)) or not anchors
            or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"yes", "true", "1"}
            or not math.isfinite(deadline) or start >= deadline or start < _PAUSED_UNTIL):
        return []
    stores, items, skus = set(), set(), set()
    for anchor in anchors[:60]:
        if not isinstance(anchor, dict):
            continue
        for field in ("url", "globalUrl"):
            link = str(anchor.get(field) or "")
            if match := re.fullmatch(r"https://www\.aliexpress\.(?:us|com)/item/([1-9][0-9]{7,21})\.html(?:[?#].*)?", link):
                items.add(match[1])
        if store := _seller_identity(str(anchor.get("store") or "")):
            stores.add(store)
        if sku := str(anchor.get("sku") or ""):
            skus.add(sku)
        if re.fullmatch(r"[1-9][0-9]{7,21}", str(anchor.get("listingId") or "")):
            items.add(str(anchor["listingId"]))
    if not items or not stores:
        return []

    queries = _seller_terms(term)
    # A bare model can be shared by unrelated brands. Preserve a consistent
    # leading brand from the original listing when it precedes the model.
    if MODEL_CODE.fullmatch(queries[0]):
        prefixes = set()
        for anchor in anchors[:60]:
            if not isinstance(anchor, dict):
                continue
            title = str(anchor.get("title") or "")[:400]
            first = MODEL_CODE.search(title)
            if first and product_tokens(first[0]) & product_tokens(queries[-1]):
                prefix = title[:first.start()].strip()
                if re.fullmatch(r"[a-z][a-z0-9]{1,30}", prefix, re.I):
                    prefixes.add(prefix.casefold())
        if len(prefixes) == 1:
            prefix = prefixes.pop()
            queries = [prefix + " " + q for q in queries]
    code = MODEL_CODE.search(term)
    bundle = re.fullmatch(r"([a-z]+-?\d+[a-z]?)-([a-z0-9]+)", code[0], re.I) if code else None
    if bundle:
        queries.insert(0, MODEL_CODE.sub(code[0], queries[0], count=1))
    wanted = [product_tokens(PACK.sub(" ", q)) for q in queries]
    if not all(wanted):
        return []
    until = min(deadline, start + 9)
    search_until = until - min(3, (until-start)*.4)
    policy = _load([ROBOTS], search_until, 0).get(ROBOTS)
    if not policy or not policy.allows(BASE + "/products/"):
        return []
    parts = _ACCESSORIES
    selected = _seller_paths(queries, wanted, policy, search_until, items, skus, bundle=bool(bundle))
    records = _load(selected, until, start if refresh else 0, policy)
    leads = []
    for row in records.values():
        if not row or not _price_date(row["priceDate"], now()):
            continue
        seller = _seller_identity(row.get("store", ""))
        if not seller or seller in stores or row["listingId"] in items or row["sku"] in skus:
            continue
        title = row["title"]
        if bundle and any(m[0].casefold().replace("-", "") != code[0].casefold().replace("-", "")
                          for m in MODEL_CODE.finditer(title)
                          if m[0].casefold().startswith(bundle[1].casefold()+"-")):
            continue
        for rank, query in enumerate(queries):
            if not matches(query, title, row) or (product_tokens(title) - wanted[rank]) & parts:
                continue
            leads.append((rank, row["price"], row["listingId"], row["sku"], seller, row))
            break
    result = []
    for rank, _, item, sku, seller, row in sorted(leads, key=lambda lead: lead[:4]):
        if item in items or sku in skus or seller in stores:
            continue
        stores.add(seller)
        items.add(item)
        skus.add(sku)
        result.append({**{k:v for k,v in row.items() if k!="_tracked"}, "comparisonOnly": True,
                       "matchScope": "family" if rank else "product"})
        if len(result) == 6:
            break
    return result

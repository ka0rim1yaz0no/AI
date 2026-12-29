"""Check a product's own public seller description. Never persist the signed link or text."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from decimal import Decimal
import http.client
import json
import re
import threading
import time
from urllib.parse import unquote, parse_qs, urlsplit

from ali_live_offers import _price
from marketplace_directory import record_restriction
from site_crawl import Robots, ScanStop, WALL, pace
from sources import SourceError, SourceHTTPError, read_public


_HOME = "https://pdp.aliexpress-media.com"
_PATH = _HOME + "/product/description/stdmobile/v2/en_US/desc.json"
_DESKTOP = _HOME + "/product/description/pc/v2/en_US/desc.htm"
_ROBOTS = _HOME + "/robots.txt"
_LOCK = threading.Lock()
_POLICY = None
_RESUME = 0
_BLOCKED = "Seller description blocked"
_TIMEOUT = "Seller description timed out"
_UNREADABLE = "Seller description could not be read"
_MENTION = re.compile(r"\b(?:dut(?:y|ies)|customs|import (?:fees?|charges?|tax)|tariffs?|DDP|DAP|DDU)\b", re.I)
_STATEMENT = re.compile(
    r"SKU:?\s*([1-9]\d{10,20})\s*[|,;]\s*(?:US|USA|United States)\s*[|,;]\s*"
    r"regular(?: price)?:?\s*USD\s*([1-9]\d{0,7}|0)\.(\d{2})\s*[|,;]\s*"
    r"(?:import (?:duties|duty|charges)|customs duties)\s*:?\s*(?:are |is )?(included|not included|excluded)\.?",
    re.I | re.ASCII)


def _valid(data, url, *, desktop=False):
    base = _DESKTOP if desktop else _PATH
    if not isinstance(url, str) or len(url) > 600 or not url.startswith(base + "?"):
        return False
    values = {}
    for part in url[len(base)+1:].split("&"):
        name, _, raw = part.partition("=")
        if name not in ("productId", "key", "token", "sellerId") or name in values:
            return False
        if not re.fullmatch(r"(?:[a-zA-Z0-9_~.+!$'()*,:=@/-]|%[a-fA-F0-9]{2})+", raw):
            return False
        value = unquote(raw)
        if not re.fullmatch(r"[!-~]+", value) or any(c in value for c in "\\#?&%;"):
            return False
        values[name] = value
    product = values.get("productId", "")
    seller = values.get("sellerId", "")
    return (bool(re.fullmatch(r"100[0-9]{12,15}", product))
            and product == str(data.get("canonical_id")) == str(data.get("id"))
            and bool(re.fullmatch(r"[1-9][0-9]{0,19}", seller)) and seller == str(data.get("seller_id", seller))
            and len(values.get("key", "")) == (38 if desktop else 39) and len(values.get("token", "")) == 32)


def _delay(header):
    if re.fullmatch(r"\d{1,10}", str(header)):
        return max(300, int(header))
    if isinstance(header, str) and len(header) < 100:
        try:
            return max(300, (parsedate_to_datetime(header)-datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
    return 900


def _read(url, deadline, rules=None):
    global _RESUME
    resource = url.partition("?")[0]
    if time.monotonic() < _RESUME or record_restriction(resource):
        raise SourceHTTPError(403)
    if rules and not rules.allows(url):
        raise SourceHTTPError(403)
    pace(_HOME, rules.delay if rules else .2, deadline)
    if time.monotonic() < _RESUME:
        raise SourceHTTPError(403)
    try:
        final, body = read_public(url, redirects=0, json_data=resource == _PATH, until=deadline,
                                  limit=384_000 if rules else 128_000, socket_timeout=2)
    except SourceHTTPError as exc:
        if exc.status in (401, 403, 429, 451, 503):
            _RESUME = max(_RESUME, time.monotonic() + _delay(exc.retry_after))
        raise
    if time.monotonic() >= deadline:
        raise TimeoutError
    if final != url or WALL.search(body[:2000]):
        _RESUME = time.monotonic() + 900
        raise SourceHTTPError(403)
    return body


def _policy(deadline):
    global _POLICY
    if not _LOCK.acquire(timeout=max(0, deadline-time.monotonic())):
        raise TimeoutError
    try:
        if _POLICY and _POLICY[0] > time.monotonic():
            return _POLICY[1]
        try:
            body = _read(_ROBOTS, deadline)
            if not re.search(r"^\s*user-agent\s*:", body, re.I | re.M) or re.search(r"<html\b", body, re.I):
                raise SourceHTTPError(403)
        except SourceHTTPError as exc:
            if exc.status not in (404, 410):
                raise
            body = ""
        rules = Robots(body)
        _POLICY = (time.monotonic()+1800, rules)
        return rules
    finally:
        _LOCK.release()


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError
    return obj


def _parse(data, body):
    page = json.loads(body, object_pairs_hook=_unique)
    if not isinstance(page, dict) or page.get("version") != "2.0.0":
        return {"publicCheck": _UNREADABLE}
    modules = page.get("moduleList")
    if not isinstance(modules, list) or len(modules) > 300:
        return {"publicCheck": _UNREADABLE}
    if not modules:
        return {"publicCheck": "No seller description"}
    if all(isinstance(m, dict) and m.get("type") == "image" for m in modules):
        return {"publicCheck": "Image-only seller description"}
    # Do not interpret arbitrary prose, HTML, mixed image terms, or offers
    # qualified elsewhere. Only a complete, standalone US SKU statement
    # that repeats its own regular price can supply a comparison flag.
    if _MENTION.search(body):
        unclear = {"publicCheck": "Duty mentioned without exact terms"}
        m = modules[0]
        if (len(modules) != 1 or set(page) != {"version", "moduleList"} or not isinstance(m, dict)
                or set(m) != {"type", "data"} or m["type"] != "text"):
            return unclear
        text = m["data"]
        if isinstance(text, dict) and set(text) in ({"text"}, {"content"}):
            text = next(iter(text.values()))
        match = _STATEMENT.fullmatch(text.strip()) if isinstance(text, str) and len(text) <= 180 else None
        if not match or not isinstance(data.get("skus"), list):
            return unclear
        sku = match[1]
        matches = [s for s in data["skus"] if isinstance(s, dict) and str(s.get("id")) == sku]
        price = float(match[2]+"."+match[3])
        if len(matches) != 1 or (_price(matches[0]) or {}).get("price") != price:
            return unclear
        paid = match[4].lower() == "included"
        basis = "AliExpress · seller description · US SKU " + sku + (" · duties included" if paid else " · duties excluded")
        return {"publicCheck": "US duty terms in seller description",
                "terms": [{"sku": sku, "price": price, "dutyBasis": basis,
                           "dutyIncluded" if paid else "dutyExcluded": True}]}
    if any(not isinstance(m, dict) or m.get("type") not in ("text", "image") for m in modules):
        return {"publicCheck": _UNREADABLE}
    return {"publicCheck": "No duty statement in seller text"}


def _mobile(data, deadline):
    url = data.get("description_json_link") if isinstance(data, dict) else None
    if not url:
        return {"publicCheck": "No seller description"}
    if not _valid(data, url):
        return {"publicCheck": "Seller description link not confirmed"}
    deadline = min(deadline, time.monotonic()+2)
    if deadline <= time.monotonic():
        return {"publicCheck": _TIMEOUT}
    try:
        return _parse(data, _read(url, deadline, _policy(deadline)))
    except (TimeoutError, ScanStop):
        status = _TIMEOUT
    except SourceHTTPError as exc:
        status = "No seller description" if exc.status in (404, 410) else _BLOCKED
    except (SourceError, ValueError, LookupError, OSError, RecursionError, http.client.HTTPException):
        status = _TIMEOUT if time.monotonic() >= deadline else _UNREADABLE
    return {"publicCheck": status}


class _SellerPage(HTMLParser):
    """Read only text and ordinary table cells. Never follow assets or execute page code."""
    def __init__(self):
        super().__init__()
        self.ignore = 0
        self.outside, self.rows = [], []
        self.row = self.cell = None
        self.tables = 0
        self.ambiguous = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript"):
            self.ignore += 1
        if self.ignore:
            return
        if any(k in ("rowspan", "colspan", "hidden") or
               k == "style" and re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", v or "", re.I)
               for k,v in attrs):
            self.ambiguous = True
        if tag == "table":
            self.tables += 1
        if tag == "tr":
            if self.row is not None or len(self.rows) >= 100:
                raise ValueError
            self.row = []
        if tag in ("td", "th"):
            if self.row is None or self.cell is not None or len(self.row) >= 18:
                raise ValueError
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript"):
            self.ignore = max(0, self.ignore-1)
        elif not self.ignore and tag in ("td","th") and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif not self.ignore and tag == "tr" and self.row is not None:
            if self.cell is not None:
                raise ValueError
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if not self.ignore:
            (self.cell if self.cell is not None else self.outside).append(data)


_HEADINGS = {
    "sku": ("sku", "sku id", "sku number"),
    "zip": ("us zip", "us zip code", "usa zip", "us postal code"),
    "quantity": ("quantity", "qty"),
    "price": ("regular price", "regular unit price", "item price", "unit price"),
    "service": ("shipping service", "shipping method", "carrier service"),
    "shipping": ("shipping", "freight", "shipping fee"),
    "tax": ("sales tax", "tax", "us sales tax"),
    "duty": ("incoterm", "incoterms", "import duties", "duty", "import charges"),
    "total": ("delivered total", "total delivered", "total delivered price", "all-in total"),
    "expires": ("valid through", "valid until", "expires")
}
_CAVEAT = re.compile(r"\b(?:except|excluding|restrictions?|estimated?|illustrative|samples?|example|"
                     r"subject to|extra|additional|coupon|promo|members?|welcome|conditional|"
                     r"not included|may apply|minimum order|new (?:shopper|users?)|surcharge)\b", re.I)


def _rate_table(page):
    """A priced, expiring DDP row can prove a seller quote, never a checkout.

    Do not borrow country rates, derive tax, or interpret ambiguous price columns.
    A multiple-service schedule is resolved against the live service later.
    """
    surrounding=" ".join(page.outside)
    if (page.tables != 1 or len(page.rows)<2 or page.ambiguous or page.row is not None
            or _CAVEAT.search(surrounding) or _MENTION.search(surrounding)):
        return []
    headers=[h.lower() for h in page.rows[0]]
    names=[next((k for k,values in _HEADINGS.items()
                 if re.sub(r" (?:\(usd\)|usd)$","",h) in values),None) for h in headers]
    if len(names)!=len(_HEADINGS) or set(names)!=set(_HEADINGS):
        return []
    rows=[]
    for cells in page.rows[1:]:
        if len(cells)!=len(names):
            return []
        r=dict(zip(names,cells))
        if (not re.fullmatch(r"[1-9][0-9]{10,20}", r["sku"]) or not re.fullmatch("[0-9]{5}",r["zip"])
                or r["quantity"]!="1" or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",r["expires"])
                or len(r["service"])>120 or not r["service"]):
            return []
        if r["duty"].casefold() not in ("ddp","delivered duty paid","delivered duty paid (ddp)"):
            return []
        for k in ("price","shipping","tax","total"):
            match=re.fullmatch(r"(?:(USD\s*\$?|US\$)\s*|\$)?([0-9]{1,7}(?:\.[0-9]{1,2})?)",r[k],re.I)
            if not match or not (match[1] or "usd" in headers[names.index(k)]):
                return []
            r[k]=Decimal(match[2])
        if r["price"]<=0 or r["total"]!=r["price"]+r["shipping"]+r["tax"]:
            return []
        rows.append({k:float(v) if isinstance(v,Decimal) else v for k,v in r.items()})
    return rows


def _parse_desktop(data, body):
    page=_SellerPage()
    page.feed(body)
    page.close()
    plain=" ".join(" ".join(page.outside).split())
    if not page.rows and not page.ambiguous and _STATEMENT.fullmatch(plain):
        result=_parse(data,json.dumps({"version":"2.0.0","moduleList":[{"type":"text","data":plain}]}))
        if result.get("terms"):
            return {"desktopCheck":"US SKU duty terms", "terms":result["terms"]}
    text=plain+" "+" ".join(" ".join(cells) for cells in page.rows)
    if _MENTION.search(text):
        rates=_rate_table(page)
        if rates:
            return {"desktopCheck":"Seller DDP table", "rates":rates}
        return {"desktopCheck":"Mentions import terms without a matching quote"}
    return {"desktopCheck":"No duty statement in text" if text.strip() else "No readable seller text"}


def inspect_description(data, deadline):
    """The two seller descriptions share one time budget, access policy and backoff."""
    deadline=min(deadline,time.monotonic()+2)
    result=_mobile(data,deadline)
    url=data.get("description_link") if isinstance(data,dict) else None
    if not url or not _valid(data,url,desktop=True):
        return result
    mobile=data.get("description_json_link")
    # A PC-only description needs an independent store ID. With both formats
    # require agreement on the canonical listing and seller.
    if mobile:
        if (not _valid(data,mobile) or
                parse_qs(urlsplit(url).query)["sellerId"]!=parse_qs(urlsplit(mobile).query)["sellerId"]):
            return result
    elif not data.get("seller_id"):
        return result
    if deadline-time.monotonic()<.25:
        return {**result,"desktopCheck":"Time limit reached"}
    try:
        desktop=_parse_desktop(data,_read(url,deadline,_policy(deadline)))
        if desktop.get("terms"):
            desktop["terms"]=[*result.get("terms",()),*desktop["terms"]]
        return {**result,**desktop}
    except (TimeoutError,ScanStop):
        status="Timed out"
    except SourceHTTPError:
        status="Access unavailable"
    except (SourceError,ValueError,LookupError,OSError,RecursionError,http.client.HTTPException):
        status="Could not read seller terms"
    return {**result,"desktopCheck":status}


def bind_delivery(source, postal, quantity, at):
    """Resolve public schedules locally. Never send a buyer ZIP to a description host."""
    from site_products import boundary
    clock=boundary(at)
    def bind(raw):
        if "_postedRates" not in raw:
            return raw
        row=dict(raw)
        rates=[r for r in row.pop("_postedRates") if r["zip"]==postal]
        if (not rates or not postal or type(quantity) is not int or quantity!=1 or not clock or
                row.get("sourceMethod")!="Omkar" or row.get("sellerDeclaration") or
                row.get("currency")!="USD" or row.get("shipsFrom")!="China" or row.get("originCountry")!="CN" or
                row.get("shippingCountry")!="US" or row.get("shippingPostalCode") not in (None,postal) or
                row.get("newShopper") is not False or row.get("priceBasis") not in ("standard-sale","regular") or
                row.get("quantity",1)!=1 or row.get("available") is False or row.get("duty") not in (None,0) or
                any(row.get(k) for k in ("onePerShopper","promotion","couponCode","conditionalPrice",
                    "dutyConflict","taxConflict","shippingConflict","conflict","comparisonOnly"))):
            return row
        checked=boundary(row.get("checkedAt"))
        end=boundary(row.get("expiresAt"))
        if (not checked or not end or not checked<=clock<end or (clock-checked).total_seconds()>=3600
                or not row.get("variant") or not row.get("store") or not row.get("url")
                or not row.get("shippingMethod")):
            return row
        # One current, unambiguous price per service. An optional courier
        # must have its own matching SKU, freight, tax and published total.
        names=[r["service"].casefold() for r in rates]
        eligible=[]
        for r in rates:
            valid=boundary(r["expires"]+"T00:00:00Z")
            if (not valid or clock>=valid or names.count(r["service"].casefold())!=1
                    or row.get("sku")!=r["sku"] or r["price"]!=row.get("price")
                    or row.get("salesTax",r["tax"])!=r["tax"]):
                continue
            if r.get("alternativeCode"):
                if row.get("shippingPostalCode") or row.get("dutyExcluded"):
                    continue
            elif r["shipping"]!=row.get("countryShipping") or r["service"].casefold()!=row["shippingMethod"].casefold():
                continue
            eligible.append(r)
        if not eligible:
            return row
        r=min(eligible,key=lambda rate:(rate["total"],bool(rate.get("alternativeCode"))))
        # An unzoned date is never used on its expiry day.
        valid=boundary(r["expires"]+"T00:00:00Z")
        if row.get("dutyExcluded"):
            row.update(dutyConflict=True,desktopCheck="Seller DDP terms conflict with listing")
            return row
        link=row["url"]+"?sku_id="+r["sku"]
        if any(source.get("linkChecks",{}).get(url,{}).get("linkStatus") in ("blocked","invalid","dead")
               for url in (row["url"],row.get("globalUrl"),link)):
            return row
        if r.get("alternativeCode"):
            row.pop("shippingBasis",None)
            row.update(shippingCode=r["alternativeCode"],shippingMethod=r["service"],
                       countryShipping=r["shipping"],alternativeService=True)
        label=f"AliExpress seller delivery table · SKU {r['sku']} · US {postal} · {row['shippingMethod']} · DDP"
        proof={"recordUrl":link,"recordLocator":label,"checkedAt":row["checkedAt"],
               "expiresAt":min(end,valid).isoformat()}
        quote={"seller":row["store"],"price":r["price"],"url":row["url"],"variant":row["variant"],
               "sku":r["sku"],"currency":"USD","quantity":1,"publishedDelivery":True,
               "shippingPostalCode":postal,"shippingService":row["shippingMethod"],"shippingLocator":label,
               "shippingEstimate":r["shipping"],"salesTax":r["tax"],"dutyIncluded":True,
               "checkedAt":row["checkedAt"],"expiresAt":proof["expiresAt"],"total":r["total"],
               **{field+"Evidence":proof for field in ("goods","freight","duty","tax","total")}}
        row.update(sellerDeclaration=quote,shippingPostalCode=postal,dutyIncluded=True,
                   dutyBasis=label,dutyEvidence=proof,expiresAt=quote["expiresAt"])
        return row
    if source.get("liveOptions"):
        source["liveOptions"]=[bind(row) for row in source["liveOptions"]]

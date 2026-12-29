"""Look up a merchant's declared business address on its own storefront."""
from collections import OrderedDict
from concurrent.futures import Future, TimeoutError as FutureTimeout
import http.client
import json
from pathlib import Path
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import os
import re
import threading
import time
from urllib.parse import urlsplit

from factory_store_records import _store_url
from site_crawl import ShopPage, normalize, origin_of, scan_site
from sources import SourceError


_PATHS = ("/policies/contact-information", "/pages/contact-us", "/pages/contact", "/policies/privacy-policy",
          "/pages/terms-of-service")
_POLICIES = ("/policies/shipping-policy", "/pages/shipping-policy", "/pages/shipping-delivery", "/pages/shipping-order",
             "/pages/shipping", "/pages/shipping-information", "/pages/shipping-guide")
_CHARGE_MENTION = re.compile(r"\b(?:dut(?:y|ies)|tariffs?|customs|DDP|DAP|DDU|import fees?)\b",re.I)
_CUSTOMER_IMPORT = re.compile(
    r"\b(?:buyer|customer|recipient|importer)s? (?:must pay|(?:is|are) responsible for|will pay|will be charged) "
    r"(?:(?:any|all|applicable|additional|customs|import|local) )*(?:dut(?:y|ies)|tariffs?|customs fees?)\b"
    r"|\b(?:dut(?:y|ies)|tariffs?|import fees?)(?: and taxes)? (?:are |is )?(?:excluded|not included|unpaid|the buyer['’]s responsibility)\b"
    r"|\b(?:DDU|DAP)\b", re.I)
_US_ORDERS = r"(?:US|U\.S\.|USA|United States)(?: (?:&|and) Canada)?"
_SELLER_IMPORT = re.compile(
    rf"^(?:(?:for |on )?(?:all )?{_US_ORDERS}(?: (?:orders|deliveries|shipments|customers))?|"
    rf"(?:for |on )?all orders (?:shipped )?to (?:the )?{_US_ORDERS})\s*[:,–—-]?\s*"
    r"(?:(?:all )?(?:import|customs) duties(?: and (?:(?:applicable )?taxes|customs clearance fees))? are "
    r"(?:included in (?:our |the )?(?:item |product |displayed |shipping )?(?:prices?|fees?)|"
    r"(?:prepaid|covered|paid) by (?:us|the seller))|"
    r"(?:we (?:cover|prepay|pay)|(?:our )?(?:product prices|shipping fees) include) all "
    r"(?:import|customs) duties(?: and (?:(?:applicable )?taxes|customs clearance fees))?|"
    r"(?:(?:we |all orders )?(?:ship|are shipped) )?(?:DDP|Delivered Duty Paid)(?: \(DDP\)| \(Delivered Duty Paid\))?)[.!]?$",
    re.I)
_ADDRESS = re.compile(
    r"^(?:(physical|registered(?: office)?|business|company|legal|head office|headquarters|office|store) "
    r"address|registered office|physical store|(?:[A-Za-z-]+ )?headquarters|address|公司地址|注册地址)\s*[:：]\s*(.*)$", re.I)
_NAME = re.compile(r"^(?:trade name|store(?: name)?|shop name|商店名)\s*[:：]\s*(.+)$", re.I)
_CHINA = re.compile(r"\b(?:china|p\.?\s*r\.?\s*c\.?|cn)\s*(?:,?\s*\d{6})?[.,。\s]*$|^(?:中华人民共和国|中国)", re.I)
_OTHER = re.compile(r"\b(?:hong[\s-]*kong|hk|macau|macao|taiwan|taipei|republic of china)\b|香港|澳门|澳門|台灣|台湾", re.I)
_NOT_BUSINESS = re.compile(r"\b(?:manufactur\w*|factory|warehouse|shipping|ships?|returns?|refunds?|pickup|distribution center|logistics|fulfillment|delivery)\b|仓库|发货|退货", re.I)
_CACHE = OrderedDict()
_LOCK = threading.Lock()
_ACTIVE = {}
_RECENT = OrderedDict()


@lru_cache(maxsize=1)
def _reviewed():
    """Merchant disclosures only. Prices and shipping must come from live variants."""
    path = Path(__file__).with_name("AISSISTLY_Store_Locations.json")
    return {(origin_of(row["recordUrl"]),row["seller"].casefold()):row
            for row in json.loads(path.read_text(encoding="utf-8"))}


def known_shops():
    # Old domains may seed discovery but can never qualify an offer on their own.
    with _LOCK:
        keys = [*_reviewed(), *(k for k,v in reversed(_RECENT.items()) if v)]
    return list(dict.fromkeys(urlsplit(origin).hostname for origin,_ in keys))[:32]


def duty_shops():
    """Discovery candidates only. Recheck the policy or service on the actual offer."""
    with _LOCK:
        records = {**_reviewed(), **_RECENT}
    return list(dict.fromkeys(urlsplit(origin).hostname for (origin,_),row in records.items()
                              if row and row.get("coverage") in {"included","service"}))[:32]


def category_evidence(row, base, description):
    """Use merchant terminology only when the live variant corroborates all distinctive attributes."""
    origin = origin_of(row["url"])
    seller = row.get("seller")
    if not isinstance(seller,str):
        return None
    proof = _reviewed().get((origin,seller.casefold()),{}).get("categoryEvidence")
    if (not proof or origin_of(proof["recordUrl"])!=origin or proof["title"].casefold()!=base.casefold()
            or not proof["attributes"] or not all(re.search(r"(?<!\w)"+re.escape(s)+r"(?!\w)",description,re.I)
                                                   for s in proof["attributes"])):
        return None
    checked = datetime.fromisoformat(proof["checkedAt"].replace("Z","+00:00"))
    if timedelta(0)<=datetime.now(timezone.utc)-checked<timedelta(days=7):
        return {key:proof[key] for key in ("recordUrl","recordLocator","category","checkedAt")}
    return None


def recent(origin, seller):
    key = (origin, seller.casefold())
    with _LOCK:
        record = _RECENT.get(key, _reviewed().get(key))
    if record and record["country"]=="CN":
        stamp = datetime.fromisoformat(record["checkedAt"].replace("Z","+00:00"))
        if timedelta(0)<=datetime.now(timezone.utc)-stamp<timedelta(days=7):
            result = dict(record, seller=seller, basis="dated-location")
            policy = datetime.fromisoformat((record.get("policyCheckedAt") or record["checkedAt"]).replace("Z","+00:00"))
            if (record.get("coverage") not in (None,"service") and
                    not timedelta(0)<=datetime.now(timezone.utc)-policy<timedelta(hours=24)):
                result.pop("coverage",None)
            return result
    return None


def _identity(name):
    return re.sub(r"[\W_]+", "", name.casefold())


class _ContactPage(ShopPage):
    """Keep visible contact labels even after long menus fill the general passage sample."""
    def __init__(self):
        super().__init__()
        self.labels = []
        self.visible = []
        self.following = False

    def flush(self):
        line = " ".join(" ".join(self.words).split())
        if line and len(self.visible)<2000:
            self.visible.append(line[:1500])
        if line and len(self.labels) < 50:
            found = _ADDRESS.fullmatch(line)
            if self.following or found or _NAME.fullmatch(line) or _CHARGE_MENTION.search(line):
                self.labels.append(line[:440])
            self.following = bool(found and not found[2])
        super().flush()


def _evidence(origin, seller, pages):
    """Choose an explicit seller address only when all named countries agree."""
    records = []
    for page in pages:
        url = normalize(page.get("url"))
        if origin_of(url) != origin or urlsplit(url).path.rstrip("/") not in _PATHS or not page.get("checkedAt"):
            continue
        passages = [" ".join(p.split()) for p in page.get("passages", []) if isinstance(p, str)]
        passages.extend(" ".join(h.split()) for h in page.get("headings", []) if isinstance(h, str))
        if any(_identity(m[1]) not in {_identity(seller),_identity(seller)+"store"}
               for p in passages if (m := _NAME.fullmatch(p))):
            return None
        for index, paragraph in enumerate(passages):
            match = _ADDRESS.fullmatch(paragraph)
            if not match:
                continue
            if urlsplit(url).path.startswith("/policies/privacy") and not match[1]:
                continue
            address = match[2] or (passages[index+1] if index + 1 < len(passages) else "")
            if not address or _NOT_BUSINESS.search(address):
                continue
            country_label = (match[1] and match[1].lower() in {"physical","business","registered","company"}
                             and address.casefold() in {"中国","china","中华人民共和国"}
                             and any(_NAME.fullmatch(p) for p in passages))
            if (_OTHER.search(re.sub(r"people['’]s republic of china", "China", address, flags=re.I))
                    or not _CHINA.search(address) or (len(address)<12 and not country_label)):
                return None
            records.append({
                "country": "CN", "seller": seller, "domain": urlsplit(origin).hostname,
                "recordUrl": url, "checkedAt": page["checkedAt"],
                "recordLocator": paragraph if match[2] else paragraph + " " + address,
            })
    return min(records, key=lambda r: "headquarters" not in r["recordLocator"].casefold(), default=None)


def _policy_lines(pages):
    for page in pages:
        lines = [line for line in page.get("passages",[]) if _CHARGE_MENTION.search(line)]
        explicit_us = any(_SELLER_IMPORT.fullmatch(line) or
                          re.match(r"^" + _US_ORDERS + r"\s*:",line,re.I) for line in lines)
        for line in lines:
            if explicit_us and re.match(r"^(?:other countries|non[- ]US (?:orders|countries)|outside (?:the )?US)\s*:", line,re.I):
                continue
            yield page,line


def _terms(origin, pages):
    """Require explicit unconditional inclusion in prices for the US or all destinations."""
    policies = [page for page in pages if page.get("checkedAt") and
                page.get("url","").rstrip("/") in {origin+p for p in _POLICIES}]
    terms = list(_policy_lines(policies))
    for page,line in terms:
        if _CUSTOMER_IMPORT.search(line):
            return {"coverage":"buyer","shippingPolicy":page["url"],"policyNote":line[:440],
                    "policyCheckedAt":page["checkedAt"]}
    if any(re.search(r"\b(?:except|unless|exclud\w*|responsible|not included|may|if|above|below|over|under|"
                     r"minimum|checkout|only|orders? of|subject to|not|unpaid|extra|additional|depending)\b|[$%0-9]",
                     line,re.I) for _,line in terms):
        return {}
    for page,line in terms:
        if (_SELLER_IMPORT.fullmatch(line) or (
                re.search(r"\b(?:all (?:US |U\.S\. |United States )?(?:orders|destinations|countries)|worldwide)\b",line,re.I)
                and re.search(r"\b(?:import|customs) duties\b",line,re.I)
                and re.search(r"\b(?:are included in (?:the |our )?(?:item |product |listed |displayed |shipping )?prices?"
                              r"|(?:listed |product |shipping )?prices? include all (?:import|customs) duties)\b",line,re.I))):
            return {"coverage":"included", "shippingPolicy":page["url"], "policyNote":line[:440],
                    "policyCheckedAt":page["checkedAt"]}
    return {}


def _read(origin, seller, deadline):
    remaining = deadline - time.monotonic()
    if remaining < .2:
        return None
    paths = [origin + path for path in (*_PATHS, *_POLICIES)]
    prior = recent(origin,seller)
    key = (origin,seller.casefold())
    reviewed = _reviewed().get(key,{})
    lead = reviewed or prior
    if lead:
        if (lead.get("addressText") and origin_of(lead["recordUrl"])==origin
                and lead["recordUrl"] not in paths):
            paths.insert(0,lead["recordUrl"])
        first=(lead["recordUrl"],lead.get("shippingPolicy"))
        if prior and lead.get("shippingPolicy"):
            # When the merchant identity is still current, spend the short
            # request budget on the duty policy first.
            first=first[::-1]
        paths = list(dict.fromkeys([u for u in first if u in paths]+paths))
    labels = {}
    visible = {}

    def retain_contact(url, html):
        if url.rstrip("/") in paths:
            doc = _ContactPage()
            doc.feed(html)
            doc.close()
            doc.flush()
            labels[url] = doc.labels
            visible[url] = " ".join(doc.visible).casefold()

    scan = scan_site(paths[0], "contact information shipping policy import duties", frontier=paths,
                     max_pages=len(paths), max_seconds=min(6, remaining), max_bytes=4_000_000,
                     on_page=retain_contact)
    pages = [dict(page, passages=labels[page["url"]], headings=[]) if page.get("url") in labels else page
             for page in scan.get("pages", [])]
    found = _evidence(origin, seller, pages)
    def reconfirm(kind):
        url = reviewed.get("recordUrl" if kind=="address" else "shippingPolicy")
        phrase = reviewed.get(kind+"Text")
        content = visible.get(url,"")
        if not phrase or phrase.casefold() not in content:
            return None
        # A retained sentence can be moved to another market. When the old
        # proof was US-scoped require the scope alongside the statement.
        if (kind=="policy" and re.search(r"\b"+_US_ORDERS+r"(?=\W|$)",reviewed.get("policyNote",""))
                and not re.search(r"\b"+_US_ORDERS+r"(?=\W|$)",phrase)
                and not re.search(r"\b"+_US_ORDERS+r"\s*:\s*" + re.escape(phrase),content,re.I)):
            return None
        return next((p.get("checkedAt") for p in pages if p.get("url")==url),None)
    if not found and (checked := reconfirm("address")) and not any(
            _ADDRESS.fullmatch(p) or _NAME.fullmatch(p) for page in pages for p in page.get("passages",[])):
        found = {k:reviewed[k] for k in ("seller","country","recordUrl","recordLocator","officeNote","companyUrl") if k in reviewed}
        found["checkedAt"] = checked
    if (not found and prior and not any(_ADDRESS.fullmatch(p) or _NAME.fullmatch(p)
                                       for page in pages for p in page.get("passages",[]))
            and not any(item.get("url")==prior["recordUrl"] and item.get("httpStatus") in (404,410)
                        for item in scan.get("skipped",[]))
            and any(page.get("url","").rstrip("/") in {origin+p for p in _POLICIES} for page in pages)):
        # A policy can be refreshed independently of a recent same-store
        # address. Neither an address refresh nor a page timeout extends duty.
        found = {k:v for k,v in prior.items() if k not in ("coverage","shippingPolicy","policyCheckedAt","policyNote")}
    if found:
        found.update(_terms(origin,pages))
        if (found.get("coverage")!="buyer" and (checked := reconfirm("policy"))
                and not any(_CUSTOMER_IMPORT.search(line) for _,line in _policy_lines(
                    [page for page in pages if page["url"]==reviewed["shippingPolicy"]]))):
            found.update({k:reviewed[k] for k in ("coverage","shippingPolicy","policyNote")})
            found["policyCheckedAt"] = checked
        elif prior and prior.get("coverage")=="included" and not found.get("coverage"):
            # A partial scan of the contact page or another policy isn't
            # a change to the previous statement. Keep its own timestamp,
            # never that of a newly confirmed merchant address.
            policy=prior.get("shippingPolicy")
            opened=any(p.get("url","").rstrip("/")==policy for p in pages)
            removed=any(p.get("url")==policy and p.get("httpStatus") in (404,410)
                        for p in scan.get("skipped",[]))
            if (policy and prior.get("policyNote") and not opened and not removed
                    and not any(_policy_lines(pages))):
                found.update(coverage="included",shippingPolicy=policy,policyNote=prior["policyNote"],
                             policyCheckedAt=prior.get("policyCheckedAt") or prior["checkedAt"])
    if found or any(_ADDRESS.fullmatch(p) or _NAME.fullmatch(p) for page in pages for p in page.get("passages",[])):
        # A changed, inconclusive or conflicting address suppresses the older record.
        with _LOCK:
            _RECENT[key] = found
            if len(_RECENT)>512:
                _RECENT.popitem(last=False)
        return found
    if any(r.get("httpStatus") in (404,410) and r.get("url")==(_reviewed().get(key) or {}).get("recordUrl")
           for r in scan.get("skipped",[])):
        return None
    if prior and prior.get("shippingPolicy") and any(
            r.get("httpStatus") in (404,410) and r.get("url")==prior["shippingPolicy"]
            for r in scan.get("skipped",[])):
        prior.pop("coverage",None)
        with _LOCK:
            _RECENT[key]=prior
    return prior


def lookup(row, deadline):
    """Return same-store mainland address evidence within the caller's monotonic deadline."""
    if (os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "true", "yes") or not isinstance(row, dict)
            or row.get("retailLinkStatus") in ("blocked", "dead", "invalid")
            or not isinstance(row.get("seller"), str) or time.monotonic() >= deadline):
        return None
    seller = row["seller"].strip()
    # A reviewed address can be matched to a live catalog variant without
    # sending any requests to a storefront with automated access restrictions.
    raw = normalize(row.get("url"))
    prior = None
    if raw and (origin_of(raw),seller.casefold()) in _reviewed() and re.fullmatch(r"/products/[^/]+/?",urlsplit(raw).path):
        prior = recent(origin_of(raw),seller)
        if prior:
            # The address and policy have independent clocks. Requery the
            # price and delivery every time, not an already fresh disclosure.
            stamp=prior.get("policyCheckedAt") if prior.get("shippingPolicy") else prior["checkedAt"]
            if (stamp and (not prior.get("shippingPolicy") or prior.get("coverage"))
                    and datetime.now(timezone.utc)-datetime.fromisoformat(stamp.replace("Z","+00:00")) < timedelta(hours=12)):
                return prior
    url = _store_url(row.get("url"))
    if not url and prior:
        # A storefront may disallow automation even though a live public feed
        # supplies the variant. Use only the existing time-bounded identity.
        # recent() independently drops stale policy coverage. Do not fetch.
        return prior
    if not seller or len(seller) > 160 or not url:
        return None
    origin = origin_of(url)
    key = (origin, seller)
    with _LOCK:
        if (hit := _CACHE.get(key)) and hit[0] > time.monotonic():
            return hit[1]
        pending = _ACTIVE.get(key)
        if not pending:
            _ACTIVE[key] = request = Future()
    if pending:
        try:
            return pending.result(timeout=max(0, deadline-time.monotonic()))
        except FutureTimeout:
            return None
    evidence = None
    try:
        evidence = _read(origin, seller, deadline)
    except (OSError, SourceError, ValueError, TypeError, KeyError, http.client.HTTPException):
        pass
    finally:
        with _LOCK:
            _CACHE[key] = (time.monotonic() + (3600 if evidence else 120), evidence)
            _CACHE.move_to_end(key)
            while len(_CACHE) > 256:
                _CACHE.popitem(last=False)
            _ACTIVE.pop(key, None)
        request.set_result(evidence)
    return evidence

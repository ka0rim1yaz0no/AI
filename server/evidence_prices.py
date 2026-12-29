"""Carry literal merchant asking prices into a scenario as display-only evidence."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import http.client
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from urllib.parse import unquote, urlencode, urlsplit

from catalog_scope import phone_case_search
from cn_market_charts import ChartPage
from product_query_scope import COMPLETED_ROLE, completed_sale_day, completed_sale_window, filter_completed_sales
from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, discover, now, read_public


def identity(value):
    return " ".join(str(value or "").casefold().split())


def product_url(value):
    if not isinstance(value,str) or len(value)>2000:return ""
    try:
        parts=urlsplit(value)
        if parts.scheme not in ("https","http") or not parts.hostname or parts.username or parts.password or not parts.path.strip("/"):return ""
        return value.split("#",1)[0].rstrip("/")
    except ValueError:return ""


def subject_name(subject):
    return str(subject.get("name") or subject.get("sku") or "") if isinstance(subject,dict) else str(subject or "")


def site_observations(report,subject,as_of):
    scan=report.get("websiteScan") or {}
    named=identity(subject_name(subject))
    target=product_url(subject_name(subject))
    if not named:return []
    matches=[p for p in scan.get("products",[]) if named in (identity(p.get("name")),identity(p.get("sku"))) or
             target and (target==product_url(p.get("productUrl")) or not p.get("productUrl") and p.get("sku") and
                         target==product_url(scan.get("seedUrl")) and target in {product_url(u) for u in p.get("pageUrls",[])})]
    if len(matches)!=1:return []
    item=matches[0]
    checked_pages={p.get("url"):p for p in scan.get("pages",[]) if p.get("url") and p.get("checkedAt")}
    disputed={(o.get("recordUrl"),o.get("recordLocator")) for c in scan.get("conflicts",[]) for o in c.get("offers",[])}
    rows=[]
    amounts=set()
    for o in item.get("offers",[]):
        url,locator=o.get("recordUrl"),o.get("recordLocator")
        if not url or not locator or url not in checked_pages or (url,locator) in disputed:continue
        if checked_pages[url].get("publicOfferPriceGated"):continue
        # A category-page price or comparison-card snippet is insufficient for an exact SKU handoff.
        if product_url(url)!=product_url(item.get("productUrl") or scan.get("seedUrl")):continue
        stamp=o.get("observedAt") or checked_pages[url]["checkedAt"]
        moment=boundary(stamp)
        if not moment or not 0<=(as_of-moment).total_seconds()<=86400:continue
        if o.get("validityStatus") not in ("within-window","unknown") or o.get("conditionalPrice") or o.get("availabilityStatus")!="reported-available":continue
        if o.get("validityStatus")=="within-window" and not o.get("actionablePrice"):continue
        start=boundary(o.get("effectiveDate"));end=boundary(o.get("expiresAt"),True)
        if o.get("expiresAt") and (not end or end<as_of) or o.get("effectiveDate") and (not start or start>as_of):continue
        if o.get("sku") and item.get("sku") and identity(o["sku"])!=identity(item["sku"]):continue
        value=amount_key(o.get("price"))
        currency=str(o.get("currency") or "").upper()
        if value is None or value<=0 or not re.fullmatch("[A-Z]{3}",currency):continue
        amounts.add((value,currency))
        terms=[f"Retail asking price observed on the exact listing for {item['name']}.",
               f"Merchant reported availability at {stamp}."]
        if item.get("sku"):terms.append("SKU "+str(item["sku"])+".")
        if o.get("seller"):terms.append("Listed seller: "+str(o["seller"])+".")
        if o.get("expiresAt"):terms.append("Published offer end: "+str(o["expiresAt"])+".")
        else:terms.append("Offer expiration was unpublished.")
        terms.append("Pack, destination delivery and transaction price require separate evidence.")
        displayed=format(value,".2f") if value==round(value,2) else format(value,"f")
        rows.append({"label":"Observed merchant asking price","value":f"{currency} {displayed}","amount":str(value),"currency":currency,
                     "unit":"listed offer","variant":item["name"],"sku":item.get("sku"),"source":url,"recordUrl":url,"recordLocator":locator,
                     "checkedAt":stamp,"observationDate":stamp[:10],"effectiveDate":o.get("effectiveDate"),"expiresAt":o.get("expiresAt"),
                     "status":"sourced","priceRole":"merchant-retail-ask","useForCost":False,"actionablePrice":False,
                     "availabilityStatus":o["availabilityStatus"],
                     "seller":o.get("seller"),"condition":o.get("itemCondition"),"packQuantity":o.get("packQuantity"),
                     "conditions":" ".join(terms)})
    return rows[:1] if len(amounts)==1 else []


def original_product_urls(previous,subject):
    key=identity(subject_name(subject));links=[]
    direct=product_url(subject_name(subject))
    if direct:return [direct]
    for item in (previous.get("websiteScan") or {}).get("products",[]):
        if key in (identity(item.get("name")),identity(item.get("sku"))):
            links.append(product_url(item.get("productUrl")))
    for candidate in previous.get("productCandidates") or []:
        if candidate.get("kind")=="record" and identity(candidate.get("name"))==key:
            links.append(product_url(candidate.get("productUrl") or candidate.get("recordUrl")))
    return list(dict.fromkeys(v for v in links if v))[:2]


def merchant_url(value, *, collection_terms=(), china_sellers=False, us_sellers=False, product_name=""):
    from site_crawl import SHARED_HOST, normalize, path_kind
    from marketplace_directory import record_restriction

    url=normalize(value)
    if not url:return ""
    parts=urlsplit(url)
    host=parts.hostname or ""
    if parts.scheme!="https" or SHARED_HOST.search(host) or record_restriction(url) or any(host==domain or host.endswith("."+domain) for domain in RESTRICTED_MERCHANTS):
        return ""
    path=unquote(parts.path)
    if re.search(r"/(?:manuals?|support|learn|help|reviews?|used|refurbished|blogs?|news|downloads?|search)(?:/|$)",path,re.I):
        return ""
    if path_kind(url)=="product" or re.search(r"/[^/]+(?:-p-|-|/)[A-Z0-9]*\d{4,}[A-Z0-9]*\.html$",path,re.I):
        return url
    # A candidate URL is only a lead. The opener verifies the live product and exact matching offer.
    if product_name and re.search(r"/(?:product[-_]?detail|product-info|product-view)/[^/]+", path, re.I):
        return url
    if (product_name and not re.search(r"/(?:collections?|categor(?:y|ies)|brands?|departments?)/", path, re.I)
            and re.fullmatch(r"/(?:[\w-]+/){0,3}[\w]+(?:-[\w]+)+(?:\.html)?/?", path, re.I)):
        tokens = set(re.findall(r"[^\W_]+", identity(path))) & set(re.findall(r"[^\W_]+", identity(product_name)))
        if len({word for word in tokens if len(word) > 2}) >= 2:
            return url
    if (china_sellers or us_sellers) and re.fullmatch(r"/(?:[\w-]+/){0,3}[\w]+(?:-[\w]+)+\.html",path,re.I):
        return url
    collection=re.fullmatch(r"/(?:collections|category)/([\w-]+)/?",path,re.I)
    if collection and collection_terms:
        words=set(re.findall(r"[^\W_]+",identity(collection[1]).replace("whisky","whiskey")))
        if len(words.intersection(collection_terms))>=min(2,len(collection_terms)):
            return url
    return ""


def merchant_host(url):
    host=(urlsplit(url).hostname or "").strip(".")
    return re.sub(r"^(?:(?:www\d*|m|mobile|shop|store|en|cn|us)\.)+(?=[^.]+\.)","",host)


def verified_catalog_identity(rows, checked):
    """Use only an exact, currently opened offer with a same-page catalog identifier."""
    from delivered_offers import current_offer
    from open_prices import GTIN, sku_key

    candidates = []
    for row in rows:
        url = row.get("recordUrl")
        if (row.get("priceRole") != "merchant-retail-ask" or row.get("status") != "sourced" or not url
                or not row.get("recordLocator") or not current_offer(row, checked)):
            continue
        fields = [entry for entry in row.get("catalogIdentityEvidence", []) if product_url(entry.get("recordUrl")) == product_url(url)
                  and entry.get("recordLocator") and (stamp := boundary(entry.get("checkedAt")))
                  and -300 <= (checked - stamp).total_seconds() <= 86400]
        gtin = sku_key(row.get("gtin"))
        observed_gtins = {sku_key(entry.get("value")) for entry in fields if entry.get("field", "").startswith("gtin")}
        if gtin and observed_gtins == {gtin}:
            raw = next(GTIN.fullmatch(str(entry["value"]).strip())[1] for entry in fields if sku_key(entry.get("value")) == gtin)
            candidates.append(("gtin", gtin, raw, row))
            continue
        brand, code = str(row.get("brand") or "").strip(), str(row.get("mpn") or "").strip()
        if (re.fullmatch(r"[\w -]{2,40}", brand) and re.fullmatch(r"[\w.+/-]{2,32}", code) and re.search(r"\d", code)
                and {identity(r["value"]) for r in fields if r.get("field") == "brand"} == {identity(brand)}
                and {identity(r["value"]) for r in fields if r.get("field") in {"model", "mpn"}} == {identity(code)}):
            candidates.append(("model", identity(brand + " " + code), f'"{brand}" "{code}"', row))
    identities = {(kind, value) for kind, value, _, _ in candidates}
    variants = {(identity(row.get("variant")), row.get("packQuantity"), identity(row.get("condition")), row.get("bundleKey"))
                for _, _, _, row in candidates}
    return candidates[0] if len(identities) == len(variants) == 1 else None


def catalog_variant_traits(value):
    from product_grounding import capacities

    name = identity(value)
    return (frozenset(re.findall(r"\b(?:black|white|red|orange|yellow|green|blue|cyan|pink|purple|silver|gold)\b", name)),
            capacities(name), frozenset(PACK_COUNT.findall(name)),
            frozenset(re.findall(r"\b(?:with|without)\s+(?:the\s+)?(?:\d+\s+)?(?:charger|adapter|case|tips?|stand|batter(?:y|ies))\b", name)))


def same_catalog_offer(candidate, anchor, kind, value):
    from competitor_analysis import VARIANT_FIELDS, variant_key
    from open_prices import sku_key

    if (candidate.get("priceRole") != "merchant-retail-ask" or candidate.get("status") != "sourced"
            or not candidate.get("catalogIdentityEvidence") or candidate.get("bundleKey") != anchor.get("bundleKey")
            or candidate.get("packQuantity") != anchor.get("packQuantity")
            or identity(candidate.get("condition")) != identity(anchor.get("condition"))
            or any(identity(candidate.get(field)) != identity(anchor.get(field)) for field in VARIANT_FIELDS)):
        return False
    if kind == "gtin":
        return (sku_key(candidate.get("gtin")) == value and catalog_variant_traits(candidate.get("variant")) == catalog_variant_traits(anchor.get("variant"))
                and all(not candidate.get(field) or not anchor.get(field) or
                identity(candidate.get(field)) == identity(anchor.get(field)) for field in ("brand", "mpn")))
    return (identity(f"{candidate.get('brand', '')} {candidate.get('mpn', '')}") == value
            and variant_key(candidate) == variant_key(anchor)
            and not (candidate.get("gtin") and anchor.get("gtin") and candidate["gtin"] != anchor["gtin"]))


def catalog_followup(offers, attempts, name, direction, checked_at, deadline):
    """Reopen at most two additional publishers under the remaining lookup deadline."""
    obtained = {merchant_host(row["recordUrl"]) for row in offers if row.get("recordUrl") and row.get("status") == "sourced"
                and row.get("priceRole") == "merchant-retail-ask"}
    if len(obtained) >= 2 or time.monotonic() + 1 >= deadline:
        return [], []
    anchor = verified_catalog_identity(offers, checked_at)
    if not anchor:
        return [], []
    kind, value, token, known_offer = anchor
    refused = {merchant_host(a["url"]) for a in attempts if a.get("url") and (a.get("status") in {"blocked", "link-only"}
               or re.search(r"\bHTTP (?:401|403|429|451)\b|robots|crawl policy|challenge", a.get("reason", ""), re.I))}
    excluded = obtained | refused | {"ebay.com", "amazon.com"}
    exclusions = " ".join(f"-site:{host}" for host in sorted(excluded))
    language = "zh-CN" if direction == "US_CN" else "en-US"
    market_terms = "中国 零售 价格" if direction == "US_CN" else "US retailer in stock"
    search_term = token if kind == "model" else f'"{token}"'
    query = f"{search_term} {market_terms} {exclusions}"
    pool = ThreadPoolExecutor(max_workers=2)
    checks, results = [], []
    try:
        lookup = pool.submit(discover, query, language, limit=8)
        if not wait([lookup], timeout=max(0, min(2.5, deadline - time.monotonic() - 0.75)))[0]:
            return [], [checked("Exact catalog-ID search", None, "unavailable", "The public search exceeded the remaining lookup time.")]
        try:
            urls = lookup.result()
        except WEB_ERRORS as exc:
            return [], [checked("Exact catalog-ID search", None, "unavailable", exc)]
        checks.append(checked("Exact catalog-ID search", None, "discovery-only", "Searched independently for the verified publisher catalog identity."))
        publishers = {}
        for candidate in urls:
            if (url := merchant_url(candidate, product_name=known_offer["variant"])) and merchant_host(url) not in excluded:
                publishers.setdefault(merchant_host(url), url)
        pending = {}
        for host, url in list(publishers.items())[:2]:
            remaining = deadline - time.monotonic()
            if remaining < 0.5:
                break
            options = ({"catalog_name": f"{known_offer['brand']} {known_offer['mpn']}"} if kind == "model" else {"catalog_gtin": token})
            pending[pool.submit(merchant_record, url, name, direction, max_seconds=min(3, remaining), **options)] = (host, url)
        done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()))
        for job, (host, url) in pending.items():
            try:
                if job not in done:
                    raise SourceError("The exact product record exceeded the remaining lookup time.")
                records = destination_observations(job.result(), direction)
                exact_offers = [r for r in records if same_catalog_offer(r, known_offer, kind, value)]
                results.extend(exact_offers)
                for row in records:
                    if row.get("priceRole") not in {"merchant-buyer-shipping", "merchant-reported-sold-units", "exact-international-freight",
                            "seller-prepaid-import-charges", "merchant-delivered-landed-cost", "merchant-price-and-international-delivery"}:
                        continue
                    if any((row.get("offerRecordUrl") or row.get("recordUrl")) == offer["recordUrl"]
                           and row.get("variant") == offer.get("variant") and row.get("sku") == offer.get("sku") for offer in exact_offers):
                        results.append(row)
                checks.append(checked(host, url, "confirmed" if exact_offers else "opened-no-match",
                                      "Reopened the independent listing and matched the catalog identity." if exact_offers else
                                      "The listing did not establish the same catalog variant."))
            except WEB_ERRORS as exc:
                status = exc.status if isinstance(exc, SourceHTTPError) else None
                checks.append({**checked(host, url, "blocked" if status == 403 else "unavailable", exc),
                               **({"httpStatus": status} if status else {})})
        return results, checks
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def discover_exact(subject,direction="CN_US",*,excluded_hosts=(),sales=False,china_sellers=False,us_sellers=False,plain_fallback=False,
                   catalog_id=None,competitor=False,on_failure=None,deadline=None):
    """Discover candidates from a short catalog identity. Each result still requires an opened offer."""
    name=subject_name(subject).strip()
    if not sales and (direct:=ADAFRUIT_ID.fullmatch(name)):
        return ["https://www.adafruit.com/product/"+direct[1]]
    term=sales_search_identity(subject) if sales else merchant_search_identity(name)
    if not term:return []
    country="mainland China" if direction=="US_CN" else "US"
    language="zh-CN" if direction=="US_CN" or re.search(r"[\u3400-\u9fff]",term) else "en-US"
    host=next((domain for pattern,domain in RETAIL_PREFERENCES if pattern.search(term)),None) if direction=="CN_US" else None
    excluded={merchant_host("https://"+domain) for domain in excluded_hosts}
    exclusions=" ".join(f"-site:{domain}" for domain in ("ebay.com","amazon.com",*sorted(excluded)))
    if sales:secondary=f"{term} {country} {'销量' if language=='zh-CN' else 'units sold'} {exclusions}"
    elif host:secondary=f"{term} site:{host}"
    else:secondary=f"{term} shop listing price {exclusions}"
    price_query=term.replace('"', '') if sales else f"{term} {country} product price {exclusions}"
    queries=[(price_query,language),(secondary,language if sales else "en-US")]
    collection_terms=comparable_terms(name) if sales and not (china_sellers or us_sellers) else ()
    if china_sellers:
        local_name=re.sub(r"(?<=\d)\s+(ml|l|mm|cm|gb|tb)\b",lambda m:m[1].lower(),term,flags=re.I)
        queries=[(f"{local_name} 中国 商家 现货 价格 {exclusions}","zh-CN"),
                 (f"{term} ships from China United States duties included {exclusions}","en-US"),
                 (f"{term} China seller in stock USD international shipping {exclusions}","en-US")]
    elif us_sellers:
        queries=[(f"{term} ships to China duties included {exclusions}","en-US"),
                 (f"{term} US retail in stock USD {exclusions}","en-US")]
    elif collection_terms:
        queries.append((f"{price_query} {country} in stock",language))
    if competitor and not (china_sellers or us_sellers):
        retail = '零售 价格 现货' if language == 'zh-CN' else 'retailer buy price in stock'
        dealer = '经销商 型号 规格 运费' if language == 'zh-CN' else 'dealer shop model specifications shipping'
        queries = [(f"{term} {country} {retail} {exclusions}", language),
                   (f"{term} {country} {dealer} {exclusions}", language), (price_query, language)]
    elif sales and not (china_sellers or us_sellers) and MODEL_CODE.search(name):
        retail = '商家 现货 运费' if language == 'zh-CN' else 'online retailer price shipping'
        queries.append((f"{term} {country} {retail} {exclusions}", language))
    if plain_fallback:
        queries=[(term.replace('"',''),language)]
    elif catalog_id:
        queries.insert(0, (f'{catalog_id} {"ships from China US duties included" if china_sellers else "price in stock"} {exclusions}', "en-US"))
    results=[]
    failures=[]
    pool = ThreadPoolExecutor(max_workers=len(queries))
    try:
        search_options={"limit": 18} if plain_fallback else {"limit": 8} if sales else {}
        searches=[pool.submit(discover,query,market,**search_options) for query,market in dict.fromkeys(queries)]
        done, _ = wait(searches, timeout=None if deadline is None else max(0, deadline - time.monotonic()))
        for search in searches:
            try:
                if search not in done:
                    raise SourceError("This public search did not finish within the discovery budget.")
                results.append(search.result())
            except WEB_ERRORS as exc:
                failures.append(exc)
                results.append([])
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    if not any(results) and len(failures)==len(searches):raise failures[0]
    if on_failure and failures:
        on_failure(failures[0])
    words=set(re.findall(r"\w+",term.casefold()))

    def candidate_priority(url):
        parts=urlsplit(url)
        path_words=set(re.findall(r"\w+",unquote(parts.path).casefold()))
        known_mainland=False
        if china_sellers:
            from china_retail import accepts

            known_mainland=accepts(url) or parts.hostname.endswith(".cn")
        return not known_mainland,-len(words&path_words),host is not None and parts.hostname!=host

    batches=[sorted(dict.fromkeys(url for raw in candidates if (url:=merchant_url(raw,collection_terms=collection_terms,china_sellers=china_sellers,
                                                                                 us_sellers=us_sellers,product_name=name if sales else "")) and
                                  merchant_host(url) not in excluded),key=candidate_priority)
             for candidates in results]
    ordered=sorted(dict.fromkeys(url for batch in batches for url in batch),key=candidate_priority)
    first_by_merchant={}
    for url in ordered:
        first_by_merchant.setdefault(merchant_host(url),url)
    # Reserve a distinct seller for each search where possible before allowing a publisher's second URL.
    leads={}
    priority_batches=batches if us_sellers or catalog_id or competitor else reversed(batches)
    if sales:
        for batch in priority_batches:
            for url in batch:
                publisher=merchant_host(url)
                if publisher not in leads:
                    leads[publisher]=url
                    break
    return list(dict.fromkeys([*leads.values(),
                              *(url for publisher,url in first_by_merchant.items() if publisher not in leads),
                              *ordered]))[:6 if sales else 3]


def retail_observations(previous,subject,direction,quantity=None,as_of=None):
    """An observation is evidence about one advertised offer, independent of the order quantity."""
    previous=previous or {}
    if previous.get("direction") not in (None,direction) or direction not in ("CN_US","US_CN"):return []
    clock=boundary(as_of or now())
    if not clock:return []
    rows=site_observations(previous,subject,clock)
    if rows:return rows
    if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes") or abs((clock-datetime.now(timezone.utc)).total_seconds())>300:return []
    from site_crawl import scan_site
    from site_analysis import assemble
    links=[qualified for url in original_product_urls(previous,subject) if (qualified:=merchant_url(url))]
    if not links and any(identity(c.get("name"))==identity(subject_name(subject)) for c in previous.get("productCandidates",[])):
        try:links=discover_exact(subject,direction)
        except (SourceError,ValueError,OSError,http.client.HTTPException):return []
    for url in links:
        try:
            batch=scan_site(url,max_pages=1,max_seconds=5,max_bytes=1600000)
            report=assemble({"query":url,"direction":direction},batch)
            rows=site_observations(report,subject,boundary(report["checkedAt"]) or clock)
            if rows:return rows
        except (SourceError,ValueError,OSError,http.client.HTTPException):continue
    return []


HUAWEI_GUIDE = "https://consumer.huawei.com/cn/support/content/zh-cn15967410/"
GIZTOP = "https://www.giztop.com/huawei-mate-60-pro.html"
XTECHZ = "https://www.xtechzplus.com/products/huawei-mate-60-pro-5g-dual-sim-12gb-512gb-china-version"
EBAY = "https://www.ebay.com/sch/i.html"
WEB_ERRORS = (SourceError, OSError, ValueError, UnicodeError, http.client.HTTPException)
MERCHANT_LOOKUP_SECONDS = 9
PRODUCT_LOOKUP_GRACE_SECONDS = 6
MATE = re.compile(r"(?:huawei\s*|华为\s*)?mate\s*60\s*pro(?![+\w])", re.I)
SIZES = re.compile(r"(\d+)\s*(GB|TB)\b", re.I)
RESTRICTED_MERCHANTS = {
    "abbeybiketools.com","breville.com","bringatrailer.com","kingarthurbaking.com","lego.com","moccamaster.com","pimoroni.com","thermos.com",
    "crateandbarrel.com","diyfixtool.com","fnirsi.com","kautschhardware.com","kitchenkapers.com","oxo.com","zanduco.com",
}
ADAFRUIT_ID = re.compile(
    r"Adafruit\s+(?:(?:product|SKU|PID)\s*[:#]?\s*|#\s*)?([1-9]\d{0,5})"
    r"(?:\s+(?:(?:TFT|LCD|OLED|colo[u]r)\s+){0,3}display(?:\s+(?:module|breakout))?)?",re.I)
CATALOG_BRAND = re.compile(
    r"(?<!\w)(?:Adafruit|Anker|Bosch|Breville|Brother|Canon|Casio|Cuisinart|DeWalt|Epson|Fujifilm|Garmin|Keurig|Klean Kanteen|"
    r"Makita|Milwaukee|Nikon|Nite Ize|OXO|Pimoroni|Pololu|Rubbermaid|Shimano|Shure|Sony|SparkFun|Stanley|Thermos|Yeti)(?!\w)",re.I)
MODEL_CODE = re.compile(r"(?<![\w-])(?:[A-Za-z]{1,10}-?\d{2,10}[A-Za-z0-9-]{0,15}|\d{3,7}-\d{2,5}|\d{2,7}[A-Za-z]+\d[A-Za-z0-9-]{0,8})(?![\w-])")
PACK_COUNT = re.compile(r"\b(?:(?:pack|set) of\s+(\d+)|(\d+)\s*[- ]?(?:pack|count|pieces?\s+set))\b",re.I)
CATALOG_KIND = re.compile(
    r"(?:\d{1,3}(?:[- ]pack|[- ]piece) )?(?:(?:cotton|canvas|insulated|reusable|silicone|stainless steel|cordless|folding|wireless) )*"
    r"(?:tote bags?|water bottles?|tumblers?|spatulas?|food containers?|keyboards?|laptop stands?|espresso machines?|coffee makers?|fishing reels?|drills?)",re.I)
ALCOHOL_KIND = re.compile(
    r"(?:(?:vodka|tequila|gin|bourbon|whisk(?:e)?y|rum|brandy|cognac|liqueur|schnapps|beer|ale|lager|"
    r"wine|chardonnay|pinot|sauvignon|merlot|riesling|cabernet|champagne|prosecco)(?:\s+|$))+",re.I)
CATALOG_FAMILIES = (
    ("Breville",r"(?:the )?(?:Bambino(?: Plus)?|Barista(?: Express(?: Impress)?| Pro| Touch(?: Impress)?)|Oracle(?: Jet| Touch)?)"),
    ("Nintendo",r"Switch(?: OLED| Lite| 2)?(?: Model)?"),
    ("Pimoroni",r"Pico Inky Pack"),
)
RETAIL_PREFERENCES = (
    (re.compile(r"\b(?:Breville|espresso machines?)\b",re.I),"www.seattlecoffeegear.com"),
    (re.compile(r"\b(?:Adafruit|MiniPOV)\b",re.I),"www.adafruit.com"),
    (re.compile(r"\bSparkFun\b",re.I),"www.sparkfun.com"),
    (re.compile(r"\bPololu\b",re.I),"www.pololu.com"),
)
_retail_lock = threading.Lock()
_xtechz_last_seen = {}


def mate_subject(name):
    return bool(MATE.match(name) and not re.search(r"\b(?:plus|ultra|max|case|cover|screen|battery|charger)\b|保护|手机壳|电池",name,re.I))


def size_set(text):
    return {number + unit.upper() for number,unit in SIZES.findall(text)}


def fact(label,value,url,locator,stamp,role,conditions,**extra):
    return {"label":label,"value":value,"source":url,"recordUrl":url,"recordLocator":locator,
            "checkedAt":stamp,"observationDate":stamp[:10],"status":"sourced","priceRole":role,
            "useForCost":False,"actionablePrice":False,"conditions":conditions,**extra}


def fixed_record(url,deadline):
    from site_crawl import Robots, pace
    from sources import SourceHTTPError
    def same_record(target):
        if target.rstrip("/")!=url.rstrip("/"):
            raise SourceError("The source redirected away from the exact public record.")
    if url==XTECHZ:
        origin="https://www.xtechzplus.com"
        try:
            policy_url=origin+"/robots.txt"
            final,policy=read_public(policy_url,redirects=0,until=deadline,limit=512_000)
            if final!=policy_url or "<html" in policy[:300].lower():
                raise SourceError("The retailer's crawling policy was unavailable.")
            robots=Robots(policy)
        except SourceHTTPError as exc:
            if exc.status not in {404,410}:raise
            robots=Robots()
        if not robots.allows(url):raise SourceError("The merchant's robots policy disallows this product record.")
        pace(origin,robots.delay,deadline)
    return read_public(url,guard=same_record,until=deadline,limit=2_500_000)[1]


def launch_prices(name,body,stamp):
    root=ChartPage(body).root
    if not re.search(r"建议零售价\s*[（(]首发[）)]",root.text()):
        return []
    requested=size_set(name)
    rows=[]
    for table in root.elements("table"):
        if "价格（元）" not in table.text() or "开售时间" not in table.text():
            continue
        for tr in table.elements("tr"):
            cells=[td.text() for td in tr.elements("td")]
            for idx,cell in enumerate(cells[:-2]):
                model=re.fullmatch(r"HUAWEI\s+Mate\s*60\s+Pro\s+(\d+GB)\s*\+\s*(\d+[GT]B)",cell,re.I)
                if not model or not requested <= size_set(cell):
                    continue
                event=re.fullmatch(r"开售\s*[:：]\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s+\d{1,2}:\d{2}",cells[idx+1])
                if not event or not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?",cells[idx+2]):
                    continue
                day=date(*map(int,event.groups())).isoformat()
                if day>stamp[:10]:continue
                amount=cells[idx+2]
                rows.append(fact("Mainland China launch RRP","CNY "+amount,HUAWEI_GUIDE,
                                 f"建议零售价（首发） > {cell} > 预售/开售时间, 价格（元）",stamp,
                                 "historical-manufacturer-rrp","Huawei's suggested retail price at first sale in mainland China. Historical benchmark only.",
                                 currency="CNY",country="China",variant=cell,unit="handset",observationDate=day,effectiveDate=day))
    variants={r["variant"] for r in rows}
    return rows if len(rows)==len(variants) else []


def giztop_stock(name,body,stamp):
    root=ChartPage(body).root
    titles=[v.text() for v in root.elements("h1")]
    stock={v.text().casefold() for v in root.elements(css="stock")}
    sku=[v.text() for v in root.elements() if v.attrs.get("itemprop")=="sku"]
    if titles!=["Huawei Mate 60 Pro"] or sku!=["HWMT60PR"] or stock!={"out of stock"}:return []
    return [fact("Giztop stock check","Out of stock",GIZTOP,"h1 + [itemprop=sku] + .stock.unavailable",stamp,
                 "merchant-availability","Publisher-reported availability for the configurable handset page. Embedded price metadata cannot be used as a purchasable offer.",
                 variant=titles[0],sku=sku[0])]


def xtechz_offers(name,body,stamp):
    """Read explicit variant offers on this public retailer detail page; currency comes from each offer."""
    from sources import Page
    page=Page()
    page.feed(body)
    if re.search(r"captcha|robot check|access denied|security verification|verify you are human",page.title,re.I):
        raise SourceError("The retailer requires an interactive access check.")
    if re.search(r'<meta\b[^>]*name=["\x27]robots["\x27][^>]*content=["\x27][^"\x27]*(?:noindex|none)',body,re.I):return []
    if re.search(r"\b(?:refurbished|used|pre-owned|parts|damaged)\b|二手|翻新",name,re.I):return []
    if not mate_subject(name) or not size_set(name)<={"12GB","512GB"}:return []
    selected_color=re.search(r"\b(cyan|purple|silver|black|red|blue|green|white|gold|pink)\b",name,re.I)
    prefix="Huawei Mate 60 Pro 5G Dual SIM 12GB+512GB (China Version)"
    rows={}
    disputed=set()
    for script_index,node in enumerate(page.structured):
        if not isinstance(node,dict) or node.get("@type")!="Product" or identity(node.get("name"))!=identity(prefix):continue
        offers=node.get("offers") or []
        for index,offer in enumerate(offers if isinstance(offers,list) else [offers]):
            if not isinstance(offer,dict) or offer.get("@type")!="Offer":continue
            title=offer.get("name","")
            color=re.fullmatch(re.escape(prefix)+r"\s*-\s*(Cyan|Purple|Black|Silver)",title,re.I)
            if not color or selected_color and selected_color[1].lower()!=color[1].lower():continue
            sku=offer.get("sku","")
            link=offer.get("url","")
            if not re.fullmatch(r"XTM\d{5,9}",sku) or not re.fullmatch(re.escape(XTECHZ)+r"\?variant=\d{8,18}",link):continue
            raw=str(offer.get("price",""))
            if not re.fullmatch(r"(?:[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)(?:\.\d{1,2})?",raw):continue
            amount=amount_key(raw.replace(",",""))
            end=offer.get("priceValidUntil","")
            if (offer.get("priceCurrency")!="SGD" or not amount or amount<=0 or
                not re.fullmatch(r"https?://schema.org/InStock",offer.get("availability","")) or
                not re.fullmatch(r"https?://schema.org/NewCondition",offer.get("itemCondition","")) or
                not re.fullmatch(r"\d{4}-\d{2}-\d{2}",end) or not boundary(end,True) or boundary(end,True)<boundary(stamp) or
                any(offer.get(k) for k in ("priceSpecification","eligibleQuantity","eligibleCustomerType","eligibleRegion","validFrom","availabilityStarts"))):
                disputed.add(sku);continue
            if sku in rows and (rows[sku]["amount"]!=str(amount) or rows[sku]["offerUrl"]!=link or rows[sku]["variant"]!=title):
                disputed.add(sku);continue
            locator=f'JSON-LD Product "{prefix}" [script {script_index+1}] > offers[{index}] (sku {sku}) > price, priceCurrency, availability, itemCondition, priceValidUntil'
            rows[sku]=fact("Singapore merchant retail asking price","SGD "+format(amount,",.2f"),XTECHZ,locator,stamp,
                           "merchant-retail-ask","XTECHZ+ reports the single handset in stock in new condition. Delivery destination, freight, taxes, wholesale terms and completed US sales are separate.",
                           amount=str(amount),unit="handset",sku=sku,variant=title,offerUrl=link,expiresAt=end,
                           condition="New",currency="SGD",country="Singapore merchant",availabilityStatus="reported-available")
    return [row for sku,row in rows.items() if sku not in disputed][:4]


def remember_xtechz(name,rows,stamp):
    """Only keep offers independently read by this process from the fixed retail page."""
    with _retail_lock:
        for sku,row in list(_xtechz_last_seen.items()):
            if acceptable_model(name,row["variant"]) and row["checkedAt"]<=stamp:
                _xtechz_last_seen.pop(sku,None)
        for row in rows:
            if row["sku"] not in _xtechz_last_seen or _xtechz_last_seen[row["sku"]]["checkedAt"]<=row["checkedAt"]:
                _xtechz_last_seen[row["sku"]]=dict(row)
        while len(_xtechz_last_seen)>8:
            oldest=min(_xtechz_last_seen,key=lambda sku:_xtechz_last_seen[sku]["checkedAt"])
            _xtechz_last_seen.pop(oldest)


def read_xtechz(name,deadline):
    body=fixed_record(XTECHZ,deadline)
    stamp=now()
    rows=xtechz_offers(name,body,stamp)
    remember_xtechz(name,rows,stamp)
    return rows,[]


def earlier_xtechz(name,stamp):
    clock=boundary(stamp)
    with _retail_lock:rows=list(_xtechz_last_seen.values())
    for row in rows:
        if (not acceptable_model(name,row["variant"]) or re.search(r"\bused|refurbished|二手|翻新",name,re.I) or
            not 0<=(clock-boundary(row["checkedAt"])).total_seconds()<86400 or boundary(row["expiresAt"],True)<clock):
            continue
        return {**row,"priceRole":"previous-merchant-observation","label":"Previously observed merchant asking price",
                "availabilityStatus":"not-reconfirmed","conditions":"The merchant previously reported this exact SKU and price at the cited check time. The new live request failed. Current availability and price are unknown."}
    return None


def acceptable_model(name,title,*,identifiers=(),published_brand="",published_codes=()):
    from manufacturer_releases import ACCESSORY, model_key, models, publishers
    from pololu_shipping import PART_NUMBER
    from product_grounding import capacities

    def same_title(value):
        return identity(re.sub(r"[^\w.+-]+"," ",str(value).replace("™", "").replace("®", "")))

    if same_title(name) and same_title(name)==same_title(title):return True
    if published_brand and same_title(name)==same_title(published_brand+" "+title):return True
    if ACCESSORY.search(title):return False
    colors=re.findall(r"\b(?:black|white|cyan|silver|purple|blue|red|green|gold|pink)\b",name,re.I)
    if colors and not all(re.search(r"\b"+color+r"\b",title,re.I) for color in colors):return False
    requested_pack={first or second for first,second in PACK_COUNT.findall(name)}
    offer_pack={first or second for first,second in PACK_COUNT.findall(title)}
    if (requested_pack or offer_pack) and (requested_pack or {"1"})!=(offer_pack or {"1"}):return False
    if not capacities(name)<=capacities(title) or not size_set(name)<=size_set(title):return False
    for pattern in (r"\b(?:pre-owned|used)\b", r"\b(?:renewed|refurbished)\b", r"\b(?:open[- ]box)\b"):
        if bool(re.search(pattern,name,re.I))!=bool(re.search(pattern,title,re.I)):return False
    if published_brand and not offer_pack and any(re.fullmatch(r"[\w-]{3,28}",code) and any(c.isdigit() for c in code) and
                                                  same_title(name)==same_title(published_brand+" "+code)
                                                  for code in published_codes):
        return True
    if mate_subject(name):
        return bool(re.search(r"\b(?:huawei|华为)\s+mate\s*60\s*pro(?![+\w]|\s*(?:plus|max|ultra)\b)",title,re.I))
    recorded={identity(value) for value in identifiers}
    if direct:=ADAFRUIT_ID.fullmatch(name):
        return bool((re.search(r"\bAdafruit\b",title,re.I) or "adafruit" in recorded) and direct[1] in recorded)
    if part:=PART_NUMBER.fullmatch(name):
        return bool((re.search(r"\bPololu\b",title,re.I) or "pololu" in recorded) and part[1] in recorded)
    brands=set(publishers(name,"China")+publishers(name,"USA"))
    for brand in brands:
        wanted={model_key(model) for model in models(name,brand)}
        found={model_key(model) for model in models(title,brand)}
        if wanted and wanted==found:return True
    for brand,pattern in CATALOG_FAMILIES:
        family=re.escape(brand)+r"\s+("+pattern+r")(?![\w+])"
        wanted=re.fullmatch(family,name,re.I)
        published=re.match(family,title,re.I)
        if not published and identity(brand) in recorded:
            published=re.match(family,brand+" "+title,re.I)
        if wanted and published and re.sub(r"^the\s+","",identity(wanted[1]))==re.sub(r"^the\s+","",identity(published[1])):
            return True
    brand=CATALOG_BRAND.search(name)
    wanted={model_key(code) for code in MODEL_CODE.findall(name)}
    found={model_key(code) for code in MODEL_CODE.findall(title)}
    if not found:
        found={model_key(value) for value in recorded if MODEL_CODE.fullmatch(value)}
    return bool(brand and (re.search(r"(?<!\w)"+re.escape(brand[0])+r"(?!\w)",title,re.I) or identity(brand[0]) in recorded)
                and len(wanted)==1 and wanted==found)


def catalog_phrase(name, *, max_chars=85, max_words=11):
    if not 2 <= len(name) <= max_chars or not re.fullmatch(r"[\w .'’&#+()/×®™–-]+",name) or len(name.split())>max_words:return False
    if not re.search(r"[^\W\d_]",name) or re.search(r"\d(?:[() .-]*\d){8,}",name):return False
    if re.search(r"\b(?:my|our|your|please|password|secret|account|email|contact|invest|price|cost|profit|customer|order|ship|address|invoice|quote|supplier)\b|密码|地址|账户|订单|发票",name,re.I):return False
    return True


def shareable_model(name):
    """An external search receives only a short catalog identity, never a conversation."""
    if not catalog_phrase(name):return False
    from manufacturer_releases import models, publishers
    brands=set(publishers(name,"China")+publishers(name,"USA"))
    if mate_subject(name):brands.add("Huawei")
    for brand in brands:
        for model in models(name,brand):
            residue=re.sub(re.escape(model)," ",name,count=1,flags=re.I)
            residue=re.sub(re.escape(brand)," ",residue,flags=re.I)
            residue=re.sub(r"\b(?:\d+\s*[GT]B|black|white|silver|cyan|purple|blue|red|green|gold|new|used|refurbished|unlocked|RAM|ROM|5G)\b",
                           " ",residue,flags=re.I)
            if not residue.strip(" +-/#,()"):return True
    from product_grounding import category_hint
    return bool(category_hint(name))


def merchant_search_identity(name):
    """Return a named public product, or only its supported brand and exact model code."""
    from open_prices import GTIN, sku_key
    if sku_key(name):
        return '"'+GTIN.fullmatch(name.strip())[1]+'"'
    if not catalog_phrase(name):return ""
    if shareable_model(name) or ADAFRUIT_ID.fullmatch(name) or CATALOG_KIND.fullmatch(name):return '"'+name+'"'
    for brand,family in CATALOG_FAMILIES:
        if re.fullmatch(re.escape(brand)+r"\s+"+family,name,re.I):return '"'+name+'"'
    brand=CATALOG_BRAND.search(name)
    codes=list(dict.fromkeys(MODEL_CODE.findall(name)))
    if not brand or len(codes)!=1:return ""
    return '"'+brand[0]+'" "'+codes[0]+'"'


def sales_search_identity(subject):
    """Search for a selected product, without sending the prompt or order terms."""
    import county_sales
    import municipal_sales
    import open_prices
    import pololu_shipping

    name=subject_name(subject).strip()
    if open_prices.sku_key(name):return merchant_search_identity(name)
    if not catalog_phrase(name):return ""
    if isinstance(subject,dict) and subject.get("kind")=="photo category":
        from photo_market_refs import BLACK_CAP

        if BLACK_CAP.search(name):return '"black flat bill snapback cap"'
        return f'"{name}"'
    if part:=pololu_shipping.PART_NUMBER.fullmatch(name):return f'"Pololu" "{part[1]}"'
    if term:=merchant_search_identity(name):return term
    county_product=county_sales.product_request(name)
    if (county_product and not ALCOHOL_KIND.fullmatch(county_product[0]) or
        municipal_sales.eligible(name) or pololu_shipping.eligible(name) or
        open_prices.eligible(name) and (open_prices.sku_key(name) or open_prices.FOOD_BRAND.match(name)) or
        isinstance(subject,dict) and subject.get("kind") in (
            "user-named","record","catalog identity","manufacturer identity","chart identity",
            "user-confirmed photo candidate","product from prior analysis","user-supplied listing link")):
        return f'"{name}"'
    return ""


def comparable_terms(name):
    """Recognize an unqualified catalog category without treating a model as interchangeable."""
    from product_grounding import category_hint

    if not catalog_phrase(name) or re.search(r"\d",name) or CATALOG_BRAND.search(name):
        return ()
    terms=re.findall(r"[^\W_]+",identity(name).replace("whisky","whiskey"))
    for length in range(min(3,len(terms)),0,-1):
        if category_hint(" ".join(terms[-length:])):
            return tuple(terms)
    return ()


def merchant_record(url,name,direction,*,china_sellers=False,us_sellers=False,catalog_name="",catalog_gtin="",max_seconds=5):
    from delivered_offers import bind_delivery
    from site_analysis import assemble
    from site_crawl import scan_site
    collection=not merchant_url(url,china_sellers=china_sellers,us_sellers=us_sellers,product_name=name)
    if collection and us_sellers:return []
    if collection and not merchant_url(url,collection_terms=comparable_terms(name)):
        raise SourceError("The URL is outside the public merchant product sources.")
    if collection:
        batch=scan_site(url,query=name,max_pages=4,max_seconds=8,max_bytes=3_000_000)
    else:
        batch=scan_site(url,max_pages=1,max_seconds=max_seconds,max_bytes=1_700_000)
    report=assemble({"query":url,"direction":direction},batch)
    pages=report["websiteScan"]
    if not pages["pages"]:
        if any(row.get("httpStatus")==403 or "HTTP 403" in row.get("reason","") for row in pages.get("skipped",[])):
            raise SourceHTTPError(403)
        raise SourceError(next((x["reason"] for x in pages.get("skipped",[]) if x.get("reason")), "The retailer did not expose the product page."))
    clock = boundary(report["checkedAt"])
    rows=merchant_report_rows(report,name,clock,collection=collection,china_sellers=china_sellers,us_sellers=us_sellers,
                              catalog_name=catalog_name,catalog_gtin=catalog_gtin)
    markets={page["url"]:page["storefrontMarket"] for page in batch["pages"] if page.get("storefrontMarket")}
    for row in rows:
        if row["priceRole"]=="merchant-retail-ask" and row["recordUrl"] in markets:
            row["country"],row["marketRecordLocator"]=markets[row["recordUrl"]]
            row["marketRecordUrl"]=row["recordUrl"]
    delivery=bind_delivery(rows,direction)
    for price in rows:
        if price.get("priceRole") != "merchant-retail-ask":
            continue
        matched = next((row for row in delivery if row.get("shipsFromCountry") and
                        (row.get("offerRecordUrl") or row.get("recordUrl")) == price.get("recordUrl") and
                        row.get("sku") == price.get("sku") and row.get("variant") == price.get("variant") and
                        price.get("recordLocator") in (row["offerRecordLocator"], row["offerRecordLocator"] + ".price")), None)
        if matched:
            price.update(crossBorderOffer=True, shipsFromCountry=matched["shipsFromCountry"])
    if us_sellers:
        rows=[*us_source_offers(rows,markets),*(row for row in rows if row.get("priceRole")=="merchant-declared-origin")]
    if not rows and any(row.get("httpStatus")==403 or "HTTP 403" in row.get("reason","") for row in pages.get("skipped",[])):
        raise SourceHTTPError(403)
    for page in pages["pages"]:
        if page.get("publicOfferPriceGated"):
            rows.append(fact("Seller price access", "Cart or quote required", page["url"], "Public listing price notice", page["checkedAt"],
                             "merchant-conditional-price", "The public listing directs buyers to a cart or a seller quote for the actual price.",
                             displayOnly=True, useForCost=False))
    return [*rows,*delivery]


def merchant_report_rows(report,name,clock,*,collection=False,china_sellers=False,us_sellers=False,catalog_name="",catalog_gtin=""):
    pages=report["websiteScan"]
    sections={section["productId"]:section["items"] for section in report["sections"] if section.get("productId")}
    records={page["url"] for page in pages["pages"] if merchant_url(page["url"],china_sellers=china_sellers,us_sellers=us_sellers,product_name=name) and (stamp:=boundary(page.get("checkedAt")))
             and clock and 0<=(clock-stamp).total_seconds()<=86400}
    prices,observations,origins,identities,examples=[],[],[],[],[]
    requested=product_url(name)
    terms=set(comparable_terms(name))
    for item in pages["products"][:12]:
        fields=[row for row in sections.get(item["id"],[]) if row.get("recordUrl") in records and row.get("recordLocator")]
        identifiers=[row["value"] for row in fields if row.get("field") in ("brand","sku","model","mpn","gtin","gtin8","gtin12","gtin13","gtin14")]
        from open_prices import sku_key
        wanted_gtin = sku_key(catalog_gtin or name)
        gtins = {sku_key(r["value"]) for r in fields if r.get("field") in ("gtin","gtin8","gtin12","gtin13","gtin14")}
        if wanted_gtin and gtins != {wanted_gtin}:
            continue
        brands={row["value"] for row in fields if row.get("field")=="brand"}
        codes={row["value"] for row in fields if row.get("field") in ("model","mpn")}
        exact_url=requested and (product_url(item.get("productUrl"))==requested or not item.get("productUrl") and
            item.get("sku") and name in item.get("pageUrls",[]) and len(pages["products"])==1)
        if us_sellers and not (exact_url or wanted_gtin):
            title=identity(item.get("name"))
            exact_titles={title,*(identity(brand+" "+title) for brand in brands)}
            exact_titles.update(identity(brand+" "+code) for brand in brands for code in codes if any(c.isdigit() for c in code))
            if identity(name) not in exact_titles:continue
        publisher_brand = next(iter(brands)) if len(brands) == 1 else ""
        match = acceptable_model(name,item.get("name",""),identifiers=identifiers,published_brand=publisher_brand,published_codes=codes)
        if not match and catalog_name and publisher_brand and len(codes) == 1:
            match = acceptable_model(catalog_name, item.get("name", ""), published_brand=publisher_brand, published_codes=codes)
        if not exact_url and not wanted_gtin and not match:
            title=item.get("name","")
            title_terms=set(re.findall(r"[^\W_]+",identity(title).replace("whisky","whiskey")))
            observed_terms=title_terms
            if collection:
                text=" ".join(str(row["value"]) for row in fields if row.get("field") in ("description","category"))
                observed_terms=title_terms | set(re.findall(r"[^\W_]+",identity(text).replace("whisky","whiskey")))
                if "vintage" in terms and re.search(r"\b(?:19|20)\d\d\b",title):
                    observed_terms.add("vintage")
            if terms and terms<=observed_terms and (title_terms-terms):
                from manufacturer_releases import ACCESSORY

                if not ACCESSORY.search(title) and not re.search(r"\b(?:empty|sample|glassware|gift card|tasting glasses?|replica)\b",title,re.I):
                    examples.extend({**row,"label":"Comparable listing price","priceRole":"merchant-comparable-ask",
                                     "displayOnly":True,"conditions":row["conditions"]+
                                     " This listing is a specific example within the requested category."}
                                    for row in site_observations(report,item.get("sku") or title,clock))
            continue
        from product_variants import VARIANT_FIELDS

        catalog={}
        offer_page=product_url(item.get("productUrl"))
        linked_identifiers = [r for r in fields if r.get("status") == "sourced" and product_url(r["recordUrl"]) == offer_page
                              and r.get("field") in {"brand", "mpn", "model", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", *VARIANT_FIELDS}]
        local_gtins = {sku_key(r["value"]) for r in linked_identifiers if r["field"].startswith("gtin")}
        local_brands = {r["value"] for r in linked_identifiers if r["field"] == "brand"}
        local_codes = {r["value"] for r in linked_identifiers if r["field"] in {"mpn", "model"}}
        if len(local_gtins) == 1 and "" not in local_gtins:
            catalog["gtin"] = next(iter(local_gtins))
        if len(local_brands) == len(local_codes) == 1:
            catalog.update(brand=next(iter(local_brands)), mpn=next(iter(local_codes)))
        for field in VARIANT_FIELDS:
            values = {r["value"] for r in linked_identifiers if r["field"] == field}
            if len(values) == 1:
                catalog[field] = next(iter(values))
        if catalog:
            catalog["catalogIdentityEvidence"] = [{k:r[k] for k in ("field", "value", "recordUrl", "recordLocator", "checkedAt") if k in r}
                                                   for r in linked_identifiers]
        packaged = [{**row, "variant": item["name"], "sourceName": merchant_host(row["recordUrl"]),
                     "priceRole": "merchant-packaged-weight", "displayOnly": True, "useForCost": False}
                    for row in fields if (row.get("field") == "packagedWeight" and row.get("status") == "sourced"
                    and product_url(row["recordUrl"]) == offer_page and type(row.get("quantity")) is int and row["quantity"] == 1
                    and (not row.get("sku") or row["sku"] == item.get("sku")) and amount_key(row.get("packagedWeightLb")))]
        weights = {amount_key(row["packagedWeightLb"]) for row in packaged}
        weight_record = packaged[0] if len(weights) == 1 else None
        if len(weights) > 1:
            observations.extend({**row, "status": "unverified", "conditions": row["conditions"] +
                                 " The publisher lists conflicting weights for this package."} for row in packaged)
        elif weight_record:
            observations.append(weight_record)
        for row in site_observations(report,item.get("sku") or item["name"],clock):
            weight = ({"packagedWeightLb": weight_record["packagedWeightLb"], "packagedWeightRecord": weight_record}
                      if weight_record and row["recordUrl"] == weight_record["recordUrl"] else {})
            prices.append({**row, **catalog, **weight})
        exact_title=identity(name) in {identity(item["name"]),*(identity(brand+" "+item["name"]) for brand in brands),
                                      *(identity(brand+" "+code) for brand in brands for code in codes)}
        if exact_url or wanted_gtin or exact_title:
            for origin in fields:
                if (origin.get("field")=="countryOfOrigin" and origin.get("status")=="sourced" and origin.get("value")
                        and product_url(origin["recordUrl"])==offer_page):
                    origins.append(fact(
                        "Merchant-declared manufacturing origin",str(origin["value"]),origin["recordUrl"],
                        origin["recordLocator"],origin["checkedAt"],"merchant-declared-origin",
                        "Declared for the exact matched product record. The shipment's origin is subject to customs determination.",
                        variant=item["name"],sku=item.get("sku"),matchedProduct=name,displayOnly=True))
        if not collection and (exact_url or wanted_gtin or match):
            for declaration in fields:
                if (declaration.get("field") == "usImportTariffCode" and declaration.get("status") == "sourced"
                        and product_url(declaration["recordUrl"]) == offer_page
                        and re.fullmatch(r"\d{4}(?:\.\d{2}){2,3}|\d{8}|\d{10}", declaration.get("value", ""))):
                    origins.append(fact("Merchant’s US tariff classification", declaration["value"], declaration["recordUrl"],
                                        declaration["recordLocator"], declaration["checkedAt"], "merchant-us-tariff-code",
                                        "Published for this exact item. It is a classification lead for the official US tariff lookup.",
                                        variant=item["name"], sku=item.get("sku"), country="US", matchedProduct=name,
                                        unit="US tariff code", displayOnly=True, useForCost=False))
        observations.extend({**row,"displayOnly":True,"useForCost":False} for row in fields
                            if row.get("status") in ("sourced","unverified") and row.get("priceRole") in (
                                "merchant-buyer-shipping","merchant-reported-sold-units") and
                            (product_url(row["recordUrl"])==offer_page or not offer_page and item.get("sku") and len(pages["products"])==1))
        for key in ("sku","model","mpn","brand"):
            identifiers=[row for row in fields if row.get("field")==key]
            if len({row["value"] for row in identifiers})!=1:continue
            row=identifiers[0]
            identities.append(fact("Merchant product identification · "+key,str(row["value"]),row["recordUrl"],row["recordLocator"],row["checkedAt"],
                                   "merchant-product-identity","The opened product record publishes this identifier. Stock and pricing require separate offer fields.",
                                   variant=item["name"],sku=item.get("sku")))
            break
    return prices[:3]+observations[:6]+origins+identities[:3]+examples[:2]


def us_source_offers(records,markets=None):
    """Retain exact active US offers solely as source-market retail references."""
    result=[]
    for offer in records:
        if (offer.get("priceRole")!="merchant-retail-ask" or offer.get("status")!="sourced" or offer.get("currency")!="USD" or
            offer.get("availabilityStatus")!="reported-available" or not offer.get("recordUrl") or not offer.get("recordLocator")):
            continue
        country,locator=(markets or {}).get(offer["recordUrl"],(offer.get("country"),offer.get("marketRecordLocator")))
        if country and country!="US":continue
        if not locator:
            # Tie the domestic destination to the exact offer in the publisher's structured record.
            prefix=offer["recordLocator"].rpartition(".")[0]
            match=next((row for row in records if row.get("priceRole")=="merchant-buyer-shipping" and row.get("status")=="sourced" and
                        row.get("country")=="US" and all(row.get(k)==offer.get(k) for k in ("recordUrl","sku")) and
                        row.get("variant") in (offer["variant"],offer.get("sku")) and
                        prefix and row.get("recordLocator","").startswith(prefix+".")),None)
            if not match:continue
            country,locator="US",match["recordLocator"]
        if country!="US":continue
        result.append({**offer,"label":"US retail asking price","priceRole":"us-source-retail-ask","country":"US",
                       "market":"US retail","marketRecordUrl":offer.get("marketRecordUrl",offer["recordUrl"]),"marketRecordLocator":locator,
                       "displayOnly":True,"useForCost":False,
                       "conditions":offer["conditions"]+" US retail reference only. Wholesale terms, manufacturing origin, export delivery and Chinese resale require separate evidence."})
    return result


def scope_destination_retail(dossier, subject, direction):
    """Keep US retail comparisons distinct from a China acquisition and its costs."""
    if direction != "CN_US":
        return
    from domestic_checkout_records import CHECKOUT_DELIVERED, LIVE_MODE, PRODUCTS, checkout_product
    from open_prices import sku_key

    name = subject_name(subject)
    selected = subject if isinstance(subject, dict) else {}
    known = PRODUCTS.get(checkout_product(subject), {})
    wanted_gtin = sku_key(selected.get("gtin") or known.get("gtin") or name)
    wanted_model = identity(selected.get("mpn") or known.get("mpn"))
    wanted_brand = identity(selected.get("brand") or known.get("brand"))
    retail_modes = {LIVE_MODE, "reviewed-us-retail-quote", "public-us-product-catalog"}
    roles = {"merchant-retail-ask", "merchant-comparable-ask", "merchant-buyer-shipping", CHECKOUT_DELIVERED}
    selected_link = product_url(selected.get("productUrl") or name)
    variants = {identity(row.get("variant")) for row in dossier.get("observations", [])
                if row.get("priceRole") == "merchant-retail-ask" and row.get("variant") and not row.get("crossBorderOffer")}
    for field in ("observations", "facts"):
        for row in dossier.get(field, []):
            if (row.get("priceRole") not in roles or row.get("crossBorderOffer")
                    or row.get("shipsFromCountry") == "CN" or row.get("currency") != "USD"):
                continue
            country = str(row.get("country") or "").upper()
            if country and country not in {"US", "USA", "UNITED STATES"}:
                continue
            domestic = country or row.get("evidenceMode") in retail_modes
            row["evidenceScope"] = "destination-retail" if domestic else "retail-market-unconfirmed"
            variant = str(row.get("variant") or "")
            same_id = (wanted_gtin and wanted_gtin == sku_key(row.get("gtin")) or
                       wanted_brand and wanted_model and (wanted_brand, wanted_model) ==
                       (identity(row.get("brand")), identity(row.get("mpn"))))
            if not same_id and selected_link:
                same_id = selected_link == product_url(row.get("offerRecordUrl") or row.get("recordUrl"))
            branded = identity(row.get("brand"))
            match = bool(variant and acceptable_model(
                name, variant, published_brand=branded, published_codes=[str(row.get("mpn") or "")]
            ))
            brand_named = bool(branded and set(branded.split()) <= set(identity(name).split()))
            if ((row.get("evidenceMode") in retail_modes or len(variants) > 1) and not (brand_named or MODEL_CODE.search(name))
                    or branded and not brand_named and identity(name) == identity(variant)):
                # A storefront may publish just the category as its product title.
                # Neither its private GTIN nor the store's name selects a brand for the user.
                match = False
            row["comparisonOnly"] = bool(row.get("comparisonOnly") or row.get("priceRole") == "merchant-comparable-ask"
                                         or not (same_id or match))


def destination_observations(records,direction):
    if direction!="US_CN":
        return records
    result=[]
    for row in records:
        role=row["priceRole"]
        if role in {"merchant-retail-ask","merchant-comparable-ask"}:
            if row.get("currency")!="CNY" or row.get("country") not in (None,"CN"):
                continue
            if row.get("country")!="CN" or not row.get("marketRecordLocator"):
                prefix=(row.get("recordLocator") or "").rpartition(".")[0]
                match=next((r for r in records if r.get("priceRole")=="merchant-buyer-shipping" and r.get("country")=="CN"
                            and r.get("status")=="sourced" and prefix and (r.get("recordLocator") or "").startswith(prefix+".")
                            and all(r.get(k)==row.get(k) for k in ("recordUrl","sku")) and r.get("variant") in (row["variant"],row.get("sku"))),None)
                if not match:
                    continue
                row={**row,"country":"CN","marketRecordLocator":match["recordLocator"],"marketRecordUrl":row["recordUrl"]}
        elif role in {"merchant-buyer-shipping","merchant-reported-sold-units"} and row.get("country")!="CN":
            continue
        result.append(row)
    return result


def ebay_host(url):
    try:host=urlsplit(url).hostname or ""
    except ValueError:return False
    return bool(re.fullmatch(r"(?:[\w-]+\.)*ebay\.(?:[a-z]{2,3}\.)?[a-z]{2,3}",host))


def ebay_references(product):
    from ebay_listings import item_link
    from marketplace import SELLER_GUIDE

    name=subject_name(product)
    query={"_nkw":name} if catalog_phrase(name) else {}
    exact=next((url for url in (product.get("productUrl"), product.get("recordUrl")) if item_link(url)),None)
    pages=(
        ("ebay_active_item","eBay active listings",exact or EBAY+("?"+urlencode(query) if query else ""),
         "Capture the exact listing ID, condition, variant, pack, asking price, listing sold count and buyer delivery ZIP."),
        ("ebay_completed_items","eBay completed and sold listings",EBAY+"?"+urlencode({**query,"LH_Sold":"1","LH_Complete":"1"}),
         "Use matching completed sales with sale dates and final prices. A crossed-out price can hide an accepted offer."),
        ("us_sold","eBay Product Research",SELLER_GUIDE,
         "Attach a dated export you are authorized to share, with product, buyer market, completed-sale period and units."),
    )
    return [{"id":key,"topic":"Selling prices and sales evidence","topicKey":"selling-price","sourceName":title,
             "url":url,"status":"Manual check","reason":reason,"checks":[],"access":"Open on eBay"}
            for key,title,url,reason in pages]


def browse_offers(name):
    from ebay_auto import collect, evidence_rows

    batch=collect([("",name,name)])
    rows=[]
    matches=[record for record in batch["records"] if acceptable_model(name,record["product"])]
    for record in matches[:3]:
        for row in evidence_rows(record,False):
            rows.append({**row,"priceRole":"ebay-browse-observation","displayOnly":True,"useForCost":False})
    return rows,batch["attempts"]


def checked(publisher,url,status,reason):
    return {"sourceName":publisher,"url":url,"status":status,"reason":str(reason)[:350],"checkedAt":now()}


def specialist_sources():
    import county_sales
    import iowa_sales
    import municipal_sales
    import open_prices
    import pololu_shipping

    return (
        (county_sales.PUBLISHER,county_sales.SALES,county_sales.eligible,county_sales.observations),
        (iowa_sales.SOURCE,iowa_sales.CATALOG,iowa_sales.eligible,iowa_sales.observations),
        (municipal_sales.SOURCE,municipal_sales.CATALOG,municipal_sales.eligible,municipal_sales.observations),
        ("Open Food Facts Open Prices",open_prices.API+"/prices",open_prices.eligible,open_prices.observations),
        ("Pololu",pololu_shipping.ORDERING,pololu_shipping.eligible,pololu_shipping.observations),
    )


def distinct_auction_facts(rows):
    from ux_auction_export import EXPORT, HAMMER, REFERENCE

    def keys(row):
        return {(row[field], row.get("observationDate"), amount_key(row.get("amount")))
                for field in ("recordUrl", "listingUrl", "marketRecordUrl") if row.get(field) and row[field] != EXPORT}

    confirmed = {key for row in rows if row.get("priceRole") == HAMMER for key in keys(row)}
    seen = set()
    distinct = []
    for row in rows:
        role = row.get("priceRole")
        if role in {HAMMER, REFERENCE}:
            records = keys(row)
            if seen.intersection(records) or role == REFERENCE and confirmed.intersection(records):
                continue
            seen.update(records)
        distinct.append(row)
    return distinct


def product_evidence(previous,subject,direction,quantity=None,as_of=None,marketplace=None,refresh=False,*,order_text="",pango_result=None,
                     competitor=False, live_transactions_only=False, prefer_aliexpress=False):
    """Check current records and preserve each claim's role and exact opened source."""
    previous=previous or {}
    name=subject_name(subject).strip()
    stamp=as_of or now()
    dossier={"subject":name,"checkedAt":stamp,"observations":[],"facts":[],"attempts":[],"summary":[],"nextStep":""}
    if not name or direction not in ("CN_US","US_CN") or previous.get("direction") not in (None,direction):
        previous={}
        if not name or direction not in ("CN_US","US_CN"):return dossier
    clock=boundary(stamp)
    if not clock:return dossier
    if prefer_aliexpress:
        import aliexpress_offers
        dossier["aliexpress"] = {"marketplace":"AliExpress", "searchUrl":aliexpress_offers.search_url(subject,direction),
                                 "candidates":[], "records":[], "attempts":[], "checkedAt":stamp}
    if not refresh:
        if previous.get("websiteScan",{}).get("pages"):
            historic=site_observations(previous,name,clock)+[row for row in merchant_report_rows(previous,name,clock)
                            if row["priceRole"] in ("merchant-buyer-shipping","merchant-reported-sold-units","merchant-declared-origin")]
            for row in destination_observations(historic,direction):
                dossier["observations" if row["priceRole"]=="merchant-retail-ask" else "facts"].append(row)
    ebay=direction=="CN_US" and identity(marketplace) in {"ebay","ebay.com","ebay us"}
    phone=mate_subject(name)
    dossier["nextStep"]=("Specify storage, color and new or used condition. " if phone else "")+(
        "Match a dated supplier quote for your quantity with an eBay Product Research export showing actual sold prices, accepted offers, sale dates, condition, shipping and buyer market."
        if ebay else "Match a dated supplier quote for your quantity with completed destination sales for the same variant and condition.")
    if os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"} or abs((clock-datetime.now(timezone.utc)).total_seconds())>300:
        return dossier

    from checkout_merchants import eligible as checkout_eligible, lookup_public_merchant_offer, publisher_host
    from county_sales import observations as county_observations
    from beelle_offers import eligible_beelle_subject, lookup_beelle_offer
    from delivered_offers import BEFORE_DUTIES, DELIVERED, bind_delivery
    from auction_sale_sources import METHODOLOGY, discover_auction_sales, eligible_auction_subject, lookup_auction_sales
    from completed_sale_records import COMPARABLE_BADGE, COMPARISON, reviewed_comparable_badge, reviewed_completed_sales, saved_sale_reference
    from equipment_seller_catalog import eligible_equipment_sellers, lookup_equipment_sellers
    from duty_paid_merchants import eligible as duty_paid_eligible, lookup_duty_paid_offer
    from photo_market_refs import CANDIDATE, observations as photo_observations, scope as photo_scope
    from reviewed_offer_records import reviewed_import_offers
    from mana_pool_sales import lookup_mana_pool_sales, subject_scope as card_scope
    from pango_sales import lookup_pango_sales
    from cameraworth_sales import eligible as camera_archive, lookup_cameraworth_sales
    from tool_resale_records import reviewed_tool_records
    from ux_auction_export import eligible as auction_export, lookup_ux_auction_sales

    def checkout_records(candidate, *, discovered=False, lookup=lookup_public_merchant_offer):
        offer = lookup(candidate, direction, as_of=stamp, order_text=order_text) or {}
        records = offer.get("rows", [])
        attempts = offer.get("attempts", [])
        if discovered and not any(row.get("priceRole") == "merchant-retail-ask" and
                (identity(row.get("sku")) == identity(name) or acceptable_model(name, row["variant"])) for row in records):
            return [], attempts
        delivery = bind_delivery(records, direction)
        prices = [{**row, "crossBorderOffer": True, "displayOnly": True, "useForCost": False}
                  for row in records if row.get("priceRole") == "merchant-retail-ask"]
        policies = [row for row in records if row.get("priceRole") == "alternate-seller-delivery-policy"]
        return [*prices, *policies, *delivery], attempts

    def merchant_task(url):
        def read():
            if checkout_eligible(url, direction):
                return checkout_records(url, discovered=True)
            if duty_paid_eligible(url, direction):
                return checkout_records(url, discovered=True, lookup=lookup_duty_paid_offer)
            options = {"catalog_name": catalog_name} if catalog_name else {}
            return destination_observations(merchant_record(url, name, direction, **options), direction), []

        return urlsplit(url).hostname, url, "merchant", read

    specialists=[(label,url,reader) for label,url,eligible,reader in specialist_sources() if direction=="CN_US" and eligible(name)]
    county_product = any(reader is county_observations for _, _, reader in specialists)
    if live_transactions_only and pango_result is None and direction == "CN_US" and not county_product and not phone and not photo_scope(subject):
        from tradelane_identity import possible_book_title
        if marketplace in (None, "PangoBooks") and possible_book_title(name):
            pango_result = lookup_pango_sales(subject, direction, as_of=stamp)

    def specialist_read(reader):
        options = {"deadline":request_deadline - 0.75} if reader is county_observations else {}
        return reader(name, direction, as_of=stamp, **options), []

    specialist_tasks = [(label,url,"merchant",lambda r=reader:specialist_read(r)) for label,url,reader in specialists]
    tasks = []
    photo = photo_scope(subject)
    completed_rows = []
    catalog_name, catalog_search = "", {}
    if direction == "CN_US" and not photo:
        completed = reviewed_completed_sales(subject, direction, as_of=stamp, marketplace=marketplace)
        completed_rows = [row for row in completed["rows"] if row["priceRole"] == "marketplace-completed-sale"]
        codes = {(row.get("brand"), row.get("mpn")) for row in completed_rows}
        if len(codes) == 1:
            brand, code = next(iter(codes))
            if brand and code and re.fullmatch(r"[\w -]{2,40}", brand) and re.fullmatch(r"[\w-]{3,30}", code):
                catalog_name = f"{brand} {code}"
                catalog_search = {"catalog_id": f'"{brand}" "{code}"'}
        if live_transactions_only:
            # Reviewed eBay item URLs can subsequently display a live/out-of-stock
            # offer and cumulative sold badge. Neither proves the dated sale amount.
            # Keep exact saved listings as discovery leads. A reviewed transaction
            # for another bundle can be shown as explicitly different context.
            dossier["attempts"].extend(saved_sale_reference(row) for row in completed["rows"])
            dossier["facts"].extend({**row, "comparisonOnly":True} for row in completed["rows"] if row["priceRole"] == COMPARISON)
            dossier["facts"].extend(badge for row in completed["rows"] if (badge := reviewed_comparable_badge(row,clock)))
            completed_rows = []
        else:
            dossier["facts"].extend(completed["rows"])
            dossier["attempts"].extend(completed["attempts"])
        reviewed = reviewed_import_offers(subject, direction, as_of=stamp, order_text=order_text)
        if live_transactions_only:
            # Keep saved offers as discovery leads while independent, current seller
            # and carrier adapters establish the price for the actual destination.
            reviewed = {"rows":[], "attempts":[checked(row.get("sourceName","Seller"),row["recordUrl"],"saved quote",
                        f"Earlier supplier quote checked {row['checkedAt']}; its delivery and price need a new check.")
                        for row in reviewed["rows"] if row.get("priceRole") == "merchant-retail-ask"]}
        dossier["observations"].extend(row for row in reviewed["rows"] if row["priceRole"] == "merchant-retail-ask")
        dossier["facts"].extend(row for row in reviewed["rows"] if row["priceRole"] != "merchant-retail-ask")
        dossier["attempts"].extend(reviewed["attempts"])
        equipment = reviewed_tool_records(subject, direction, as_of=stamp, order_text=order_text)
        if live_transactions_only:
            equipment = {"rows":[], "attempts":[checked(row.get("sourceName","Seller"),row["recordUrl"],"saved record",
                         f"Saved price reference checked {row['checkedAt']}; excluded from a current delivered-profit calculation.")
                         for row in equipment["rows"] if row.get("priceRole") in ("merchant-retail-ask","auction-archive-hammer")]}
        dossier["observations"].extend(row for row in equipment["rows"] if row["priceRole"] == "merchant-retail-ask")
        dossier["facts"].extend(row for row in equipment["rows"] if row["priceRole"] != "merchant-retail-ask")
        dossier["attempts"].extend(equipment["attempts"])
        if eligible_equipment_sellers(subject, direction):
            options = lookup_equipment_sellers(subject, direction, as_of=stamp, order_text=order_text)
            for row in options["rows"]:
                dossier["observations" if row["priceRole"] in {"merchant-retail-ask", "merchant-comparable-ask"} else "facts"].append(row)
            dossier["attempts"].extend(options["attempts"])
        duty_subject = next((url for url in original_product_urls(previous, name) if duty_paid_eligible(url, direction)), name)
        if duty_paid_eligible(duty_subject, direction):
            tasks.insert(0, ("China-direct seller catalogs",None,"merchant",
                             lambda:checkout_records(duty_subject, lookup=lookup_duty_paid_offer)))
    if photo:
        tasks.insert(0, ("Photo candidate catalog and comparable listings",None,"facts",
                         lambda:photo_observations(subject,direction,discover,stamp)))
    from oshpark_shipping import PRODUCT as OSHPARK_PROJECT, eligible as oshpark_eligible, observations as oshpark_observations

    if oshpark_eligible(name, direction):
        tasks.insert(0, ("OSH Park fabrication and shipping", OSHPARK_PROJECT, "merchant",
                         lambda: oshpark_observations(name, direction, as_of=stamp)))
    term = sales_search_identity(subject)
    if not photo and not completed_rows:
        for label, eligible, lookup in (("Public tools and equipment sale records", auction_export, lookup_ux_auction_sales),
                                        ("CameraWorth electronics sale records", camera_archive, lookup_cameraworth_sales)):
            if eligible(subject, direction):
                def equipment_sales(reader=lookup):
                    outcome = reader(subject, direction, as_of=stamp)
                    return outcome["rows"], outcome["attempts"]

                tasks.insert(0, (label,None,"facts",equipment_sales))
    direct_auction = eligible_auction_subject(name, direction)
    if direct_auction or (direction == "CN_US" and term and not photo and not county_product
                          and (not completed_rows or refresh) and not comparable_terms(name)):
        def archive_sales():
            reader = lookup_auction_sales if direct_auction else discover_auction_sales
            outcome = reader(name, direction, as_of=stamp) or {}
            return outcome.get("rows", []), outcome.get("attempts", [])

        tasks.insert(0, ("U.S. completed auction archive", METHODOLOGY, "facts", archive_sales))
    if direction == "CN_US" and not photo and not phone and not county_product and not completed_rows:
        def card_sales():
            outcome = lookup_mana_pool_sales(subject, direction, as_of=stamp)
            return outcome["rows"], outcome["attempts"]

        def book_sales():
            outcome = pango_result if pango_result is not None else lookup_pango_sales(subject, direction, as_of=stamp)
            return outcome["rows"], outcome["attempts"]

        card = card_scope(subject, direction)
        if marketplace in (None, "eBay", "Mana Pool") and card:
            tasks.insert(0, ("Mana Pool trading card sales",None,"facts",card_sales))
        if marketplace in (None, "eBay", "PangoBooks") and not (card and card["explicit"]):
            if live_transactions_only and pango_result is not None:
                dossier["facts"].extend(pango_result["rows"])
                dossier["attempts"].extend(pango_result["attempts"])
            else:
                tasks.insert(0, ("PangoBooks completed book sales",None,"facts",book_sales))
    checkout_subject = next((candidate for candidate in original_product_urls(previous, name)
                             if checkout_eligible(candidate, direction)), name)
    checkout_host = publisher_host(checkout_subject, direction)
    if checkout_host:
        tasks.insert(0, ("Published seller delivery", None, "merchant", lambda: checkout_records(checkout_subject)))
    beelle = eligible_beelle_subject(name, direction)
    seller_hosts = {checkout_host} if checkout_host else set()
    if beelle:
        def beelle_offer():
            offer = lookup_beelle_offer(name, direction, as_of=stamp, order_text=order_text, refresh=refresh) or {}
            return offer.get("rows", []), offer.get("attempts", [])

        seller_hosts.add("shop.beelle.cn")
        tasks.insert(0, ("BEELLE product and shipping terms", None, "merchant", beelle_offer))
    import hardware_supply
    hardware=hardware_supply.eligible(name)
    if hardware:
        tasks.append(("Hardware Supply",hardware_supply.LISTING,"merchant",lambda:hardware_supply.observations(name,direction)))
        from alternate_sellers import KT_ITEM, NL_ITEM, kitchen_time, meesterslijpers
        tasks.extend([("KitchenTime",KT_ITEM,"facts",lambda:kitchen_time(name,direction)),
                      ("Meesterslijpers",NL_ITEM,"facts",lambda:meesterslijpers(name,direction))])
    if phone:
        for label,url,reader in (("Huawei China purchase guide",HUAWEI_GUIDE,launch_prices),("Giztop",GIZTOP,giztop_stock)):
            tasks.append((label,url,"facts",lambda u=url,r=reader:(r(name,fixed_record(u,deadline),now()),[])))
    known_links=[qualified for url in original_product_urls(previous,name) if (qualified:=merchant_url(url))]
    links=known_links
    adafruit=ADAFRUIT_ID.fullmatch(name)
    if adafruit:links=["https://www.adafruit.com/product/"+adafruit[1]]
    if phone and size_set(name)<={"12GB","512GB"}:
        tasks.append(("XTECHZ+ Singapore",XTECHZ,"observations",lambda:read_xtechz(name,deadline)))
    market_tasks = []
    case_search = phone_case_search(name) if direction == "CN_US" and not photo else None
    retail_name, retail_term = name, term
    if case_search:
        retail_name, note = case_search
        retail_term = retail_name
        dossier["summary"].append(note)
    if prefer_aliexpress:
        search_url = dossier["aliexpress"]["searchUrl"]
        market_tasks.append(("AliExpress",search_url,"aliexpress",lambda:(
            aliexpress_offers.lookup(subject,direction,as_of=stamp,order_text=order_text,refresh=refresh),[])))
        if direction == "CN_US" and retail_term and not photo:
            import shop_import_catalog

            market_tasks.append(("Shop catalog · China sellers",shop_import_catalog.GUIDE,"merchant",
                                 lambda:shop_import_catalog.lookup(retail_name,retail_term,request_deadline)))
    if live_transactions_only and direction == "CN_US" and not photo:
        from china_wholesale import ORIGIN as CHINA_WHOLESALE, makeup_wipes, request_count

        if request_count(name) is not None:
            market_tasks.append(("Chinagoods wholesale catalog", CHINA_WHOLESALE, "facts",
                                 lambda:makeup_wipes(name, request_deadline)))
    if term and not photo:
        primary_hosts=tuple(urlsplit(url).hostname for url in [*(url for _,url,_ in specialists),*links, *([hardware_supply.LISTING] if hardware else [])])
        primary_hosts=(*primary_hosts, *sorted(seller_hosts))
        market_tasks.append(("Public product-page discovery",None,"merchant",lambda:public_merchants(primary_hosts)))
        if direction=="CN_US" and isinstance(subject,dict):
            market_tasks.append(("Mainland China seller search",None,"facts",lambda:china_merchants()))
        if direction=="US_CN":
            market_tasks.append(("US retail source-market search",None,"facts",lambda:us_merchants()))
        from woo_products import observations as woo_observations, stores as woo_stores
        buyer_market="US" if direction=="CN_US" else "CN"
        for origin in [origin for origin,market in woo_stores().items() if market==buyer_market][:2]:
            tasks.append(("WooCommerce · "+urlsplit(origin).hostname,origin,"merchant",lambda host=origin:(woo_observations(host,name,buyer_market,query=term.replace('"',"")),[])))
    if term and direction=="CN_US" and isinstance(subject,dict):
        from marketplace_directory import MIC_DISCOVERY, supplier_links

        dossier["supplierLinks"]=[]
        tasks.append(("Made-in-China supplier discovery",MIC_DISCOVERY,"supplierLinks",lambda:(supplier_links(term,discover,refresh=refresh),[])))
    scanned=previous.get("websiteScan") or {}
    scanned_urls={product_url(page.get("url")) for page in scanned.get("pages",[])
                  if (checked_at:=boundary(page.get("checkedAt"))) and 0<=(clock-checked_at).total_seconds()<=86400}
    tasks.extend(merchant_task(url) for url in links[:2] if urlsplit(url).hostname not in seller_hosts
                 and (refresh or product_url(url) not in scanned_urls))
    from ebay_auto import configured as browse_configured
    if direction=="CN_US" and not photo and browse_configured() and merchant_search_identity(name):
        tasks.append(("eBay Browse listings",EBAY,"facts",lambda:browse_offers(name)))
    def probe(task):
        label,url,key,read=task
        try:
            rows,details=read()
            if key=="aliexpress":
                return key,rows,rows["attempts"]
            if label == "China-direct seller catalogs" and not (rows or details):
                return key, rows, details
            if key=="supplierLinks":
                reason=f"Public search returned {len(rows)} candidate listing links. Product terms require an authorized quote."
                return key,rows,[checked(label,url,"discovery-only",reason),*details]
            if any(row.get("priceRole")=="county-reported-sold-units" and row.get("salesEvidenceMode")=="saved-publisher-record" for row in rows):
                reason="The live county sales check could not be completed. The report shows the last verified monthly sales records."
                if any(row.get("priceRole")=="county-retail-ask" for row in rows):
                    reason+=" The county's retail asking price was verified separately."
                return key,rows,[checked(label,url,"unavailable",reason),*details]
            if not rows and url is None and details and all(item["status"] in ("unavailable","blocked") for item in details):
                return key,rows,[checked(label,None,"unavailable","The discovered public product records could not be opened."),*details]
            if gate := next((row for row in rows if row.get("priceRole") == "merchant-conditional-price"), None):
                if not any(row.get("priceRole") == "merchant-retail-ask" for row in rows):
                    return key,rows,[checked(label,gate["recordUrl"],"opened-no-match",gate["conditions"]),*details]
            reason="Verified the cited product-specific fields." if rows else (
                "No matching active offer with listing-level evidence was verified." if label.startswith("eBay") else
                "No exact dated sale or usable offer was verified from the public search results." if url is None else
                "The opened record did not establish the required fields for this product and variant.")
            return key,rows,[checked(label,url,"confirmed" if rows else "opened-no-match",reason),*details]
        except WEB_ERRORS as exc:
            status=exc.status if isinstance(exc,SourceHTTPError) else 403 if re.search(r"\bHTTP 403\b",str(exc),re.I) else None
            if status==403:
                return key,[],[{**checked(label,url,"blocked","This publisher refused access (HTTP 403). Other public publishers remain eligible."),"httpStatus":403}]
            return key,[],[checked(label,url,"unavailable",str(exc))]

    def coverage_found(rows, coverage, min_seller_hosts, seller_roles):
        observed = {row.get("priceRole") for row in rows if row.get("status") == "sourced" or
                    row.get("priceRole") == DELIVERED and row.get("status") == "calculated"}
        sellers = {merchant_host(row["recordUrl"]) for row in rows if row.get("priceRole") in seller_roles
                   and (row.get("status") == "sourced" or row.get("priceRole") == DELIVERED
                        and row.get("status") == "calculated") and row.get("recordUrl")}
        return len(sellers) >= min_seller_hosts and all(observed & alternatives for alternatives in coverage)

    def refused_access(item):
        return item["status"]=="blocked" or (item["status"]=="unavailable" and
                re.search(r"\bHTTP (?:401|429|451)\b|robots|crawl policy|challenge", item.get("reason",""),re.I))

    def read_independent(urls, task, coverage, min_seller_hosts, seller_roles, prior_rows):
        remaining = dict(enumerate(list(dict.fromkeys(urls))[:6]))
        blocked, pending, findings = set(), {}, {}
        observations = list(prior_rows)
        pool = ThreadPoolExecutor(max_workers=2)
        try:
            while remaining or pending:
                busy = {merchant_host(url) for _, url in pending.values()}
                for index, url in list(remaining.items()):
                    if len(pending) == 2 or time.monotonic() >= deadline:
                        break
                    host = merchant_host(url)
                    if host in blocked:
                        remaining.pop(index)
                    elif host not in busy:
                        pending[pool.submit(probe, task(url))] = (index, url)
                        busy.add(host)
                        remaining.pop(index)
                if not pending:
                    break
                done, _ = wait(pending, timeout=max(0, deadline - time.monotonic()), return_when=FIRST_COMPLETED)
                if not done:
                    for index, url in pending.values():
                        findings[index] = [], [checked(merchant_host(url), url, "unavailable",
                                                       "The publisher did not finish within this product lookup.")]
                    break
                for job in done:
                    index, url = pending.pop(job)
                    _, rows, details = job.result()
                    findings[index] = rows, details
                    observations.extend(rows)
                    if any(refused_access(item) for item in details):
                        blocked.add(merchant_host(url))
                if coverage_found(observations, coverage, min_seller_hosts, seller_roles):
                    break
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        ordered = [findings[index] for index in sorted(findings)]
        return [row for rows, _ in ordered for row in rows], [detail for _, details in ordered for detail in details]

    def search_merchants(market,task,coverage,*,excluded=(),min_seller_hosts=0,
                         seller_roles=("merchant-retail-ask",),prior_rows=(),enrich_identity=False,**options):
        # A qualified search can miss a named product entirely. Widen the candidate pool
        # with its catalog identity alone, retaining all first-round failures for the report.
        seen={merchant_host("https://"+host) for host in excluded}
        searched=set()
        observations,attempts=[],[]
        for plain in (False,True):
            if time.monotonic() >= deadline:
                break
            if plain and enrich_identity:
                exact_rows, exact_attempts = catalog_followup([*prior_rows, *observations], attempts, name, market, clock, deadline)
                observations.extend(exact_rows)
                attempts.extend(exact_attempts)
                seen.update(merchant_host(row["recordUrl"]) for row in exact_rows if row.get("recordUrl") and row.get("priceRole") in seller_roles)
                seen.update(merchant_host(item["url"]) for item in exact_attempts if item.get("url") and refused_access(item))
                if coverage_found([*prior_rows,*observations], coverage, min_seller_hosts, seller_roles):
                    break
            label="Product-name search" if plain else "Marketplace product search"
            def record_failure(exc):
                attempts.append(checked(label,None,"unavailable",exc))
            try:
                # Leave time to open product records even when one search provider stalls.
                time_left = max(0, deadline - time.monotonic())
                search_deadline = deadline - min(2.5, time_left / 2)
                urls=discover_exact(subject,market,excluded_hosts=tuple(sorted(seen)),sales=True,
                                    on_failure=record_failure,deadline=search_deadline,**options,
                                    **({"plain_fallback":True} if plain else catalog_search))
            except WEB_ERRORS as exc:
                record_failure(exc)
                continue
            fresh=[url for url in urls if url not in searched and not ebay_host(url) and merchant_host(url) not in seen]
            rows,details=read_independent(fresh,task,coverage,min_seller_hosts,seller_roles,[*prior_rows,*observations])
            attempts.extend(details)
            observations.extend(rows)
            if coverage_found([*prior_rows,*observations], coverage, min_seller_hosts, seller_roles):
                break
            searched.update(item["url"] for item in details if item.get("url"))
            seen.update(merchant_host(item["url"]) for item in details if item.get("url") and refused_access(item))
            seen.update(merchant_host(row["recordUrl"]) for row in rows if row.get("recordUrl") and
                        row.get("priceRole") in seller_roles and row.get("status") in ("sourced","calculated"))
        return observations,attempts

    def public_merchants(primary_hosts):
        coverage = ({"merchant-retail-ask"}, {"merchant-buyer-shipping"}, {"merchant-reported-sold-units"})
        options = {"competitor":True} if competitor else {}
        return search_merchants(direction, merchant_task, coverage, excluded=primary_hosts, min_seller_hosts=2, enrich_identity=True, **options)

    def us_merchants():
        import pololu_shipping

        attempts,primary=[],[]
        if pololu_shipping.eligible(name):
            url=pololu_shipping.ORDERING
            _,primary,attempts=probe(("Pololu US retail",url,"facts",lambda:(
                us_source_offers(pololu_shipping.us_retail(name,as_of=stamp,source_only=True)),[])))
        def task(url):
            return urlsplit(url).hostname,url,"facts",lambda:(merchant_record(url,name,"US_CN",us_sellers=True),[])
        rows,details=search_merchants("CN_US",task,({"us-source-retail-ask"},),us_sellers=True,
                                     min_seller_hosts=2,seller_roles=("us-source-retail-ask",),prior_rows=primary,
                                     excluded=("pololu.com",) if primary else ())
        return [*primary,*rows],[*attempts,*details]

    def china_merchants():
        import china_retail
        from delivered_offers import BEFORE_DUTIES, DELIVERED, FREIGHT, PREPAID

        def offer_rows(url):
            if china_retail.accepts(url):
                records=china_retail.observations(url,subject)
            else:
                options = {"catalog_name": catalog_name} if catalog_name else {}
                records=merchant_record(url,name,"CN_US",china_sellers=True,**options)
            rows=[]
            for record in records:
                role=record.get("priceRole")
                if role in {BEFORE_DUTIES,DELIVERED,FREIGHT,PREPAID}:
                    rows.append(record)
                    continue
                if (role == "merchant-retail-ask" and record.get("status") == "sourced" and
                        record.get("crossBorderOffer") and record.get("shipsFromCountry") == "CN"):
                    rows.append({**record, "displayOnly":True, "useForCost":False})
                    continue
                if record.get("status")!="sourced" or record.get("currency")!="CNY":
                    continue
                region=record.get("country") or record.get("sellerCountry")
                if role=="merchant-retail-ask":
                    same_offer=any(r.get("priceRole")=="merchant-buyer-shipping" and r.get("status")=="sourced" and
                                   r.get("country")=="CN" and all(r.get(key)==record.get(key) for key in ("recordUrl","sku","variant"))
                                   for r in records)
                    mainland=region=="CN" or (not region and same_offer)
                    if region and region!="CN":
                        continue
                    rows.append({**record,"label":"Mainland China retail asking price" if mainland else "CNY listing · buyer market undisclosed",
                                 "priceRole":"china-seller-ask" if mainland else "china-price-reference",
                                 "country":"CN" if mainland else None,"displayOnly":True,"useForCost":False,
                                 "conditions":record["conditions"]+" Retail listing only. Export availability, freight and manufacturing origin are separate."})
                elif role=="china-domestic-shipping" or role=="merchant-buyer-shipping" and region=="CN":
                    rows.append({**record,"label":"Mainland China domestic delivery","priceRole":"china-domestic-shipping",
                                 "displayOnly":True,"useForCost":False})
            return rows,[]

        def task(url):
            return urlsplit(url).hostname,url,"facts",lambda:offer_rows(url)

        return search_merchants("US_CN",task,({"china-seller-ask"}, {DELIVERED}),
                                excluded=(checkout_host,) if checkout_host else (),china_sellers=True,
                                min_seller_hosts=2,seller_roles=("china-seller-ask","merchant-retail-ask",DELIVERED))

    deadline=time.monotonic()+MERCHANT_LOOKUP_SECONDS
    request_deadline=deadline+PRODUCT_LOOKUP_GRACE_SECONDS
    from domestic_delivery_lookup import discover_checkout, supported_name as delivery_name

    delivery_product = subject
    if case_search:
        delivery_product = {**subject, "name":retail_name} if isinstance(subject, dict) else retail_name
    if not photo and (delivery_subject := delivery_name(delivery_product, direction, quantity, order_text)):
        from tradelane_identity import different_item
        delivery_options = {"reject_variant": lambda variant: different_item(retail_name, variant)}
        tasks.insert(0, ("Live delivered seller comparison", None, "merchant",
                        lambda:discover_checkout(delivery_subject, request_deadline, **delivery_options)))
    # Start the separate source and destination markets even if a specialist source is slow.
    tasks = market_tasks + specialist_tasks + tasks
    if tasks:
        pool = ThreadPoolExecutor(max_workers=4)
        try:
            jobs = [pool.submit(probe, task) for task in tasks]
            done, _ = wait(jobs, timeout=max(0,request_deadline-time.monotonic()))
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        for task, job in zip(tasks, jobs):
            if job not in done:
                label, url, _, _ = task
                dossier["attempts"].append(checked(label, url, "unavailable", "The source did not finish within this product lookup."))
                continue
            key,rows,attempts = job.result()
            if key=="aliexpress":
                if rows:
                    dossier[key] = {**rows,"checkedAt":stamp}
            elif key=="merchant":
                for row in rows:
                    dossier["observations" if row["priceRole"]=="merchant-retail-ask" else "facts"].append(row)
            else:dossier[key].extend(rows)
            dossier["attempts"].extend(attempts)
    if term and not photo and not any(a.get("sourceName") == "Exact catalog-ID search" for a in dossier["attempts"]):
        exact_rows, exact_attempts = catalog_followup(dossier["observations"], dossier["attempts"], name, direction, clock, request_deadline)
        for row in exact_rows:
            dossier["observations" if row["priceRole"] == "merchant-retail-ask" else "facts"].append(row)
        dossier["attempts"].extend(exact_attempts)
    dossier["facts"] = distinct_auction_facts(dossier["facts"])
    from tradelane_identity import filter_product_matches
    filter_product_matches(dossier, name)
    merge_catalog_references(dossier)
    if sale_window := completed_sale_window(order_text, direction, marketplace, clock):
        dossier["facts"] = filter_completed_sales(dossier["facts"], sale_window)
        dossier["facts"] = [row for row in dossier["facts"] if row["priceRole"] != COMPARABLE_BADGE
                            and (row["priceRole"] != COMPARISON
                                 or ((sold := completed_sale_day(row)) and sale_window[0] <= sold <= sale_window[1]))]
        if not any(row["priceRole"] == COMPLETED_ROLE and row["status"] == "sourced" for row in dossier["facts"]):
            start, end = sale_window
            dates = str(start) if start == end else f"{start} to {end}"
            dossier["summary"].append(f"The sources checked did not establish a completed marketplace sale for {dates}.")
    historic=[r for r in dossier["facts"] if r["priceRole"]=="historical-manufacturer-rrp"]
    if historic:
        entries=[r["variant"].split(" Pro ")[-1]+" "+r["value"]+" ("+r["effectiveDate"]+")" for r in historic]
        dossier["summary"].append("Huawei’s mainland launch guide lists "+", ".join(entries)+". These are historical launch prices.")
    if any(r["priceRole"]=="merchant-availability" for r in dossier["facts"]):
        dossier["summary"].append("Giztop currently marks its Mate 60 Pro handset listing out of stock.")
    if dossier["observations"]:
        observed = sorted(dossier["observations"], key=lambda row: amount_key(row.get("amount")) or float("inf"))
        for row in observed[:2]:
            host = urlsplit(row["recordUrl"]).hostname
            if row.get("appliedDiscount"):
                dossier["summary"].append(f"{host} 的 {row['variant']} 自动优惠后价格为 {row['value']}。" if case_search else
                                          f"{host} quoted {row['value']} for {row['variant']} after an automatic discount.")
            else:
                dossier["summary"].append(f"{host} 的 {row['variant']} 零售标价为 {row['value']}。" if case_search else
                                          f"{host} displayed a retail asking price of {row['value']} for {row['variant']}.")
    if not marketplace and (note := catalog_summary(dossier["facts"], zh=bool(case_search))):
        dossier["catalogSummary"] = note
        dossier["summary"].append(note)
    elif (not dossier["observations"] and any(r["priceRole"]=="merchant-product-identity" for r in dossier["facts"])
          and not any(r["priceRole"] in {"us-source-retail-ask","china-seller-ask"} for r in dossier["facts"])):
        row=next(r for r in dossier["facts"] if r["priceRole"]=="merchant-product-identity")
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} identifies {row['variant']} with {row['label'].split(' · ')[-1]} {row['value']}. A matching, available offer with a confirmed price is still needed.")
    for row in [r for r in dossier["facts"] if r["priceRole"]=="merchant-comparable-ask"][:2]:
        dossier["summary"].append(f"One listing in this category is {row['variant']} at {row['value']} from {urlsplit(row['recordUrl']).hostname}.")
    for row in [r for r in dossier["facts"] if r["priceRole"]==CANDIDATE][:2]:
        dossier["summary"].append(f"A possible photo match is {row['variant']}. {urlsplit(row['recordUrl']).hostname} publishes a catalog price of {row['value']}. {row['conditions']}")
    for row in [r for r in dossier["facts"] if r["priceRole"]=="china-seller-ask"][:3]:
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} lists {row['variant']} at {row['value']} for mainland China buyers.")
    if any(a.get("url")==XTECHZ and a["status"]=="unavailable" for a in dossier["attempts"]):
        prior_offer=earlier_xtechz(name,now())
        if prior_offer:
            dossier["facts"].append(prior_offer)
            dossier["summary"].append(f"At {prior_offer['checkedAt']}, XTECHZ+ displayed {prior_offer['value']} for {prior_offer['variant']}. The latest check could not reconfirm that offer or stock.")
    for row in [r for r in dossier["facts"] if r["priceRole"]=="us-source-retail-ask"][:2]:
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} lists {row['variant']} at {row['value']} in the US retail market. This is a sourcing reference for the USA → China route.")
    transactions = [r for r in dossier["facts"] if r["priceRole"] == "marketplace-completed-sale"]
    for row in transactions[:2]:
        dossier["summary"].append(f"{row['sourceName']} recorded a completed sale of {row['variant']} for {row['value']} on {row['observationDate']}.")
    for row in [r for r in dossier["facts"] if r["priceRole"] in (DELIVERED, BEFORE_DUTIES)][:2]:
        dossier["summary"].append(f"{row['label']} is {row['value']} for one {row['variant']}. {row['conditions']}")
    for row in [r for r in dossier["facts"] if r["priceRole"] == "auction-archive-hammer"][:2]:
        publisher = row.get("sourceName") or urlsplit(row["recordUrl"]).hostname or "The auction publisher"
        dossier["summary"].append(f"{publisher} records a {row['value']} hammer price for {row['variant']} on {row['observationDate']}. {row['conditions']}")
    grocery=[row for row in dossier["facts"] if row["priceRole"] in ("open-prices-receipt","open-prices-shelf-tag")]
    for row in grocery[:2]:
        kind="receipt" if row["priceRole"]=="open-prices-receipt" else "shelf tag"
        figure=f"An Open Food Facts Open Prices {kind} from {row['seller']} records {row['value']} per {row['packSize']} package on {row['observationDate']}."
        if (quantity_on_receipt:=row.get("receiptQuantity")) is not None:
            unit="package" if quantity_on_receipt==1 else "packages"
            figure+=f" The receipt records {quantity_on_receipt} {unit} purchased in that transaction."
        dossier["summary"].append(figure)
    delivery=[row for row in dossier["facts"] if row["priceRole"]=="merchant-buyer-shipping" and row["status"]=="sourced"]
    sold=[row for row in dossier["facts"] if row["priceRole"]=="merchant-reported-sold-units" and row["status"]=="sourced"]
    for row in delivery[:2]:
        region = str(row.get("destinationRegion") or "")
        postal = str(row.get("postalCode") or "")
        place = " ".join(filter(None,(region,postal if postal not in region.split() else "",row.get("country"))))
        merchant = row.get("seller") or urlsplit(row["recordUrl"]).hostname
        if row.get("evidenceMode")=="live-merchant-cart-quote":
            total = matching_cart_total(row, dossier["facts"])
            dossier["summary"].append(cart_summary(row, merchant, place, total, zh=bool(case_search)))
        else:
            dossier["summary"].append(f"{merchant} publishes buyer delivery of {row['value']} for {row['variant']} to {place}. See the rate’s quantity and service terms in the evidence.")
    for row in sold[:2]:
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} reports {row['value']} units sold for {row['variant']} from {row['periodStart']} through {row['periodEnd']}.")
    fleet_sales=[row for row in dossier["facts"] if row["priceRole"]=="municipal-completed-sale" and row["status"]=="sourced"]
    for row in fleet_sales[:2]:
        dossier["summary"].append(f"Seattle's municipal fleet reported a completed sale of {row['variant']} for {row['value']} on {row['observationDate']}.")
    fleet_count=next((row for row in dossier["facts"] if row["priceRole"]=="municipal-sold-lots" and row["status"]=="sourced"),None)
    if fleet_count:
        dossier["summary"].append(f"Seattle's fleet dataset records {fleet_count['value']} matching assets sold from {fleet_count['periodStart']} through {fleet_count['periodEnd']}. Its most recent matching sale was on {fleet_count['observationDate']}.")
    county_sales=[row for row in dossier["facts"] if row["priceRole"]=="county-reported-sold-units" and row["status"]=="sourced"]
    saved_checks=list(dict.fromkeys(row["checkedAt"] for row in county_sales if row.get("salesEvidenceMode")=="saved-publisher-record"))
    if saved_checks:
        dossier["summary"].append(f"The live county sales check could not be completed. The monthly sales records shown were last verified at {', '.join(saved_checks)}.")
    for row in county_sales[:2]:
        dossier["summary"].append(f"{row['label']} totaled {row['value']} for {row['variant']} ({row['packSize']}) from {row['periodStart']} through {row['periodEnd']}.")
    for row in (row for row in dossier["facts"] if row["priceRole"]=="county-retail-ask" and row["status"]=="sourced"):
        dossier["summary"].append(f"Montgomery County published a retail price of {row['value']} for {row['variant']} ({row['packSize']}) as of {row['observationDate']}.")
    for row in (row for row in dossier["facts"] if row["priceRole"]=="county-catalog-price" and row["status"]=="sourced"):
        dossier["summary"].append(f"The county catalog listed {row['variant']} at {row['value']} on {row['observationDate']}. Current stock is unconfirmed.")
    for row in (row for row in dossier["facts"] if row["priceRole"]=="iowa-wholesale-delivered-bottles" and row["status"]=="sourced"):
        dossier["summary"].append(f"Iowa's published wholesale register recorded {row['value']} ({row['variant']}). See the price and delivery scope in the evidence.")
    browse=[row for row in dossier["facts"] if row["priceRole"]=="ebay-browse-observation" and row["status"]=="sourced"]
    for offer in (row for row in browse if row["label"]=="Asking price"):
        related=[row for row in browse if row["recordUrl"]==offer["recordUrl"]]
        quoted=[f"{row['label']}: {row['value']}" for row in related if row["label"].startswith("Buyer shipping")]
        count=next((row["value"] for row in related if row["label"]=="Estimated sold"),None)
        if count is not None:quoted.append(f"{count} estimated listing units sold, with no published measurement period")
        dossier["summary"].append(f"eBay lists {offer['variant']} at {offer['value']}"+(" with "+" and ".join(quoted) if quoted else "")+".")
    if any(row["status"]=="unverified" and row["priceRole"] in ("merchant-buyer-shipping","merchant-reported-sold-units") for row in dossier["facts"]):
        dossier["summary"].append("A merchant published conflicting figures for the same scope. The report shows both records for review.")
    if dossier["attempts"]:
        gaps=[]
        if not delivery and not any(row["label"].startswith("Buyer shipping") for row in browse):gaps.append("resale buyer shipping")
        if not sold and not county_sales and not fleet_count:
            if transactions:
                dossier["summary"].append("The individual sale records are a sample. Total units sold over the period remain unverified.")
            else:
                gaps.append("dated product-level sold count")
        if gaps:dossier["summary"].append("The sources checked did not establish "+" or ".join(gaps)+".")
    return dossier


def merge_catalog_references(dossier):
    """The same variant can appear in both national catalogs and a direct quote."""
    from catalog_scope import storefront_variant
    def key(url):
        # Locale and tracking parameters may differ for the same seller option.
        variant = storefront_variant(url)
        return (urlsplit(url).hostname, variant) if variant else url
    direct = {key(r.get("recordUrl")) for r in dossier["observations"] if r.get("priceRole") == "merchant-retail-ask"}
    records, refs = [], {}
    for row in dossier["facts"]:
        if row.get("priceRole") != "shop-catalog-price-reference":
            records.append(row)
            continue
        url = key(row.get("recordUrl"))
        if not url or url in direct:
            continue
        prior = refs.get(url)
        if not prior:
            refs[url] = row
        elif prior.get("amount") != row.get("amount") or row.get("priceConflict"):
            refs[url] = {**prior, "priceConflict":True, "comparisonOnly":True,
                         "conditions":"The catalog and seller records could not establish a consistent price for this option."}
    dossier["facts"] = [*records, *sorted(refs.values(), key=lambda r: amount_key(r.get("amount")) or float("inf"))]


def catalog_summary(facts, *, zh=False):
    """Never present catalog-only references as current seller confirmations."""
    entries = []
    by_amount = {}
    for row in facts:
        if (row.get("priceRole") != "shop-catalog-price-reference" or row.get("status") != "sourced"
                or row.get("priceConflict") or row.get("currency") != "USD" or not row.get("displayOnly")
                or row.get("disputed") or not row.get("seller") or not row.get("value") or not row.get("variant")
                or not (amount := amount_key(row.get("amount")))):
            continue
        entries.append((amount, row["seller"], row["variant"]))
        by_amount.setdefault(amount, {})[row["seller"]] = row["value"]
    if not entries:
        return None
    entries.sort()
    low, seller, variant = entries[0]
    if len(entries) > 2:
        low, high = min(by_amount), max(by_amount)
        span = f"USD {low:,.2f}"
        if high > low:
            span += (" 至 " if zh else " to ") + f"USD {high:,.2f}"
        common = max(by_amount, key=lambda price: len(by_amount[price]))
        sellers = list(by_amount[common])
        shared = ""
        if len(sellers) > 1 and high > low:
            shared = (f"{sellers[0]} 和 {sellers[1]} 均标价 USD {common:,.2f}。" if zh else
                      f" {sellers[0]} and {sellers[1]} each list USD {common:,.2f} in the catalog.")
        if zh:
            return f"Shop 目录中 {len(entries)} 条相关商品的参考标价为 {span}，最低标价来自 {seller}。{shared}尚未向卖家核实当前价格、库存或运费。"
        return (f"The {len(entries)} matching Shop catalog listings in this report show {span}. "
                f"{seller} has the lowest catalog price in this sample.{shared}"
                " Current seller prices, stock and shipping remain unverified.")
    extra = ""
    if len(entries) == 2:
        price, other, _ = entries[1]
        extra = f"{other} 的标价为 USD {price:,.2f}。" if zh else f" {other} lists USD {price:,.2f}."
    if zh:
        return f"Shop 目录中的最低参考标价为 USD {low:,.2f}，来自 {seller}（{variant}）。{extra}尚未向卖家核实当前价格、库存或运费。"
    return (f"The lowest Shop catalog price in this report was USD {low:,.2f} from {seller} for {variant}.{extra}"
            " Current seller prices, stock and shipping remain unverified.")


def matching_cart_total(shipping, facts):
    """Only quote a total tied to the exact same seller cart and item."""
    fields = ("recordUrl", "offerRecordUrl", "variant", "checkedAt", "postalCode", "currency", "quantity")
    if any(not shipping.get(key) for key in fields):
        return None
    totals = {r.get("value") for r in facts if r.get("priceRole") == "merchant-checkout-delivered-price"
              and r.get("status") == "calculated" and r.get("evidenceMode") == "live-merchant-cart-quote"
              and all(r.get(key) == shipping[key] for key in fields)}
    return next(iter(totals)) if len(totals) == 1 else None


def cart_summary(row, merchant, place, total, *, zh=False):
    """Keep the discounted price and the shipping quote together in the answer."""
    item, discount = row.get("cartItemPrice"), row.get("cartDiscount")
    if zh:
        line = f"{merchant} 预估将一件 {row['variant']} 配送至 {place} 的运费为 {row['value']}。"
        if item:
            line += f"自动减免 {discount} 后商品价格为 {item}。" if discount else f"商品价格为 {item}。"
        return line + (f"该零售订单的预计总额为 {total}。" if total else "")
    line = f"{merchant} quoted buyer shipping of {row['value']} for one {row['variant']} to {place}."
    if item:
        line += f" The item costs {item}" + (f" after a {discount} automatic discount." if discount else ".")
    return line + (f" The estimated retail order total is {total}." if total else " This is a retail delivery estimate.")

"""Find factory offers and wholesale leads without using marketplace snippets as prices."""

from collections import Counter, OrderedDict
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, wait
from decimal import Decimal, InvalidOperation
from itertools import zip_longest
import os
import http.client
import re
import sqlite3
import threading
import time
from threading import BoundedSemaphore
from urllib.parse import urlsplit

from marketplace_directory import supplier_links, supplier_search_url
from site_crawl import PRODUCT, SHARED_HOST, normalize
from sources import SourceError, discover, now


POOL = ThreadPoolExecutor(max_workers=18, thread_name_prefix="manufacturer")
CATALOG_INDEX = BoundedSemaphore(2)
LOCK = threading.Lock()
CACHE = OrderedDict()
DISCOVERY_ONLY = re.compile(r"(?:^|\.)(?:made-in-china\.com|globalsources\.com|dhgate\.com|"
                            r"chinagoods\.com|yiwugo\.com|accio\.com|bestsuppliers\.com|"
                            r"ec21\.com|ecer\.com|tradeindia\.com|indiamart\.com|thomasnet\.com)$", re.I)
MACHINES = re.compile(r"\b(?:machines?|machinery|production lines?|molds?|moulds?|tooling)\b", re.I)
OEM = re.compile(r"\b(?:factory|manufacturer|oem|odm|private label)\b", re.I)
CATALOG_PAGE = re.compile(r"/(?:product|products|items|catalog|collections?)/", re.I)
ALIBABA_ITEM = re.compile(r"/product-detail/[\w.%~-]+_\d{6,22}\.html/?", re.I)
ROUNDUP = re.compile(r"\b(?:top\s+\d+|directory of|list of)\b", re.I)
REMOVAL = re.compile(r"\bremov(?:e|er|al|ing)\b", re.I)
SUPPLIER_PRIORITY = {"manufacturer-declared": 0, "factory-owner-declared": 1, "factory-unconfirmed": 2,
                     "reseller-declared": 3}


def matches_finished_product(name, title, row=None):
    from product_prices import matches

    return (matches(REMOVAL.sub("remover", name), REMOVAL.sub("remover", title), row) and
            (not MACHINES.search(title) or bool(MACHINES.search(name))))


def excludes_product(name,*descriptions):
    """A seller can title a parts listing with the name of the full device."""
    from html import unescape
    part=r"(?:tips?|heads?|accessor(?:y|ies)|replacement parts?|spares?|cases?|covers?|chargers?|cables?|lids?|filters?|adapters?|blades?|refills?)"
    if re.search(r"\b"+part+r"\b",name,re.I):
        return False
    for raw in descriptions:
        if not isinstance(raw,str):
            continue
        note=" ".join(unescape(re.sub(r"<[^>]*>"," ",raw[:32000])).split())
        if re.search(r"\b(?:(?:not includ(?:ing|ed?)|does not (?:include|come with)|excludes?|without) (?:the |a |an )?(?:main )?"
                     r"(?:machine|device|unit|tool|iron|appliance|product)|(?:machine|device|main unit|tool|iron|appliance) "
                     r"(?:is )?(?:not included|sold separately)|"+part+r"[- ]only|"
                     r"(?:only (?:sell(?:s|ing)?|for sale)|just sale for|only includes?) (?:[\w-]+ ){0,3}"+part+r")\b",
                     note,re.I):
            return True
    return False


def matches_selection(name,title,option,row=None):
    """Let a specific selected option finish a family title, never replace it."""
    from ali_chart_catalog import _seller_terms
    from ali_live_offers import _plug_text, _selected_match
    from ali_variant_tables import option_search_term
    from catalog_scope import option_conflict
    from product_prices import MODEL_CODE
    if (not option or excludes_product(name,title,option) or option_conflict(name,title,option)
            or not _selected_match(_plug_text(name),title,_plug_text(option))):
        return False
    if matches_finished_product(name,title,row):
        return True
    # Preserve the brand, base model and pack on the actual product.
    # A selected size or suffix cannot rescue an unrelated device.
    bases=[*_seller_terms(name),option_search_term(name)]
    if not any(base and matches_finished_product(base,title,row) for base in bases):
        return False
    code=MODEL_CODE.search(name)
    if code and (prefix:=re.match(r"[a-z]+",code[0],re.I)):
        def clean(value):
            return re.sub(r"[^a-z0-9]","",value.casefold())
        expected=clean(code[0])
        if any(not expected.startswith(clean(c)) for c in MODEL_CODE.findall(title)
               if (other:=re.match(r"[a-z]+",c,re.I)) and other[0].casefold()==prefix[0].casefold()):
            return False
    return matches_finished_product(name,title+" "+option,row)


def direct_product_url(value):
    safe = normalize(value)
    parts = urlsplit(safe)
    return (safe if parts.scheme == "https" and parts.hostname and len(parts.path.strip("/")) > 5
            and not SHARED_HOST.search(parts.hostname) and not DISCOVERY_ONLY.search(parts.hostname) else "")


def alibaba_listing_link(value):
    safe = normalize(value)
    parts = urlsplit(safe)
    if (parts.scheme == "https" and parts.hostname in {"www.alibaba.com", "alibaba.com"}
            and ALIBABA_ITEM.fullmatch(parts.path)):
        return f"https://{parts.hostname}{parts.path}"
    return ""


def indexed_factory_pages(name, deadline, *, quote_search=False, duty_paid_search=False, shop_search=False,
                          catalog_terms=None, catalog_index="yandex", identity_only=False):
    if time.monotonic() >= deadline:
        return None if catalog_terms else []
    language = "zh-CN" if re.search(r"[\u3400-\u9fff]", name) else "en-US"
    suffix = ('"AliExpress" manufacturer China -site:aliexpress.com -site:aliexpress.us' if shop_search else
              'factory minimum order delivered duty paid DDP shipping USA' if duty_paid_search else
              'factory wholesale price MOQ China' if quote_search else 'OEM manufacturer China')
    def candidate_link(value):
        return direct_product_url(value) or (alibaba_listing_link(value) if duty_paid_search else "")

    cutoff = min(deadline, time.monotonic() + 3)
    # General web indexes can return an entire page of unrelated results.
    # Use the same phrase-preserving provider as the marketplace directory.
    precise = bool(catalog_terms and os.getenv("AISSISTLY_SEARXNG_URL","").strip())
    if identity_only and not precise:
        return None
    primary = catalog_terms if identity_only else (
        f'"{name}" {catalog_terms}' if precise else f"{name} {catalog_terms or suffix}")
    # Public item / SKU batches can locate a manufacturer's own page even
    # when a search index has replaced a translated product title. Never
    # use a number from the user's free-text query as a binding.
    identifiers = (set(re.findall(r'"([1-9][0-9]{5,21})"',catalog_terms))
                   if precise and re.match(r'^"(?:AliExpress|Alibaba)" \(',catalog_terms) else set())
    queries = [primary]
    if not duty_paid_search and not shop_search and not catalog_terms:
        # Direct catalog paths often have a product title but no OEM keyword.
        # Avoid generic directory pages in the second retrieval.
        queries.append(f'{name} "unit price" "FOB" China' if quote_search
                       else f'{name} manufacturer China -site:alibaba.com -site:made-in-china.com')
    found = []
    for index, query in enumerate(queries):
        if time.monotonic() >= cutoff:
            if catalog_terms:
                return None
            break
        if precise and not CATALOG_INDEX.acquire(timeout=max(0,cutoff-time.monotonic()-.25)):
            return None
        try:
            found.extend(discover(query, language, limit=13, accept=candidate_link, include_titles=True,
                                  **({"marketplace_index":catalog_index} if precise else {}),
                                  **({"include_excerpt":True} if identifiers else {}),
                                  until=cutoff if index or duty_paid_search or shop_search or catalog_terms
                                  else min(cutoff,time.monotonic()+1.65)))
        except (SourceError, OSError, ValueError, http.client.HTTPException):
            if catalog_terms:
                # A failed second-pass request must not count as a successful empty response.
                return None
            continue
        finally:
            if precise:
                CATALOG_INDEX.release()
        if catalog_terms and not found and time.monotonic() >= cutoff:
            return None
        if sum(1 for row in found if matches_finished_product(name, row.get("title") or "")) >= 3:
            break
    rows = []
    linked = []
    for row in found:
        title = row.get("title") or ""
        if not title or ROUNDUP.search(title) or excludes_product(name,title,row.get("excerpt")):
            continue
        url = candidate_link(row.get("url"))
        if not url:
            continue
        path=urlsplit(url).path
        if catalog_terms and re.search(r"/(?:blogs?|news|articles?|videos?|guides?|reviews?|forums?|compare)(?:/|$)",path,re.I):
            continue
        if identifiers:
            # The ID is a discovery hint only. Do not pass the excerpt,
            # prices or shipping claims to downstream readers. They must
            # still open the document and bind the actual offer and route.
            from marketplace_directory import record_restriction
            lookup=" ".join((title,path,str(row.get("excerpt") or "")[:500]))
            if identifiers.intersection(re.findall(r"(?<![0-9])[0-9]{6,22}(?![0-9])",lookup)) and not record_restriction(url):
                linked.append({"url":url,"title":title,"platform":urlsplit(url).hostname,
                               "manufacturerStatus":"factory-unconfirmed"})
                continue
        if not matches_finished_product(name, title):
            continue
        if duty_paid_search and (item := alibaba_listing_link(url)):
            rows.append({"url":item, "title":title, "platform":"Alibaba", "status":"link-only",
                         "manufacturerStatus":"factory-unconfirmed",
                         "terms":"Check the exact listing for the supplier's minimum order and Portland duty-paid terms."})
        elif url and (OEM.search(title) or CATALOG_PAGE.search(urlsplit(url).path)
                      or catalog_terms and PRODUCT.search(urlsplit(url).path)):
            rows.append({"url":url, "title":title, "platform":urlsplit(url).hostname,
                         "manufacturerStatus":"factory-unconfirmed"})
    return list({row["url"]:row for row in [*linked,*rows]}.values())[:5]


def official_references(name):
    """Link to known selected variants on restricted maker catalogs without automated reads."""
    from equipment_seller_catalog import eligible_equipment_sellers, OFFER_RECORDS

    if not eligible_equipment_sellers(name, "CN_US"):
        return []
    leads = []
    for record in OFFER_RECORDS:
        title = record["variant"].replace("HS-02A ", "HS-02A soldering iron kit ").replace("six tips", "6 tips")
        if record["seller"] == "FNIRSI" and matches_finished_product(name, title):
            leads.append({"url":record["url"], "title":title, "supplier":record["seller"],
                          "platform":"Official manufacturer storefront", "status":"link-only",
                          "terms":"Previously offered from a U.S. warehouse. Check current fulfillment on the selected variant.",
                          "manufacturerStatus":"factory-unconfirmed"})
    return leads


def read_factory_page(name, url, deadline):
    from evidence_prices import RESTRICTED_MERCHANTS
    from manufacturer_price_guides import read_factory_records
    from marketplace_directory import record_restriction

    host = urlsplit(url).hostname or ""
    if not direct_product_url(url) or record_restriction(url) or any(
            host == domain or host.endswith("." + domain) for domain in RESTRICTED_MERCHANTS):
        return [], []
    if (remaining := deadline - time.monotonic()) <= .1:
        return [], []
    references = []
    market_offers = []
    checked_catalogs = []
    records, guides = read_factory_records(name, url, min(4, remaining),ali_references=references,
                                           market_offers=market_offers,checked_catalogs=checked_catalogs)
    offers = [{**row, "manufacturerStatus":"manufacturer-declared", "platform":row.get("sourceName"),
               "tierMinQuantity":row.get("minQuantity"), "tierMaxQuantity":row.get("maxQuantity")}
              for row in records]
    return offers, guides, references, market_offers, checked_catalogs


def linked_ali_pages(name, candidates, deadline, visited=()):
    """Look for public seller declarations of the actual item IDs in a free search.

    A marketplace listing is a discovery hint only. Read the seller's own
    product page and require a declaration naming the same AliExpress ID.
    """
    from aliexpress_offers import item_url
    from ali_chart_catalog import _seller_identity
    stats={"itemIdsSearched":0,"linkedPagesAttempted":0,"itemSearchesCompleted":0}
    if (os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes") or
            not os.getenv("AISSISTLY_SEARXNG_URL","").strip() or time.monotonic()+.6>=deadline):
        return [],stats
    targets, selections, public_variants = {}, {}, {}
    for row in candidates:
        number=row.get("listingId")
        method = row.get("sourceMethod")
        if not row.get("comparisonOnly") or not isinstance(number,str):
            continue
        if method in ("Omkar","Public SKU"):
            skus, store = row.get("skus"), row.get("store")
            if (row.get("discoveryOnly") is not True or not isinstance(store,str) or not _seller_identity(store)
                    or not isinstance(skus,list) or not 1<=len(skus)<=24
                    or not all(isinstance(s,str) and re.fullmatch(r"[1-9][0-9]{10,20}",s) for s in skus)):
                continue
        us = method in {"Melovo","OneFindMe","Omkar","Public SKU"} and re.fullmatch(r"3256[0-9]{12}",number)
        global_item = method in {"ChartBuy","Omkar","Public SKU"} and row.get("discoveryOnly") and re.fullmatch(r"100[0-9]{12,15}",number)
        if (not (us or global_item) or
                row.get("url")!=f"https://www.aliexpress.{'us' if us else 'com'}/item/{number}.html"):
            continue
        if method=="Public SKU":
            options=row.get("options")
            if (not isinstance(options,dict) or set(options)!=set(skus) or
                    not all(isinstance(label,str) and label.isprintable() and 1<=len(label.strip())<=280
                            for label in options.values())):
                continue
            public_variants[row["url"]]=options
        targets[number]=row["url"]
        if method in ("Omkar","Public SKU"):
            selections[row["url"]]=(_seller_identity(store),set(skus))
    if not targets:
        return [],stats
    # Use only the public product identity and item numbers. Omit the buyer,
    # shipping address, seller-provided text, margins and other order terms.
    cutoff=min(deadline-.55,time.monotonic()+(4.2 if public_variants else 3.1))
    # Store pages often have a family title and separate purchasable options.
    # Broaden index discovery only. Read the record against the original name.
    from ali_chart_catalog import _seller_terms
    from evidence_prices import catalog_phrase
    family=_seller_terms(name)[-1] if public_variants and catalog_phrase(name) else name
    if not catalog_phrase(family):
        family=name
    # A US listing and its global alias can describe the same SKU. Check
    # one ID per distinct shop first. Preserve both aliases for evidence
    # binding when they are independently confirmed by the same live row.
    first_ids,other_ids,unbound=[],[],[]
    stores=set()
    for number,url in targets.items():
        if url not in selections:
            unbound.append(number)
            continue
        merchant=selections[url][0]
        (other_ids if merchant in stores else first_ids).append(number)
        stores.add(merchant)
    ids=(first_ids+other_ids+unbound)[:20]
    exact=bool(first_ids)
    searched={targets[number] for number in ids}
    if public_variants or any(r.get("sourceMethod")=="ChartBuy" for r in candidates):
        # One link per shop. Item aliases and different package IDs do not
        # count as additional sellers. Never export old amounts or terms.
        leads={}
        for row in candidates:
            url=row.get("url")
            store=row.get("store") or row.get("seller")
            if (url not in searched or not isinstance(store,str) or not store.isprintable()
                    or not 1<=len(store)<=110 or not _seller_identity(store)):
                continue
            option=next(iter(public_variants.get(url,{}).items()),None)
            lead={"store":store,"url":url}
            if option:
                lead.update(url=url+"?sku_id="+option[0],option=option[1])
            leads.setdefault(_seller_identity(store),lead)
        if leads:
            stats["sellerLeads"]=list(leads.values())[:12]
    seen={clean for url in visited if (clean:=normalize(url))}
    reads=Counter(urlsplit(url).hostname.removeprefix("www.") for url in seen)
    found=[]
    resolved=set()

    def ready(job):
        if not job.done() or job.cancelled() or job.exception():
            job.cancel()
            return None
        return job.result()

    def indexed(numbers, until, *, variants=False, by_terms=False):
        jobs=[]
        prefix="sku" if variants else "item"
        # Leave time to retry an interrupted public listing batch on the
        # independent SKU index. Both passes share the same request deadline.
        fallback=not variants and bool(public_variants or by_terms) and until-time.monotonic()>1.4
        first_end=until-min(1.1,(until-time.monotonic())*.45) if fallback else until
        queries=[]
        for pos in range(0,len(numbers),5):
            group=numbers[pos:pos+5]
            suffix='"AliExpress" ('+' OR '.join('"'+n+'"' for n in group)+') -site:aliexpress.us -site:aliexpress.com'
            # Look up public SKU IDs alone. The product name is retained
            # locally for filtering titles and seller pages, never in this query.
            options={"identity_only":True,"catalog_index":"bing,yahoo"} if variants else {}
            queries.append(suffix)
            jobs.append(POOL.submit(indexed_factory_pages,family,first_end,catalog_terms=suffix,**options))
        stats[prefix+"IdsSearched"]=len(numbers)
        terms=None
        if by_terms:
            if catalog_phrase(name):
                # Some sellers put item and SKU IDs only inside their structured
                # offers. Search the visible title and terms, then bind the IDs
                # from the underlying record just as for a direct ID hit.
                suffix=('"AliExpress" ("DDP" OR "import charges included" OR "duties paid" '
                        'OR "duty included") -site:aliexpress.us -site:aliexpress.com')
                terms=POOL.submit(indexed_factory_pages,family,until,catalog_terms=suffix,catalog_index="bing,yahoo")
        if fallback:
            wait(jobs,timeout=max(0,first_end-time.monotonic()))
            for i,job in enumerate(jobs):
                if ready(job) is None and time.monotonic()+.25<until:
                    stats["itemBatchesRetried"]=stats.get("itemBatchesRetried",0)+1
                    jobs[i]=POOL.submit(indexed_factory_pages,family,until,catalog_terms=queries[i],
                                        identity_only=True,catalog_index="bing,yahoo")
        wait(jobs+([terms] if terms else []),timeout=max(0,until-time.monotonic()))
        urls=[]
        completed=0
        for job in jobs:
            hits=ready(job)
            if hits is not None:
                completed+=1
                urls.extend(direct_product_url(hit.get("url")) for hit in hits)
        stats[prefix+"SearchesCompleted"]=completed
        if completed<len(jobs):
            stats[prefix+"IdsIncomplete"]=sum(len(numbers[i:i+5]) for i,job in
                    zip(range(0,len(numbers),5),jobs) if ready(job) is None)
        if terms:
            hits=ready(terms)
            stats["termsSearchCompleted"]=hits is not None
            urls.extend(direct_product_url(hit.get("url")) for hit in hits or ())
        return urls

    def read(urls, limit, required_skus=None, until=deadline):
        # Give each host a first turn. Both passes share the two-per-host
        # and overall page caps, including pages previously checked.
        pages=[]
        for turn in range(2):
            for url in urls:
                if not url or url in seen or len(pages)>=limit or time.monotonic()+.2>=until:
                    continue
                host=urlsplit(url).hostname.removeprefix("www.")
                if reads[host]!=turn:
                    continue
                seen.add(url)
                reads[host]+=1
                pages.append(POOL.submit(read_factory_page,name,url,until))
        stats["linkedPagesAttempted"]+=len(pages)
        wait(pages,timeout=max(0,until-time.monotonic()))
        for job in pages:
            result=ready(job)
            if not result or len(result)<=2:
                continue
            for ref in result[2]:
                link=ref.get("url")
                item=item_url(link)
                if item not in searched or required_skus and item not in selections:
                    continue
                if item in selections:
                    seller, skus=selections[item]
                    merchant=ref.get("seller") or ref.get("manufacturer")
                    option=re.fullmatch(r"sku_?id=([0-9]+)",urlsplit(link).query,re.I)
                    if (not option or option[1] not in skus or not isinstance(merchant,str)
                            or _seller_identity(merchant)!=seller
                            or required_skus and option[1] not in required_skus):
                        continue
                    if item in public_variants:
                        label=public_variants[item][option[1]]
                        if ref.get("selectedVariant") and ref["selectedVariant"].casefold()!=label.casefold():
                            continue
                        ref={**ref,"selectedVariant":label}
                    elif any(route.get("importChargesIncluded") is True
                           for offer in ref.get("publishedOffers",())
                           for route in offer.get("deliveryOptions",())):
                        resolved.add(option[1])
                found.append(ref)

    first=cutoff-min(1.45,(cutoff-time.monotonic())*.48) if exact else cutoff
    pages=6 if len(first_ids)>5 else 4
    urls=indexed(ids,first,by_terms=not exact and any(r.get("discoveryOnly") for r in candidates))
    read(urls,min(pages-1,4) if exact else pages,until=first if exact else deadline)
    if exact and time.monotonic()+.3<cutoff:
        # Global and US listings may identify the same SKU. Interleave sellers
        # before checking a second variant from one item.
        groups=[sorted(selections[targets[n]][1]-resolved) for n in ids if targets[n] in selections]
        retry=list(dict.fromkeys(s for group in zip_longest(*groups) for s in group if s))[:12]
        if retry:
            more=indexed(retry,cutoff,variants=True,by_terms=bool(public_variants) or not any(urls))
            read(more,pages-stats["linkedPagesAttempted"],set(retry))
    if exact and stats["linkedPagesAttempted"]<pages:
        read(urls,pages-stats["linkedPagesAttempted"])
    return found,stats


def wholesale_offers(name, deadline, quantity):
    from china_wholesale import lookup_catalog

    rows, _ = lookup_catalog(name, deadline, quantity=quantity)
    return [{**row, "title":row.get("title") or row["variant"], "url":row.get("url") or row["recordUrl"],
             "price":row.get("price") or row["amount"], "supplier":row.get("supplier") or row["seller"],
             "manufacturerStatus":row.get("manufacturerStatus") or "factory-unconfirmed",
             "terms":row.get("terms") or row["conditions"],
             "market":row.get("market") or "China domestic wholesale"} for row in rows]


def single_tier(row, quantity):
    try:
        amount = Decimal(str(row["price"]))
        if not amount.is_finite() or not 0 < amount <= 1_000_000_000:
            return None
    except (InvalidOperation, KeyError):
        return None
    minimum = row.get("minOrderQuantity")
    low, high = row.get("tierMinQuantity") or minimum, row.get("tierMaxQuantity")
    applies = (quantity is not None and isinstance(low, int) and quantity >= low and
               (minimum is None or quantity >= minimum) and (high is None or quantity <= high))
    if row.get("standardUnitOffer") is True and low is None and high is None:
        applies = quantity == 1
    return {**row, "price":float(amount), "appliesToQuantity":applies}


def offer_order(row):
    # Group identical price bases before sorting. A domestic pack and an FOB piece are separate.
    scope = (row.get("currency") or "", row.get("market") or "", row.get("incoterm") or "",
             row.get("salesUnit") or row.get("unit") or "", row.get("packQuantity") or 0)
    minimum = row.get("tierMinQuantity") or row.get("minOrderQuantity") or 0
    return (not row["appliesToQuantity"], SUPPLIER_PRIORITY.get(row.get("manufacturerStatus"), 2), scope,
            minimum if not row["appliesToQuantity"] else 0, row["price"], minimum, row["url"])


def result_rows(task, default=()):
    if not task.done():
        task.cancel()
        return default
    try:
        return task.result()
    except (SourceError, OSError, ValueError, KeyError, http.client.HTTPException):
        return default


def search_manufacturers(name, *, quantity=None, refresh=False, seconds=8, postal_code=None):
    from factory_delivery import summarize_delivery
    from manufacturer_price_guides import CATALOG_SEEDS

    search = {"searchUrl":supplier_search_url(name), "orderQuantity":quantity}
    at_minimum = quantity is None
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1","true","yes"}:
        return {**search, "status":"offline", "offers":[], "priceGuides":[], "leads":[], "checkedAt":now(),
                "delivery": summarize_delivery([], postal_code, quantity, at_minimum=at_minimum)}
    key = name.casefold(), quantity, postal_code
    with LOCK:
        if not refresh and (entry := CACHE.get(key)) and time.monotonic() < entry[0]:
            return entry[1]
    deadline = time.monotonic() + seconds
    direct = POOL.submit(indexed_factory_pages, name, deadline)
    # Look for primary catalog pages declaring the shop, independently of
    # wholesale queries. A search result itself is never manufacturer evidence.
    shops = POOL.submit(indexed_factory_pages, name, deadline, shop_search=True)
    alternate = POOL.submit(indexed_factory_pages, name, deadline, quote_search=True)
    duty_paid = POOL.submit(indexed_factory_pages, name, deadline, quote_search=True, duty_paid_search=True) if postal_code else None
    directory = POOL.submit(supplier_links, name, discover, refresh=refresh, until=deadline, finished_goods=True)
    wholesale = POOL.submit(wholesale_offers, name, deadline, quantity)
    seeds = [url for title, url in CATALOG_SEEDS if matches_finished_product(name, title)]
    checks = [POOL.submit(read_factory_page, name, url, deadline) for url in seeds]
    wait((direct,), timeout=max(0, min(3.1, deadline-time.monotonic())))
    primary = result_rows(direct)
    primary_urls = list(dict.fromkeys(lead["url"] for lead in primary if lead["url"] not in seeds))[:3]
    checks.extend(POOL.submit(read_factory_page, name, url, deadline) for url in primary_urls)
    wait([shops, alternate, *([duty_paid] if duty_paid else [])], timeout=max(0, min(1.2, deadline-time.monotonic())))
    known = set(seeds + primary_urls)
    backup = result_rows(alternate)
    shop_pages = result_rows(shops)
    duty_candidates = result_rows(duty_paid) if duty_paid else []
    candidate_urls = dict.fromkeys(lead["url"] for lead in [*shop_pages[:2], *duty_candidates, *backup, *primary, *shop_pages[2:]]
                                   if lead["url"] not in known and lead.get("status") != "link-only")
    checks.extend(POOL.submit(read_factory_page, name, url, deadline) for url in list(candidate_urls)[:5])
    wait([directory, wholesale, *checks], timeout=max(0, deadline-time.monotonic()))
    pages = [result_rows(task,((), ())) for task in checks]
    directory_rows = [{**lead, "manufacturerStatus":"factory-unconfirmed"} for lead in result_rows(directory)
                      if matches_finished_product(name,lead["title"])]
    leads = [*official_references(name), *duty_candidates, *primary, *shop_pages, *backup, *directory_rows]
    return _assemble(key, search, postal_code, pages, leads, result_rows(wholesale), single_delivery=at_minimum)


def _catalog_history(name, fresh):
    """Remember only public page locations, never offers, query text or buyer details."""
    from ali_reference_prices import _IDENTITY_DB, _lead_key
    from ali_seller_search import safe_catalog_label
    from marketplace_directory import record_restriction
    if not _IDENTITY_DB or not safe_catalog_label(name):
        return []
    def public(url):
        return (isinstance(url,str) and len(url)<=512 and not any(c in url for c in ("?","#","@"))
                and direct_product_url(url)==url and url and not record_restriction(url))
    key=_lead_key("manufacturer pages "+name)
    stamp=int(time.time())
    try:
        with closing(sqlite3.connect(_IDENTITY_DB,timeout=.12)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS catalog_discovery (
                product BLOB, url TEXT, seen INTEGER, PRIMARY KEY (product,url))""")
            previous=db.execute("""SELECT url FROM catalog_discovery WHERE product=? AND seen>?
                AND seen<=? ORDER BY seen DESC,rowid LIMIT 8""",(key,stamp-86400,stamp)).fetchall()
            entries=[(key,url,stamp) for url in fresh[:8] if public(url)]
            if entries:
                db.executemany("INSERT OR REPLACE INTO catalog_discovery VALUES(?,?,?)",entries)
                db.execute("""DELETE FROM catalog_discovery WHERE seen<=? OR rowid IN
                    (SELECT rowid FROM catalog_discovery ORDER BY seen DESC,rowid DESC LIMIT -1 OFFSET 2048)""",
                    (stamp-86400,))
        return [url for url, in previous if public(url) and url not in fresh]
    except (sqlite3.Error,OSError,ValueError,TypeError):
        return []


def search_alternatives(name, *, quantity=1, postal_code=None, refresh=False, seconds=8):
    """Look beyond the initial catalog results at the same product, order and destination.

    AliExpress listings are read by the authorized marketplace adapter upstream.
    This pass looks for shop declarations on maker sites and direct alternatives.
    Never send a user's margin, budget, postal code or order details to an index.
    """
    from factory_delivery import summarize_delivery

    name = " ".join(name.split())
    if not name or (quantity is not None and (type(quantity) is not int or quantity < 1)):
        raise ValueError("Provide a product name and a positive whole order quantity.")
    search = {"searchUrl":supplier_search_url(name), "orderQuantity":quantity}
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1","true","yes"}:
        return {**search, "status":"offline", "offers":[], "priceGuides":[], "leads":[], "checkedAt":now(),
                "directPricing":{"offers":[], "guides":[]}, "searchesAttempted":0, "searchesCompleted":0,
                "pagesAttempted":0,
                "delivery":summarize_delivery([], postal_code, quantity, at_minimum=quantity is None)}
    base = name.casefold(), quantity, postal_code
    key = ("alternatives", *base)
    with LOCK:
        if not refresh and (entry := CACHE.get(key)) and time.monotonic() < entry[0]:
            return entry[1]
        first = CACHE.get(base)
        if quantity == 1 and (not first or first[0] <= time.monotonic()):
            first = CACHE.get((base[0], None, postal_code))
        previous = first[1] if first and time.monotonic() < first[0] else {}
    known = {row["url"] for field in ("offers", "priceGuides", "leads") for row in previous.get(field, ())}
    deadline = time.monotonic() + max(0, min(8, seconds))
    cutoff = min(deadline, time.monotonic() + 3)
    terms = (
        '"AliExpress" China manufacturer',
        'China manufacturer DDP',
        'OEM China price MOQ',
        'China manufacturer low MOQ in stock' if quantity and quantity <= 10
        else 'China wholesale "unit price" DDP',
    )
    # Some sellers list a model family and put the chosen plug, pack or
    # color only in the structured offer. Reserve two discovery queries
    # for those pages without increasing the existing search/page budget.
    from ali_chart_catalog import _seller_terms
    from ali_variant_tables import option_search_term
    from ali_seller_search import safe_catalog_label
    family=option_search_term(_seller_terms(name)[-1]) if postal_code and safe_catalog_label(name) else name
    broaden=bool(family and family!=name and safe_catalog_label(family))
    queries=[(name,term) for term in terms]
    if broaden:
        queries[2:]=[(family,'"AliExpress" "DDP" -site:aliexpress.com -site:aliexpress.us'),
                     (family,'"Alibaba" "delivered duty paid" -site:alibaba.com')]
    # A manufacturer may publish the marketplace SKU and duty terms only
    # in structured data, with neither term in the index. Keep one of the
    # four searches free of logistics keywords and read the original offer.
    if postal_code and safe_catalog_label(name) and os.getenv("AISSISTLY_SEARXNG_URL","").strip():
        del queries[1 if broaden else 2]
        queries.insert(0,(family if broaden else name,"official store"))
    tasks = [POOL.submit(indexed_factory_pages, phrase, cutoff, catalog_terms=suffix) for phrase,suffix in queries
             if time.monotonic() < cutoff]
    wait(tasks, timeout=max(0, cutoff-time.monotonic()))
    results = [rows for task in tasks if (rows := result_rows(task, None)) is not None]
    # If the phrase-preserving provider is unavailable, use a different index
    # once. Keep the original deadline and leave time to open any product pages.
    if (tasks and not results and os.getenv("AISSISTLY_SEARXNG_URL", "").strip()
            and deadline-time.monotonic() > 1.5):
        recovery = min(deadline-1, time.monotonic()+2.4)
        retry = POOL.submit(indexed_factory_pages, name, recovery,
                            catalog_terms='"AliExpress" China factory MOQ DDP', catalog_index="bing,yahoo")
        tasks.append(retry)
        wait([retry], timeout=max(0, recovery-time.monotonic()))
        if (rows := result_rows(retry, None)) is not None:
            results.append(rows)
    # Round-robin the new searches, preferring unseen URLs and a variety of publishers.
    leads, hosts, reads = {}, set(), []
    for group in zip_longest(*results):
        for row in group:
            if row and row.get("status") != "link-only":
                leads.setdefault(row["url"], row)
    for repeat in (False, True):
        remaining = []
        for url in sorted(leads, key=lambda u: (not bool(OEM.search(leads[u]["title"])),
                                                not bool(PRODUCT.search(urlsplit(u).path)))):
            if (url in known) != repeat:
                continue
            host = urlsplit(url).hostname.removeprefix("www.")
            if host not in hosts:
                hosts.add(host)
                reads.append(url)
            else:
                remaining.append(url)
        reads.extend(remaining)
    # Search engines may temporarily return fewer sellers, or no results at
    # all. Reopen previously indexed pages in unused slots under the same
    # deadline. Never redate a stored link just because it was read again.
    saved=_catalog_history(name,reads) if tasks and time.monotonic()+.25<deadline else []
    checks=[]
    reopened=0
    for url in [*reads,*(url for url in saved if url not in known)][:8]:
        if deadline-time.monotonic()<=.1:
            break
        checks.append(POOL.submit(read_factory_page,name,url,deadline))
        reopened += int(url in saved)
    wait(checks, timeout=max(0, deadline-time.monotonic()))
    pages = [result_rows(task, ((), ())) for task in checks]
    progress = {"searchesAttempted":len(tasks), "searchesCompleted":len(results), "pagesAttempted":len(checks),
                "priorPagesAttempted":reopened}
    visible=leads.values()
    if broaden:
        progress["familySearchTerm"]=family
        visible=[r for r in visible if matches_finished_product(name,r["title"])]
    return _assemble(key, {**search, **progress}, postal_code, pages, visible)


def _assemble(key, search, postal_code, pages, candidates, wholesale=(), *, single_delivery=False):
    from factory_delivery import summarize_delivery
    from manufacturer_pricing import manufacturer_prices

    quantity = search["orderQuantity"]
    priced = [row for records in [*(page[0] for page in pages), wholesale] for raw in records
              if (row := single_tier(raw, quantity)) is not None]
    priced = list({(row["url"],row["currency"],row["price"],row.get("tierMinQuantity"),row.get("tierMaxQuantity"),
                    row.get("promotion"),row.get("unit")):row for row in priced}.values())
    priced.sort(key=offer_order)
    guides = [guide for page in pages for guide in page[1]]
    shop_records = [ref for page in pages if len(page)>2 for ref in page[2]]
    found = {row["url"] for row in [*priced, *guides]}
    leads = {lead["url"]:lead for lead in candidates if lead["url"] not in found}
    outcome = {**search, "status":"results" if priced or guides or leads else "no matches", "offers":priced[:8],
               "priceGuides": guides[:8], "leads":list(leads.values())[:6], "checkedAt":now(),
               "delivery": summarize_delivery(priced, postal_code, quantity, at_minimum=quantity is None, minimum_guides=guides)}
    outcome["directPricing"] = manufacturer_prices(priced, guides, quantity)
    if single_delivery:
        # Preserve each catalog's own minimum-order comparison. A separate
        # one-unit comparison cannot spend a bulk discount or a bulk freight quote.
        singles = [unit for row in priced if (unit := single_tier(row, 1)) and unit["appliesToQuantity"]]
        outcome["singleDelivery"] = summarize_delivery(singles, postal_code, 1)
    if shop_records:
        outcome["aliexpressReferences"] = shop_records[:30]
    maker_catalog = [row for page in pages if len(page)>3 for row in page[3]]
    if maker_catalog:
        outcome["marketCatalog"] = maker_catalog[:40]
    checked = [row for page in pages if len(page)>4 for row in page[4] if row["url"] not in found]
    if checked:
        outcome["checkedCatalogs"] = checked[:8]
    if search.get("searchesCompleted") == 0:
        return outcome  # A provider outage is not a cacheable empty catalog.
    with LOCK:
        CACHE[key] = (time.monotonic() + (600 if priced or guides or leads else 60), outcome)
        CACHE.move_to_end(key)
        if len(CACHE) > 128:
            CACHE.popitem(last=False)
    return outcome

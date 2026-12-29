"""On-demand US AliExpress option checks. No buyer details or recorded prices."""
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor, TimeoutError, wait
from copy import deepcopy
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
from threading import RLock
import time
from urllib.parse import urlencode

from sources import now

HOST="aliexpress-scraper-api.omkar.cloud"
LOCK=RLock()
WORKERS=ThreadPoolExecutor(max_workers=5,thread_name_prefix="ali-product")
COMPARISONS=ThreadPoolExecutor(max_workers=2,thread_name_prefix="ali-comparison")
DISCOVERY=ThreadPoolExecutor(max_workers=3,thread_name_prefix="ali-discovery")
PENDING={}
CACHE=OrderedDict()
VERIFIED_IDS=OrderedDict()
SEARCH_PENDING={}
SEARCH_HINTS=OrderedDict()
NEXT=0.0
PAUSED=0.0
FREE_LIMIT_UNTIL=0.0
RESERVED=0
FINISHED=0
# https://www.omkar.cloud/tools/aliexpress-scraper-api/pricing
# Free plan checked 2026-12-21. Always respect the smaller account allowance.
PUBLIC_FREE_LIMIT=1000
# Shared by initial product discovery and the delivery follow-up. Keep the
# saved-ID refresh bounded separately so it never grows with a manual search.
MAX_DETAILS=12
MAX_SAVED=8
TARGET_STORES=5
KEY_FILE=Path("/etc/aissistly/omkar-free.key")
NUMBER=re.compile(r"(?:3256\d{12}|100\d{12,15})")


class _TemporaryDetailError(OSError):
    """The provider failed before returning an item, with no retry hold."""


def _key():
    # Both AliExpress and Alibaba use this gate. A leftover key on the
    # host must not enable provider requests, even for an account check.
    if (os.getenv("AISSISTLY_ENABLE_OMKAR","").strip()!="1"
            or os.getenv("AISSISTLY_OFFLINE","").strip().lower() in {"true","yes","1"}):
        return ""
    token=os.getenv("AISSISTLY_OMKAR_FREE_KEY","").strip()
    if not token:
        try:
            if KEY_FILE.is_symlink() or KEY_FILE.stat().st_size>512:
                return ""
            token=KEY_FILE.read_text(encoding="ascii").strip()
        except (OSError,UnicodeError):
            return ""
    return token if re.fullmatch(r"[!-~]{12,512}",token) else ""


def _get(path,key,deadline):
    # Never follow redirects or pass a user-controlled URL, address, cookie or prompt.
    left=deadline-time.monotonic()
    if left<=.3:
        return {}
    connection=HTTPSConnection(HOST,timeout=min(left,8 if path.startswith("/aliexpress/v2/") else 5.5))
    try:
        connection.request("GET",path,headers={"API-Key":key,"Accept":"application/json"})
        response=connection.getresponse()
        if response.status!=200:
            if response.status in (401,402,403,429):
                global PAUSED
                with LOCK:
                    PAUSED=time.monotonic()+300
            elif (path.startswith("/aliexpress/v2/product?") and response.status in (408,500,502,503,504)
                    and response.getheader("Retry-After") is None):
                raise _TemporaryDetailError(response.status)
            return {}
        blob=response.read(600001)
        if len(blob)>600000:
            return {}
        result=json.loads(blob)
        return result if isinstance(result,dict) else {}
    finally:
        connection.close()


def _free_remaining(usage):
    """Bound actual usage, even if the Free account has extra credits."""
    if (not isinstance(usage,dict) or usage.get("api")!="aliexpress-scraper-api"
            or usage.get("status")!="active" or str(usage.get("plan","")).lower() not in ("free","free plan")):
        return 0
    available=usage.get("requests_remaining")
    limit=usage.get("requests_limit")
    if type(available) is not int or type(limit) is not int or not 0<available<=limit:
        return 0
    # Legacy 100-call plans did not always send a used counter. Larger
    # allocations must explicitly reconcile all three counters.
    used=usage.get("requests_used",limit-available if limit<=100 else None)
    if type(used) is not int or used<0 or used+available!=limit:
        return 0
    return max(0,min(available,PUBLIC_FREE_LIMIT-used))


def _allow(usage):
    return _free_remaining(usage)>0


def _free_lookup(path,key,deadline):
    """One rate limit for search and details, including parallel product lookups."""
    global NEXT, RESERVED, FINISHED, PAUSED, FREE_LIMIT_UNTIL
    if time.monotonic()<PAUSED or deadline-time.monotonic()<.5:
        return {}
    with LOCK:
        before=FINISHED
    usage=_get("/account/usage",key,deadline)
    remaining=_free_remaining(usage)
    if not remaining:
        if usage.get("requests_remaining")==0 or (
                type(usage.get("requests_used")) is int and usage["requests_used"]>=PUBLIC_FREE_LIMIT):
            with LOCK:
                PAUSED=time.monotonic()+300
                if usage.get("api")=="aliexpress-scraper-api" and str(usage.get("plan","")).lower() in ("free","free plan"):
                    FREE_LIMIT_UNTIL=PAUSED
        return {}
    with LOCK:
        start=max(time.monotonic(),NEXT)
        if (start+.5>=deadline or time.monotonic()<PAUSED
                or RESERVED+(FINISHED-before)>=remaining):
            return {}
        NEXT=start+.55
        RESERVED+=1
    try:
        time.sleep(max(0,start-time.monotonic()))
        if time.monotonic()<PAUSED:
            return {}
        return _get(path,key,deadline)
    finally:
        with LOCK:
            RESERVED-=1
            FINISHED+=1


def _detail(number,key,deadline):
    from ali_live_offers import _conditional, DUTY_FIELDS
    if not NUMBER.fullmatch(number) or not key or time.monotonic()>=deadline:
        return None
    ident=(sha256(key.encode()).digest(),number)
    with LOCK:
        if (hit:=CACHE.get(ident)) and hit[0]>time.monotonic():
            return deepcopy(hit[1])
        active=PENDING.get(ident)
        if not active:
            PENDING[ident]=job=Future()
    if active:
        try:
            return deepcopy(active.result(timeout=max(0,deadline-time.monotonic())))
        except TimeoutError:
            return None
    result=None
    try:
        path="/aliexpress/v2/product?"+urlencode({"product":number,"country_code":"US"})
        try:
            # On a cold board, leave time for a single bounded retry
            # instead of allowing one slow connection to consume the job.
            first=deadline-3.2 if deadline-time.monotonic()>=9 else deadline
            data=_free_lookup(path,key,first)
        except (_TemporaryDetailError,TimeoutError,ConnectionResetError):
            # One shared retry of the exact item, inside the original time
            # budget. Recheck the free account before spending another call.
            if deadline-time.monotonic()<2 or time.monotonic()<PAUSED:
                return None
            time.sleep(.35)
            data=_free_lookup(path,key,deadline)
        if (isinstance(data.get("skus"),list) and data.get("store")
                and not _conditional(data) and time.monotonic()<deadline):
            # Cache only the product fields required to re-evaluate every
            # prompt. Exclude description URLs, signed links and tracking.
            keep=("id","canonical_id","title","link","skus","sku_properties","pricing","store",
                  "shipping","specifications","max_per_buyer","stock",*DUTY_FIELDS)
            product={k:data[k] for k in keep if k in data}
            checked=now()
            if (data.get("description_json_link") or data.get("description_link")) and time.monotonic()+.45<deadline:
                # Never retain the provider's signed URL or raw description.
                # A public seller check is not a ZIP-specific checkout.
                from ali_description_terms import inspect_description
                try:
                    product["_sellerTerms"]=inspect_description(data,deadline-.2)
                except (OSError,HTTPException,ValueError,RecursionError):
                    product["_sellerTerms"]={"publicCheck":"Seller description interrupted"}
            result=product,checked
    except (OSError,HTTPException,ValueError,RecursionError):
        return None
    finally:
        with LOCK:
            PENDING.pop(ident,None)
            CACHE[ident]=(time.monotonic()+(3300 if result else 45),result)
            CACHE.move_to_end(ident)
            while len(CACHE)>100:
                CACHE.popitem(last=False)
            job.set_result(result)
    return deepcopy(result)


def _leads(term,anchors,items):
    from ali_chart_catalog import _seller_identity
    from ali_reference_prices import _candidate_stores, _item_id
    from ali_live_offers import _selected_match, _plug_text
    from price_comparison import _matches_label
    learned={}
    for a in anchors:
        if not a.get("store") or not a.get("variant") or not _selected_match(_plug_text(term),a.get("title",""),_plug_text(a["variant"])):
            continue
        if (num:=_item_id(a.get("url"))) and NUMBER.fullmatch(num):
            learned[num]=a
    market=_candidate_stores(term,items,set())
    combined={}
    for r in items:
        num=str(r.get("listingId",""))
        if not NUMBER.fullmatch(num) or not r.get("store"):
            continue
        if num not in learned and num not in market and not _matches_label(term,r.get("title","")):
            continue
        seller=_seller_identity(r["store"])
        if num in learned and seller!=_seller_identity(learned[num]["store"]):
            continue
        combined[num]=(seller,r.get("price") or float("inf"))
    for num,a in learned.items():
        combined.setdefault(num,(_seller_identity(a["store"]),float("inf")))
    def order(num):
        hint=learned.get(num,{})
        return (not re.search(r"\busa?[ -]*plug\b",hint.get("variant",""),re.I),
                hint.get("sellerCountry") in ("HK","MO","TW"),hint.get("sellerCountry")!="CN",
                num not in learned,combined[num][1])
    seen=set()
    for number in sorted(combined,key=order):
        seller=combined[number][0]
        if seller and seller not in seen:
            seen.add(seller)
            yield number,seller


def _shared_title(labels,title):
    """Permit a shared series title as an ID lead, never as a priced SKU."""
    from ali_variant_tables import _normalized_model
    from evidence_prices import MODEL_CODE
    from price_comparison import _matches_label
    requested=MODEL_CODE.findall(labels[0])
    if len(requested)!=1 or not (stem:=re.match(r"[a-z]+\d+",_normalized_model(requested[0]))):
        return False
    siblings={_normalized_model(c) for c in MODEL_CODE.findall(title)
              if re.match(stem[0]+r"(?!\d)",_normalized_model(c))}
    if len(siblings)<2:
        return False
    for label in labels:
        codes=MODEL_CODE.findall(label)
        if len(codes)!=1 or (selected:=_normalized_model(codes[0])) not in siblings:
            continue
        # Remove sibling identifiers only. Keep brand, product type and
        # accessory words so a tip or case cannot become the device.
        others=siblings-{selected}
        candidate=MODEL_CODE.sub(lambda m:"·" if _normalized_model(m[0]) in others else m[0],title)
        candidate=re.sub(r"\s*[/&]?\s*·\s*[/&]?\s*"," ",candidate)
        if _matches_label(label,candidate):
            return True
    return False


_PAID_WORDS=re.compile(r"\b(?:DDP|delivered duty paid|(?:tariffs?|import (?:charges|duties)|dut(?:y|ies)) (?:included|prepaid))\b",re.I)


def _product_search(term,key,deadline,*,relevance=False,stem=False,ddp=False,choice=False):
    """Discover listing IDs only. All details must pass the original query."""
    from ali_seller_search import safe_catalog_label
    from ali_chart_catalog import _seller_terms, _seller_identity
    from ali_variant_tables import expand_series_title, option_search_term
    from evidence_prices import MODEL_CODE
    from price_comparison import _matches_label
    if (not safe_catalog_label(term)
            or time.monotonic()<PAUSED or time.monotonic()+1.5>deadline):
        return []
    # Sellers often put the selected color, size or model suffix in their
    # SKU table only. Never use a family title as evidence for that option.
    family=option_search_term(term)
    codes=MODEL_CODE.findall(term)
    # An exact bundle code may be in the title even when its requested
    # plug, color or pack is listed only in the SKU table.
    model=MODEL_CODE.sub(codes[0],family) if len(codes)==1 and len(MODEL_CODE.findall(family))==1 else ""
    labels=tuple(dict.fromkeys(q for q in (term,model,family,*_seller_terms(term)) if q))
    params={"query":term,"country_code":"US"}
    if choice:
        # A separate pool of merchants for service discovery. Choice is
        # never used as evidence of freight, tax, duty or SKU identity.
        params["query"]=family if family and safe_catalog_label(family) else term
        params["choice"]="true"
    elif ddp:
        # A shipping term is for discovery only. It must never be part of
        # the product identity or establish a seller's actual duty terms.
        label=family if family and safe_catalog_label(family) else term
        params["query"]=label+" DDP"
    elif stem:
        # A marketplace may only index the base model. The search response
        # supplies identifiers, never the model suffix, price or plug.
        base=_seller_terms(term)[-1].strip()
        if (not base or base.casefold() in (term.casefold(),family.casefold())
                or not safe_catalog_label(base)):
            return []
        params["query"]=base
    elif not relevance:
        params["sort_by"]="price_low_to_high"
    elif family and safe_catalog_label(family):
        # Default ordering can surface the complete item when price sorting
        # returned only accessories. Never broaden an unsafe original query.
        params["query"]=family
    try:
        data=_free_lookup("/aliexpress/v2/search?"+urlencode(params),key,deadline)
    except (OSError,HTTPException,ValueError,RecursionError):
        return None if ddp or choice else []
    if data.get("currency")!="USD" or not isinstance(data.get("results"),list):
        return None if ddp or choice else []
    output={}
    for row in data["results"][:60]:
        if not isinstance(row,dict) or not isinstance(row.get("title"),str) or len(row["title"])>600:
            continue
        num=str(row.get("id",""))
        if not NUMBER.fullmatch(num):
            continue
        if choice and row.get("is_choice") is not True:
            continue
        title=expand_series_title(row["title"]) if codes else row["title"]
        rank=next((i for i,q in enumerate(labels) if _matches_label(q,title)),None)
        if rank is None and codes and _shared_title(labels,title):
            rank=len(labels)
        if rank is not None:
            labels_text=title+" "+str(row.get("tags") or "")[:500]
            signal=bool(_PAID_WORDS.search(labels_text) and not re.search(
                r"\b(?:no|not|without|excluding|excluded|except|DDU|DAP)\b",labels_text,re.I))
            output.setdefault(num,(_seller_identity(str(row.get("store_name") or "")),rank,signal,
                                   row.get("is_choice") is True))
    # Advertised price order often puts spare parts ahead of the actual kit.
    # Prefer distinct shops named for the requested brand, keeping other leads.
    brand=_seller_identity(term.split()[0])
    order=sorted(output,key=lambda n:(not output[n][2],output[n][1] if codes and (ddp or choice) else output[n][1]>0,
        ddp and not output[n][3],not bool(output[n][0]),
        not (len(brand)>=4 and output[n][0].startswith(brand)),output[n][1]))
    return [(n,output[n][0]) for n in order]


def _detail_leads(term,anchors,items):
    """Check proven stores and the two cheapest independent ads, even on a tie.

    The ad supplies a listing identity only. The selected option, seller and
    eligibility must all be verified anew by the detail response.
    """
    from ali_reference_prices import _candidate_stores, _item_id
    from ali_chart_catalog import _seller_identity
    from price_comparison import _binding
    leads=list(_leads(term,anchors,items))[:3]
    seen={n for n,_ in leads}
    ads=_candidate_stores(term,items,set())
    # A family title can omit the requested suffix. Keep the two cheapest
    # sellers even when the exact option was previously confirmed only by
    # its SKU. A duplicate must not consume another detail request.
    prices={}
    for r in items:
        n=r.get("listingId")
        if (not n or not r.get("title") or not r.get("store") or r.get("currency")!="USD"
                or type(r.get("price")) not in (int,float) or not 0<r["price"]<10**7
                or not NUMBER.fullmatch(str(n)) or _item_id(r.get("url"))!=n):
            continue
        if n not in ads and _binding(term,r,anchors):
            ads[n]=_seller_identity(r["store"])
        if n in ads:
            prices[n]=r["price"]
    stores={seller for _,seller in leads}
    for number in sorted(prices,key=lambda n:(prices[n],n)):
        if number not in seen and ads[number] not in stores:
            leads.append((number,ads[number]))
            stores.add(ads[number])
            if len(leads)>=5:
                break
    return leads


def _search_once(ident,term,key,deadline,*,relevance=False,stem=False,ddp=False,choice=False):
    """Share simultaneous name searches, including when a lookup returns no usable IDs."""
    if choice:
        ident=(*ident,"choice")
    elif ddp:
        ident=(*ident,"ddp")
    elif stem or relevance:
        ident=(*ident,"stem" if stem else "relevance")
    with LOCK:
        if (hit:=SEARCH_HINTS.get(ident)) and hit[0]>time.monotonic():
            return hit[1]
        if time.monotonic()<PAUSED or time.monotonic()+1.5>deadline:
            return ()
        active=SEARCH_PENDING.get(ident)
        if not active:
            SEARCH_PENDING[ident]=job=Future()
    if active:
        try:
            return active.result(timeout=max(0,deadline-time.monotonic()))
        except TimeoutError:
            return []
    leads=()
    interrupted=True
    try:
        # Keep IDs only. A later duty check can skip sellers already visited
        # without repeating the search or trusting an advertised amount.
        mode={"choice":True} if choice else {"ddp":True} if ddp else {"stem":True} if stem else {"relevance":relevance}
        response=_product_search(term,key,deadline,**mode)
        interrupted=response is None
        leads=tuple((response or ())[:60])
        return leads
    finally:
        with LOCK:
            SEARCH_PENDING.pop(ident,None)
            # A result still needs a fresh detail/option match before it is
            # eligible for a later refresh. Do not retain search amounts.
            SEARCH_HINTS[ident]=(time.monotonic()+(300 if leads else 45),leads,interrupted)
            SEARCH_HINTS.move_to_end(ident)
            while len(SEARCH_HINTS)>128:
                SEARCH_HINTS.popitem(last=False)
            job.set_result(leads)


def _identity(term,key):
    return (sha256(key.encode()).digest(),sha256(" ".join(term.casefold().split()).encode()).digest())


def _remember_matches(ident,matched):
    """Keep a partial response from deleting other recent seller identities."""
    if not matched:
        return
    with LOCK:
        clock=time.monotonic()
        expires,previous=VERIFIED_IDS.get(ident,(0,()))
        prior=dict(previous) if expires>clock else {}
        merged=tuple({**matched,**prior}.items())[:MAX_SAVED]
        # A failed recheck must not extend that ID's original lifetime.
        until=expires if any(n not in matched for n,_ in merged) else clock+43200
        VERIFIED_IDS[ident]=(until,merged)
        VERIFIED_IDS.move_to_end(ident)
        while len(VERIFIED_IDS)>128:
            VERIFIED_IDS.popitem(last=False)


def _recheck_leads(term,leads,previous,remembered):
    """Reopen saved exact listings alongside the current search's candidates.

    An identity supplies no amount, variant assumption or delivery terms.
    Match the seller again on every detail read, including regional aliases.
    """
    from ali_reference_prices import _item_id
    saved=dict(_leads(term,remembered,()))
    aliases={}
    for row in remembered:
        number,canonical=_item_id(row.get("url")),_item_id(row.get("globalUrl"))
        if number and canonical:
            aliases[number]=canonical
    for number,seller in previous:
        saved.setdefault(number,seller)
    exact,fresh=[],[]
    seen=set()
    # Always reopen the saved regional URL, even when today's ad uses the
    # global alias. A different ad seller cannot replace its known identity.
    for number,seller in [*saved.items(),*leads]:
        canonical=aliases.get(number,number)
        if canonical in seen:
            continue
        (exact if number in saved else fresh).append((number,seller))
        seen.add(canonical)
    # Start one wave of exact IDs first, while keeping space for new stores.
    return (exact[:3]+fresh[:2]+exact[3:]+fresh[2:])[:MAX_SAVED]


def _read_details(term,leads,key,deadline,started=None,*,visited=None,stores_read=None,read_ids=None):
    from ali_chart_catalog import _seller_identity
    from ali_live_offers import parse_product
    started=started or {}
    jobs={started.get(number) or WORKERS.submit(_detail,number,key,deadline):(number,seller) for number,seller in leads}
    ready,pending=wait(jobs,timeout=max(0,deadline-time.monotonic()-.05))
    for job in pending:
        job.cancel()
    rows,checks,matched=[],[],{}
    read=0
    for job,(number,seller) in jobs.items():
        if job not in ready or job.cancelled() or job.exception() or not job.result():
            continue
        body,stamp=job.result()
        if not isinstance(body.get("store"),dict):
            continue
        if visited is not None and body.get("id") and str(body["id"])==str(body.get("canonical_id")):
            visited.add(str(body["id"]))
        actual=_seller_identity(str(body["store"].get("name","")))
        if not actual or seller and actual!=seller:
            continue
        read+=1
        if read_ids is not None:
            read_ids.add(number)
        if stores_read is not None:
            stores_read.add(actual)
        promos=[]
        options=parse_product(term,number,body,stamp,variant_checks=promos,unavailable=promos)
        if options or promos:
            matched[number]=actual
            rows.extend(options)
            checks.extend(promos)
    return rows,checks,matched,read


def _untried(hints,visited,ranked,limit):
    """Prefer independent sellers. One failed listing need not rule out the shop."""
    seen=set(visited)
    stores={seller for _,seller in ranked if seller}
    first,other=[],[]
    for number,seller in hints:
        if number in seen:
            continue
        seen.add(number)
        (other if seller and seller in stores else first).append((number,seller))
        if seller:
            stores.add(seller)
    return (first+other)[:limit]


def _discovery_order(ident,hints):
    """Keep successful matches and rotate past already inspected nonmatches.

    Saved exact IDs get their own recheck. A prior failure for another
    variant must not exclude this product. Only order this search's leads.
    """
    clock=time.monotonic()
    with LOCK:
        expiry,matched=VERIFIED_IDS.get(ident,(0,()))
        known=set(dict(matched)) if expiry>clock else set()
        def rank(pair):
            number=pair[0]
            cached=CACHE.get((ident[0],number))
            return bool(number not in known and cached and cached[0]>clock)
        return sorted(hints,key=rank)


def _hints(ident,mode):
    with LOCK:
        hit=SEARCH_HINTS.get((*ident,mode))
        return hit[1] if hit and hit[0]>time.monotonic() else ()


def _shops(rows,*,covered=False):
    """US route coverage is a search hint, never a ZIP-specific checkout."""
    from ali_chart_catalog import _seller_identity
    return {_seller_identity(r["store"]) for r in rows
            if r.get("store") and not r.get("comparisonOnly") and r.get("newShopper") is False
            and r.get("shipsFrom")=="China" and r.get("originCountry") in (None,"CN")
            and not r.get("dutyConflict") and (not covered or (
                r.get("dutyIncluded") and r.get("dutyBasis") and r.get("countryShipping") is not None))}


def _order(row):
    return row.get("price") or float("inf"),row["url"],row["sku"]


def _references(checks):
    # Stock is per warehouse. Preserve distinct disabled SKUs, putting
    # explicit destination restrictions before out-of-stock warehouse rows.
    inactive=[r for r in checks if r.get("availabilityReason")]
    promo=[r for r in checks if not r.get("availabilityReason")]
    def rank(row):
        return (row["availabilityReason"]!="no-us-shipping",
                row.get("shipsFrom") not in ("United States","China"),_order(row))
    return {k:v for k,v in (("unavailableOptions",sorted(inactive,key=rank)[:96]),
                            ("variantChecks",sorted(promo,key=_order)[:24])) if v}


def _comparison(term,row):
    from ali_live_offers import selection_key, _VOLTAGE
    # Compare the requested model/plug only. The original voltage label
    # remains on each seller, never copied to another merchant's SKU.
    if not _VOLTAGE.search(term):
        label=re.sub(r"\b100v?\s*[-–]\s*240v\s+(?=us[ -]*plug\b)","",row.get("variant",""),flags=re.I)
        row={**row,"variant":label}
    return selection_key(row)


def _keep_options(rows):
    # Reserve space for independent sellers and explicit duty statements
    # before filling remaining slots with low-price sibling options.
    from ali_chart_catalog import _seller_identity
    if len(rows)<=24:
        return sorted(rows,key=_order)
    from ali_route_policy import current_codes, search_priority
    codes=current_codes()
    def rank(row):
        # This only reserves evidence slots. A national rate never becomes
        # the verified checkout charge or a reason to add duty twice.
        shipping=row.get("countryShipping")
        route=shipping is not None and row.get("shipsFrom")=="China" and not row.get("dutyConflict")
        return (not (route and row.get("_postedRates")),not (route and row.get("dutyIncluded")),
                not row.get("dutyIncluded"),not route,search_priority(row,codes),
                row["price"]+shipping if route else float("inf"),_order(row))
    keep={}
    for row in sorted(rows,key=rank):
        keep.setdefault(_seller_identity(row["store"]),row)
    chosen=list(keep.values())[:24]
    return sorted((chosen+sorted((r for r in rows if r not in chosen),key=_order))[:24],key=_order)


def _other_sellers(term,known,market,key,deadline,limit,checked=(),visited=(),merchants=(),*,targeted=False):
    """Prefer independent sellers, then recheck distinct listings from known shops.

    Only the normalized product name and public IDs leave the server.
    Validate each candidate against the original option, never a sibling's
    checkout, a search snippet, a country average or a new-customer price.
    """
    from ali_chart_catalog import _seller_identity
    from ali_reference_prices import _item_id
    from concurrent.futures import CancelledError
    remaining=deadline-time.monotonic()
    if remaining<.6:
        return [],{"alternativeInterrupted":True}
    # Requests are dispatched at least 550 ms apart even across users.
    # Leave time for the final HTTP response and the seller evidence pass.
    limit=min(limit,max(1,int((remaining-1.5)/.55)))
    # The detail request covers an entire listing. Don't spend another
    # slot on its regional alias, even for a disabled or promotional SKU.
    # Only a regular offer has already covered the seller.
    regular=[r for r in known if not r.get("comparisonOnly")]
    ids={_item_id(r[k]) for r in [*known,*checked] for k in ("url","globalUrl") if r.get(k)}
    ids.update(visited)
    prior={_seller_identity(r["store"]) for r in regular}
    stores_read=set(merchants)|prior
    stores=set(prior)
    previous=set(ids)
    selections={_comparison(term,r) for r in known}-{None}
    ident=_identity(term,key)
    try:
        items=market.result(timeout=0).get("items",[])
    except (CancelledError,TimeoutError,RuntimeError,OSError,ValueError,HTTPException):
        items=[]
    leads=[]
    deferred=[]
    started={}
    def add(candidates):
        for number,seller in candidates:
            if len(leads)>=limit:
                break
            if number in ids:
                continue
            ids.add(number)
            if seller and seller in stores:
                # One store can publish multiple item IDs for the same option.
                # Hold these until independent shops have had their slots.
                deferred.append((number,seller))
                continue
            if seller:
                stores.add(seller)
            leads.append((number,seller))
            # Open known IDs during the next catalog read. Otherwise a slow
            # keyword fallback can leave no time to read these sellers.
            started[number]=WORKERS.submit(_detail,number,key,deadline)
    # Reserve part of the remaining budget for the targeted duty search.
    # Results can be ordinary products even when the query includes DDP.
    duty=_discovery_order(ident,_hints(ident,"ddp"))
    # The first detail wave may be cached and finish before its keyword
    # requests. Join the existing DDP read while trying other sources.
    with LOCK:
        waiting=SEARCH_PENDING.get((*ident,"ddp")) if targeted and not duty else None
    add(_untried(duty,ids,[(None,s) for s in stores],min(3,(limit+1)//2)))
    choice=()
    if targeted and len(leads)<limit:
        # Search a second catalog pool for sellers using platform logistics.
        # IDs compete for the original 12 slots. Never buy more API capacity.
        choice=_hints(ident,"choice")
        if not choice and time.monotonic()+3<deadline:
            choice=_search_once(ident,term,key,min(deadline-2,time.monotonic()+2.5),choice=True)
        choice=_discovery_order(ident,choice)
        if not duty:
            if waiting:
                try:
                    waiting.result(timeout=max(0,min(1.6,deadline-time.monotonic()-3)))
                except (TimeoutError,CancelledError):
                    pass
            duty=_discovery_order(ident,_hints(ident,"ddp"))
            add(_untried(duty,ids,[(None,s) for s in stores],min(3,(limit+1)//2)))
        add(_untried(choice,ids,[(None,s) for s in stores],min(3,limit-len(leads))))
    # Do not let an old anchor displace the cheapest unread ad for its shop.
    add(_leads(term,(),[r for r in items if str(r.get("listingId")) not in ids]))
    # Reuse the discovery pass before spending time on another keyword
    # search. Only IDs and shop identities are cached, never ad prices.
    with LOCK:
        cached=[pair for group in (ident,(*ident,"relevance"),(*ident,"stem"))
                if (hit:=SEARCH_HINTS.get(group)) and hit[0]>time.monotonic()
                for pair in hit[1] if pair[1]]
    add(_discovery_order(ident,cached))
    add(duty)
    add(choice)
    if len(leads)<limit:
        add(_search_once(ident,term,key,deadline-1.4))
    if len(leads)<limit and time.monotonic()+3<deadline:
        # Color, size, capacity, pack and plug may all be option-only fields.
        add(_search_once(ident,term,key,deadline-1.4,relevance=True))
    if len(leads)<limit and time.monotonic()+3<deadline:
        add(_search_once(ident,term,key,deadline-1.4,stem=True))
    leads.extend(deferred[:limit-len(leads)])
    opened=set()
    rows,checks,_,read=_read_details(term,leads,key,deadline,started,stores_read=stores_read,read_ids=opened)
    # Two regional links can resolve to a single listing. Admit only one
    # link per selected SKU and never reopen an already covered alias.
    aliases={}
    def comparable(row):
        if (_item_id(row["globalUrl"]) in previous
                or aliases.setdefault((row["globalUrl"],row["sku"]),row["url"])!=row["url"]):
            return False
        selection=_comparison(term,row)
        if not selection:
            return False
        if not selections or selection in selections:
            return True
        # Don't let a first seller's free-form option name prevent an
        # independent exact model from entering its own comparison group.
        # parse_product already checked every requested attribute on the SKU.
        from evidence_prices import MODEL_CODE
        from ali_live_offers import _model_text
        codes=MODEL_CODE.findall(term)
        # A generic product name doesn't select the first store's color.
        # Keep other validated options in their own selection groups.
        return not codes or (len(codes)==1 and {_model_text(c) for c in MODEL_CODE.findall(row["variant"])}=={_model_text(codes[0])}
                and any(selection[1:]==s[1:] for s in selections))
    output=[r for r in rows if r.get("shipsFrom")=="China"
            and r.get("originCountry") in (None,"CN") and not r.get("dutyConflict")
            and comparable(r)]
    verified={_item_id(r["url"]):_seller_identity(r["store"]) for r in output}
    # An exact item may be restricted to another warehouse, or its
    # shipment may have no US rate. Keep it in the research-only list.
    for row in rows:
        if row in output or row.get("dutyConflict") or row.get("shipsFrom")=="China":
            continue
        reason="other-origin" if row.get("shipsFrom") else "no-shipping-rate"
        if row.get("shipsFrom") or row.get("countryShipping") is None:
            checks.append(dict(row,comparisonOnly=True,availabilityReason=reason))
    refs=_references([r for r in checks if comparable(r)])
    _remember_matches(ident,{**verified,**{_item_id(r["url"]):_seller_identity(r["store"])
                                           for group in refs.values() for r in group}})
    refreshed={}
    if targeted:
        with LOCK:
            for group in ("ddp","choice"):
                recent=SEARCH_HINTS.get((*ident,group))
                if recent and recent[0]>time.monotonic() and not any(recent[2:]):
                    refreshed["_"+group+"Count"]=len(recent[1])
    return output,{**refreshed,"alternativeListings":len(leads),"alternativeRead":read,"allDetailStores":len(stores_read),
                   "ddpAdditionalRead":len(opened.intersection(n for n,_ in duty)),
                   "choiceAdditionalRead":len(opened.intersection(n for n,_ in choice)),
                   **{"_"+name:values for name,values in refs.items()},
                   "alternativeSellers":len(set(verified.values())-prior),"alternativeInterrupted":read<len(leads)}


def start_others(term,source,market,quantity,deadline,*,attempted=0):
    # No extra name searches for background refreshes or offline reports.
    attempted=max(attempted,source.get("detailAttempts",0))
    if (market is None or attempted>=MAX_DETAILS or quantity not in (None,1) or source.get("supplierOnly")
            or not isinstance(term,str) or not term.strip() or len(term)>180):
        return None
    key=_key()
    if not key or time.monotonic()<PAUSED:
        return None
    known=[r for r in source.get("liveOptions",()) if r.get("sourceMethod")=="Omkar"
           and r.get("newShopper") is False and r.get("shipsFrom")=="China"
           and r.get("variant") and r.get("store") and r.get("sku") and r.get("url")
           and not r.get("dutyConflict")]
    from ali_chart_catalog import _sku_anchors
    from ali_sourcing import _fresh
    from site_products import boundary
    clock=boundary(now())
    checked=[r for k in ("variantChecks","unavailableOptions") for r in source.get(k,())
             if isinstance(r,dict) and r.get("sourceMethod")=="Omkar" and r.get("comparisonOnly") is True
             and (r.get("newShopper") is True and r.get("priceBasis")=="new-shopper"
                  if k=="variantChecks" else bool(r.get("availabilityReason")))
             and _fresh(r.get("checkedAt"),clock) and (boundary(r.get("expiresAt")) or clock)>clock
             and _sku_anchors([r])]
    if not known:
        # A restricted listing is a valid search hint, never a regular
        # price. Recheck different shops even when the first has no stock.
        known=checked
    targeted=bool(source.get("ddpSearch"))
    if not targeted and (not known or len(_shops(known,covered=True))>=TARGET_STORES):
        return None
    if targeted and not known:
        from ali_seller_search import safe_catalog_label
        if not safe_catalog_label(term):
            return None
    return COMPARISONS.submit(_other_sellers,term,known,market,key,deadline,MAX_DETAILS-attempted,checked,
                              source.get("_detailVisited",()),source.get("_detailMerchants",()),targeted=targeted)


def lookup(term,anchors,market,deadline,*,remembered=(),duty_search=False):
    from ali_reference_prices import _identities, _item_id
    key=_key()
    if not key or not isinstance(term,str) or not term.strip() or len(term)>180:
        return {}
    # A scheduled check omits the marketplace search. Remember only the IDs
    # and seller identities that yielded actual matches for this product.
    # Never replay a price/variant/ZIP or retain raw query text here.
    ident=_identity(term,key)
    with LOCK:
        expires,previous=VERIFIED_IDS.get(ident,(0,()))
        if expires<=time.monotonic():
            VERIFIED_IDS.pop(ident,None)
            previous=()
    # Start exact product IDs during marketplace discovery, rather than
    # consuming up to 3.2 seconds of the detail window waiting for ads.
    remembered=_identities([*remembered,*anchors])
    exact=_recheck_leads(term,[],previous,remembered)
    # All five visible sellers get the same deadline before the ad search.
    # The free-account reservations and global request pacing still apply.
    started={n:WORKERS.submit(_detail,n,key,deadline) for n,_ in exact[:5]}
    hints_job=None
    duty_job=choice_job=None
    # Overlap the first free catalog search with the existing detail and
    # ad reads. Sequential requests can leave no time to open a second shop.
    # Background refreshes still submit no keywords, only known IDs.
    if duty_search and market is not None and deadline-time.monotonic()>5 and time.monotonic()>=PAUSED:
        from ali_seller_search import safe_catalog_label
        if safe_catalog_label(term):
            duty_job=DISCOVERY.submit(_search_once,ident,term,key,deadline-.35,ddp=True)
    if market is not None and len(started)<TARGET_STORES and deadline-time.monotonic()>8.5:
        from ali_chart_catalog import _seller_terms
        from ali_variant_tables import option_search_term
        base=_seller_terms(term)[-1]
        short=base.casefold() not in (term.casefold(),option_search_term(term).casefold())
        mode={"stem":True} if short and started else {}
        hints_job=DISCOVERY.submit(_search_once,ident,term,key,deadline-3,**mode)
    if duty_job and deadline-time.monotonic()>7:
        choice_job=DISCOVERY.submit(_search_once,ident,term,key,deadline-.35,choice=True)
    items=[]
    if market is not None:
        try:
            items=market.result(timeout=max(0,min(3.2,deadline-time.monotonic()-4))).get("items",[])
        except (OSError,TimeoutError,ValueError,RuntimeError):
            pass
    # Ad amounts order new leads only. They cannot outrank known exact IDs
    # or set a comparison price without a new selected-option detail match.
    amounts={r["listingId"]:r["price"] for r in items if r.get("listingId") and type(r.get("price")) in (float,int)}
    leads=sorted(_detail_leads(term,anchors,items),key=lambda pair:amounts.get(pair[0],float("inf")))
    ranked=_recheck_leads(term,leads,previous,remembered)
    visited={n for n,_ in ranked}
    visited.update(_item_id(r.get("globalUrl")) for r in remembered if _item_id(r.get("url")) in visited)
    if hints_job and len(ranked)<5:
        try:
            hints=hints_job.result(timeout=min(1.5,max(0,deadline-time.monotonic()-5.5)))
        except (TimeoutError,OSError,ValueError,RuntimeError):
            hints=[]
        # Before reading the first set of details, we only know aliases from
        # prior records. Use separately named merchants for these early slots.
        stores={s for _,s in ranked if s}
        for n,s in _discovery_order(ident,hints):
            if n in visited or not s or s in stores:
                continue
            ranked.append((n,s))
            visited.add(n)
            stores.add(s)
            if len(ranked)>=5:
                break
    merchants=set()
    opened=set()
    # Keep the price-first and known seller checks. Use unfilled slots for
    # duty discovery when those results have already arrived.
    if duty_job and len(ranked)<5:
        try:
            duty=duty_job.result(timeout=min(.8,max(0,deadline-time.monotonic()-5)))
        except (TimeoutError,OSError,ValueError,RuntimeError):
            duty=()
        for number,seller in _untried(_discovery_order(ident,duty),visited,ranked,5-len(ranked)):
            if seller and any(s==seller for _,s in ranked):
                continue
            ranked.append((number,seller))
            visited.add(number)
    rows,checks,matched,read=_read_details(term,ranked,key,deadline,started,visited=visited,stores_read=merchants,
                                          read_ids=opened)
    if market is not None:
        # A real but incomplete match, disabled SKU or welcome price should
        # not end the search. If a full search timeout plus a detail read
        # would risk losing a useful response, the independent delivery pass
        # continues from these IDs and the same cached search results.
        modes=[{},{"relevance":True},{"stem":True}]
        if duty_job:
            modes.insert(0,{"ddp":True})
            if choice_job:
                modes.insert(1,{"choice":True})
        for mode in modes:
            regular=_shops(rows)
            remaining=deadline-time.monotonic()
            # On a warm lookup the first few details may all be cached.
            # Leave the remaining live requests to the independent seller
            # pass, where they have fresh time and duplicates are excluded.
            if duty_job and len(ranked)>=TARGET_STORES and (regular or checks or choice_job):
                break
            if (len(ranked)>=MAX_DETAILS or remaining<=1.5 or len(regular)>=TARGET_STORES
                    or len(ranked)>=MAX_SAVED and remaining<5.5
                    or (regular or checks) and remaining<7):
                break
            hints=_search_once(ident,term,key,deadline-1,**mode)
            # Avoid spending scarce slots on another ad for a matched shop.
            # A failed or promotional offer can still have a regular sibling.
            fresh=[(n,s) for n,s in hints if not s or s not in regular]
            cap=min(MAX_DETAILS-len(ranked),3 if mode.get("ddp") else 5 if not mode or regular else MAX_DETAILS)
            batch=_untried(_discovery_order(ident,fresh),visited,ranked,cap)
            if not batch:
                continue
            ranked.extend(batch)
            visited.update(n for n,_ in batch)
            more,other,found,completed=_read_details(term,batch,key,deadline,visited=visited,stores_read=merchants,
                                                      read_ids=opened)
            read+=completed
            rows.extend(more)
            checks.extend(other)
            matched.update(found)
        _remember_matches(ident,matched)
    result={"liveOptions":_keep_options(rows),"detailAttempts":len(ranked),"detailRead":read,
            "detailStores":len(merchants),"_detailVisited":sorted(n for n in visited if n),
            "_detailMerchants":sorted(merchants)}
    if duty_job:
        with LOCK:
            hit=SEARCH_HINTS.get((*ident,"ddp"))
            duty=hit[1] if hit and hit[0]>time.monotonic() else ()
        completed=hit and hit[0]>time.monotonic() and not any(hit[2:])
        result["ddpSearch"]={"status":"completed" if duty else "no-results" if completed else "interrupted",
                             "candidates":len(duty),"opened":len(opened.intersection(n for n,_ in duty))}
        if choice_job:
            pool=_hints(ident,"choice")
            result["choiceSearch"]={"candidates":len(pool),"opened":len(opened.intersection(n for n,_ in pool))}
    result.update(_references(checks))
    if not result["liveOptions"] and time.monotonic()<min(PAUSED,FREE_LIMIT_UNTIL):
        result["optionCheck"]="free-limit"
    return result

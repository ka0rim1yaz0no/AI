"""Quantity-specific Alibaba.com offers through Omkar's free product API.

Only public catalog terms and numeric listing IDs leave the server. Public
offer data can be shared. Quantity, ZIP, tax and delivery decisions cannot.
"""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError, wait
from datetime import timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
import json
import os
import re
import threading
import time
from urllib.parse import urlencode, urlsplit

from sources import now
from site_products import boundary


HOST = "alibaba-scraper.omkar.cloud"
CHECKOUT_FILE=Path("/var/lib/aissistly/alibaba-checkouts.json")
FREE_LIMIT = 1000
MAX_ITEMS = 5
EXTRA_ITEMS = 7
POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="b2b-prices")
DETAILS = ThreadPoolExecutor(max_workers=5, thread_name_prefix="b2b-product")
DDP_SEARCH = ThreadPoolExecutor(max_workers=2, thread_name_prefix="b2b-ddp")
LOCK = threading.Lock()
GATE = threading.Lock()
ACTIVE = {}
CACHE = OrderedDict()
NEXT = PAUSED = IN_FLIGHT = 0
# Scheduling hint only. Every request still performs a fresh, serialized
# free-plan check before dispatch, including concurrent searches.
FREE_SLOTS = None
PAUSE_REASON = "limit"
ITEM = re.compile(r"/product-detail/[\w.~-]*_([0-9]{6,22})\.html/?")
PLUG = re.compile(r"\b(US|USA|UK|EU|AU|CN)[ -]*(?:type[ -]+)?plugs?\b|\bplug(?:[ -]+type)?\s*[:=-]?\s*(US|USA|UK|EU|AU|CN)\b",re.I)
UNITS = {"pcs":"piece","pc":"piece","pieces":"piece","piece":"piece","sets":"set","set":"set",
         "pairs":"pair","pair":"pair","boxes":"box","box":"box","pack":"pack","packs":"pack",
         "bags":"bag","bag":"bag","units":"unit","unit":"unit","meters":"meter","meter":"meter",
         "kilograms":"kg","kg":"kg","kilogram":"kg","rolls":"roll","roll":"roll","cartons":"carton",
         "carton":"carton","lots":"lot","lot":"lot","bottles":"bottle","bottle":"bottle"}


class Unavailable(Exception):
    pass


def _pause(reason):
    global PAUSED, PAUSE_REASON
    PAUSE_REASON = reason
    PAUSED = time.monotonic()+300
    raise Unavailable(reason)


def _get(path, key, deadline):
    remaining = deadline-time.monotonic()
    if remaining < .4:
        raise Unavailable("interrupted")
    conn = HTTPSConnection(HOST, timeout=min(remaining, 15 if "/search?" in path else 7))
    try:
        conn.request("GET",path,headers={"API-Key":key,"Accept":"application/json"})
        res = conn.getresponse()
        if res.status in (401,403):
            _pause("not-configured")
        if res.status in (402,429):
            _pause("limit")
        if res.status!=200:
            raise Unavailable("interrupted")
        raw = res.read(3_000_001)
        if len(raw)>3_000_000:
            raise Unavailable("interrupted")
        data = json.loads(raw)
        if not isinstance(data,dict):
            raise Unavailable("interrupted")
        return data
    finally:
        conn.close()


def free_remaining(usage):
    # https://www.omkar.cloud/docs/api — a separate plan for each API.
    if not isinstance(usage,dict) or (usage.get("api"),usage.get("plan"),usage.get("status")) != (
            "alibaba-scraper","Free","active"):
        return 0
    cap,used,left = (usage.get(k) for k in ("requests_limit","requests_used","requests_remaining"))
    if (not all(type(x) is int for x in (cap,used,left)) or not 0<cap<=FREE_LIMIT or
            used<0 or left<=0 or used+left!=cap):
        return 0
    return left


def _read(path, deadline):
    global NEXT, IN_FLIGHT, FREE_SLOTS
    from ali_live_lookup import _key
    key = _key()
    if not key:
        raise Unavailable("not-configured")
    # Serialize dispatch, including the free balance check. Different API
    # hosts have separate allowances. Never follow redirects or upgrade.
    if not GATE.acquire(timeout=max(0,deadline-time.monotonic())):
        raise Unavailable("interrupted")
    try:
        if time.monotonic()<PAUSED:
            raise Unavailable(PAUSE_REASON)
        if NEXT>deadline-.5:
            raise Unavailable("interrupted")
        time.sleep(max(0,NEXT-time.monotonic()))
        balance = _get("/account/usage",key,min(deadline,time.monotonic()+3))
        left = free_remaining(balance)
        FREE_SLOTS = max(0,left-IN_FLIGHT-1)
        if not left:
            _pause("limit")
        if left<=IN_FLIGHT:
            raise Unavailable("limit")
        start = time.monotonic()
        NEXT = start+.6
        if start<PAUSED:
            raise Unavailable(PAUSE_REASON)
        IN_FLIGHT += 1
    finally:
        GATE.release()
    try:
        return _get(path,key,deadline)
    finally:
        with GATE:
            IN_FLIGHT-=1


def _positive(value):
    try:
        number = Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError):
        return None
    return number if number.is_finite() and 0<number<=10**8 else None


def _count(value):
    n = _positive(value)
    return int(n) if n and n==n.to_integral_value() else None


def _money(value):
    return float(value.quantize(Decimal(".01"),rounding=ROUND_HALF_UP))


def _text(value, limit=220):
    if not isinstance(value,str) or re.search(r"[\x00-\x08<>@]|https?://",value,re.I):
        return ""
    return " ".join(value.split())[:limit]


def _unit(label):
    return UNITS.get(_text(label).lower())


def _item(row):
    code = str(row.get("id",""))
    try:
        parts = urlsplit(row.get("link") or "")
    except (ValueError,TypeError):
        return None
    match = ITEM.fullmatch(parts.path)
    if (parts.scheme!="https" or parts.netloc not in {"www.alibaba.com","alibaba.com"}
            or not match or match[1]!=code):
        return None
    return code, "https://"+parts.netloc+parts.path


def _subject(term,title):
    from product_prices import storage_synonyms,words
    from alibaba_search import _SECONDARY, _listing_subject
    title = _listing_subject(term, title)
    if not title:
        return ""
    # A DDP keyword search often returns freight agents naming the products
    # they carry. Such advertisements cannot supply a goods price or duty.
    if re.search(r"\b(?:freight forward\w*|customs broker\w*|(?:logistics?|shipping|cargo|freight|courier)"
                 r" (?:services?|agents?|forward\w*|compan(?:y|ies)))\b",title,re.I):
        return ""
    extras=(words(title)-words(term)) & _SECONDARY
    # Some translations use "packaging cubes" alongside "packing cubes".
    if extras=={"packaging"} and storage_synonyms(term,title) and re.search(
            r"\bpackaging cubes?\b",title,re.I) and not re.search(
            r"\b(?:only|empty|boxes|labels?|wrappers?|supplies)\b",title,re.I):
        return re.sub(r"\bpackaging cubes?\b|\bpackaging$","",title,flags=re.I)
    return "" if extras else title


def _discovery_term(term):
    """Relax options only for discovery. Keep explicit part numbers intact."""
    from ali_variant_tables import option_search_term
    from product_prices import MODEL_CODE, safe_name
    from ali_seller_search import safe_catalog_label
    _,without_plug=_plug_search(term)
    base=option_search_term(without_plug or term)
    if MODEL_CODE.findall(base)!=MODEL_CODE.findall(term):
        base=without_plug
    if (base and base.casefold()!=term.casefold() and safe_name(base)==base
            and safe_catalog_label(base) and re.search(r"[^\W\d_]{3}",base)):
        return base
    return ""


def _alternate_term(term):
    """Look for product families whose bundle codes exist only in SKU tables."""
    from ali_chart_catalog import _seller_terms
    from ali_seller_search import safe_catalog_label
    from product_prices import MODEL_CODE, safe_name
    for family in _seller_terms(term):
        if (family and family.casefold()!=term.casefold() and MODEL_CODE.search(family)
                and safe_name(family)==family and safe_catalog_label(family)):
            return family
    return _discovery_term(term)


def _ddp_query(term):
    """A public product family plus the trade term. Never send buyer details."""
    from ali_chart_catalog import _seller_terms
    from ali_seller_search import safe_catalog_label
    from product_prices import safe_name
    if not safe_catalog_label(term) or safe_name(term)!=term or re.search(r"\bDDP\b",term,re.I):
        return ""
    # The title may stop at the base model, with the plug, pack, or color
    # available only on the option. The detail still needs the original term.
    base=_discovery_term(term) or term
    family=_seller_terms(base)[-1]
    if family and safe_name(family)==family and safe_catalog_label(family):
        base=family
    return base+" DDP USA"


def _ddp_hint(row):
    # Discovery only. Neither seller keywords nor a tariff flag prove
    # availability, a specific delivery route or a paid checkout.
    price=row.get("price")
    fields=[row.get("title"),row.get("delivery_terms"),
            price.get("price_type") if isinstance(price,dict) else None]
    for name in ("badges","selling_points","highlights"):
        values=row.get(name)
        if isinstance(values,list):
            for value in values[:20]:
                if isinstance(value,dict):
                    fields.extend(value.get(key) for key in ("text","name","label","title"))
                else:
                    fields.append(value)
    return any(re.search(r"\b(?:DDP|delivered duty paid|import duties included|tariffs? included)\b",field,re.I)
               and not re.search(r"\b(?:not|no|except|excludes?|excluding|unavailable|without|DDU|DAP)\b",field,re.I)
               for field in map(_text,fields) if field)


def _candidates(term, response, quantity, directory=None):
    from product_prices import matches
    from ali_chart_catalog import _seller_identity, _seller_terms
    if response.get("currency")!="USD" or not isinstance(response.get("results"),list):
        return []
    candidates = {}
    family = _seller_terms(term)
    if base:=_discovery_term(term):
        family.append(base)
    for i,row in enumerate(response["results"][:48]):
        if not isinstance(row,dict) or not (item:=_item(row)):
            continue
        title = _subject(term,_text(row.get("title")))
        seller = row.get("supplier") or {}
        if (not isinstance(seller,dict) or seller.get("country_code")!="CN" or not title
                or not isinstance(row.get("moq") or {},dict) or not isinstance(row.get("price") or {},dict)):
            continue
        exact = matches(term,title)
        if not exact and not any(t!=term and matches(t,title) for t in family):
            continue
        moq = _count((row.get("moq") or {}).get("quantity")) or 10**8
        price = row.get("price") or {}
        # Prices from search only order the candidates. Open each product ID
        # before using an amount. A low range floor often requires bulk volume.
        ask = _positive(price.get("max")) or _positive(price.get("min"))
        supplier = _seller_identity(_text(seller.get("name"))) or item[0]
        candidates.setdefault(item[0],dict(id=item[0],url=item[1],seller=supplier,order=i,ddp=_ddp_hint(row),
            eligible=moq<=quantity,moq=moq,rank=(not exact,moq>quantity,not row.get("is_alibaba_guaranteed"),i),
            goods=max(quantity,moq)*ask if ask else Decimal("Infinity")))
    pool = list(candidates.values())
    ranked = sorted(pool,key=lambda r:r["rank"])
    cheap = sorted(pool,key=lambda r:(not r["eligible"],r["goods"],r["moq"],r["order"]))
    # Keep high-relevance results even when search omits the price. Reserve
    # slots for a low minimum and a low order cost from independent sellers.
    # A platform guarantee is a useful lead for listings with published
    # logistics, never proof of stock, tax, freight or prepaid duty.
    with_terms = sorted((r for r in pool if not r["rank"][2]),key=lambda r:(r["rank"][:2],r["goods"],r["order"]))
    # Keep the marketplace's own relevance order within each group, but
    # don't let sponsored bulk-only results consume every detail lookup.
    orderable=[r for r in pool if r["eligible"]]
    ddp = [r for r in cheap if r["ddp"] and r["eligible"]]
    sequence = ranked[:1]+orderable[:1]+cheap[:1]+ddp[:2]+with_terms[:1]+pool[:1]+ranked[1:3]+cheap[1:3]+ddp+ranked+cheap
    choices = {}
    sellers = set()
    for distinct in (True,False):
        for row in sequence:
            if len(choices)>=MAX_ITEMS+EXTRA_ITEMS:
                break
            if row["id"] in choices or distinct and row["seller"] in sellers:
                continue
            sellers.add(row["seller"])
            choices[row["id"]]=row["url"]
            if directory is not None:
                directory.setdefault(row["id"],row)
    return list(choices.items())


def _indexed_items(term,discovery,deadline,wait_for_index=False):
    """Re-open independent public product IDs. Search snippets are never offers."""
    from alibaba_search import _link
    from product_prices import matches
    from sources import SourceError
    if not discovery:
        return []
    result,task=discovery
    if task is not None:
        try:
            timeout=min(1.5,max(0,deadline-time.monotonic()-2)) if wait_for_index else 0
            result=task.result(timeout=timeout)
        except (TimeoutError,SourceError,ValueError,TypeError,RuntimeError,OSError):
            return []
    items=[]
    for row in result.get("links") or []:
        if not isinstance(row,dict) or row.get("kind")!="listing":
            continue
        item=_link(row.get("url"))
        if (item and item[0]==str(row.get("listingId"))
                and matches(term,_subject(term,_text(row.get("title"))))):
            items.append(item)
    return items


def _tiers(price):
    ladder = price.get("ladder") or []
    if not isinstance(ladder,list) or len(ladder)>60:
        return None
    tiers = []
    for row in ladder:
        if not isinstance(row,dict):
            return None
        low,high = _count(row.get("min_quantity")),_count(row.get("max_quantity"))
        amount = _positive(row.get("price"))
        if not low or not amount or (row.get("max_quantity") is not None and (not high or high<low)):
            return None
        tiers.append({"minimum":low,"maximum":high,"price":float(amount)})
    tiers.sort(key=lambda r:r["minimum"])
    if any(not a["maximum"] or a["maximum"]>=b["minimum"] for a,b in zip(tiers,tiers[1:])):
        return None
    return tiers


def _plug_search(term):
    selections=list(PLUG.finditer(term))
    if len(selections)!=1:
        return "",""
    plug=next(v for v in selections[0].groups() if v).upper().replace("USA","US")
    return plug," ".join(PLUG.sub(" ",term).strip(" -/,").split())


def _selection(term,title,variants,quantity,per_sku):
    from product_prices import matches,MODEL_CODE
    from ali_variant_tables import option_match,_SUFFIX
    from alibaba_search import _mouse_part
    from catalog_scope import option_conflict
    attrs, fixed = {}, set()
    plugs=set()
    for field in (variants.get("attributes") or [])[:30]:
        for opt in (field.get("values") or [])[:300]:
            value=_text(opt.get("name"),85)
            if re.fullmatch(r"(?:plug(?: type)?|power plug|adapter type)",field.get("name",""),re.I):
                if re.fullmatch(r"(?:US|USA|UK|EU|AU|CN)",value,re.I):
                    value=value.upper().replace("USA","US")+" plug"
            attrs[(field.get("id"),opt.get("id"))]=value
            if PLUG.search(value):
                plugs.add(value)
            if len(field["values"])==1 and re.fullmatch(r"(?:max operating temp|wattage|power source)",field.get("name",""),re.I):
                fixed.add(_text(opt.get("name"),85))
    requested,base=_plug_search(term)
    if requested and base:
        term=base+" "+requested+" plug"
    codes = MODEL_CODE.findall(term)
    bundle = next((c for c in codes if _SUFFIX.fullmatch(c)),None)
    # One selected bundle must occur on a single option, not be assembled
    # from multiple sibling models or a list of advertised alternatives.
    exact = matches(term,title)
    choices = []
    skus = variants.get("skus") or []
    for sku in skus[:500]:
        if not isinstance(sku,dict) or not str(sku.get("id","")).isdigit():
            continue
        if sku.get("stock") is not None and (_count(sku["stock"]) or 0)<quantity:
            continue
        parts = [attrs.get((x.get("attribute_id"),x.get("value_id"))) for x in sku.get("attribute_values") or []]
        if not parts or not all(parts):
            continue
        label = " / ".join(dict.fromkeys(parts))
        if bundle:
            pattern = re.escape(re.sub(r"^([A-Za-z]+)-?(\d)",r"\1-\2",bundle)).replace(r"\-",r"-?",1)
            if not re.search(r"(?<![\w-])"+pattern+r"(?![\w-])",label,re.I):
                continue
        selected=label
        if bundle:
            # Fixed specifications printed on every SKU are not variant choices.
            selected=" / ".join(p for p in parts if p not in fixed or p.casefold() in term.casefold())
            # An iron can specify a tip shape in its model field. Never accept
            # separate replacement tips on the strength of that field.
            if re.search(r"\bsoldering iron\b",title,re.I) and not re.search(
                    r"\b(?:tips?|heads?|parts?|replacement|only)\b",title,re.I):
                selected=re.sub(r"\s+round pointed tip(?= /|$)","",selected,flags=re.I)
        if (_mouse_part(term,selected) or option_conflict(term,title,selected)
                or not option_match(term,title,selected)):
            continue
        amount = _positive(sku.get("price")) if per_sku else None
        if per_sku and not amount:
            continue
        choices.append((amount or Decimal(0),label,str(sku["id"])))
    if choices:
        price,label,ident = min(choices)
        return {"variant":label,"sku":ident},price or None
    if (requested and base and codes and not plugs and not PLUG.search(title)
            and not re.search(r"\b(?:without|no) (?:plug|adapter|charger)|\b(?:EU|UK|AU|CN|US) (?:spec|adapter|charger)\b",
                              " ".join([title,*attrs.values()]),re.I)):
        # Related exact-model records are useful when the plug is unknown.
        # A reference never contributes freight or duty to the selected order.
        near,amount=_selection(base,title,variants,quantity,per_sku)
        if near and near.get("sku"):
            return {**near,"matchIssue":"Plug not specified by this seller","requestedPlug":requested},amount
    if bundle or not exact or skus or requested:
        return None,None
    # Some merchant pages have no option labels. A listing-level tier
    # can be displayed, but cannot identify an exact SKU for comparison.
    return {},None


def _shipping(shipment,offer):
    if not isinstance(shipment,dict) or shipment.get("deliver_to")!="US":
        return
    rates, originals = [], []
    pattern = r"(?:US)?\$((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d{1,2})?)"
    for row in (shipment.get("options") or [])[:20]:
        if not isinstance(row,dict):
            continue
        text = _text(row.get("price"),150)
        original = re.fullmatch(pattern,_text(row.get("original_price")),re.I)
        if text.casefold()=="free shipping":
            offer["shippingNote"]="US free shipping advertised. Order size and eligibility unspecified."
            if original and (reference:=_positive(original[1].replace(",",""))):
                originals.append((reference,_text(row.get("method"),55)))
            continue
        m = re.fullmatch(pattern+r"(?:\s+"+pattern+r")? for ([\d,]+) ([a-z]+)",text,re.I)
        if not m or _unit(m[4])!=offer["unit"] or _count(m[3].replace(",",""))!=offer["quantity"]:
            continue
        # A two-price offer, such as "$9.11 $29.11 for 10 sets", contains
        # a conditional discount. Only use the explicit original rate.
        shown = _positive((m[2] or m[1]).replace(",",""))
        if not shown or m[2] and not original:
            continue
        amount = _positive(original[1].replace(",","")) if original else shown
        if not amount or amount!=shown:
            continue
        rates.append((amount,_text(row.get("method"),55),bool(m[2])))
    if originals:
        regular,method=min(originals)
        if rates and min(rates)[0]>regular*20:
            # Different quantities can explain a large spread. Never substitute
            # the lower rate as a verified freight charge for this order.
            offer["conflictingFreight"]=float(min(rates)[0])
            rates=[]
        if not rates:
            offer.update(freightReference=float(regular),referenceMethod=method)
            offer["shippingNote"]="Original US rate before a free shipping promotion. Quantity and ZIP are unspecified."
    if rates:
        rate,method,discount = min(rates)
        offer.update(countryFreight=float(rate),freightMethod=method,freightQuantity=offer["quantity"],
                     freightUnit=offer["unit"])
        offer.pop("shippingNote",None)
        if discount:
            offer["shippingNote"]="Regular US freight shown. Promotional shipping excluded."


def parse_offer(term,item,url,d,quantity,checked):
    from product_prices import pack_size
    from manufacturer_search import excludes_product
    record = _item(d)
    title = _text(d.get("title"))
    supplier, price, minimum = d.get("supplier") or {},d.get("price") or {},d.get("moq") or {}
    seller = _text(supplier.get("name"),125)
    subject=_subject(term,title)
    if (not record or record[0]!=item or _item({"link":url,"id":item})!=(item,url) or not subject or not seller
            or excludes_product(term,title,d.get("description"),d.get("seller_note"))
            or supplier.get("country_code")!="CN" or d.get("ships_from_country") not in ("CN",None)
            or price.get("currency")!="USD" or d.get("currency_requested") not in ("USD",None)):
        return None
    moq,unit = _count(minimum.get("quantity")),_unit(minimum.get("unit"))
    if not moq or not unit or price.get("unit") and _unit(price["unit"])!=unit:
        return None
    count = max(moq,quantity)
    per_sku = price.get("is_per_sku") is True
    choice,amount = _selection(term,subject,d.get("variants") or {},count,per_sku)
    if choice is None:
        return None
    tiers = _tiers(price)
    low,high = _positive(price.get("min")),_positive(price.get("max"))
    if tiers is None or not low or not high or low>high:
        return None
    if tiers and not per_sku:
        tier = next((r for r in tiers if r["minimum"]<=count and (not r["maximum"] or r["maximum"]>=count)),None)
        if not tier:
            return None
        amount = _positive(tier["price"])
    elif low==high and not per_sku:
        amount=low
    if amount and not low<=amount<=high:
        return None
    stock = (d.get("inventory") or {}).get("total_stock")
    available = d.get("is_available") if type(d.get("is_available")) is bool else None
    if stock is not None and (_count(stock) or 0)<count:
        available=False
    reference = (choice.get("matchIssue") or
                 ("Insufficient stock or unavailable" if available is False else
                  "Stock unconfirmed" if available is None else
                  "China dispatch unconfirmed" if d.get("ships_from_country")!="CN" else
                  "Conditional price" if price.get("promotion") or price.get("sale_type") not in (None,"normal") else ""))
    row = {"listingId":item,"url":url,"title":title,"seller":seller,"checkedAt":checked,
           "expiresAt":(boundary(checked)+timedelta(minutes=60)).isoformat(),"currency":"USD",
           "manufacturer":supplier.get("is_verified_manufacturer") is True,
           "available":available,"terms":_text(price.get("price_type"),20),
           "shipsFrom":d.get("ships_from_country"),"moq":moq,"unit":unit,"quantity":count,
           "tiers":[] if per_sku else tiers,"minPrice":float(low),"maxPrice":float(high),
           "tariffFlag":d.get("is_tariff_included") is True,
           "originCountry":d.get("country_of_origin") if d.get("country_of_origin") in ("CN",None) else "other",
           "scope":"reference" if reference else "range" if not amount else "tier" if tiers else "item",**choice}
    if reference:
        row["referenceReason"]=reference
    if _ddp_hint(d):
        row["ddpLead"]=True
    if amount:
        row.update(unitPrice=float(amount),goodsTotal=_money(amount*count))
    pack = pack_size(choice.get("variant",""),query=term) or pack_size(title,query=term)
    if pack:
        row["packQuantity"]=pack
    if not choice.get("matchIssue"):
        _shipping(d.get("shipping"),row)
    return row


def _details(term,quantity,deadline,checked,candidates,result,sellers,ddp_ids=()):
    from ali_chart_catalog import _seller_identity
    jobs={}
    try:
        for item,_ in candidates:
            path="/products/details?"+urlencode({"product":item,"currency":"USD"})
            jobs[DETAILS.submit(_read,path,deadline)]=item
        result["detailAttempts"]+=len(jobs)
        completed,pending=wait(jobs,timeout=max(0,deadline-time.monotonic()))
        status="interrupted" if pending else "no-match"
        for task,item in jobs.items():
            if task not in completed:
                continue
            try:
                raw=task.result()
                record=_item(raw)
                if not record or record[0]!=item:
                    continue
                result["detailChecks"]+=1
                if item in ddp_ids:
                    result["ddpSearch"]["extraRead"]+=1
                supplier=raw.get("supplier") or {}
                seller=_seller_identity(_text(supplier.get("name")))
                if seller and supplier.get("country_code")=="CN":
                    sellers.add(seller)
                offer=parse_offer(term,item,record[1],raw,quantity,checked)
                if offer:
                    result["offers"].append(offer)
            except Unavailable as exc:
                if status not in ("limit","not-configured"):
                    status=str(exc)
            except (HTTPException,OSError,TypeError,AttributeError,ValueError,KeyError,ArithmeticError):
                if status=="no-match":
                    status="interrupted"
        return status
    finally:
        for task in jobs:
            if not task.done():
                task.cancel()


def _slots(deadline):
    # Do not queue a dozen tasks against a nearly empty allowance or an
    # expiring search. _read rechecks balance under the shared dispatch gate.
    limit=MAX_ITEMS+EXTRA_ITEMS
    remaining=deadline-max(NEXT,time.monotonic())
    paced=max(0,1+int((remaining-.5)//.6))
    return min(limit if FREE_SLOTS is None else FREE_SLOTS,paced)


def _extra_items(candidates,initial,directory,sellers,limit):
    """Try independent stores before spending more calls on a known supplier."""
    seen={item for item,_ in initial}
    names=sellers|{directory[item]["seller"] for item in seen if item in directory}
    independent,repeat,bulk=[],[],[]
    for item,url in candidates:
        if item in seen:
            continue
        seen.add(item)
        meta=directory.get(item,{})
        supplier=meta.get("seller") or item
        if meta.get("moq",10**8)<10**8 and not meta.get("eligible"):
            bulk.append((item,url))
        elif supplier in names:
            repeat.append((item,url))
        else:
            independent.append((item,url))
            names.add(supplier)
    # A small reserve can discover a changed MOQ in a detail record. Do
    # not exhaust the extra free calls on a page of bulk-only offers.
    return (independent+repeat+bulk[:3])[:limit]


def _ddp_candidates(job,term,quantity,directory,deadline,stats,have_other_ids):
    # Do not let an optional query prevent opening ordinary listings.
    remaining=max(0,deadline-time.monotonic()-3)
    try:
        page=job.result(timeout=min(2 if have_other_ids else 5,remaining))
        if page.get("currency")!="USD" or not isinstance(page.get("results"),list):
            return []
        candidates=_candidates(term,page,quantity,directory)
        stats.update(status="completed",candidates=len(candidates))
        return candidates
    except Unavailable as exc:
        stats["status"]=str(exc)
    except (HTTPException,OSError,TimeoutError,TypeError,AttributeError,ValueError,KeyError):
        pass
    finally:
        job.cancel()
    return []


def _lookup(term,quantity,deadline,discovery=None):
    checked=now()
    result={"pricingStatus":"interrupted","pricingCheckedAt":checked,"offers":[],
            "searchAttempts":1,"detailAttempts":0,"detailChecks":0,"sellersChecked":0}
    sellers=set()
    directory={}
    ddp_task=None
    try:
        try:
            search=_read("/products/search?"+urlencode({"query":term,"currency":"USD"}),deadline)
            if search.get("currency")!="USD" or not isinstance(search.get("results"),list):
                raise Unavailable("interrupted")
        except (Unavailable,HTTPException,OSError,ValueError) as error:
            if str(error) in ("limit","not-configured"):
                raise
            search={}
        candidates=_candidates(term,search,quantity,directory)
        # _candidates puts one listing per supplier first. Save every repeat
        # for the second pass so alternate sellers can use those slots.
        distinct=len({directory[item]["seller"] for item,_ in candidates})
        initial=candidates[:min(MAX_ITEMS,_slots(deadline),distinct)]
        base=_alternate_term(term)
        # Share one extra free search across the entire result, including
        # simultaneous viewers. Reserve the first page's detail reads, an
        # alternate search if necessary, and at least one additional opening.
        if (search and _slots(deadline)>=len(initial)+2+bool(base)
                and time.monotonic()+6<deadline and (query:=_ddp_query(term))):
            result["searchAttempts"]+=1
            result["ddpSearch"]={"status":"interrupted","candidates":0,"extraListings":0,"extraRead":0}
            ddp_task=DDP_SEARCH.submit(_read,"/products/search?"+urlencode({"query":query,"currency":"USD"}),
                                       min(time.monotonic()+9,deadline-3))
        status=_details(term,quantity,deadline,checked,initial,result,sellers)
        incomplete=status=="interrupted" or not search
        # An orderable item or a national tariff flag does not establish
        # delivered cost. Keep looking even when the first five have prices.
        # Public catalog work is shared, so no ZIP-specific receipt can stop
        # other shoppers from discovering sellers at a different destination.
        extra=candidates[len(initial):]
        if (base and status not in ("limit","not-configured") and _slots(deadline)>1
                and time.monotonic()+4<deadline and
                sum(1 for item,_ in extra if directory[item]["eligible"] and
                    directory[item]["seller"] not in sellers)<EXTRA_ITEMS):
            try:
                result["searchAttempts"]+=1
                alternate=_read("/products/search?"+urlencode({"query":base,"currency":"USD"}),
                                deadline-2)
                more=_candidates(term,alternate,quantity,directory)
                result["discoveryTerm"]=base
                extra.extend(more)
            except Unavailable as exc:
                status=str(exc)
                incomplete=True
            except (HTTPException,OSError,TypeError,AttributeError,ValueError,KeyError):
                incomplete=True
        if status not in ("limit","not-configured") and _slots(deadline)>0:
            indexed=_indexed_items(term,discovery,deadline,wait_for_index=not extra)
            ddp_ids=set()
            if ddp_task is not None:
                paid=_ddp_candidates(ddp_task,term,quantity,directory,deadline,
                                     result["ddpSearch"],bool(extra or indexed))
                # A DDP query can return the same page as the regular search.
                # Give new shops a few early slots without crowding out
                # indexed and low-price leads. _extra_items avoids repeats.
                previous={item for item,_ in initial+indexed+extra}
                fresh=[pair for pair in paid if pair[0] not in previous]
                fresh.sort(key=lambda pair:not directory[pair[0]]["ddp"])
                ddp_ids={item for item,_ in fresh}
                extra=fresh[:3]+indexed+extra+fresh[3:]
            else:
                extra=indexed+extra
            limit=min(MAX_ITEMS+EXTRA_ITEMS-len(initial),_slots(deadline))
            additional=_extra_items(extra,initial,directory,sellers,limit)
            if additional:
                if ddp_ids:
                    result["ddpSearch"]["extraListings"]=sum(item in ddp_ids for item,_ in additional)
                status=_details(term,quantity,deadline,checked,additional,result,sellers,ddp_ids)
        if FREE_SLOTS==0:
            status="limit"
        if incomplete and status=="no-match":
            status="interrupted"
        result["pricingStatus"]="results" if result["offers"] else status
        if status in ("limit","interrupted","not-configured"):
            result["pricingIncomplete"]=status
    except Unavailable as exc:
        result["pricingStatus"]=str(exc)
    except (HTTPException,OSError,TypeError,AttributeError,ValueError,KeyError,ArithmeticError):
        pass
    finally:
        if ddp_task is not None:
            ddp_task.cancel()
    result["sellersChecked"]=len(sellers)
    return result


def _save(key,task):
    with LOCK:
        ACTIVE.pop(key,None)
        if task.cancelled() or task.exception():
            return
        data=task.result()
        if data.get("pricingIncomplete"):
            # Preserve early matches during a brief interruption. A partial
            # search should not prevent a fresh seller check for 55 minutes.
            lifetime=120 if data["pricingIncomplete"]=="interrupted" else 300
        else:
            lifetime=3300 if data["offers"] else 300 if data["pricingStatus"]=="no-match" else 40
        CACHE[key]=(time.monotonic(),lifetime,data)
        CACHE.move_to_end(key)
        while len(CACHE)>128:
            CACHE.popitem(last=False)


def start(term,quantity,*,refresh=False,automatic=False,discovery=None):
    from ali_live_lookup import _key
    from ali_seller_search import safe_catalog_label
    from product_prices import safe_name
    if (not _count(quantity) or not term or safe_name(term)!=term or not safe_catalog_label(term)
            or not _key()):
        return None
    key=term.casefold(),int(quantity)
    clock=time.monotonic()
    with LOCK:
        cached=CACHE.get(key)
        if cached and clock-cached[0]<cached[1] and (not refresh or automatic or clock-cached[0]<60):
            return {**cached[2],"pricingCached":True},None,clock
        if key in ACTIVE:
            return ACTIVE[key]
        empty={"pricingStatus":"interrupted","offers":[]}
        if clock<PAUSED:
            return {**empty,"pricingStatus":PAUSE_REASON},None,clock
        if len(ACTIVE)>=3:
            return empty,None,clock
        stop=clock+22
        task=POOL.submit(_lookup,term,int(quantity),stop,discovery)
        ACTIVE[key]=handle=(empty,task,stop)
    task.add_done_callback(lambda done:_save(key,done))
    return handle


def _tax(output,postal,term,clock):
    from china_stores import _general_tax,_oregon_evidence
    from tradelane_shipping import SPECIAL_PURCHASE_TAX
    if postal!="97201" or SPECIAL_PURCHASE_TAX.search(term):
        return None
    for source in ((output.get("chinaStores") or {}).get("generalTaxEvidence"),
                   (output.get("supplier") or {}).get("generalTax")):
        if (proof:=_oregon_evidence(source,postal,clock)) and proof.get("amount",0)==0:
            return proof
    proof=_general_tax(time.monotonic()+1.4)
    return _oregon_evidence(proof,postal,boundary(now()))


def _maker_bundle(row,quote,evidence,postal):
    """Allow one all-in manufacturer record only for its own linked offer."""
    from manufacturer_search import direct_product_url
    page=row.get("referenceUrl")
    if (row.get("sourceMethod")!="Manufacturer catalog" or not page or direct_product_url(page)!=page
            or row.get("originCountry")!="CN" or row.get("shipsFrom")!="CN"
            or not row.get("sku") or row.get("postalCode")!=postal or quote.get("url")!=page
            or quote.get("marketplaceUrl")!=row.get("url")
            or quote.get("checkedAt")!=row.get("checkedAt")):
        return False
    goods,moq=row.get("priceEvidence") or {},row.get("moqEvidence") or {}
    return all(e.get("url")==page and e.get("locator") and e.get("checkedAt")==row["checkedAt"]
               for e in (goods,moq,*evidence))


def _delivery(row,factories,postal,clock):
    """Use only confirmed ZIP shipments already validated by factory_delivery."""
    from delivered_offers import DDP
    if not postal or not row.get("variant") or row.get("matchIssue") or row["scope"] not in {"item","tier"}:
        return
    totals={}
    for name in ("delivery","singleDelivery"):
        summary=factories.get(name) or {}
        if summary.get("postalCode")!=postal:
            continue
        for quote in summary.get("matches") or []:
            check=boundary(quote.get("checkedAt"))
            link=quote.get("marketplaceUrl") or quote.get("url")
            if (not check or not timedelta(0)<=clock-check<timedelta(hours=1)
                    or not _item({"link":link,"id":row["listingId"]})
                    or quote.get("currency")!="USD" or quote.get("promotion")
                    or quote.get("supplier")!=row["seller"] or quote.get("variant")!=row["variant"]
                    or quote.get("quantity")!=row["quantity"] or _unit(quote.get("unit"))!=row["unit"]
                    or (quote.get("packQuantity") or 1)!=(row.get("packQuantity") or 1)
                    or quote.get("condition") not in (None,"new")):
                continue
            bundled=quote.get("shippingIncluded") is True
            if (quote.get("dutyExcluded") or quote.get("dutyConflict") or quote.get("taxConflict")
                    or quote.get("dutyIncluded",True) is not True
                    or any(k in quote and not DDP.fullmatch(_text(quote[k])) for k in ("shippingTerms","incoterm","incoterms"))
                    or quote.get("sku")!=row.get("sku")
                    or quote.get("postalCode",postal)!=postal
                    or quote.get("shippingPostalCode",postal)!=postal
                    or quote.get("duty") not in (None,0,"0","0.00")
                    or bundled and (quote.get("shippingAmount") is not None or
                                    quote.get("purchaseTaxIncluded") is not True)):
                continue
            fields=("freight","import","tax","total") if bundled else ("freight","import","tax")
            evidence=[quote.get(k+"Evidence") or {} for k in fields]
            maker_bundle=False
            if bundled and not all(_item({"link":ev.get("url"),"id":row["listingId"]}) for ev in evidence):
                if not _maker_bundle(row,quote,evidence,postal):
                    continue
                maker_bundle=True
            if not all(ev.get("url") and ev.get("locator") and (stamp:=boundary(ev.get("checkedAt")))
                       and timedelta(0)<=clock-stamp<timedelta(hours=1) for ev in evidence):
                continue
            try:
                goods,tax,total=(Decimal(str(quote.get(k))) for k in (
                    "goodsAmount","purchaseTaxAmount","totalAmount"))
                freight=Decimal(0) if bundled else Decimal(str(quote.get("shippingAmount")))
                if (not all(n.is_finite() and 0<=n<=10**9 and n==n.quantize(Decimal(".01"))
                            for n in (goods,freight,tax,total)) or goods!=Decimal(str(row["goodsTotal"]))
                        or quote.get("purchaseTaxIncluded") and tax!=0
                        or (total<goods if bundled else goods+freight+tax!=total)):
                    continue
            except InvalidOperation:
                continue
            expiry=min([boundary(row["expiresAt"]),check+timedelta(hours=1)]+
                       [boundary(ev["checkedAt"])+timedelta(hours=1) for ev in evidence])
            if quote.get("expiresAt"):
                valid=boundary(quote["expiresAt"])
                if not valid or valid<=clock:
                    continue
                expiry=min(expiry,valid)
            totals[total]=dict(shipping=None if bundled else float(freight),tax=float(tax),taxUrl=evidence[2]["url"],
                               shippingIncluded=bundled,taxIncluded=quote.get("purchaseTaxIncluded") is True,
                               shippingPostalCode=postal,checkoutVerified=False,
                               dutyIncluded=True,total=float(total),scope="delivered",
                               deliveryEvidence=evidence,expiresAt=expiry.isoformat())
            if maker_bundle:
                totals[total]["bundleBinding"]={k:row[k] for k in ("url","sku","variant","seller",
                    "quantity","unit","goodsTotal","postalCode","checkedAt","referenceUrl")}
                totals[total]["bundleBinding"]["total"]=float(total)
    if totals:
        row.update(totals[min(totals)])
        row.pop("shippingNote",None)


def _receipts():
    """Optional operator-authorized public checkout evidence. No HTTP uploads.

    Keep buyer data and personalized discounts out of the shared marketplace
    result. Never put this file, its contents, or receipts in the search cache.
    """
    try:
        if CHECKOUT_FILE.is_symlink() or not CHECKOUT_FILE.is_file():
            return []
        with CHECKOUT_FILE.open("rb") as stream:
            raw=stream.read(1_000_001)
        data=json.loads(raw) if len(raw)<=1_000_000 else None
        return data if isinstance(data,list) and len(data)<=1000 else []
    except (OSError,ValueError,RecursionError):
        return []


def _checkout(row,records,postal,clock):
    if (not postal or not re.fullmatch(r"\d{5}",postal) or not row.get("sku") or not row.get("variant")
            or row.get("matchIssue") or row["scope"] not in {"tier","item"} or row.get("available") is not True):
        return
    required={k:row[k] for k in ("listingId","sku","seller","variant","quantity","unit","currency","shipsFrom")}
    required.update(postalCode=postal,publicTerms=True,priceBasis="regular",marketplace="Alibaba.com",
                    destination="US",packQuantity=1 if row.get("packQuantity") is None else row["packQuantity"])
    amounts=("goodsTotal","shipping","tax","duty","total")
    expected=set(required)|set(amounts)|{"checkedAt","url","service","dutyIncluded"}
    choices={}
    for entry in records:
        if (not isinstance(entry,dict) or set(entry)!=expected or any(
                type(entry[k]) is not type(v) or entry[k]!=v for k,v in required.items())
                or type(entry["dutyIncluded"]) is not bool or not isinstance(entry["checkedAt"],str)
                or not isinstance(entry["url"],str)
                or _item(entry|{"id":row["listingId"],"link":entry["url"]})!=(row["listingId"],entry["url"])
                or not _text(entry["service"],90) or any(not isinstance(entry[k],str) or
                    not re.fullmatch(r"(?:0|[1-9]\d{0,7})\.\d{2}",entry[k]) for k in amounts)):
            continue
        checked=boundary(entry["checkedAt"])
        if not checked or not timedelta(0)<=clock-checked<timedelta(minutes=15):
            continue
        goods,shipping,tax,duty,total=(Decimal(entry[k]) for k in amounts)
        if (goods!=Decimal(str(row["goodsTotal"])) or total!=goods+shipping+tax+duty or
                entry["dutyIncluded"] and duty or row.get("tariffFlag") and duty):
            continue
        service=_text(entry["service"],90)
        evidence={"url":entry["url"],"locator":"Alibaba.com checkout · SKU "+row["sku"]+" · "+service,
                  "checkedAt":entry["checkedAt"]}
        value=dict(total=float(total),shipping=float(shipping),tax=float(tax),duty=float(duty),
                   dutyIncluded=entry["dutyIncluded"],checkoutVerified=True,checkedAt=entry["checkedAt"],
                   scope="delivered",shippingPostalCode=postal,deliveryEvidence=[evidence],
                   expiresAt=min(boundary(row["expiresAt"]),checked+timedelta(minutes=15)).isoformat())
        key=service.casefold()
        old=choices.get(key)
        if not old or old[0]<checked:
            choices[key]=(checked,value)
        elif old[0]==checked and old[1]!=value:
            choices[key]=(checked,None)
    valid=[v for _,v in choices.values() if v]
    if valid:
        row.update(min(valid,key=lambda q:q["total"]))
        for k in ("shippingNote","conflictingFreight","freightReference","countryFreight"):
            row.pop(k,None)


def _scenario(row,term,schedule,clock):
    """Keep conditional national rates out of both actuals and ZIP rankings."""
    shipping=row.get("countryFreight")
    if shipping is None and row["quantity"]==row["moq"] and not row.get("conflictingFreight"):
        shipping=row.get("freightReference")
    if shipping is None or row.get("tax")!=0 or not row.get("goodsTotal"):
        return
    base=Decimal(str(row["goodsTotal"]))+Decimal(str(shipping))
    if row["tariffFlag"]:
        key="estimatedTotal" if row.get("countryFreight") else "scenarioTotal"
        row[key]=_money(base)
        return
    row["beforeDuty"]=_money(base)
    if not schedule or row.get("originCountry")=="other":
        return
    from us_customs import _line,_rates,_format,_cost
    checked=boundary(schedule.get("checkedAt"))
    if not checked or not timedelta(0)<=clock-checked<timedelta(hours=24):
        return
    option=row.get("variant","")
    # A selected tip shape in the specifications of a complete iron is
    # not itself a separately sold tip. Keep the accessory guard for
    # every other title and for requests that explicitly mention tips.
    if row.get("sku") and re.search(r"\belectric soldering iron\b",row["title"],re.I) and not re.search(
            r"\b(?:tips?|heads?|parts?|replacement|only|compatible)\b",term+" "+row["title"],re.I):
        option=re.sub(r"\s+round pointed tip(?= /|$)","",option,flags=re.I)
    code,reason=_line(schedule,term,row["title"]+" "+option)
    day=clock.date().isoformat()
    rates=code and _rates(schedule,code,day)
    if not rates:
        return
    costs=_cost(row["goodsTotal"],shipping,0,rates,day)
    row["dutyScenario"]={"hts":_format(code),"lineUrl":"https://hts.usitc.gov/search?query="+_format(code),
                         "reason":reason,"duty":costs["duty"],"components":costs["components"],
                         "total":costs["withDuty"],"checkedAt":schedule["checkedAt"]}


def _order_rank(row,requested):
    # Only compare money within the same order basis. A low unit price at
    # a 500-unit minimum isn't the cheapest option for a one-unit order.
    scope=row["scope"]
    if row["available"] is False:
        group=6
    elif row["available"] is not True or scope=="reference" or row.get("matchIssue"):
        group=5
    elif row["quantity"]!=requested:
        group=4 if scope=="range" else 3
    else:
        group=0 if scope=="delivered" else 2 if scope=="range" else 1
    return (group, bool(row.get("matchIssue")), row["quantity"]!=requested,
            row.get("total",float("inf")) if group==0 else row.get("goodsTotal",float("inf")),
            row["moq"],not row.get("manufacturer"))


def finish(handle,output,term,postal,quantity,customs_task=None):
    from ali_chart_catalog import _seller_identity
    from tradelane_shipping import SPECIAL_PURCHASE_TAX
    data,task,stop=handle
    if task is not None:
        try:
            data=task.result(timeout=max(0,stop+.1-time.monotonic()))
        except (TimeoutError,RuntimeError):
            pass
    proof=_tax(output,postal,term,boundary(now())) if data["offers"] else None
    clock=boundary(now())
    schedule=None
    if customs_task and customs_task.done() and not customs_task.cancelled() and not customs_task.exception():
        schedule=customs_task.result()
    rows=[]
    receipts=_receipts() if postal and data["offers"] else ()
    for offer in data["offers"]:
        if boundary(offer["expiresAt"])<=clock:
            continue
        row={**offer,"postalCode":postal}
        _checkout(row,receipts,postal,clock)
        if not row.get("checkoutVerified"):
            _delivery(row,output.get("manufacturers") or {},postal,clock)
        if proof and row["scope"] in {"item","tier"} and not SPECIAL_PURCHASE_TAX.search(
                row["title"]+" "+row.get("variant","")):
            row.update(tax=0,taxUrl=proof["recordUrl"],taxCheckedAt=proof["checkedAt"])
            # National freight and the tariff flag are never ZIP checkout evidence.
            try:
                _scenario(row,term,schedule,clock)
            except (TypeError,KeyError,AttributeError,ArithmeticError,ValueError):
                pass
        rows.append(row)
    rows.sort(key=lambda r:_order_rank(r,quantity))
    # A seller with a higher item price may provide the lowest duty-paid
    # delivery. Keep every opened match for the final cross-market comparison.
    qualified={_seller_identity(r["seller"]) for r in rows
               if r["scope"]=="delivered" and r["quantity"]==quantity}
    output["alibaba"].update({**data,"offers":rows,"quantity":quantity,"postalCode":postal,
                              "provider":"Omkar","deliveredSellers":len(qualified)})

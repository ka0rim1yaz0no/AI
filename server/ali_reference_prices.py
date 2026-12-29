"""Independent listing observations for AliExpress. Never an input to landed cost."""
from collections import OrderedDict, deque
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, TimeoutError as FutureTimeout, wait
from contextlib import closing
from datetime import date, datetime, timezone, timedelta
from hashlib import sha256
import http.client
import json
import math
import os
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

from affiliate_price_search import RESTRICTED_PRICE
from aliexpress_offers import ITEM_PATH, item_url
from sources import SourceError, SourceHTTPError, read_public


_READERS = ThreadPoolExecutor(max_workers=6, thread_name_prefix="ali-catalog")
_EXTRA = ThreadPoolExecutor(max_workers=6, thread_name_prefix="ali-variants")
_SELLERS = ThreadPoolExecutor(max_workers=6, thread_name_prefix="ali-sellers")
_REGULAR = ThreadPoolExecutor(max_workers=6, thread_name_prefix="ali-regular")
_ORIGINS = {"Kubabu":"kubabu.com", "ChartBuy":"www.chartbuy.com", "DipScout":"dipscout.com"}
_DIP_READERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ali-id-price")
_DIP_LOCK = threading.RLock()
_DIP_WINDOW = deque()
_DIP_PENDING = {}
_DIP_CACHE = OrderedDict()
_DIP_PAUSED = 0.0
_LEADS = OrderedDict()
_IDENTITY_DB = None
_SKU_LEADS = OrderedDict()
_SKU_TTL = 7*86400
# Public identifiers only. A tracker can re-open an older URL if it independently
# repeats the item, SKU, title and store. Never retain a price on this clock.
_TRACKER_ID_TTL = 30*86400


def _item_id(url):
    canonical = item_url(url)
    return ITEM_PATH.fullmatch(urlsplit(canonical).path)[1] if canonical else None


def _lead_key(term):
    return sha256(" ".join(term.casefold().split()).encode()).digest()


def enable_public_cache(path):
    global _IDENTITY_DB
    _IDENTITY_DB=path


def _identities(rows):
    """Public US/global listing and SKU crosswalk only, never a quote."""
    from ali_chart_catalog import _seller_identity, _sku_anchors
    # The live board can hold 24 variants. A single listing with several
    # cheap colors shouldn't consume all eight persistent recheck slots.
    stores,first,other=set(),[],[]
    for row in sorted(rows[:72],key=lambda r:not (isinstance(r,dict) and
            re.search(r"\busa?[ -]*plug\b",str(r.get("variant","")),re.I))):
        store=_seller_identity(row.get("store","")) if isinstance(row,dict) and isinstance(row.get("store"),str) else ""
        (other if not store or store in stores else first).append(row)
        stores.add(store)
    return tuple({**fields,"sku":sku} for (_,sku),fields in _sku_anchors(first+other).items())[:8]


def _remember_skus(term, source):
    # Reopen comparison-only identities too. The crosswalk deliberately
    # drops amount, eligibility and shipping fields before storage.
    rows=_identities([r for k in ("liveOptions","variantChecks","unavailableOptions")
                      for r in source.get(k,()) if r.get("sourceMethod")=="Omkar" and
                      (k!="liveOptions" or r.get("newShopper") is False and not r.get("comparisonOnly"))])
    if not rows:
        return
    key=_lead_key(term)
    with _DIP_LOCK:
        # A partial refresh can miss a store for a few seconds. Save each
        # identity on its own clock. Never revive an older option merely
        # because a different seller supplied an update.
        prior=_saved_identities(key,_TRACKER_ID_TTL)
        stamp=time.time()
        refreshed={r["url"] for r in rows}
        current=[dict(r,seenAt=stamp) for r in rows]
        combined=current+[r for r in prior if r["url"] not in refreshed]
        stamps={(r["globalUrl"],r["sku"]):r["seenAt"] for r in combined}
        rows=tuple(dict(r,seenAt=stamps[r["globalUrl"],r["sku"]]) for r in _identities(combined))
        _SKU_LEADS[key]=(stamp,rows)
        _SKU_LEADS.move_to_end(key)
        while len(_SKU_LEADS)>256:
            _SKU_LEADS.popitem(last=False)
    if _IDENTITY_DB is None:
        return
    try:
        with closing(sqlite3.connect(_IDENTITY_DB,timeout=.15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS ali_public_skus (
                product BLOB PRIMARY KEY, checked REAL NOT NULL, bindings TEXT NOT NULL)""")
            db.execute("""INSERT INTO ali_public_skus VALUES (?,?,?) ON CONFLICT(product)
                DO UPDATE SET checked=excluded.checked,bindings=excluded.bindings
                WHERE excluded.checked>=ali_public_skus.checked""",(key,stamp,json.dumps(rows)))
            db.execute("""DELETE FROM ali_public_skus WHERE checked<=? OR product IN
                (SELECT product FROM ali_public_skus ORDER BY checked DESC LIMIT -1 OFFSET 256)""",
                (stamp-_TRACKER_ID_TTL,))
    except (OSError,sqlite3.Error):
        pass


def _saved_identities(key,max_age=_SKU_TTL):
    hit=_SKU_LEADS.get(key)
    if not hit and _IDENTITY_DB is not None:
        try:
            with closing(sqlite3.connect(_IDENTITY_DB,timeout=.15)) as db:
                row=db.execute("SELECT checked,bindings FROM ali_public_skus WHERE product=?",(key,)).fetchone()
            if row:
                hit=(row[0],json.loads(row[1]))
        except (OSError,sqlite3.Error,TypeError,ValueError,RecursionError):
            pass
    if not hit or not isinstance(hit[1],(list,tuple)):
        return ()
    stamp,bindings=hit
    clock=time.time()
    clean=[]
    for r in bindings[:8]:
        if not isinstance(r,dict):
            continue
        seen=r.get("seenAt",stamp)
        if type(seen) in (int,float) and 0<=clock-seen<max_age:
            clean.extend(dict(v,seenAt=seen) for v in _identities([r]))
    return tuple(clean)


def _previous_skus(term,*,max_age=_SKU_TTL):
    with _DIP_LOCK:
        rows=list(_saved_identities(_lead_key(term),max_age))
        # A more specific search can reuse the identities discovered by a
        # generic name search, never its selected price or checkout terms.
        from ali_live_offers import _selected_match,_plug_text
        from product_prices import MODEL_CODE
        query=_plug_text(term)
        model=" ".join(re.sub(r"\b(?:US|UK|EU|AU)[ -]?plug\b"," ",query,flags=re.I).split())
        if model and model!=query and MODEL_CODE.search(model):
            rows.extend(r for r in _saved_identities(_lead_key(model),max_age) if
                        _selected_match(query,r.get("title",""),_plug_text(r.get("variant",""))))
        return _identities(rows)


def remember_leads(term,source):
    """Keep only public identities, not prior amounts or buyer details, across catalog rotations."""
    _remember_skus(term,source)
    regional={}
    for row in source.get("optionRecords",()):
        if row.get("comparisonOnly") and _item_id(row["url"]):
            regional.setdefault(row["url"],{key:row[key] for key in ("url","store","title","variant")})
    public_ids=[r["listingId"] for r in source.get("priceReferences",())
                if not r.get("conflict") and not r.get("sku") and r.get("listingId")==_item_id(r["url"])]
    if regional or public_ids:
        key=_lead_key(term)
        with _DIP_LOCK:
            _LEADS[key]=(time.monotonic()+86400,tuple(regional.values())[:2],tuple(public_ids[:5]))
            _LEADS.move_to_end(key)
            if len(_LEADS)>256:
                _LEADS.popitem(last=False)


def previous_leads(term):
    with _DIP_LOCK:
        key=_lead_key(term)
        if saved:=_LEADS.get(key):
            if saved[0]>time.monotonic():
                return saved[1:]
            _LEADS.pop(key)
    return (),()


def needs_references(source):
    """Supplement sparse or item-only feeds. Keep each tracker outside landed costs."""
    if (source.get("partial") or source.get("feed") == "export" or
            any(r.get("newShopper") or r.get("priceBasis")=="public-sale"
                for k in ("storefrontOffers","lastObservedOffers") for r in source.get(k,()))):
        return True
    # A feed can list the same item more than once, sometimes as separate
    # SKU links. Supplement it until there is a full set of distinct offers
    # with published shipping. Trackers cannot fill the shipping field.
    complete = set()
    for row in source.get("listings", ()):
        identity = _item_id(row.get("url"))
        freight = row.get("shippingEstimate")
        if (identity and type(row.get("price")) in (float, int) and 0 < row["price"] < 1e9
                and type(freight) in (float, int) and 0 <= freight < 1e9 and row.get("shippingLocator")
                and row.get("shippingPostalCode") and not row.get("newShopper")
                and not row.get("promotion") and not row.get("conditionalPrice")):
            complete.add(identity)
    return len(complete) < 5


def _catalog_search(provider, term, deadline, refresh):
    """Retry local directory discovery on a compact label, never relax record matching."""
    from product_prices import MODEL_CODE, PACK, matches

    rows = provider.search_catalog(term, deadline, refresh=refresh)
    if rows or time.monotonic() + 1.0 >= deadline:
        return rows
    # Directory slugs may truncate pack information or a kit suffix. The
    # actual product record still has to identify the requested pack/model.
    hint = PACK.sub(" ", term)
    if MODEL_CODE.search(hint):
        hint = re.sub(r"\s+(?:kit|set|bundle)$", "", hint.strip(), flags=re.I)
    hint = " ".join(hint.split()).strip(" ,.-")
    if not hint or hint == term or not re.search(r"[a-z]{2}|[\u3400-\u9fff]", hint, re.I):
        return []
    retry = provider.search_catalog(hint, deadline, refresh=refresh)
    return [r for r in retry if isinstance(r, dict) and isinstance(r.get("title"), str)
            and matches(term, r["title"], r)]


def _supplement(term, deadline, refresh, option_tables, preferred=()):
    if option_tables:
        import ali_variant_tables
        options=ali_variant_tables.lookup(term, deadline, refresh, preferred=preferred)
        result={"options":options}
        # Discovery runs independently of any export. Recheck the actual US
        # listing behind a newly discovered option, even for first-time users.
        if not preferred and options and time.monotonic()+.4 < deadline:
            result.update(_listing_checks(options,deadline,refresh))
        return result
    import ali_dip_catalog
    return {"publicIds":ali_dip_catalog.search_catalog(term, deadline, refresh)}


def _candidate_stores(term, items, covered):
    """Index US IDs for option discovery only, retaining the original seller."""
    from ali_chart_catalog import _seller_identity, _seller_terms
    from ali_variant_tables import option_search_term
    from price_comparison import _matches_label

    hints = tuple(dict.fromkeys([term, option_search_term(term), *_seller_terms(term)]))
    candidates = []
    for row in items:
        number, price = row.get("listingId"), row.get("price")
        if (not isinstance(number, str) or not re.fullmatch(r"3256\d{12}", number)
                or number in covered or row.get("url") != f"https://www.aliexpress.us/item/{number}.html"
                or row.get("currency") != "USD" or type(price) not in (int, float) or not 0 < price < 10**7
                or not row.get("store") or not row.get("title")
                or not any(q and _matches_label(q, row["title"]) for q in hints)):
            continue
        candidates.append((price, number, _seller_identity(row["store"])))
    return {number:store for _,number,store in sorted(candidates) if store}


def _market_options(term, anchors, tables, deadline, refresh, market):
    """Use the same on-demand market search to check otherwise missed option tables."""
    from ali_chart_catalog import _seller_identity
    from ali_regular import alternatives
    from ali_variant_tables import lookup

    # Promotions already trigger a targeted lookup. Keep that path independent
    # of the ordinary title search, without reading the same tables twice.
    result = alternatives("OneFindMe", term, anchors, tables, deadline, refresh, market)
    if result or time.monotonic()+.6 >= deadline:
        return result
    try:
        existing = tables.result(timeout=0).get("options", ())
        items = market.result(timeout=max(0, deadline-time.monotonic()-.6)).get("items", ())
    except (CancelledError, FutureTimeout, RuntimeError, OSError, ValueError, SourceError):
        return {}
    if not items or time.monotonic()+.6 >= deadline:
        return {}
    covered = {_item_id(r.get("url")) for r in existing}
    preferred = _candidate_stores(term,items,covered)
    if not preferred:
        return {}
    # Reuse the catalog's cache and in-flight reads. A lead never supplies
    # the option, price or dispatch country. Parse the original query again.
    rows = lookup(term, deadline, refresh, preferred=tuple(preferred)[:4], only_preferred=True)
    return {"options":[row for row in rows
                       if preferred.get(_item_id(row.get("url"))) == _seller_identity(row["store"])]}


def _cheaper_selections(scope, selections, clock):
    """Narrow a follow-up to unresolved SKUs that could beat a comparable quote.

    A US shipping rate can prioritize a search but cannot rule out a
    different price for the requested ZIP. Use only the goods price as
    the lower bound, with neither free freight nor zero duty assumed.
    """
    from ali_chart_catalog import _seller_identity
    from ali_regular import _key, _money
    from site_products import boundary

    complete = [r for r in scope.get("offers", ()) if r.get("total")]
    if not complete:
        return selections
    postal = scope.get("postalCode")
    if scope.get("quantity") != 1 or not postal:
        return []
    resolved, totals = set(), {}
    for quote in complete:
        sku = quote.get("sku")
        seller = _seller_identity(quote.get("seller") or "")
        stamp, expiry = boundary(quote.get("checkedAt")), boundary(quote.get("expiresAt"))
        if (not isinstance(sku,str) or not sku or not seller or not _money(quote["total"]) or quote["total"] <= 0
                or quote.get("shippingPostalCode") != postal or quote.get("quantity") != 1
                or not stamp or not expiry or not stamp <= clock < expiry):
            continue
        identity = (_item_id(quote.get("url")), seller, sku)
        resolved.add(identity)
        # Seller-published quotes often identify only a SKU. Recover the
        # readable option solely from that same seller, listing and SKU.
        key = _key(quote)
        if not key or key == ("sku "+sku,):
            matches = {_key(r) for r, aliases, name in selections
                       if identity[0] in aliases and (name, r["sku"]) == identity[1:]
                       and r.get("price") == quote.get("price")}
            if len(matches) != 1:
                continue
            key = matches.pop()
        group = (key, quote.get("packQuantity") or 1)
        # A lower checkout with buyer-paid duties cannot eliminate a
        # slightly dearer seller that may be the first duty-paid offer.
        prepaid=(quote.get("dutyIncluded") is True and not quote.get("dutyExcluded")
                 and not quote.get("dutyConflict") and quote.get("duty") in (None,0))
        limit=round(quote["total"]*100) if prepaid else math.inf
        totals[group] = min(totals.get(group, math.inf), limit)
    cheaper = []
    for row, aliases, seller in selections:
        limit = totals.get((_key(row), row.get("packQuantity") or 1))
        price, shipping = row.get("price"), row.get("countryShipping")
        if (not limit or not _money(price) or not price or row.get("quantity", 1) != 1
                or row.get("shipsFrom") != "China" or row.get("shippingPostalCode") not in (None, postal)
                or any((number, seller, row["sku"]) in resolved for number in aliases)):
            continue
        hint = round(price*100)
        if shipping is not None:
            if not _money(shipping) or row.get("shippingCountry") != "US":
                continue
            hint += round(shipping*100)
        if round(price*100) < limit:
            cheaper.append((hint, row, aliases, seller))
    # Keep space for independent stores before checking multiple listings
    # of one shop. Duplicate US and global IDs share the same search.
    primary, others, stores, seen = [], [], set(), set()
    for _,row,aliases,name in sorted(cheaper,key=lambda entry:(bool(entry[1].get("newShopper")),entry[0])):
        keys={(number,name,row["sku"]) for number in aliases}
        if seen.intersection(keys):
            continue
        seen.update(keys)
        (others if name in stores else primary).append((row,aliases,name))
        stores.add(name)
    return (primary+others)[:12]


def _live_delivery_ids(source, term, blocked, clock):
    """Look for declarations of the selected US options, even without a market ad.

    Keep the merchant local. Only validated public item and option IDs can
    enter the seller declaration search. Both aliases come from one record.
    """
    from ali_chart_catalog import _seller_identity
    from ali_regular import _money
    from ali_live_offers import _selected_match, _plug_text
    from ali_route_policy import current_codes, search_priority
    from site_products import boundary

    candidates, conflicts, sellers, selections = {}, set(), {}, []
    tagged=[(r,False) for r in source.get("liveOptions", ())]
    tagged.extend((r,True) for r in source.get("variantChecks", ()))
    for row,welcome in tagged:
        if (not isinstance(row, dict) or row.get("sourceMethod") != "Omkar"
                or row.get("currency") != "USD" or row.get("shippingCountry") not in (None, "US")
                or row.get("shipsFrom") not in (None, "China")
                or row.get("originCountry") not in (None, "CN") or row.get("newShopper") is not welcome
                or welcome and (row.get("priceBasis")!="new-shopper" or not row.get("comparisonOnly")
                                or row.get("shipsFrom")!="China" or not _money(row.get("price")) or not row["price"])
                or not welcome and (row.get("priceBasis") not in ("regular","standard-sale")
                                    or row.get("comparisonOnly") or row.get("onePerShopper"))
                or row.get("available") is False or row.get("inStock") is False or row.get("stock")==0
                or any(row.get(k) for k in ("conflict", "dutyConflict", "conditionalPrice","couponCode","promotion"))
                or not all(isinstance(row.get(k), str) and row[k].strip()
                           for k in ("url", "store", "title", "variant", "sku"))
                or not re.fullmatch(r"[1-9][0-9]{10,20}", row["sku"])):
            continue
        if row.get("sellerCountry") != "CN":
            # Comparison shops can supply their own duty terms, never CN
            # supplier identity. Only request evidence for a specific route.
            if (not re.fullmatch("[A-Z]{2}",str(row.get("sellerCountry")))
                    or row.get("originCountry") != "CN" or row.get("shipsFrom") != "China"
                    or row.get("shippingCountry") != "US" or not _money(row.get("countryShipping"))
                    or not row.get("shippingMethod") or not _money(row.get("price")) or not row["price"]
                    or row.get("dutyExcluded") or row.get("quantity",1)!=1
                    or row.get("dutyIncluded") and not row.get("dutyBasis")):
                continue
        stamp, expiry = boundary(row.get("checkedAt")), boundary(row.get("expiresAt"))
        seller = _seller_identity(row["store"])
        if (not stamp or not expiry or not stamp <= clock < expiry <= stamp+timedelta(hours=1)
                or not seller or not _selected_match(_plug_text(term),row["title"],_plug_text(row["variant"]))):
            continue
        canonical = row.get("globalUrl") or row["url"]
        if (not isinstance(canonical, str)
                or not re.fullmatch(r"https://www\.aliexpress\.com/item/100[0-9]{12,15}\.html", canonical)
                or row["url"] != canonical and not re.fullmatch(
                    r"https://www\.aliexpress\.us/item/3256[0-9]{12}\.html", row["url"])):
            continue
        aliases = {number:url for url in (row["url"], canonical) if (number:=_item_id(url))}
        if blocked.intersection(aliases):
            continue
        for number in aliases:
            identity = seller, row["sellerCountry"]
            if sellers.setdefault(number, identity) != identity:
                conflicts.add(number)
        selections.append((row, aliases, seller))
    valid = [selection for selection in selections if not conflicts.intersection(selection[1])]
    # Keep all qualifying IDs for binding. The public index prioritizes
    # independent sellers before spending the remaining budget on aliases.
    codes = current_codes()
    def priority(selection):
        row=selection[0]
        return (bool(row.get("newShopper")),search_priority(row,codes),
                not re.search(r"\bUS[ -]*plug\b",row["variant"],re.I))
    valid.sort(key=priority)
    for row, aliases, seller in _cheaper_selections(source.get("chinaSourcing",{}),valid,clock):
        for number, url in aliases.items():
            identity = candidates.setdefault(number, {"url":url, "listingId":number, "store":row["store"],
                "sourceMethod":"Omkar", "comparisonOnly":True, "discoveryOnly":True, "skus":[]})
            if row["sku"] not in identity["skus"]:
                identity["skus"].append(row["sku"])
    return candidates


def _public_delivery_ids(source, term, blocked):
    """Use public listing/option bindings as search keys only, never delivery evidence."""
    from ali_chart_catalog import _seller_identity, _sku_anchors
    from ali_live_offers import _selected_match, _plug_text

    fresh=[r for r in source.get("skuChecks",()) if isinstance(r,dict) and
           not (r.get("conflict") or r.get("newShopper") or r.get("conditionalPrice"))]
    current={r.get("globalUrl") for r in fresh if r.get("sku")}
    hints=[*fresh,*(r for r in _previous_skus(term,max_age=_TRACKER_ID_TTL) if r["globalUrl"] not in current)]
    ids, bad = {},set()
    for (_,sku),row in _sku_anchors(hints).items():
        seller=_seller_identity(row["store"])
        if not seller or not _selected_match(_plug_text(term),row["title"],_plug_text(row["variant"])):
            continue
        urls=dict.fromkeys([row["url"],row["globalUrl"]])
        if any(_item_id(u) in blocked for u in urls):
            continue
        for url in urls:
            number=_item_id(url)
            target=ids.setdefault(number,dict(url=url,listingId=number,store=row["store"],
                sourceMethod="Public SKU",comparisonOnly=True,discoveryOnly=True,skus=[],options={}))
            if (_seller_identity(target["store"])!=seller or target["url"]!=url
                    or target["options"].setdefault(sku,row["variant"])!=row["variant"]):
                bad.add(number)
            elif sku not in target["skus"]:
                target["skus"].append(sku)
    return {n:r for n,r in ids.items() if n and n not in bad}


def _discovery_ids(source, term, items, blocked, matched, clock):
    """Find independent catalog IDs for seller-declaration checks only.

    A verified historical selection wins over an unbound advertisement in
    the public price board. That must not suppress the search for competing
    sellers. Forward only identities, never advertisements or prices.
    """
    from ali_chart_catalog import _seller_identity, _seller_terms, _price_date
    from evidence_prices import MODEL_CODE
    from price_comparison import _matches_label
    from site_products import boundary

    terms = tuple(dict.fromkeys([term, *_seller_terms(term)]))
    leads = {}
    # Non-model searches already keep all matching live ads. Public tracker
    # records with exact publisher/item paths can also identify a new shop
    # without a prior selection or a welcome promotion.
    hints = list(items) if MODEL_CODE.search(term) else []
    hints.extend(source.get("_catalogStores",()))
    hints.extend(lead for batch in source.get("_sellerSearch",())
                 if batch.get("provider")=="ChartBuy" for lead in batch.get("leads",()))
    for row in source.get("priceReferences",()):
        if (row.get("sourceMethod")=="ChartBuy" and not row.get("conflict")
                and reference(term,row)):
            hints.append({**row, "comparisonOnly":True})
    for row in hints:
        number, provider = row.get("listingId"), row.get("sourceMethod")
        if (not isinstance(number,str) or number in blocked or number in matched
                or not row.get("comparisonOnly") or row.get("currency")!="USD"
                or row.get("conflict") or not row.get("title") or not row.get("store")):
            continue
        if provider=="OneFindMe" and re.fullmatch(r"3256\d{12}",number):
            domain = "us"
        elif (provider=="ChartBuy" and re.fullmatch(r"100\d{12,15}",number)
              and _price_date(row.get("priceDate"),clock.isoformat())):
            domain = "com"
        else:
            continue
        if row.get("url")!=f"https://www.aliexpress.{domain}/item/{number}.html":
            continue
        when = boundary(row.get("checkedAt"))
        if not when or not timedelta()<=clock-when<timedelta(minutes=15 if provider=="OneFindMe" else 60):
            continue
        seller = _seller_identity(row["store"])
        rank = next((i for i,q in enumerate(terms) if q and _matches_label(q,row["title"])),None)
        if not seller or rank is None:
            continue
        identity = {k:row[k] for k in ("listingId","sourceMethod","url","store","title","checkedAt")}
        identity.update(seller=row["store"],comparisonOnly=True,discoveryOnly=True)
        if leads.setdefault(number,(rank,seller,identity))!=(rank,seller,identity):
            leads[number] = None
    # Interleave different sellers before additional product IDs from a
    # single shop. The declaration search still has a shared 20-ID limit.
    used = set()
    first, rest = [], []
    for rank, seller, row in sorted((r for r in leads.values() if r),key=lambda r:r[0]):
        (rest if seller in used else first).append(row)
        used.add(seller)
    return (first+rest)[:max(0,20-len(matched))]


def more_sellers(source, term, market, deadline, refresh=False):
    """Second pass after an incomplete delivery. Never send another shopping query.

    Retain the same guards as the displayed price board but let the caller look
    beyond its first five stores. Each matched item is a lead for a separate
    shipping check. No table price, banner or country implies a checkout total.
    """
    from ali_chart_catalog import _seller_identity
    from site_products import boundary
    from sources import now

    summary = dict(matchedListings=0,matchedSellers=0,extraListings=0,extraSellers=0,
                   tablesRead=0,matchedTables=0)
    result = {"summary":summary,"options":[],"candidates":[]}
    if (source.get("supplierOnly") or not isinstance(term,str) or not term.strip()
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}
            or not math.isfinite(deadline) or time.monotonic()>=deadline):
        return result
    blocked = {_item_id(url) for url,check in source.get("linkChecks",{}).items()
               if check.get("linkStatus") in {"invalid","dead","blocked"}}
    def seller(row):
        return _seller_identity(row.get("store") or row.get("seller") or "")
    public = _public_delivery_ids(source,term,blocked)
    if public:
        summary.update(publicSkus=len({sku for r in public.values() for sku in r["skus"]}),
                       publicSkuStores=len({seller(r) for r in public.values()}))
    if market is None or any(r.get("total") for r in source.get("chinaSourcing",{}).get("offers",())):
        # Scheduled refreshes and comparisons against an existing complete
        # quote can recheck exact IDs only. Never start a new market search.
        live = {**public,**_live_delivery_ids(source,term,blocked,boundary(now()))}
        if live:
            result["candidates"] = list(live.values())
            summary.update(discoveryListings=len(live), discoverySellers=len({seller(r) for r in live.values()}))
        return result
    from ali_options_discovery import additional_tables
    from ali_variant_tables import option_search_term, parse_options
    from price_comparison import supplier_sample
    deadline = min(deadline,time.monotonic()+4)
    try:
        items = market.result(timeout=0).get("items",())[:20]
    except (CancelledError,FutureTimeout,RuntimeError,SourceError,OSError,ValueError,http.client.HTTPException):
        items = []
    old = [r for key in ("storefrontOffers","listings","marketListings","optionRecords")
           for r in source.get(key,())]
    known = {_item_id(r.get("url")) for r in old}
    sellers = {seller(r) for r in old}
    options = source.get("optionRecords",())
    excluded = blocked | {_item_id(r.get("url")) for r in options}
    hints = _candidate_stores(term,items,excluded)
    # Sort previously undiscovered stores first, then the lower item prices.
    preferred = sorted(hints,key=lambda key:hints[key] in sellers)
    # Even on manual refresh, reuse the freshly examined tables and robots
    # rules. The second pass must not repeat an interrupted first pass.
    try:
        tables = additional_tables(option_search_term(term) or term,deadline,preferred=preferred,
                                   excluded=excluded)
    except (RuntimeError,ValueError,SourceError,OSError,http.client.HTTPException):
        tables = {}
    summary["tablesRead"] = len(tables)
    groups = {}
    for url,html in tables.items():
        try:
            records = parse_options(term,url,html,now())
        except (TypeError,ValueError,OverflowError,RecursionError):
            continue
        if not records:
            continue
        key = records[0]["listingId"]
        if key in excluded or (key in hints and hints[key]!=seller(records[0])):
            continue
        # Retain multiple real variants without letting one giant option table
        # crowd out all other sellers.
        groups[key] = sorted(records,key=lambda r:(r["price"],r["variant"]))[:4]
        result["options"].extend(groups[key])
    summary["matchedTables"] = len(groups)
    anchors = [*source.get("storefrontOffers",()),*options,*result["options"]]
    # Existing ads may be linked to observed options through earlier records.
    # Preserve those identities even if the option table is now inaccessible.
    ads = supplier_sample(term,items,anchors,boundary(now()))
    candidates = {}
    for row in [*source.get("marketListings",()),*ads]:
        key = _item_id(row["url"])
        if not key or key in blocked or key in candidates or not seller(row):
            continue
        candidates[key] = {k:v for k,v in row.items() if k!="referralUrl"}
    for row in [*options,*result["options"]]:
        key = _item_id(row["url"])
        if (key and key not in blocked and row.get("comparisonOnly") and row.get("sourceMethod")=="Melovo"
                and seller(row)):
            candidates.setdefault(key,row.copy())
    # Preserve the distinction between dated options and US market ads.
    # Never splice a banner from one into the advertised price of the other.
    result["candidates"] = sorted(candidates.values(),key=lambda r:(seller(r) in sellers,r["price"],r["url"]))
    matched = {seller(r) for r in result["candidates"]}
    summary.update(matchedListings=len(candidates),matchedSellers=len(matched),
                   extraListings=len(candidates.keys()-known),extraSellers=len(matched-sellers))
    clock = boundary(now())
    live = {**public,**_live_delivery_ids(source,term,blocked,clock)}
    # Reserve the bounded lookup for exact SKU identities before generic ads.
    # A second ad for the same item cannot remove its seller/SKU constraint.
    if live:
        result["candidates"] = list(live.values()) + [
            row for row in result["candidates"] if _item_id(row["url"]) not in live]
    discovery = _discovery_ids(source,term,items,blocked,candidates.keys() | live.keys(),clock)
    if discovery:
        result["candidates"].extend(discovery)
    if public or source.get("_catalogStores"):
        summary["candidateStores"]=len({seller(r) for r in result["candidates"] if seller(r)})
    if discovery or live:
        summary["discoveryListings"] = len(discovery) + len(live.keys()-candidates.keys())
        summary["discoverySellers"] = len({seller(r) for r in [*discovery,*live.values()]}-matched)
    return result


def _regular_options(term,deadline,refresh,bindings):
    from ali_chart_catalog import lookup_regular
    # Query-specific IDs only. An updated selection for an item supersedes
    # ALL older options for that item, including those for another region.
    current={r.get("globalUrl") for r in bindings if r.get("sku")}
    bindings=[*bindings,*(r for r in _previous_skus(term,max_age=_TRACKER_ID_TTL)
                          if r["globalUrl"] not in current)]
    family=[]
    rows=lookup_regular(term,deadline,refresh,options=bindings,family_out=family)
    identities={(r.get("globalUrl"),r.get("sku"),r.get("store"),r.get("variant")):r for r in bindings}
    valid={}
    for row in rows:
        key=(row.get("globalUrl"),row.get("sku"),row.get("store"),row.get("variant"))
        ref=identities.get(key)
        row=dict(row)
        if ref and ref.get("url")==row.get("url"):
            row["variantSource"]="AliExpress option ID"
            if ref.get("sellerCountry") and ref.get("checkedAt"):
                row.update(sellerCountry=ref["sellerCountry"],locationCheckedAt=ref["checkedAt"])
        prior=valid.setdefault(key,row)
        if not prior or any(prior.get(k)!=row.get(k) for k in ("price","trackedAt","countryShipping")):
            valid[key]=None
    result={"skuChecks":[row for row in valid.values() if row]}
    if family:
        # An unnamed sibling is only a pointer to a store. Keep its amount,
        # SKU and freight out of the exact-option and delivery comparisons.
        result["catalogStores"]=[{k:r[k] for k in ("url","listingId","title","store",
            "sourceMethod","priceDate","checkedAt","currency","comparisonOnly") if k in r} for r in family[:12]]
    if not valid and family:
        # Kept out of SKU checks, freight and profit. One price per seller.
        sellers={}
        for row in sorted(family,key=lambda r:(r["price"],r["url"],r["sku"])):
            sellers.setdefault(row["store"].strip().casefold(),row)
        result["regularLeads"]=list(sellers.values())[:5]
    return result


def start_ali_only(term, deadline, *, anchors=(), automatic=False, refresh=False):
    """Read only AliExpress SKUs, even when the Affiliate feed has no credentials."""
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"true","1","yes"} or deadline <= time.monotonic():
        return []
    import ali_live_lookup
    remembered=_previous_skus(term)
    if not ali_live_lookup._key():
        # The tracker checks AliExpress SKUs only. Reopen identifiers,
        # never cached prices. Ads run separately and cannot bind a SKU.
        saved=_previous_skus(term,max_age=_TRACKER_ID_TTL)
        checks=[_REGULAR.submit(_regular_options,term,deadline-.2,refresh,[*anchors,*remembered])]
        if saved:
            checks.append(_EXTRA.submit(_listing_checks,saved,deadline,refresh))
        return checks
    # Interactive lookups can discover IDs directly in AliExpress. Give the
    # reader an empty ad set without starting a cross-market search. None
    # keeps unattended refreshes restricted to previously identified items.
    market=None
    if not automatic:
        market=Future()
        market.set_result({"items":[]})
    return [_REGULAR.submit(ali_live_lookup.lookup,term,anchors,market,deadline-.2,
                            remembered=remembered)]


def start(term, deadline, refresh, *, anchors=(), options=(), market=None):
    if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"true","1","yes"} or deadline <= time.monotonic():
        return []
    import ali_chart_catalog
    import ali_public_catalog
    saved,public_ids=previous_leads(term)
    # An export can cover just one seller. Reopen other sellers' exact
    # options independently, even if no product-detail quota remains.
    identities=_previous_skus(term)
    known={(a.get("url"),a.get("sku")) for a in anchors}
    anchors=[*anchors,*(r for r in (*identities,*saved) if (r["url"],r.get("sku")) not in known)]
    preferred=tuple(dict.fromkeys(_item_id(r["url"]) for r in anchors))
    # The public listing check is bounded to two items. Prefer the sellers
    # whose exact options were recently seen over older directory entries.
    follow=[_EXTRA.submit(_listing_checks,[*identities,*anchors],deadline,refresh)] if preferred else []
    bindings=[*anchors,*options]
    import ali_live_lookup
    follow.append(_REGULAR.submit(_regular_options,term,deadline-.2,refresh,bindings))
    if ali_live_lookup._key():
        follow.append(_REGULAR.submit(ali_live_lookup.lookup,term,bindings,market,deadline-.2,remembered=identities,
                                      duty_search=market is not None))
    if public_ids:
        # An expired tracker URL can seed the free ID lookup. Its prior price
        # never competes with new records, including when the provider fails.
        seed=Future()
        seed.set_result({"publicIds":public_ids})
        follow.append(seed)
    tables=_EXTRA.submit(_supplement,term,deadline,refresh,True,preferred)
    # Start immediately on a known welcome price. On a first visit wait for
    # independent option discovery in a separate pool under the same deadline.
    from ali_regular import alternatives
    follow.append(_SELLERS.submit(alternatives,"ChartBuy",term,anchors or options,tables,deadline,refresh))
    if market is not None:
        follow.append(_SELLERS.submit(_market_options,term,anchors or options,tables,deadline,refresh,market))
    return ([_READERS.submit(_catalog_search, provider, term, deadline, refresh)
             for provider in (ali_chart_catalog, ali_public_catalog)] +
            [tables,_EXTRA.submit(_supplement,term,deadline,refresh,False,preferred)]+follow)


def reference(term, item):
    """Accept only a publisher record tied to the same numeric AliExpress ID."""
    import ali_chart_catalog
    import ali_public_catalog
    from product_prices import listings

    if not isinstance(item,dict):
        return None
    method = item.get("sourceMethod")
    identifier = item.get("listingId")
    price = item.get("price")
    if (not isinstance(identifier,str) or not re.fullmatch(r"[1-9][0-9]{7,21}",identifier)
            or item.get("url") != f"https://www.aliexpress.com/item/{identifier}.html"
            or type(price) not in (float,int) or not 0 < price < 1e9 or not math.isfinite(price)
            or item.get("currency") != "USD" or not isinstance(method, str) or method not in _ORIGINS
            or any(item.get(key) for key in ("promotion","conditionalPrice","newShopper","onePerShopper","couponCode"))
            or not isinstance(item.get("title"),str) or RESTRICTED_PRICE.search(item["title"])):
        return None
    url = item.get("referenceUrl")
    if not isinstance(url,str) or len(url)>600 or re.search(r"[\s\\?#]",url):
        return None
    try:
        uri = urlsplit(url)
        if uri.scheme!="https" or uri.netloc!=_ORIGINS[method]:
            return None
        # A numeric ID appearing elsewhere in a slug (or in the variant
        # position) is not evidence that this is the requested listing.
        if method == "ChartBuy":
            path = ali_chart_catalog.ITEM.fullmatch(uri.path)
            if not path or path[2] != identifier or item.get("sku",path[3]) != path[3]:
                return None
        elif method == "DipScout":
            if not re.fullmatch(r"/product/[a-z0-9-]{1,300}-i"+identifier,uri.path):
                return None
        else:
            path = ali_public_catalog._ITEM.fullmatch(url)
            if not path or path[1] != identifier:
                return None
        field = "pageDate" if method=="Kubabu" else "priceDate"
        stamp = date.fromisoformat(item[field])
        checked = datetime.fromisoformat(item["checkedAt"].replace("Z","+00:00"))
        current = datetime.now(timezone.utc)
        if (not timedelta(0)<=current-checked<timedelta(hours=1)
                or not current.date()-timedelta(days=14)<=stamp<=checked.astimezone(timezone.utc).date()):
            return None
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
        return None
    # Pass only price, title and URL into the same product/pack/variant matcher
    # as official offers. In particular, never inherit estimated freight or tax.
    public = {key:item[key] for key in ("title","url","price","currency")}
    rows = listings(term, [public], item["checkedAt"])
    if not rows:
        return None
    result = dict(rows[0],sourceMethod=method,referenceUrl=url,listingId=identifier,
                  currency="USD",**{field:stamp.isoformat()})
    if method=="Kubabu":
        # These are tracker-reported orders with no transaction dates or
        # geography. They must never enter the completed-sales ledger.
        count, rating = item.get("reportedOrders"), item.get("reportedRating")
        if type(count) is int and 0<=count<10**9:
            result["reportedOrders"]=count
        if type(rating) in (float,int) and 1<=rating<=5:
            result["reportedRating"]=rating
    if isinstance(item.get("sku"),str) and re.fullmatch(r"\d{6,24}",item["sku"]):
        result["sku"] = item["sku"]
    if isinstance(item.get("store"),str) and re.fullmatch(r"[^<>@\r\n]{2,90}",item["store"]):
        result["store"] = item["store"]
    return result


def _dip_product(identifier, deadline, *, check=False):
    """Read one public price by numeric ID, never an affiliate redirect or discount."""
    from marketplace_directory import record_restriction
    global _DIP_PAUSED
    endpoint = "https://dipscout.com/api/v1/" + ("check?product=" if check else "products/") + identifier
    if not re.fullmatch(r"[1-9]\d{7,21}",identifier) or record_restriction(endpoint):
        return None
    # https://dipscout.com/terms permits 60/min per IP. Leave headroom for
    # other users of this address. A pause also applies to queued requests.
    with _DIP_LOCK:
        clock = time.monotonic()
        while _DIP_WINDOW and _DIP_WINDOW[0] <= clock-60:
            _DIP_WINDOW.popleft()
        if clock >= deadline or clock < _DIP_PAUSED or len(_DIP_WINDOW) >= 30:
            return None
        _DIP_WINDOW.append(clock)
    try:
        final, body = read_public(endpoint, redirects=0, json_data=True, limit=250_000, until=deadline)
        data = json.loads(body)
        if final != endpoint or not isinstance(data,dict):
            return None
        source = data.get("dataSource")
        row = data.get("data")
        if check:
            row = row.get("product") if isinstance(row,dict) else None
        if (not isinstance(source,str) or not source.startswith("Last recorded reading from the AliExpress affiliate API")
                or "dhgate" in source.casefold() or not isinstance(row,dict) or row.get("id") != identifier
                or row.get("isActive") is not True or row.get("currency")!="USD" or row.get("priceRange") is not None
                or row.get("market") not in ("global","us") or row.get("platform","AliExpress") != "AliExpress"
                or any(row.get(k) for k in ("promotion","conditionalPrice","couponCode","newShopper","onePerShopper"))
                or not isinstance(row.get("title"),str) or not 2<=len(row["title"].strip())<=500
                or not isinstance(row.get("pageUrl"),str)
                or not re.fullmatch(r"https://dipscout\.com/product/[a-z0-9-]{1,300}-i"+identifier,row["pageUrl"])
                or RESTRICTED_PRICE.search(row["title"])
                or type(row.get("price")) not in (int,float) or not 0<row["price"]<1e9
                or not re.fullmatch(r"\d{1,9}(?:\.\d{1,2})?",str(row["price"]))):
            return None
        stamp = datetime.fromisoformat(row["lastReadAt"].replace("Z","+00:00")).astimezone(timezone.utc)
        checked = datetime.now(timezone.utc)
        if not row["lastReadAt"].endswith(("Z","+00:00")) or not timedelta(0)<=checked-stamp<=timedelta(days=14):
            return None
        return {"url":f"https://www.aliexpress.com/item/{identifier}.html","listingId":identifier,
                "referenceUrl":row["pageUrl"],"sourceMethod":"DipScout","checkedAt":checked.isoformat(),
                "priceDate":stamp.date().isoformat(),"price":row["price"],"store":row.get("shop"),
                "currency":"USD","title":row["title"],"observedAt":stamp.isoformat(),"market":row["market"]}
    except SourceHTTPError as exc:
        # A missing history can be checked once via the public affiliate feed.
        # Only the listing number is sent. Never retry a denial or a throttle.
        if exc.status == 404 and not check and time.monotonic() < deadline:
            return _dip_product(identifier,deadline,check=True)
        if exc.status in (401,403,429,451,503):
            from ali_public_catalog import _delay
            with _DIP_LOCK:
                _DIP_PAUSED = max(_DIP_PAUSED,time.monotonic()+max(60,_delay(exc.retry_after)))
    except (SourceError, OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError,
            OverflowError, http.client.HTTPException):
        pass
    return None


def _dip_complete(identifier, job):
    with _DIP_LOCK:
        _DIP_PENDING.pop(identifier,None)
        if not job.cancelled() and not job.exception():
            record = job.result()
            _DIP_CACHE[identifier] = (time.monotonic() + (600 if record else 60),record)
            _DIP_CACHE.move_to_end(identifier)
            while len(_DIP_CACHE)>256:
                _DIP_CACHE.popitem(last=False)


def _dip_records(identifiers, deadline, refresh):
    if (os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}
            or time.monotonic()>=deadline):
        return {}
    ready, jobs = {}, {}
    with _DIP_LOCK:
        for identity in tuple(dict.fromkeys(identifiers))[:2]:
            expiry, record = _DIP_CACHE.get(identity,(0,None))
            if not refresh and expiry>time.monotonic():
                ready[identity]=record
            elif identity in _DIP_PENDING:
                jobs[_DIP_PENDING[identity]]=identity
            elif len(_DIP_PENDING)<6:
                job=_DIP_READERS.submit(_dip_product,identity,deadline)
                _DIP_PENDING[identity]=job
                jobs[job]=identity
                job.add_done_callback(lambda f,key=identity:_dip_complete(key,f))
    if jobs:
        done, _ = wait(jobs,timeout=max(0,deadline-time.monotonic()))
        for job in done:
            if not job.cancelled() and not job.exception():
                ready[jobs[job]]=job.result()
    return ready


def _listing_checks(anchors, deadline, refresh):
    """Recheck listing identities, never carry a variant price or shipping into this feed."""
    from product_prices import product_tokens
    by_id={}
    for anchor in anchors:
        url=anchor.get("url","")
        identity=_item_id(url)
        if (identity and url==f"https://www.aliexpress.us/item/{identity}.html"
                and anchor.get("variant") and anchor.get("title") and anchor.get("store")):
            by_id.setdefault(identity,anchor)
    rows=[]
    items=_dip_records(by_id,min(deadline-.15,time.monotonic()+3.5),refresh)
    for identity,item in items.items():
        if not item or item.get("market")!="us" or not isinstance(item.get("store"),str):
            continue
        previous=by_id[identity]
        if (item["store"].strip().casefold()!=previous["store"].strip().casefold()
                or not re.fullmatch(r"[^<>@\r\n]{2,100}",item["store"])):
            continue
        # Same seller and ID are necessary but a repurposed listing can still
        # be a different product. Require its previous title tokens as well.
        before=product_tokens(previous["title"])
        after=product_tokens(item["title"])
        if (not before or not before <= after or
                {"replacement","accessory","spare","only","compatible"} & (after-before)):
            continue
        rows.append(dict(item,url=previous["url"],comparisonOnly=True))
    return {"listingChecks":rows}


def _dip_references(source, term, excluded, deadline, refresh):
    """Only unmatched public AliExpress leads. Share reads of the same item between users."""
    if (source.get("supplierOnly") or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}
            or time.monotonic()>=deadline):
        return []
    deadline = min(deadline,time.monotonic()+2.2)
    links = {}
    for lead in source.get("links",()):
        url = lead.get("url")
        identity = _item_id(url)
        if (not identity or identity in excluded or identity in links or "?" in url
                or any(lead.get(k) for k in ("promotion","conditionalPrice","couponCode","newShopper","onePerShopper","price","sku"))
                or lead.get("linkStatus") in ("dead","invalid") or RESTRICTED_PRICE.search(str(lead.get("title","")))):
            continue
        links[identity] = url
        if len(links)==2:
            break
    ready = _dip_records(links,deadline,refresh)
    # Match each user's original variant independently, even for cache hits.
    return [dict(row,url=links[key]) for key,item in ready.items() if item and (row:=reference(term,item))]


def finish(source, tasks, term, deadline, refresh):
    """Keep current primary offers first. Never pick the cheaper of conflicting observations."""
    from product_prices import check_supplier_rows

    attempts=0
    if not tasks:
        return attempts
    done, pending = wait(tasks,timeout=max(0,deadline-time.monotonic()))
    for job in pending:
        job.cancel()
    known = {_item_id(r["url"]) for field in ("listings","manufacturerListings","storefrontOffers")
             for r in source.get(field,())}
    known.update(_item_id(r.get("globalUrl")) for r in source.get("storefrontOffers",()))
    checks = source["linkChecks"]
    known.update(_item_id(url) for url,check in checks.items() if check.get("linkStatus") in {"invalid","dead"})
    found, options, extra_links, price_checks, sku_checks = {}, [], [], [], []
    discovery=[]
    live_options=[]
    variant_checks=[]
    unavailable_options=[]
    regular_leads=[]
    for job in tasks:
        if job not in done or job.cancelled() or job.exception() is not None:
            continue
        candidates = job.result()
        if isinstance(candidates,dict):
            if "sellerSearch" in candidates:
                discovery.append(candidates["sellerSearch"])
                options.extend(candidates.get("options",[]))
                continue
            # Storefront links refer to a family of options. Do not promote an
            # option table or an ID-only discovery hit to a regular purchase price.
            options.extend(candidates.get("options",[]))
            sku_checks.extend(candidates.get("skuChecks",[]))
            if candidates.get("catalogStores") and not source.get("supplierOnly"):
                source["_catalogStores"]=candidates["catalogStores"]
            regular_leads.extend(candidates.get("regularLeads",[]))
            live_options.extend(candidates.get("liveOptions",[]))
            attempts+=candidates.get("detailAttempts",0)
            for key in ("detailAttempts","detailRead","detailStores","ddpSearch","choiceSearch","optionCheck","_detailVisited","_detailMerchants"):
                if key in candidates:
                    source[key]=candidates[key]
            variant_checks.extend(candidates.get("variantChecks",[]))
            unavailable_options.extend(candidates.get("unavailableOptions",[]))
            price_checks.extend(candidates.get("listingChecks",[]))
            extra_links.extend({"url":f"https://www.aliexpress.com/item/{num}.html"}
                              for num in candidates.get("publicIds",[])
                              if isinstance(num,str) and re.fullmatch(r"[1-9]\d{7,21}",num))
            continue
        if not isinstance(candidates,(list,tuple)):
            continue
        for candidate in candidates:
            row = reference(term, candidate)
            if not row or row["listingId"] in known:
                continue
            previous = found.get(row["url"])
            if previous and previous.get("conflict"):
                continue  # A later duplicate cannot erase a documented disagreement.
            if previous and previous["price"]!=row["price"]:
                # A different SKU or a site update date cannot settle a price discrepancy.
                row["conflict"] = {k:previous[k] for k in ("referenceUrl","price","sourceMethod","priceDate","pageDate") if k in previous}
            if not previous or row.get("conflict") or "priceDate" in row:
                found[row["url"]] = row
    if not source.get("supplierOnly") and len(source.get("listings",())) + sum("conflict" not in r for r in found.values()) < 5:
        excluded=known | {r["listingId"] for r in found.values()}
        leads = {**source,"links":[*extra_links,*source.get("links",())]}
        for row in _dip_references(leads,term,excluded,deadline,refresh):
            found[row["url"]]=row
    ordered = sorted(found.values(),key=lambda r:(bool(r.get("conflict")),r["price"],r["url"]))
    if discovery:
        source["_sellerSearch"]=discovery
    options=list({(r["url"],r["variant"],r.get("priceDate"),r["price"]):r for r in options}.values())
    other=[r for batch in discovery for r in batch["leads"]]
    pending_links = list({r["url"]:r for r in [*live_options,*sku_checks,*price_checks,*options,*ordered,*other,*regular_leads] if r["url"] not in checks}.values())
    if pending_links and time.monotonic()<deadline:
        try:
            checks.update(check_supplier_rows(pending_links[:8],refresh,deadline))
        except (OSError, ValueError, RuntimeError, SourceError):
            pass
    source["priceReferences"] = [r for r in ordered if checks.get(r["url"],{}).get("linkStatus")
                                 not in ("invalid","dead")][:5]
    if options:
        source["optionRecords"] = [r for r in options if checks.get(r["url"],{}).get("linkStatus")
                                   not in ("invalid","dead")]
    if live_options:
        source["liveOptions"]=[r for r in live_options
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    if variant_checks:
        # Keep conditional prices out of the delivery, customs and profit paths.
        source["variantChecks"]=[r for r in variant_checks
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    if unavailable_options:
        source["unavailableOptions"]=[r for r in unavailable_options
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    if sku_checks:
        source["skuChecks"]=[r for r in sku_checks
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    elif regular_leads:
        source["regularLeads"]=[r for r in regular_leads
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    if price_checks:
        source["listingPriceChecks"]=[r for r in price_checks
            if checks.get(r["url"],{}).get("linkStatus") not in ("invalid","dead")]
    presented = {r["listingId"] for r in source["priceReferences"]}
    source["links"] = [r for r in source["links"] if r.get("makerReference") or _item_id(r["url"]) not in presented]
    return attempts

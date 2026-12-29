"""Mainland merchant evidence and destination-bound store estimates, separate from customs."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import os
import re
import threading
import time
from urllib.parse import parse_qs, urlsplit

from delivery_scope import PORTLAND_ZIP
from site_products import boundary
from sources import now
from tradelane_shipping import SPECIAL_PURCHASE_TAX


_GROUPS = ThreadPoolExecutor(max_workers=3, thread_name_prefix="cn-sample")
_READERS = ThreadPoolExecutor(max_workers=15, thread_name_prefix="cn-merchant")
_CATALOG = ThreadPoolExecutor(max_workers=12, thread_name_prefix="cn-catalog")
_MERGE = ThreadPoolExecutor(max_workers=3, thread_name_prefix="cn-merge")
_TAX_LOCK = threading.Lock()
_VARIANT_LOCK = threading.Lock()
_VARIANTS = OrderedDict()
_TAX = None
_TAX_READER = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cn-tax")
# Last independently opened state record. A successful live check replaces it.
# This is the general tax rule only, never a checkout or customs declaration.
_LAST_TAX = {"sourceName":"Oregon Department of Revenue",
             "recordUrl":"https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx",
             "checkedAt":"2026-12-14T18:02:00Z",
             "recordLocator":"About sales tax in Oregon · No general sales or use/transaction tax"}


def _recent_tax(checked):
    proof = _LAST_TAX
    stamp = boundary(proof.get("checkedAt")) if proof else None
    if stamp and timedelta(0)<=boundary(checked)-stamp<timedelta(hours=24):
        return {**proof,"basis":"recent-state-rule",
                "recordLocator":proof["recordLocator"]+" · Previously checked during the past 24 hours"}
    return None


def _general_tax(deadline):
    from domestic_checkout_records import oregon_tax_rule
    global _TAX, _LAST_TAX
    with _TAX_LOCK:
        if _TAX and time.monotonic() < _TAX[0]:
            return _TAX[1]
        if deadline <= time.monotonic():
            return None
        proof, check = oregon_tax_rule(now(), deadline)
        # Only the state rule was checked here. This isn't a cart receipt.
        result = None
        if proof and proof.get("value") == "USD 0.00":
            result = {key: proof[key] for key in ("recordUrl","recordLocator","sourceName","checkedAt")}
            _LAST_TAX = result
        elif not proof and check.get("status")=="unavailable":
            _TAX = (time.monotonic()+30,None)
            return _recent_tax(now())
        else:
            # An opened, changed record invalidates the old rule immediately.
            _LAST_TAX = None
        _TAX = (time.monotonic() + (3600 if result else 30), result)
        return result


def _host(row):
    return (urlsplit(row["url"]).hostname or "").removeprefix("www.")


def _identity(row):
    url = urlsplit(row["url"])
    return _host(row), url.path.rstrip("/"), tuple(parse_qs(url.query).get("variant", ()))


def _search_key(query):
    return sha256(" ".join(query.casefold().split()).encode()).digest()


def _remember_variants(query,rows):
    """Remember public product identities only, never quotes, buyer information or prices."""
    found={_identity(row) for row in rows if _variant_id(row) and row.get("seller")
           and row.get("retailLinkStatus") not in {"dead","blocked","invalid"}
           and row.get("shippingLocator") and row.get("priceWithShipping") is not None}
    if not found:
        return
    key=_search_key(query)
    with _VARIANT_LOCK:
        clock=time.monotonic()
        prior=_VARIANTS.pop(key,{})
        entries={identity:clock+86400 for identity in sorted(found)[:10]}
        for identity,expiry in prior.items():
            if expiry>clock and len(entries)<10:
                entries.setdefault(identity,expiry)
        _VARIANTS[key]=entries
        if len(_VARIANTS)>256:
            _VARIANTS.popitem(last=False)


def _variant_leads(query):
    """Old reviewed pages can identify a SKU, never establish today's terms."""
    from reviewed_offer_records import REVIEWED
    from completed_sale_records import exact_match
    rows={}
    for record in REVIEWED:
        link={"url":record["recordUrl"]}
        if (_variant_id(link) and "/products/" in urlsplit(link["url"]).path
                and exact_match({"name":query},record,match_code=not record.get("bundleKey"))):
            rows[_identity(link)]=None
    with _VARIANT_LOCK:
        for identity,expiry in _VARIANTS.get(_search_key(query),{}).items():
            if expiry>time.monotonic():
                rows[identity]=None
    return tuple(rows)[:10]


def _reopen_variants(query,postal,deadline,leads):
    from competitor_price_search import lookup_cn_variants
    from product_prices import listings
    ids=list(dict.fromkeys(identity[2][0] for identity in leads))
    fresh=lookup_cn_variants(ids,postal,deadline)
    accepted=[]
    for row in fresh:
        if (_identity(row) not in leads or _variant_id(row)!=row.get("variantId")
                or row.get("shippingPostalCode")!=postal or row.get("condition")!="new"
                or row.get("currency")!="USD" or not row.get("shippingLocator")):
            continue
        accepted.append(row)
    # Reconfirm the name, model and requested pack against the new listing.
    return listings(query,accepted,now())


def _scoped(query, postal, deadline, *, discovery=None, **scope):
    from competitor_price_search import _collect, shopify
    from product_prices import listings
    raw, _, _ = _collect("shopify",shopify(discovery or query, deadline, postal_code=postal, pages=1, **scope))
    return listings(query, raw, now())


def _duty_service(name):
    """Reject conditional or ambiguous shipping labels, even if they mention DDP."""
    if not isinstance(name,str) or re.search(
            r"\b(?:DDU|DAP|excluded|excluding|except|no|non|not|unless|if|only|subject|may|unpaid|buyer|extra|plus|"
            r"additional|above|over|under|below|minimum|Europe|EU|UK|Canada|Australia|optional|estimate[d]?|"
            r"deposit|excludes|excluding|surcharge|elsewhere|possible|limits?|conditional|countries|regions)\b|[$%?]",
            name,re.I):
        return False
    return bool(re.search(r"\b(?:DDP|delivered dut(?:y|ies) paid|(?:import )?dut(?:y|ies)"
                          r"(?: (?:fee|fees))?(?: (?:and|&) tax(?:es)?)? (?:included|prepaid|paid))\b", name,re.I))


def _potential(row,postal):
    from store_location import recent
    from site_crawl import origin_of
    if (not postal or row.get("shippingPostalCode")!=postal or not row.get("shippingLocator") or
            row.get("priceWithShipping") is None or row.get("retailLinkStatus") in {"blocked","dead","invalid"}):
        return False
    proof=recent(origin_of(row["url"]),row.get("seller") or "")
    return bool(proof and (proof.get("coverage")=="included" or
                (not proof.get("policyNote") or proof.get("coverage")=="service") and _duty_service(row.get("shippingService"))))


def _duty_round(catalog, batches, query, postal, shops, deadline):
    """Use the same deadline for every pass. Never replace the original query for product matching."""
    def read(tasks, seconds):
        done,_ = wait(tasks,timeout=max(0,min(seconds,deadline-time.monotonic()-.95)))
        return [row for task in done if not task.cancelled() and not task.exception() for row in task.result()]
    # A dedicated merchant search prevents high-volume stores from crowding out
    # sellers whose US policies cover duty. Catalog ranking often hides colors.
    targeted = []
    if shops:
        targeted.append(_CATALOG.submit(_scoped,query,postal,deadline-.5,shops=shops))
    initial = read(batches,1.6)
    retry = not initial or any(not _potential(row,postal) for row in initial)
    if retry and time.monotonic()+1.3<deadline:
        targeted.append(_CATALOG.submit(_scoped,query,postal,deadline-.5,discovery=query+" duty paid"))
    searched = read(targeted[:1],2.9) if targeted else []
    qualified = [row for row in initial+searched if _potential(row,postal)]
    price_limit = None
    if qualified and time.monotonic()+1.25<deadline:
        ceiling = min(round(row["priceWithShipping"]*100) for row in qualified)-1
        hosts = list(dict.fromkeys([*shops,*(urlsplit(r["url"]).hostname for r in qualified)]))
        if ceiling>0 and hosts:
            price_limit = ceiling
            targeted.append(_CATALOG.submit(_scoped,query,postal,deadline-.4,shops=hosts,max_cents=ceiling))
    output = _expanded(catalog, [*batches,*targeted], query, deadline)
    _remember_variants(query,output["listings"])
    output["dutySearch"]={"requested":len(targeted), "completed":sum(t.done() and not t.cancelled()
        and not t.exception() for t in targeted), "lowerPriceLimitCents":price_limit}
    return output


def _expanded(catalog, batches, query, deadline):
    from product_prices import completed_source
    done, pending = wait([catalog, *batches], timeout=max(0, deadline-time.monotonic()-.25))
    for task in pending:
        task.cancel()
    base = completed_source("shopify", catalog, query, time.monotonic())
    extra = [row for task in batches if task in done and not task.cancelled() and not task.exception()
             for row in task.result()]
    if not extra:
        return base
    # A repeated variant isn't a second merchant. Do not select the lower
    # observation when overlapping catalog samples contradict each other.
    rows, conflicts = {}, set()
    for row in [*base["listings"], *extra]:
        key = _identity(row)
        old = rows.get(key)
        if old:
            if (old["price"] != row["price"] or old.get("seller") != row.get("seller")
                    or (old.get("priceWithShipping") is not None and row.get("priceWithShipping") is not None
                        and old["priceWithShipping"] != row["priceWithShipping"])):
                conflicts.add(key)
            if old.get("priceWithShipping") is not None or old.get("retailLinkStatus") or not row.get("shippingLocator"):
                continue
        rows[key] = row
    combined = sorted((row for key,row in rows.items() if key not in conflicts),
                      key=lambda r:(r["price"],r["title"],r["url"]))
    reason = "Conflicting variant prices excluded." if conflicts else base["reason"] if base["listings"] else ""
    return {**base, "listings":combined, "status":"results" if combined else "no match", "reason":reason,
            "checkedAt":now(), "excludedConflicts":len(conflicts)}


def expand(catalog, query, postal, deadline):
    """Broaden the US sample without treating dispatch country as a seller address."""
    from store_location import known_shops, duty_shops
    if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes") or time.monotonic()+1 >= deadline:
        return catalog
    scopes = [{"dispatch_cn": True}]
    covered = duty_shops()
    if shops := [s for s in known_shops() if s not in covered]:
        scopes.append({"shops":shops})
    batches = [_CATALOG.submit(_scoped,query,postal,deadline-.4,**scope) for scope in scopes]
    if postal and (leads:=_variant_leads(query)):
        batches.append(_CATALOG.submit(_reopen_variants,query,postal,deadline-.4,leads))
    return _MERGE.submit(_duty_round,catalog,batches,query,postal,covered,deadline)


def _read(catalog, postal, deadline):
    from competitor_price_search import lookup_cn_variants
    from store_location import lookup, recent
    from site_crawl import origin_of
    tax = _TAX_READER.submit(_general_tax,deadline) if postal==PORTLAND_ZIP else None
    data = catalog.result(timeout=max(0,deadline-time.monotonic()))
    # Keep completed proofs when a different seller's website stalls.
    deadline = min(deadline, time.monotonic()+4)
    rows = data.get("listings",[])
    selected = {}
    blocked = {_host(row) for row in rows if row.get("retailLinkStatus") in ("dead","invalid","blocked")}
    ranked = sorted(rows,key=lambda r:(not _potential(r,postal),
                                       not recent(origin_of(r["url"]),r.get("seller") or ""),
                                       not _duty_service(r.get("shippingService")),
                                       r.get("priceWithShipping") is None,r.get("priceWithShipping") or r["price"]))
    for row in ranked:
        if not row.get("seller") or not (row.get("shippingLocator") or row.get("linkCheckedAt")
                                        or _variant_id(row) and recent(origin_of(row["url"]),row["seller"])):
            continue
        host = _host(row)
        if host and host not in blocked:
            selected.setdefault(host,row)
        if len(selected) >= 14:
            break
    # A state tax lookup is independent of merchant discovery. Keep the
    # result available for AliExpress even if no competing shop responded.
    # Anonymous lookup_catalog accepts at most ten variant IDs per call.
    # Give each store a slot before expanding to additional colors and packs.
    ids = list(dict.fromkeys(v for r in [*selected.values(), *ranked]
                             if _host(r) in selected and (v := _variant_id(r))))[:24]
    routes = [_CATALOG.submit(lookup_cn_variants,ids[i:i+10],postal,deadline)
              for i in range(0,len(ids),10)] if postal else []
    work = {host:_READERS.submit(lookup,row,deadline) for host,row in selected.items()}
    futures = [*work.values(), *routes, *([tax] if tax else [])]
    done, pending = wait(futures, timeout=max(0,deadline-time.monotonic()-.05))
    for task in pending:
        task.cancel()
    def completed(task):
        if task in done and not task.cancelled() and task.exception() is None:
            return task.result()
    rule = completed(tax)
    if tax and not rule:
        rule = _recent_tax(now())
    locations = {}
    for host,task in work.items():
        row = selected[host]
        # A timeout cannot invalidate a still-current merchant disclosure.
        # An actual negative check must suppress that disclosure.
        locations[host] = (recent(origin_of(row["url"]),row["seller"]) if task in pending else completed(task))
    return locations, rule, len(work), [q for task in routes for q in completed(task) or []]


def _variant_id(row):
    values = parse_qs(urlsplit(row["url"]).query,keep_blank_values=True).get("variant",[])
    if len(values)==1 and re.fullmatch("[1-9][0-9]{0,19}",values[0]):
        return values[0]
    return None


def _route(row, proof, quotes, postal, clock):
    """Use only the original exact listing and keep the origin filter distinct from a shipping receipt."""
    if not quotes or not (variant := _variant_id(row)):
        return row
    matches = [quote for quote in quotes
               if quote.get("variantId")==variant and _identity(quote)==_identity(row)
               and quote.get("shippingPostalCode")==postal and quote.get("seller")==row.get("seller")
               and quote.get("condition")=="new" and quote.get("currency")=="USD"
               and (checked := boundary(quote.get("checkedAt"))) and timedelta(0)<=clock-checked<timedelta(hours=1)]
    if not matches:
        return row
    # Reject ambiguous pricing and mismatched model references instead of
    # mixing a cheap item from one response with freight from another.
    quote = matches[0]
    if len(matches)!=1 or quote["price"]!=row["price"] or any(
            quote.get(k) and row.get(k) and quote[k]!=row[k] for k in ("gtin","brand","mpn","sku","condition")):
        return None
    option = quote
    if (quote.get("dutyOption") and proof.get("coverage") != "included" and
            (proof.get("coverage")=="service" or not proof.get("policyNote") and not proof.get("coverage"))):
        option = quote["dutyOption"]
    if (row.get("shippingPostalCode")==postal and row.get("shippingService")==option.get("shippingService")
            and row.get("shippingEstimate") is not None and row["shippingEstimate"]!=option["shippingEstimate"]):
        return None
    return {**row, **{k:quote[k] for k in ("sku","mpn","gtin","condition","brand") if quote.get(k)},
            **{k:option[k] for k in ("shippingEstimate","priceWithShipping","shippingLocator",
                                      "shippingPostalCode","shippingService")},
            "shipsFromCountry":"CN","checkedAt":quote["checkedAt"],
            "dispatchEvidence":{"recordUrl":row["url"],"checkedAt":quote["checkedAt"],
                                "basis":"catalog-origin-filter",
                                "recordLocator":f"Shopify lookup_catalog · variant {variant} · available · "
                                                f"ships_from CN · ships_to US {postal}. "
                                                "China dispatch option. Final warehouse assigned at checkout or fulfillment."}}


def start(catalog, postal, deadline):
    if catalog is not None and os.getenv("AISSISTLY_OFFLINE","").lower() not in ("1","true","yes"):
        return _GROUPS.submit(_read,catalog,postal,deadline)
    return None


def _money(value):
    try:
        n=Decimal(str(value))
        if n.is_finite() and 0 <= n <= 10**9 and n == n.quantize(Decimal(".01")):
            return n
    except (InvalidOperation, ValueError):
        pass
    return None


def estimate(row, postal, quantity, tax):
    """Catalog delivery is for one listed package, not a quantity-scalable freight quote."""
    if (quantity!=1 or postal != PORTLAND_ZIP or not tax or
            row.get("shippingPostalCode")!=postal or not row.get("shippingLocator") or
            row.get("currency","USD")!="USD" or SPECIAL_PURCHASE_TAX.search(row["title"])):
        return {}
    price, shipping, total = (_money(row.get(key)) for key in ("price","shippingEstimate","priceWithShipping"))
    if not price or shipping is None or total != price+shipping:
        return {}
    return {"priceWithTax":float(total), "salesTax":0, "taxEvidence":tax}


def _coverage(entry, clock):
    """Only an explicit price inclusion can turn a catalog subtotal into a delivered estimate."""
    proof = entry["storeLocation"]
    coverage = proof.get("coverage")
    if ("priceWithTax" in entry and entry["marketplace"]=="Shopify" and _duty_service(entry.get("shippingService"))
            and (coverage=="service" or not proof.get("policyNote") and not coverage)):
        return {"dutyTreatment":"included","deliveredEstimate":entry["priceWithTax"],
                "dutyEvidence":{"recordUrl":entry["url"],"checkedAt":entry["checkedAt"],"basis":"service",
                                "recordLocator":entry["shippingLocator"]+" · "+entry["shippingService"]}}
    policy = proof.get("shippingPolicy")
    stamp = boundary(proof.get("policyCheckedAt") or proof.get("checkedAt"))
    if ("priceWithTax" not in entry or coverage not in {"included","domestic-conditional","checkout"}
            or not policy or not proof.get("policyNote") or not stamp or not timedelta(0)<=clock-stamp<timedelta(hours=24)
            or urlsplit(policy).scheme!="https" or urlsplit(policy).hostname!=urlsplit(entry["url"]).hostname):
        return {}
    evidence = {"recordUrl":policy, "recordLocator":proof["policyNote"], "checkedAt":stamp.isoformat()}
    if coverage == "domestic-conditional":
        # A merchant's warehouse collection is not proof of this order's actual dispatch.
        stock = proof.get("stockUrl","")
        if (entry.get("shipsFromCountry")=="CN" or urlsplit(entry["url"]).path not in proof.get("stockPaths",[])
                or not proof.get("stockVariant") or proof["stockVariant"].casefold() not in entry["title"].casefold()
                or urlsplit(stock).scheme!="https" or urlsplit(stock).hostname!=urlsplit(policy).hostname):
            return {}
        evidence["stockUrl"] = stock
    fields = {"dutyTreatment":coverage,"dutyEvidence":evidence}
    if coverage=="included":
        fields["deliveredEstimate"] = entry["priceWithTax"]
    return fields


def _oregon_evidence(proof, postal, clock):
    """Only expose a currently applicable state rule, never a merchant's implied zero."""
    from tradelane_shipping import TAX
    if (postal != PORTLAND_ZIP or not clock or not isinstance(proof,dict)
            or str(proof.get("recordUrl")).casefold() != TAX.casefold()
            or proof.get("sourceName") != "Oregon Department of Revenue" or not proof.get("recordLocator")
            or proof.get("value","USD 0.00") != "USD 0.00"):
        return None
    checked = boundary(proof.get("checkedAt"))
    if checked and timedelta(0) <= clock-checked < timedelta(hours=24):
        return dict(proof)
    return None


def _published_route(entry, sellers, tax, postal, quantity, clock):
    """Use the complete, independent China warehouse route for the same retailer SKU.

    Shopify sometimes quotes USPS. Do not apply a YunExpress shipping policy
    to USPS, another merchant, a marketplace listing or a different package.
    """
    from tradelane_shipping import POLICY, STORE, _product_lead

    if (not sellers or entry.get("marketplace")!="Shopify" or postal!=PORTLAND_ZIP or type(quantity)!=int
            or quantity!=1 or entry.get("seller","").casefold() not in ("openelab","openelab inc.","openelab inc")
            or entry.get("shipsFromCountry") not in (None,"CN") or entry.get("condition") not in (None,"new")
            or entry.get("shippingPostalCode") not in (None,postal) or SPECIAL_PURCHASE_TAX.search(entry["title"])
            or entry.get("dutyTreatment") or entry["storeLocation"].get("coverage") not in (None,"included")
            or entry["storeLocation"].get("shippingPolicy") not in (None,POLICY)
            or not entry["storeLocation"]["recordUrl"].startswith(STORE+"/")
            or any(entry.get(k) for k in ("conflict","promotion","newShopper","conditionalPrice","importConflict"))):
        return {}
    uri = urlsplit(entry["url"])
    params = parse_qs(uri.query,keep_blank_values=True)
    variant = _variant_id(entry)
    if (not variant or uri.scheme!="https" or uri.netloc!="openelab.com" or uri.fragment
            or params.get("currency",["USD"])!=["USD"] or params.get("country",["US"])!=["US"]
            or any(k not in {"currency","country","variant","_gsid"} and not k.startswith("utm_") for k in params)):
        return {}
    options = [r for r in sellers if isinstance(r,dict) and r.get("supplier")=="OpenELAB"
               and r.get("variantId")==variant]
    if len(options)!=1:
        return {}
    offer = options[0]
    url = offer.get("url")
    stamp, expiry = boundary(offer.get("checkedAt")),boundary(offer.get("expiresAt"))
    if (not _product_lead(url) or _identity(entry)!=_identity(offer) or offer.get("title")!=entry["title"]
            or offer.get("route")!="CN_US" or offer.get("shipsFromCountry")!="CN"
            or offer.get("manufacturerStatus")!="reseller-declared" or offer.get("postalCode")!=postal
            or type(offer.get("orderQuantity"))!=int or offer["orderQuantity"]!=1 or offer.get("currency")!="USD"
            or offer.get("shippingName")!="YunExpress" or offer.get("importTreatment")!="Included in the item price"
            or not stamp or not timedelta(0)<=clock-stamp<timedelta(hours=1) or not expiry or expiry<=clock
            or any(offer.get(k) for k in ("conflict","promotion","newShopper","conditionalPrice","importConflict"))):
        return {}

    def proven(key, expected_url):
        row = offer.get(key)
        observed = boundary(row.get("checkedAt")) if isinstance(row,dict) else None
        return (observed and timedelta(0)<=clock-observed<timedelta(hours=1)
                and row.get("url")==expected_url and isinstance(row.get("locator"),str) and row["locator"].strip())

    goods = proven("goodsEvidence",url)
    freight = proven("freightEvidence",POLICY)
    duty = proven("importEvidence",POLICY)
    if (not goods or not goods.startswith(f"Variant {variant} · ") or "warehouse" not in goods
            or not freight or "YunExpress" not in freight or "contiguous US" not in freight
            or not duty or "Customs" not in duty):
        return {}
    price, shipping = _money(offer.get("goodsAmount")), _money(offer.get("shippingAmount"))
    if (not price or price!=_money(entry["price"]) or shipping is None
            or entry.get("shippingEstimate") is not None and _money(entry["shippingEstimate"])!=shipping
            or entry.get("priceWithShipping") is not None and _money(entry["priceWithShipping"])!=price+shipping):
        return {}
    if "purchaseTaxAmount" in offer:
        from tradelane_shipping import TAX
        if _money(offer["purchaseTaxAmount"])!=0 or not proven("taxEvidence", TAX):
            return {}
        tax = {"sourceName":"Oregon Department of Revenue", "recordUrl":TAX,
               "recordLocator":offer["taxEvidence"]["locator"], "checkedAt":offer["taxEvidence"]["checkedAt"]}
    if not tax or ("totalAmount" in offer and (_money(offer["totalAmount"])!=price+shipping
                   or not proven("totalEvidence",url) or offer.get("conditional") is not True)):
        return {}
    total = float(price+shipping)
    return {"url":url, "shippingPostalCode":postal, "shippingService":"YunExpress",
            "shippingLocator":freight+" · Published seller rate, subject to checkout.",
            "shippingEstimate":float(shipping), "priceWithShipping":total,
            "priceWithTax":total, "salesTax":0, "taxEvidence":tax, "shipsFromCountry":"CN",
            "dispatchEvidence":{"recordUrl":url,"recordLocator":goods,"checkedAt":offer["goodsEvidence"]["checkedAt"],
                                "basis":"seller-warehouse"},
            "dutyTreatment":"included", "deliveredEstimate":total,
            "dutyEvidence":{"recordUrl":POLICY,"recordLocator":duty+" · "+offer["importTreatment"],
                            "checkedAt":offer["importEvidence"]["checkedAt"],"basis":"seller-policy"},
            "expiresAt":min(expiry,boundary(entry["expiresAt"]),stamp+timedelta(hours=1)).isoformat(),
            "checkedAt":offer["checkedAt"], "conditional":True}


def compare(result, locations, tax, quantity, checked, attempts=0, quotes=()):
    analysis = result["analysis"]
    postal = analysis.get("postalCode")
    clock = boundary(checked)
    state_rule = _oregon_evidence(tax,postal,clock)
    sellers = (result.get("manufacturers") or {}).get("resellerOffers",())
    stores=[]
    supplier = result["supplier"]
    offers = [("AliExpress",row,row["storeLocation"]) for row in supplier.get("chinaListings",[])]
    for source in result.get("competitors",[]):
        if source.get("name")!="Shopify" or source.get("status")!="results":
            continue
        for row in source["listings"]:
            proof = locations.get(_host(row))
            if proof and proof["seller"].casefold()==str(row.get("seller")).casefold():
                if quotes and quantity==1 and postal and clock:
                    row = _route(row, proof, quotes, postal, clock)
                if row:
                    offers.append((source["name"],row,proof))
    for market,row,proof in offers:
        stamp = boundary(row.get("checkedAt"))
        if (not stamp or not clock or not timedelta(0)<=clock-stamp<timedelta(hours=1)
                or row.get("sellerCountry") not in (None,"CN") or row.get("currency","USD")!="USD"
                or proof.get("country")!="CN" or not proof.get("recordUrl") or not proof.get("recordLocator")
                or not proof.get("checkedAt") or row.get("retailLinkStatus") in {"blocked","dead","invalid"}):
            continue
        if market=="AliExpress" and supplier.get("linkChecks",{}).get(row["url"],{}).get("linkStatus") in {"dead","invalid","blocked"}:
            continue
        until=stamp+timedelta(hours=1)
        if row.get("expiresAt"):
            expiry=boundary(row["expiresAt"])
            if not expiry or expiry <= clock:
                continue
            until=min(until,expiry)
        entry={**row,"marketplace":market, "seller":proof["seller"],"storeLocation":proof,
               "expiresAt":until.isoformat(), **estimate(row,postal,quantity,tax)}
        entry.update(_coverage(entry,clock))
        entry.update(_published_route(entry,sellers,state_rule,postal,quantity,clock))
        if quantity!=1 or postal!=row.get("shippingPostalCode"):
            for field in ("shippingEstimate","priceWithShipping","shippingPostalCode","shippingService","shippingLocator"):
                entry.pop(field,None)
        stores.append(entry)
    # First find the lowest priced package per store. A missing tax or shipping
    # amount cannot beat a complete estimate. AliExpress wins an equal total.
    stores.sort(key=lambda r:("deliveredEstimate" not in r,"priceWithTax" not in r,r.get("priceWithTax",0),
                              r["marketplace"]!="AliExpress",r.get("priceWithShipping",r["price"]),r["url"]))
    distinct={}
    for row in stores:
        distinct.setdefault(row["seller"].strip().casefold(),row)
    rows=list(distinct.values())
    shown=rows[:3]
    ali=next((r for r in rows if r["marketplace"]=="AliExpress"),None)
    if ali and ali not in shown:
        shown[-1]=ali
    return {"listings":shown,"pricedCount":len(stores),"storeCount":len(rows),
            **({"generalTaxEvidence":state_rule} if state_rule else {}),
            "dutySearch":next((s["dutySearch"] for s in result.get("competitors",[]) if s.get("dutySearch")),None),
            "dutyIncludedCount":sum("deliveredEstimate" in row for row in stores),
            "quotedCount":sum("priceWithTax" in row for row in stores),"checkedAt":checked,
            "checkedDomains":attempts,"quantity":quantity,"postalCode":postal,
            "defaultDestination":analysis.get("defaultDestination",False)}


def finish(result,job,quantity,deadline):
    locations,tax,attempts,quotes={},None,0,[]
    if job:
        try:
            locations,tax,attempts,quotes=job.result(timeout=max(0,min(4.5,deadline-time.monotonic())))
        except Exception:
            # A failed store search must leave existing marketplace data intact.
            job.cancel()
    return compare(result,locations,tax,quantity if quantity is not None else 1,now(),attempts,quotes)

"""Compare other AliExpress sellers without transferring an offer between variants."""
from concurrent.futures import CancelledError, TimeoutError as FutureTimeout
from datetime import date, timedelta
from decimal import Decimal
import math
import re
import time

from ali_chart_catalog import _seller_identity, _seller_terms
from aliexpress_offers import item_url
from site_products import boundary
from sources import now


def _variant(row):
    fields=row.get("optionValues")
    if fields:
        parts=[v+" plug" if "plug" in k.lower() and "plug" not in v.lower() else v
               for k,v in fields.items() if k.casefold()!="ships from"]
        return " / ".join(parts)
    return row.get("variant","")


def _key(row):
    # Match all chosen options within one row. A bag, an extra charger,
    # another pack size or a different plug defines a different purchase.
    return tuple(sorted(" ".join(s.casefold().split()) for s in _variant(row).split(" / ") if s.strip()))


def _promos(rows):
    return [r for r in rows if r.get("newShopper") and r.get("store") and _key(r)]


def _aliases(row):
    return {item.split("/")[-1].split(".")[0] for key in ("url","globalUrl")
            if (item:=item_url(row.get(key)))}


def _independent(row,reference):
    store=_seller_identity(row.get("store") or "")
    ids=_aliases(row)
    return (store and ids and store!=_seller_identity(reference["store"]) and
            not ids.intersection(_aliases(reference)) and
            (not row.get("sku") or row["sku"]!=reference.get("sku")))


def _search_label(term,promos):
    from product_prices import MODEL_CODE
    # Only complete an unambiguous model already present in the question.
    # Never send arbitrary seller text or a delivery address to the search API.
    codes={MODEL_CODE.search(_variant(r))[0] for r in promos if MODEL_CODE.search(_variant(r))}
    model=MODEL_CODE.search(term)
    if model and len(codes)==1:
        target=next(iter(codes))
        if target.casefold().startswith(model[0].casefold()+"-"):
            term=term[:model.start()]+target+term[model.end():]
        if all("us plug" in _key(r) for r in promos) and not re.search(r"\bplug\b",term,re.I):
            term=re.sub(r"\s+kit$","",term,flags=re.I)+" US plug"
    return term


def alternatives(provider,term,anchors,tables,deadline,refresh,market=None):
    from product_prices import matches, product_tokens
    # An expired selection can seed another seller search without reusing
    # any expired amounts. Public sale observations also need alternatives.
    promos=_promos(anchors) or [r for r in anchors if r.get("store") and _key(r)
                              and (r.get("priceBasis")=="public-sale" or
                                   r.get("globalUrl") and r.get("sku") and "price" not in r)]
    if not promos:
        try:
            promos=_promos(tables.result(timeout=max(0,deadline-time.monotonic())).get("options",[]))
        except (FutureTimeout,CancelledError,RuntimeError,ValueError,OSError):
            return {}
    if not promos or time.monotonic()>=deadline:
        return {}
    if provider=="OneFindMe":
        from ali_seller_search import search_alternatives
        rows=(market.result(timeout=max(0,deadline-time.monotonic())).get("items",[])
              if market is not None else search_alternatives(_search_label(term,promos),deadline,refresh))
    else:
        from ali_chart_catalog import alternative_sellers
        rows=alternative_sellers(term,promos,deadline,refresh)
    other=[]
    queries=list(dict.fromkeys([term,*_seller_terms(term)]))
    parts={"replacement","accessory","spare","insert","nut","head","adapter","cable","toolbox"}
    for row in rows:
        if not all(_independent(row,p) for p in promos):
            continue
        if (product_tokens(row["title"])-product_tokens(term)) & parts:
            continue
        if provider=="OneFindMe" and not any(matches(q,row["title"],row) for q in queries):
            continue
        other.append(row)
    result={"sellerSearch":{"provider":provider,"leads":other[:12]}}
    if provider=="OneFindMe" and other and time.monotonic()+.6<deadline:
        # Open the indexed US option tables for newly found stores. The
        # search card alone never establishes either option or eligibility.
        from ali_variant_tables import lookup
        ids=tuple(r["listingId"] for r in other if r.get("listingId"))
        if ids:
            result["options"]=lookup(term,deadline,refresh,preferred=ids,only_preferred=True)
    return result


def _recent(row,clock):
    day=boundary(row.get("checkedAt"))
    if not day or not timedelta()<=clock-day<timedelta(hours=1):
        return False
    if row.get("expiresAt"):
        return (boundary(row["expiresAt"]) or clock)>clock
    try:
        return timedelta()<=clock.date()-date.fromisoformat(row["priceDate"])<=timedelta(days=1)
    except (TypeError,ValueError,KeyError):
        return False


def _money(value):
    return type(value) in (int,float) and math.isfinite(value) and 0<=value<1e9 and round(value,2)==value


def _partial_checkout(row, postal):
    """Validate a regular-price SKU receipt, without substituting city freight."""
    receipt = row.get("partialCheckout")
    if (not isinstance(receipt, dict) or row.get("checkout") is not None
            or row.get("priceBasis") != "regular" or not row.get("sku")
            or receipt.get("sku") != row["sku"] or receipt.get("postalCode") != postal
            or set(receipt) - {"sku", "postalCode", "shipping", "tax", "duty"}
            or not _money(receipt.get("shipping")) or receipt["shipping"] != row.get("shipping")
            or any(not _money(receipt[k]) for k in ("tax", "duty") if k in receipt)):
        return None
    return receipt


def _settled_checkout(row,postal):
    """Reconcile the normalized receipt against this one regular offer.

    affiliate_export already checks the SKU before projecting a receipt to
    its four public fields. If richer context survives, require it to agree
    with the offer rather than silently ignoring another service or fee.
    """
    receipt=row.get("checkout")
    if (not isinstance(receipt,dict) or row.get("partialCheckout") is not None
            or not row.get("sku") or not postal or receipt.get("postalCode")!=postal
            or set(receipt)-{"sku","postalCode","seller","variant","quantity","currency","price",
                             "shipping","shippingMethod","tax","duty","total","internalNote"}
            or receipt.get("sku",row["sku"])!=row["sku"] or receipt.get("currency","USD")!="USD"
            or any(key in receipt and receipt[key]!=row.get(field) for key,field in (
                ("seller","store"),("variant","variant"),("shippingMethod","shippingMethod")))
            or any(type(obj.get("quantity",1)) is not int or obj.get("quantity",1)!=1
                   for obj in (row,receipt))
            or any(not _money(receipt.get(key)) for key in ("tax","duty","total"))
            or any(key in receipt and (not _money(receipt[key]) or receipt[key]!=row.get(key))
                   for key in ("price","shipping"))
            or any(row.get(key) for key in ("taxConflict","dutyConflict","shippingConflict"))
            or any(row.get(key) is not None and (not _money(row[key]) or row[key]!=receipt[field])
                   for key,field in (("duty","duty"),("salesTax","tax")))
            or row.get("dutyIncluded") and (row.get("dutyExcluded") or receipt["duty"]!=0)
            or row.get("taxIncluded") and receipt["tax"]!=0):
        return None
    charges=(row["price"],row["shipping"],receipt["tax"],receipt["duty"])
    if sum(Decimal(str(n)) for n in charges)==Decimal(str(receipt["total"])):
        return {key:receipt[key] for key in ("postalCode","tax","duty","total")}


def _compare(row,postal,clock,quantity):
    if (not _money(row.get("price")) or not row["price"] or row.get("currency","USD")!="USD"
            or not _recent(row,clock) or row.get("conflict")
            or row.get("available") is False or row.get("inStock") is False or row.get("stock")==0):
        return None
    result={k:row[k] for k in ("store","url","sku","price","sourceMethod","referenceUrl",
            "shippingMethod","listedShipping","priceDate","checkedAt","expiresAt","priceBasis","sellerCountry") if row.get(k) is not None}
    if not result.get("expiresAt"):
        result["expiresAt"]=min(boundary(row["checkedAt"])+timedelta(hours=1),
                                boundary(row["priceDate"])+timedelta(days=2)).isoformat()
    if row.get("onePerShopper"):
        result["onePerShopper"]=True
    result["variant"]=_variant(row)
    result["state"]="promotion" if row.get("newShopper") else "unconfirmed"
    if (not row.get("newShopper") and not any(row.get(k) for k in
            ("onePerShopper","couponCode","conditionalPrice","promotion","conflict"))
            and row.get("priceBasis")=="regular" and not row.get("comparisonOnly") and row.get("shipsFrom")=="China"):
        result["state"]="regular"
    if (quantity not in (None,1) or not postal
            or row.get("quantity",1)!=1 or type(row.get("quantity",1)) is not int
            or row.get("shippingPostalCode",postal)!=postal):
        result.pop("listedShipping",None)
        return result
    if postal!="97201" or row.get("city")!="Portland, OR":
        result.pop("listedShipping",None)
    receipt=row.get("checkout")
    partial=_partial_checkout(row,postal) if result["state"]=="regular" else None
    if _money(row.get("shipping")) and not row.get("comparisonOnly") and (
            (postal=="97201" and row.get("city")=="Portland, OR") or
            partial is not None or
            (isinstance(receipt,dict) and receipt.get("postalCode")==postal)):
        result["shipping"]=row["shipping"]
        if partial:
            result.update({k:partial[k] for k in ("postalCode","tax","duty") if k in partial})
        if result["state"]=="regular" and (confirmed:=_settled_checkout(row,postal)):
            result.update(confirmed)
            result["state"]="delivered"
    return result


def compare(source,term,postal,quantity,*,cards=()):
    """Group matches by the requested variant and rank complete checkouts independently."""
    from ali_variant_tables import option_match
    batches=source.pop("_sellerSearch",[])
    def valid(row):
        return (item_url(row.get("url")) and row.get("store") and
                source.get("linkChecks",{}).get(row["url"],{}).get("linkStatus") not in ("dead","invalid"))
    offers=[row for field in ("storefrontOffers","lastObservedOffers","optionRecords","skuChecks")
            for row in source.get(field,()) if valid(row)]
    cards=[r for r in cards if valid(r)]
    promos=_promos(offers) or _promos(cards)
    if not promos:
        return
    clock=boundary(now())
    leads=[r for batch in batches for r in batch["leads"] if valid(r)]
    groups={}
    seen=set()
    for promo in promos:
        key=_key(promo)
        if key in groups:
            continue
        group={"variant":_variant(promo),"offers":[]}
        groups[key]=group
        # Keep the original deal visible alongside the alternatives without
        # counting its seller a second time or using it as a regular quote.
        if original:=_compare(promo,postal,clock,quantity):
            group["original"]=original
        for row in [*offers,*cards]:
            if (not _independent(row,promo) or _key(row)!=key or
                    not option_match(term,row.get("title",""),_variant(row)) or
                    row.get("pieces",1)!=promo.get("pieces",1)):
                continue
            match=_compare(row,postal,clock,quantity)
            if match:
                match["foundBy"]=sorted({lead["sourceMethod"] for lead in leads
                    if _aliases(lead)&_aliases(row) and _seller_identity(lead["store"])==_seller_identity(row["store"])})
                group["offers"].append(match)
                seen.add(_seller_identity(row["store"]))
        # Single seller may use several storefront URLs. Keep the best
        # comparable record for that shop, prioritizing verified totals.
        priority={"delivered":0,"regular":1,"promotion":2,"unconfirmed":3}
        # A newer selected option supersedes an older listing from that URL.
        # A conflict on eligibility or amount at the same instant is unresolved.
        latest={}
        for offer in group["offers"]:
            identity=(_seller_identity(offer["store"]),offer["url"])
            # A tracker fetched a minute ago can describe yesterday's price.
            stamp=boundary(offer.get("priceDate")) or boundary(offer["checkedAt"])
            previous=latest.get(identity)
            if not previous or stamp>previous[0]:
                latest[identity]=(stamp,offer)
            elif previous[0]==stamp and previous[1] and any(
                    previous[1].get(k)!=offer.get(k) for k in ("price","state","total","shipping","sku","postalCode","tax","duty")):
                latest[identity]=(stamp,None)
        ranked=sorted((m for _,m in latest.values() if m),
                      key=lambda m:(priority[m["state"]],m.get("total",m["price"]),m["url"]))
        unique={}
        for m in ranked:
            unique.setdefault(_seller_identity(m["store"]),m)
        group["offers"]=list(unique.values())[:6]
    additional=[]
    for lead in leads:
        merchant=_seller_identity(lead["store"])
        if merchant in seen or not all(_independent(lead,p) for p in promos):
            continue
        # No teaser price, SKU assumption or affiliate redirect for unbound leads.
        additional.append({k:lead[k] for k in ("store","url","sourceMethod","checkedAt")})
        seen.add(merchant)
    source["alternativeSellers"]={"groups":list(groups.values()),"additional":additional[:6],
        "providers":sorted({b["provider"] for b in batches}),"postalCode":postal,
        "checkedAt":clock.isoformat(),"sellerCount":len(seen),"quantity":quantity or 1}

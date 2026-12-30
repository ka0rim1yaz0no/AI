"""Match public manufacturer delivery terms to a live Alibaba SKU.

The search index only discovers maker pages. Never send a destination to it.
Cache only public offer terms, then evaluate the user's order on this server.
"""
from collections import OrderedDict, defaultdict
from concurrent.futures import wait
from datetime import timedelta
from decimal import Decimal
import os
import re
import threading
import time
from urllib.parse import urlsplit

from alibaba_prices import ITEM, _delivery, _item, _order_rank, _unit
from alibaba_search import LISTING_LIMIT
from ali_chart_catalog import _seller_identity
from ali_store_country import mainland
from delivered_offers import BUYER_EXCEPTION, DDP, SELLER_PAID
from factory_delivery import SALES_TAX_INCLUDED, _shipment_rows, published_delivery
from manufacturer_search import POOL, direct_product_url, indexed_factory_pages, read_factory_page
from site_products import END_FIELDS, START_FIELDS, boundary, exact_text, human, types, values
from sources import now


_LOCK = threading.Lock()
_PAGES = OrderedDict()
_LOOKUPS = OrderedDict()
_INVALID = (TypeError, ValueError, KeyError, IndexError, ArithmeticError, AttributeError, RecursionError)
_EXTRA = {"additionalFee", "handlingFee", "additionalShippingCharge", "importCharges", "importChargesIncluded",
          "importDuty", "duty", "dutyIncluded", "valueAddedTaxIncluded", "paymentFee",
          "couponCode", "conditionalPrice", "validForMemberTier", "promotion", "newShopper"}
_META = {"@id", "@type", *START_FIELDS, *END_FIELDS}
_CHARGES = {"shippingRate", "purchaseTax", "shippingTerms", "shippingOrigin", "shippingDestination",
            "orderQuantity", "numItems", "doesNotShip"}


def _label(value):
    return " ".join(exact_text(value).casefold().split())


def _identity(product, offer):
    """Bind the literal listing ID and one exact SKU before normalizing URLs."""
    url = offer.get("url")
    if not isinstance(url, str):
        return
    try:
        parts = urlsplit(url)
    except ValueError:
        return
    item = ITEM.fullmatch(parts.path)
    if (not item or parts.scheme != "https" or parts.netloc not in {"www.alibaba.com", "alibaba.com"}
            or parts.fragment or parts.query and not re.fullmatch(r"sku_?id=[1-9]\d{0,21}",parts.query,re.I)):
        return
    codes = {exact_text(node["sku"]) for node in (product,offer) if "sku" in node}
    if parts.query:
        codes.add(parts.query.partition("=")[2])
    if len(codes)!=1 or not re.fullmatch(r"[1-9]\d{0,21}",sku:=codes.pop()):
        return
    return item[1],sku,parts._replace(query="").geturl()


def _direct_route(graph, detail):
    """Reject extra conditions, incomplete destination scopes and contradictory charges."""
    if (types(detail)!={"OfferShippingDetails"} or detail.get("doesNotShip")
            or detail.keys()-_META-_CHARGES-{"name","description","shippingLabel","sku","eligibleQuantity","deliveryTime"}
            or not DDP.fullmatch(exact_text(detail.get("shippingTerms")))
            or not mainland(detail.get("shippingOrigin",{}))):
        return False
    text=exact_text(detail.get("description"))
    if (not SELLER_PAID.search(text) or SALES_TAX_INCLUDED.sub("",SELLER_PAID.sub("",text)).strip(" .,;")
            or SALES_TAX_INCLUDED.search(text) and "purchaseTax" in detail):
        return False
    for key in ("shippingRate","purchaseTax"):
        if key=="purchaseTax" and key not in detail:
            continue
        rate=detail.get(key)
        if (not isinstance(rate,dict) or rate.keys()-_META-{"currency","value"} or rate.get("currency")!="USD"
                or not re.fullmatch(r"[0-9]{1,9}(?:\.[0-9]{1,2})?",exact_text(rate.get("value")))):
            return False
    destinations=list(graph.related(detail.get("shippingDestination")))
    if not destinations or len(destinations)!=len(values(detail.get("shippingDestination"))):
        return False
    for region in destinations:
        if region.keys()-_META-{"addressCountry","postalCode","postalCodeRange","postalCodePrefix"}:
            return False
        if any(r.keys()-_META-{"postalCodeBegin","postalCodeEnd"} for r in graph.related(region.get("postalCodeRange"))):
            return False
    return True


def _service_name(value):
    label=exact_text(value)
    if (not label or BUYER_EXCEPTION.search(label) or re.search(
            r"[$%]|\b(?:if|over|minimum|members?|estimated|conditional|coupon|discount|promo|extra|only)\b",
            label,re.I)):
        return ""
    return label.casefold()


def _bundle_route(graph, offer, detail, clock):
    """An all-inclusive amount belongs to the selected order, not a per-unit rate."""
    from factory_bundled_ddp import BUNDLED_AMOUNT, SHIPPING_INCLUDED, bundled_ddp_option
    from manufacturer_public import _current
    if (detail.keys()-_META-{"name","shippingLabel","description","sku","shippingTerms","shippingOrigin",
                             "shippingDestination","orderQuantity","doesNotShip"}
            or not bundled_ddp_option(graph,offer,detail,clock,_current)
            or not mainland(detail["shippingOrigin"])
            or detail["shippingDestination"].keys()-_META-{"addressCountry","postalCode"}):
        return False
    labels={_service_name(detail[k]) for k in ("name","shippingLabel") if k in detail}
    if "" in labels or len(labels)>1:
        return False
    # Reject qualifications not recognized by the shared bundled reader,
    # including a residual exception, extra charge or separate item price.
    text=exact_text(detail["description"])
    for pattern in (BUNDLED_AMOUNT,SHIPPING_INCLUDED,SELLER_PAID,SALES_TAX_INCLUDED):
        text,count=pattern.subn("",text)
        if count!=1:
            return False
    return not text.strip(" .,;")


def _route_nodes(graph, offer, detail, clock):
    """Validate one selected service per detail without flattening the evidence."""
    from factory_delivery import _field, _postal_ranges
    if "hasShippingService" not in detail:
        valid=(_direct_route(graph,detail) if "shippingRate" in detail
               else _bundle_route(graph,offer,detail,clock))
        return (detail,) if valid else ()
    chain=[detail]
    for field,kind in (("hasShippingService","ShippingService"),("shippingConditions","ShippingConditions")):
        raw=chain[-1].get(field)
        resolved=list(graph.related(raw))
        if len(values(raw))!=1 or len(resolved)!=1 or types(resolved[0])!={kind}:
            return ()
        chain.append(resolved[0])
    service,condition=chain[1:]
    # Preserve the original nodes for all evidence locators, start/end dates
    # and seller/SKU checks. Only the condition may provide the money fields.
    common=_META|(_CHARGES-{"shippingRate","purchaseTax"})|{"name","shippingLabel","description","sku","eligibleQuantity"}
    if (types(detail)!={"OfferShippingDetails"} or detail.keys()-common-{"hasShippingService"}
            or service.keys()-common-{"shippingConditions","fulfillmentType"}
            or condition.keys()-common-{"shippingRate","purchaseTax"}
            or human(service.get("fulfillmentType")).rsplit("/",1)[-1] not in ("","FulfillmentTypeDelivery")):
        return ()
    names=set()
    for node in chain:
        if node.get("doesNotShip") not in (None,False):
            return ()
        for key in ("name","shippingLabel"):
            if key in node:
                label=_service_name(node[key])
                if not label:
                    return ()
                names.add(label)
        for key in ("orderQuantity","numItems","eligibleQuantity"):
            quantity=node.get(key)
            if isinstance(quantity,dict) and quantity.keys()-_META-{"value","minValue","maxValue","unitCode","unitText"}:
                return ()
    if len(names)>1:
        return ()
    route={"@type":"OfferShippingDetails"}
    for key in ("shippingOrigin","shippingDestination","shippingTerms","description","shippingRate","purchaseTax"):
        if any(key in node for node in chain):
            value,source=_field(chain,key)
            if source is None:
                return ()
            route[key]=value
    origin=route.get("shippingOrigin")
    destination=route.get("shippingDestination")
    if (not isinstance(origin,dict) or len(values(destination))!=1
            or not 1<=len(_postal_ranges(graph,destination))<=8 or not _direct_route(graph,route)):
        return ()
    region,=graph.related(destination)
    if "postalCodeRange" in region:
        limits=region["postalCodeRange"]
        if len(values(limits))!=1 or len(list(graph.related(limits)))!=1:
            return ()
    return tuple(chain)


def _records(graph, product, maker, supplier, pack, clock):
    from manufacturer_public import _current, _identified, _listed_price, _minimum_order, PROMOTION
    addresses=list(graph.related(maker.get("address")))
    if (not addresses or len(addresses)!=len(values(maker.get("address")))
            or not all(mainland(a) for a in addresses) or product.get("hasVariant")
            or not direct_product_url(graph.page)):
        return
    for offer in graph.related(product.get("offers")):
        identity=_identity(product,offer)
        if (not identity or types(offer)!={"Offer"} or not _identified(graph,offer.get("seller"),maker,supplier)
                or "itemOffered" in offer and list(graph.related(offer["itemOffered"]))!=[product]):
            continue
        item,sku,link=identity
        details=list(graph.related(offer.get("shippingDetails")))
        if "shippingDetails" in offer and (not 1<=len(details)<=8 or len(details)!=len(values(offer["shippingDetails"]))):
            continue
        # Require order-specific service records. Aggregate offers, special
        # buyers and a seller-wide DDP banner cannot fill a missing charge.
        specs=list(graph.related(offer.get("priceSpecification")))
        routes=[_route_nodes(graph,offer,d,clock) for d in details]
        if (len(specs)>8 or any(_CHARGES.intersection(n) for n in (offer,product,*specs))
                or not all(routes)):
            continue
        nodes=[n for route in routes for n in route]
        scopes=[product,maker,*addresses,offer,*specs,*nodes]
        for d in nodes:
            for key in ("shippingRate","purchaseTax","shippingOrigin","shippingDestination",
                        "orderQuantity","numItems","eligibleQuantity"):
                scopes.extend(graph.related(d.get(key)))
            for region in graph.related(d.get("shippingDestination")):
                scopes.extend(graph.related(region.get("postalCodeRange")))
        if any(not _current(n,clock) or _EXTRA.intersection(n)
               or ("sku" in n and exact_text(n["sku"])!=sku)
               or BUYER_EXCEPTION.search(human(n.get("description")))
               or PROMOTION.search(human(n.get("description"))) for n in scopes):
            continue
        variants={_label(n["variant"]) for n in (offer,product) if "variant" in n}
        variants.update(_label(p.get("value")) for n in (offer,product)
                        for p in graph.related(n.get("additionalProperty"))
                        if _label(p.get("name")) in {"variant","selected variant","selected option","alibaba variant"})
        if not variants:
            variants.add(_label(offer.get("name")))
        if len(variants)!=1 or not (variant:=variants.pop()):
            continue
        expiry=min([clock+timedelta(minutes=30)]+[boundary(n[k],True) for n in scopes for k in END_FIELDS if k in n])
        for price,currency,(low,high,unit) in _listed_price(graph,offer,clock):
            if currency!="USD" or not _unit(unit):
                continue
            floor,moq_evidence=_minimum_order(graph,product,offer,unit)
            if floor is False:
                continue
            if any(len(route)>1 for route in routes):
                # A malformed sibling (e.g. two conflicting tier quantities)
                # must not disappear when the shared reader skips it.
                from factory_delivery import _shipping_option
                if not all(_shipping_option(graph,route[-1],route,clock,_current,unit)
                           for route in routes if "shippingRate" in route[-1]):
                    continue
            terms=published_delivery(graph,offer,clock,_current,order_unit=unit) if details else []
            if details and (not terms or len(terms)>32):
                continue
            locator=graph.loc[id(offer)]
            price_evidence=dict(url=graph.page,locator=locator+(".price" if "price" in offer else ".priceSpecification"),
                                checkedAt=graph.stamp)
            # A one-unit tier proves a single unit is possible. Larger tier
            # thresholds alone cannot establish the supplier's minimum.
            if not floor and low==1:
                moq_evidence=dict(price_evidence,locator=locator+(".eligibleQuantity" if "eligibleQuantity" in offer
                                                                  else ".priceSpecification"))
            yield dict(listingId=item,sku=sku,marketplaceUrl=link,variant=variant,
                       title=exact_text(product.get("name")),supplier=supplier,url=graph.page,
                       checkedAt=graph.stamp,expiresAt=expiry.isoformat(),price=price,
                       currency=currency,unit=unit,packQuantity=pack,deliveryOptions=terms,
                       minimum=max(low or 1,floor or 1),maximum=high,moq=floor,
                       priceEvidence=price_evidence,moqEvidence=moq_evidence,
                       taxAbsent=all("purchaseTax" not in n for n in scopes))


def remember_published(graph, product, maker, supplier, country_scope, pack, clock):
    """Hook called only after the standard reader validates the manufacturer's identity."""
    if country_scope.get("countryOfOrigin")!="CN" or country_scope.get("manufacturerAddressCountry")!="CN":
        return
    try:
        rows=list(_records(graph,product,maker,supplier,pack,clock))
        with _LOCK:
            earlier=_PAGES.get(graph.page)
            if earlier and earlier[0]>clock:
                return
            _PAGES.pop(graph.page,None)
            if rows and len(rows)<=32:
                _PAGES[graph.page]=(clock,rows)
                while len(_PAGES)>96:
                    _PAGES.popitem(last=False)
    except _INVALID:
        # Malformed optional markup must not affect other catalog readers.
        return


def _published(row,term,postal,clock):
    from manufacturer_search import matches_finished_product, matches_selection
    from tradelane_shipping import TAX, SPECIAL_PURCHASE_TAX
    with _LOCK:
        records=[r for at,rows in _PAGES.values() if timedelta()<=clock-at<timedelta(minutes=30)
                 for r in rows if (r["listingId"],r["sku"])==(row["listingId"],row["sku"])]
    routes=defaultdict(dict)
    quantity=row["quantity"]
    for offer in records:
        if (boundary(offer["expiresAt"])<=clock or offer["minimum"]>quantity
                or offer["maximum"] and quantity>offer["maximum"]):
            continue
        if (_label(offer["supplier"])!=_label(row["seller"]) or offer["variant"]!=_label(row["variant"])
                or _unit(offer["unit"])!=row["unit"] or offer["price"]!=row["unitPrice"]
                or offer["moq"] and offer["moq"]!=row["moq"]
                or (offer["packQuantity"] or 1)!=(row.get("packQuantity") or 1)
                or not (matches_finished_product(term,offer["title"],{"quantity":offer["packQuantity"]})
                        or matches_selection(term,offer["title"],offer["variant"],{"quantity":offer["packQuantity"]}))):
            return []  # The same item and SKU have contradictory identities or prices.
        for method,options in _shipment_rows(offer,postal,quantity,None,clock).items():
            for key,quote in options.items():
                # The Oregon rule can fill an absent tax field only for
                # eligible goods. Never substitute it for a malformed charge.
                tax_time=boundary(row.get("taxCheckedAt"))
                if (offer["taxAbsent"] and not quote.get("taxEvidence") and postal=="97201"
                        and row.get("tax")==0 and row.get("taxUrl")==TAX and tax_time
                        and timedelta()<=clock-tax_time<timedelta(hours=1) and quote.get("importEvidence")
                        and quote.get("shippingAmount") is not None and quote.get("goodsAmount")
                        and not SPECIAL_PURCHASE_TAX.search(offer["title"]+" "+row["variant"])):
                    quote.update(purchaseTaxAmount="0",taxEvidence=dict(url=TAX,locator="Oregon general sales tax",
                                 checkedAt=row["taxCheckedAt"]),totalAmount=str(
                                     Decimal(quote["goodsAmount"])+Decimal(quote["shippingAmount"])))
                quote.update(sku=row["sku"],variant=row["variant"],supplier=row["seller"])
                routes[_label(method)][key]=quote
    return [q for options in routes.values() if len(options)==1 for q in options.values() if "totalAmount" in q]


def _discover(term,ids,deadline,stats):
    """Share bounded ID-only index checks. No buyer details or ZIP in search terms."""
    if (not ids or time.monotonic()+.85>=deadline or not os.getenv("AISSISTLY_SEARXNG_URL","").strip()
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"true","1","yes"}):
        return
    ids=dict.fromkeys(i for i in ids if isinstance(i,str) and re.fullmatch(r"[0-9]{6,22}",i))
    with _LOCK:
        clock=time.monotonic()
        requested=list(ids)[:LISTING_LIMIT]
        ids=[i for i in requested if _LOOKUPS.get(i,0)<=clock]
        if len(requested)>len(ids):
            stats["recentIds"]=len(requested)-len(ids)
        for item in ids:
            _LOOKUPS[item]=clock+180
            _LOOKUPS.move_to_end(item)
        while len(_LOOKUPS)>256:
            _LOOKUPS.popitem(last=False)
    if not ids:
        return
    # A short ID list per query keeps the entire expression searchable.
    # Share a single deadline and the existing index semaphore across batches.
    stop=min(time.monotonic()+2.1,deadline-.55)
    searches=[]
    # Index titles often omit packaging/plug information. Use the model
    # family only to find the page, then require the original order below.
    from ali_chart_catalog import _seller_terms
    family=_seller_terms(term)[-1] or term
    for offset in range(0,len(ids),6):
        batch=ids[offset:offset+6]
        query='"Alibaba" ('+' OR '.join('"'+i+'"' for i in batch)+') -site:alibaba.com'
        searches.append(POOL.submit(indexed_factory_pages,family,stop,
                                    catalog_terms=query,identity_only=True,catalog_index="bing,yahoo"))
    stats.update(itemIdsSearched=len(ids),batchesAttempted=len(searches))
    done,_=wait(searches,timeout=max(0,stop+.05-time.monotonic()))
    pages={}
    for index,search in enumerate(searches):
        if search not in done or search.cancelled() or search.exception() or search.result() is None:
            search.cancel()
            stats.update(status="interrupted",interrupted=True)
            # A timeout does not establish that the seller published nothing.
            # Retain a short cooldown and let the next request try this batch.
            with _LOCK:
                for item in ids[index*6:index*6+6]:
                    if item in _LOOKUPS:
                        _LOOKUPS[item]=min(_LOOKUPS[item],time.monotonic()+15)
            continue
        stats["batchesCompleted"]+=1
        for hit in search.result():
            if (page:=direct_product_url(hit.get("url"))) and time.monotonic()+.2<deadline:
                pages.setdefault(urlsplit(page).hostname,page)
    started=boundary(now())
    jobs={POOL.submit(read_factory_page,term,page,deadline):page for page in list(pages.values())[:6]}
    stats["pagesAttempted"]=len(jobs)
    done,pending=wait(jobs,timeout=max(0,deadline-time.monotonic()))
    finished=[job for job in done if not job.cancelled() and not job.exception()]
    # An empty result may reflect a blocked or unreachable site. Count a
    # page only when the reader actually returned or bound a public record.
    with _LOCK:
        verified={page for page,(stamp,_) in _PAGES.items() if stamp>=started}
    stats["pagesChecked"]=sum(jobs[job] in verified or any(job.result() or ()) for job in finished)
    if len(finished)<len(jobs):
        stats.update(status="interrupted",interrupted=True)
    for job in pending:
        job.cancel()


def _checks():
    return dict(itemIdsSearched=0,batchesAttempted=0,batchesCompleted=0,pagesAttempted=0,pagesChecked=0,
                matchedOffers=0,deliveryQuotes=0,interrupted=False,status="no-match")


def attach_catalog(output,term,postal,quantity,deadline,*,automatic=False):
    """Use a maker's own SKU-linked offer when the product feed is absent.

    Indexed Alibaba titles locate public manufacturer pages. No indexed
    excerpt, seller directory or merchant-wide shipping policy prices a SKU.
    """
    from ali_seller_search import safe_catalog_label
    from alibaba_prices import _count, _money, _subject, _receipts, _checkout
    from china_stores import _oregon_evidence
    from manufacturer_search import matches_selection
    from product_prices import safe_name
    from tradelane_shipping import SPECIAL_PURCHASE_TAX

    catalog=output.get("alibaba")
    if (not catalog or catalog.get("offers") or not term or safe_name(term)!=term or not safe_catalog_label(term)
            or not _count(quantity) or not isinstance(postal,str) or not re.fullmatch("[0-9]{5}",postal)):
        return
    ids=[*catalog.get("listingIds",())]
    ids.extend(r["listingId"] for r in catalog.get("links",()) if r.get("kind")=="listing"
               and _item({"id":r.get("listingId"),"link":r.get("url")}))
    stats=_checks()
    if ids and not automatic:
        _discover(term,ids,deadline,stats)
    checked=now()
    clock=boundary(checked)
    with _LOCK:
        records=[r for at,rows in _PAGES.values() if timedelta()<=clock-at<timedelta(minutes=30)
                 for r in rows if boundary(r["expiresAt"])>clock]
    proof=_oregon_evidence((output.get("supplier") or {}).get("generalTax") or
                           (output.get("chinaStores") or {}).get("generalTaxEvidence"),postal,clock)
    selected={}
    for offer in records:
        if not offer.get("moqEvidence"):
            continue
        minimum=offer["moq"] or 1
        count=max(quantity,minimum)
        if count<offer["minimum"] or offer["maximum"] and count>offer["maximum"]:
            continue
        key=offer["listingId"],offer["sku"]
        prior=selected.setdefault(key,offer)
        # Reject conflicting supplier claims before filtering by variant.
        if not prior or any(prior[k]!=offer[k] for k in ("supplier","variant","title","price","unit","packQuantity","moq")):
            selected[key]=None
        elif offer["deliveryOptions"] and not prior["deliveryOptions"]:
            selected[key]=offer
    rows=[]
    receipts=_receipts() if selected else []
    for offer in selected.values():
        if not offer:
            continue
        title,option=offer["title"],offer["variant"]
        if not _subject(term,title) or not matches_selection(term,title,option,{"quantity":offer["packQuantity"]}):
            continue
        minimum=offer["moq"] or 1
        count=max(quantity,minimum)
        price=offer["price"]
        row={k:offer[k] for k in ("listingId","sku","variant","title","currency","checkedAt","expiresAt",
                                   "priceEvidence","moqEvidence","packQuantity")}
        row.update(url=offer["marketplaceUrl"],seller=offer["supplier"],sourceMethod="Manufacturer catalog",
                   referenceUrl=offer["url"],postalCode=postal,unit=_unit(offer["unit"]),available=True,
                   manufacturer=False,originCountry="CN",moq=minimum,quantity=count,unitPrice=price,
                   minPrice=price,maxPrice=price,goodsTotal=_money(Decimal(str(price))*count),tiers=[],
                   checkoutVerified=False,scope="tier" if offer["deliveryOptions"] else "reference",
                   shipsFrom="CN" if offer["deliveryOptions"] else None)
        if not offer["deliveryOptions"]:
            row["referenceReason"]="Dispatch location and delivery terms not published"
        elif proof and not SPECIAL_PURCHASE_TAX.search(term+" "+title+" "+option):
            row.update(tax=0,taxUrl=proof["recordUrl"],taxCheckedAt=proof["checkedAt"])
        if offer["deliveryOptions"]:
            quotes=_published(row,term,postal,clock)
            _delivery(row,{"delivery":{"postalCode":postal,"matches":quotes}},postal,clock)
            # The authorized public checkout store is independent of the
            # product feed. Keep its evidence and all charges together.
            if receipts and row["scope"]=="tier":
                _checkout(row,receipts,postal,clock)
        rows.append(row)
    if rows:
        rows.sort(key=lambda r:_order_rank(r,quantity))
        delivered=[r for r in rows if r["scope"]=="delivered" and r["quantity"]==quantity]
        stats.update(status="results",matchedOffers=len(rows),deliveryQuotes=len(delivered))
        catalog.update(provider="Manufacturer catalog",pricingStatus="results",pricingCheckedAt=checked,
                       offers=rows[:24],quantity=quantity,postalCode=postal,
                       deliveredSellers=len({_seller_identity(r["seller"]) for r in delivered}))
    if ids or rows:
        catalog["publishedChecks"]=stats


def attach_published(output,term,postal,quantity,deadline):
    """Reconcile selected Alibaba offers with seller terms without borrowing charges."""
    from ali_seller_search import safe_catalog_label
    from product_prices import safe_name
    catalog=output.get("alibaba") or {}
    if (not isinstance(postal,str) or not re.fullmatch("[0-9]{5}",postal) or catalog.get("postalCode")!=postal
            or catalog.get("quantity")!=quantity or not term or safe_name(term)!=term or not safe_catalog_label(term)):
        return
    clock=boundary(now())
    rows=[r for r in catalog.get("offers",()) if r.get("scope") in ("item","tier")
          and not r.get("matchIssue") and not r.get("checkoutVerified") and r.get("available") is True
          and r.get("quantity")==quantity and r.get("postalCode")==postal and r.get("currency")=="USD"
          and r.get("shipsFrom")=="CN" and r.get("originCountry") in (None,"CN")
          and r.get("variant") and r.get("sku") and r.get("goodsTotal") and isinstance(r.get("listingId"),str)
          and (checked:=boundary(r.get("checkedAt"))) and timedelta()<=clock-checked<timedelta(hours=1)
          and (boundary(r.get("expiresAt")) or clock)>clock and _item({"id":r.get("listingId"),"link":r.get("url")})]
    if not rows:
        return
    stats=catalog["publishedChecks"]=_checks()
    def resolve(row,at):
        if boundary(row["expiresAt"])<=at:
            return False
        candidates=_published(row,term,postal,at)
        source=output.get("additionalManufacturers") or {}
        for name in ("delivery","singleDelivery"):
            summary=source.get(name) or {}
            if summary.get("postalCode")==postal:
                candidates.extend(q for q in summary.get("matches",()) if q.get("sku")==row["sku"])
        if candidates:
            _delivery(row,{"delivery":{"postalCode":postal,"matches":candidates}},postal,at)
        if row.get("scope")=="delivered":
            for field in ("countryFreight","freightReference","conflictingFreight","estimatedTotal",
                          "scenarioTotal","beforeDuty","dutyScenario","taxCheckedAt","freightMethod",
                          "referenceMethod","freightQuantity","freightUnit"):
                row.pop(field,None)
            stats["deliveryQuotes"]+=1
        return bool(candidates)

    pending=[]
    for row in rows:
        resolve(row,clock)
        if row["scope"]=="delivered":
            stats["matchedOffers"]+=1
        else:
            pending.append(row)
    # Search first for evidence behind the strongest delivery leads. A
    # headline or tariff tag can prioritize a lookup but cannot settle it.
    pending.sort(key=lambda r:(not r.get("ddpLead"),not r.get("tariffFlag"),r["goodsTotal"]))
    _discover(term,[r["listingId"] for r in pending],deadline,stats)
    for row in pending:
        stats["matchedOffers"]+=int(resolve(row,boundary(now())))
    if stats["deliveryQuotes"]:
        stats["status"]="results"
        catalog["offers"].sort(key=lambda r:_order_rank(r,quantity))
        catalog["deliveredSellers"]=len({_seller_identity(r["seller"]) for r in catalog["offers"]
            if r["scope"]=="delivered" and r["quantity"]==quantity})

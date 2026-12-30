"""Separate seller identity, dispatch, offer eligibility and checkout for CN → US."""
from datetime import timedelta
from decimal import Decimal
import time
from urllib.parse import urlsplit

from ali_options_discovery import ITEM
from ali_regular import _compare, _key, _variant
from ali_store_country import lookup
from aliexpress_offers import _check_url, item_url
from site_products import boundary
from sources import now


def _mainland(value):
    # Hong Kong,China must not pass a substring search.
    return str(value).strip().casefold() in {
        "cn","china","mainland china","china mainland","people's republic of china",
        "china (mainland)","中国","中国大陆","中国内地"}


def _seller(row):
    return " ".join((row.get("seller") or row.get("store") or "").split())


def _fresh(value, clock, hours=1):
    stamp=boundary(value) if isinstance(value,str) else None
    return stamp and timedelta()<=clock-stamp<timedelta(hours=hours)


def _specific(row, ref):
    target=_check_url(ref.get("url"))
    if not target or item_url(target) not in (item_url(row["url"]),item_url(row.get("globalUrl"))):
        return False
    if ref.get("packQuantity") and ref["packQuantity"]!=(row.get("packQuantity") or row.get("pieces")):
        return False
    # A store-wide identity match cannot supply another SKU's shipping route.
    selected=urlsplit(target).query
    if selected and selected.partition("=")[2]!=str(row.get("sku") or ""):
        return False
    return True


def _proof(row, records, clock):
    from product_prices import maker_record
    name=_seller(row)
    if (not name or not item_url(row.get("url")) or row.get("sellerCountry") and
            not _mainland(row["sellerCountry"])):
        return None
    direct={**row,"seller":name}
    if "sellerCountry" in direct:
        direct["sellerCountry"]="CN"
    refs=[ref for ref in records if _specific(row,ref) and
          (ref.get("storeDeclared") or ref.get("sellerDeclared") or
           row.get("shopId") and row["shopId"] in ref.get("shopIds",[]))]
    if not refs:
        return None
    routes=[]
    makers=[]
    stores=[]
    for ref in refs:
        # A global link is usable only when this exact selection recorded the alias.
        candidate={**direct,"url":ref["url"],"packQuantity":row.get("packQuantity") or row.get("pieces")}
        store=lookup(candidate,[ref])
        if not store or store["seller"].casefold()!=name.casefold():
            return None
        stores.append(store)
        if ref.get("shipsFromCountry"):
            if ref["shipsFromCountry"]!="CN":
                return None
            if ref.get("dispatchEvidence") and (urlsplit(ref["url"]).query or
                                                not (row.get("variant") or row.get("sku"))):
                routes.append(ref["dispatchEvidence"])
        if not ref.get("storeDeclared") and maker_record(candidate,[ref]):
            makers.append(ref)
    if len({(r.get("seller") or r.get("manufacturer") or "").strip().casefold() for r in refs})>1:
        return None
    if row.get("shipsFrom") and not _mainland(row["shipsFrom"]):
        return None
    if row.get("shipsFromCountry") and row["shipsFromCountry"]!="CN":
        return None
    if row.get("shipsFrom")=="China" and row.get("variant"):
        routes.append({"recordUrl":row["url"],"recordLocator":"Ships from · "+row["variant"],
                       "checkedAt":row["checkedAt"]})
    route=next((r for r in routes if r.get("recordLocator") and str(r.get("recordUrl","")).startswith("https://")
                and _fresh(r.get("checkedAt"),clock)),None)
    if not route:
        return None
    info={"storeLocation":stores[0],"dispatchEvidence":route,"shipsFromCountry":"CN","seller":name,
          "role":"manufacturer" if makers else "store"}
    if makers:
        info["manufacturerEvidence"]=makers[0]
    return info


def _options(source, clock):
    """Option tables are secondary evidence only, even when they name both countries."""
    for row in source.get("optionRecords",[]):
        match=ITEM.fullmatch(row.get("referenceUrl") or "")
        day=boundary(row.get("priceDate") or "")
        if (not match or not day or not timedelta()<=clock-day<timedelta(days=91)
                or not _fresh(row.get("checkedAt"),clock) or row.get("sourceMethod")!="Melovo"
                or row.get("url")!=f"https://www.aliexpress.us/item/{match[3]}.html"
                or not _seller(row) or not row.get("sellerCountry") or not _key(row)
                or row.get("shipsFrom")!="China"):
            continue
        yield row


def _published(records,postal,quantity,clock,rule=None,*,comparison=False):
    """Process a first-party offer and its own delivery terms as one record."""
    from factory_delivery import _shipment_rows
    from china_stores import _oregon_evidence, SPECIAL_PURCHASE_TAX
    state=_oregon_evidence(rule,postal,clock)
    if state and (type(state.get("amount")) not in (float,int) or state["amount"]!=0):
        state=None
    if not postal:
        return
    for ref in records:
        sku=urlsplit(ref["url"]).query.partition("=")[2]
        seller=ref.get("seller") or ref.get("manufacturer")
        declared = (ref.get("comparisonStoreDeclared") if comparison else
                    ref.get("sellerDeclared") or ref.get("storeDeclared"))
        if (ref.get("shipsFromCountry")!="CN" or not ref.get("dispatchEvidence") or not seller
                or not ref.get("title") or not declared):
            continue
        for raw in ref.get("publishedOffers",()):
            if (not sku or raw.get("marketplaceUrl")!=ref["url"] or raw.get("supplier")!=seller
                    or raw.get("title")!=ref.get("title") or raw.get("url")!=ref.get("recordUrl") or not raw.get("recordLocator")
                    or raw.get("currency")!="USD" or not _fresh(raw.get("checkedAt"),clock)
                    or (raw.get("minOrderQuantity") or 1)>quantity
                    or (raw.get("tierMinQuantity") or 1)>quantity or (raw.get("tierMaxQuantity") or quantity)<quantity):
                continue
            offer={**raw,"title":ref["title"],"supplier":seller}
            routes=_shipment_rows(offer,postal,quantity,None,clock)
            for values in routes.values():
                if len(values)!=1:
                    continue
                shipment=next(iter(values.values()))
                # A state receipt for general sales tax may fill just that
                # field. Freight and duty coverage must originate at this SKU.
                use_state=bool(state and raw.get("taxAbsent") is True and not shipment.get("taxEvidence")
                               and not shipment.get("shippingIncluded") and shipment.get("importEvidence")
                               and shipment.get("shippingAmount") is not None and shipment.get("goodsAmount")
                               and not SPECIAL_PURCHASE_TAX.search(ref["title"]))
                partial=not shipment.get("totalAmount") and not use_state
                if partial:
                    # A selected, priced SKU can have documented ZIP freight
                    # but no import terms. Keep that pair for US customs only.
                    # A malformed tax, vague DDP or bundled quote is ambiguous.
                    if (quantity!=1 or raw.get("possibleDutyCoverage") is not False
                            or shipment.get("importEvidence") or shipment.get("shippingIncluded")
                            or shipment.get("purchaseTaxIncluded") or not shipment.get("goodsEvidence")
                            or not shipment.get("freightEvidence") or shipment.get("shippingAmount") is None
                            or not shipment.get("goodsAmount") or raw.get("taxAbsent") is not True
                            and (not shipment.get("taxEvidence") or shipment.get("purchaseTaxAmount") is None)):
                        continue
                    if any(Decimal(value)!=Decimal(value).quantize(Decimal(".01"))
                           for value in (shipment["goodsAmount"],shipment["shippingAmount"],
                                         shipment.get("purchaseTaxAmount")) if value is not None):
                        continue
                def evidence(field):
                    record=shipment[field+"Evidence"]
                    return {"recordUrl":record["url"],"recordLocator":record["locator"],"checkedAt":record["checkedAt"]}
                terms={"quantity":quantity,"shippingPostalCode":postal,
                       "shippingLocator":shipment["freightEvidence"]["locator"],"shippingService":shipment["shippingName"],
                       "goodsEvidence":evidence("goods"),
                       "freightEvidence":evidence("freight"),"publishedDelivery":True}
                if not partial:
                    amount=(Decimal(shipment["goodsAmount"])+Decimal(shipment["shippingAmount"])
                            if use_state else Decimal(shipment["totalAmount"]))
                    if amount!=amount.quantize(Decimal(".01")):
                        continue
                    terms.update(total=float(amount),dutyIncluded=True,dutyEvidence=evidence("import"))
                if shipment.get("shippingIncluded"):
                    terms.update(shippingIncluded=True,totalEvidence=evidence("total"))
                else:
                    terms["shippingEstimate"]=float(shipment["shippingAmount"])
                if use_state:
                    terms.update(salesTax=0,taxBasis="state-rule",taxEvidence=dict(state))
                elif shipment.get("purchaseTaxIncluded"):
                    terms.update(taxIncluded=True,taxEvidence=evidence("tax"))
                elif shipment.get("purchaseTaxAmount") is not None and shipment.get("taxEvidence"):
                    terms.update(salesTax=float(shipment["purchaseTaxAmount"]),taxEvidence=evidence("tax"))
                yield {"url":ref["url"],"store":seller,"price":raw["price"],"title":ref["title"],
                       "packQuantity":ref.get("packQuantity"),"checkedAt":raw["checkedAt"],
                       "expiresAt":raw.get("expiresAt"),"priceBasis":"regular","quantity":quantity,
                       **({"sku":sku,"variant":ref.get("selectedVariant") or "SKU "+sku} if sku else {}),"_terms":terms}


def _ranked(source,records,options,postal,quantity,clock):
    rows=list(source.get("storefrontOffers",[]))
    if source.get("feed")!="export":
        rows.extend(source.get("listings",[]))
    rows.extend(_published(records,postal,quantity,clock,source.get("generalTax")))
    ranked={}
    for row in rows:
        if (row.get("priceBasis")=="public-sale" or not row.get("title") or type(row.get("price")) not in (int,float) or not 0<row["price"]<=1e9
                or not _seller(row) or row.get("comparisonOnly") or not _check_url(row.get("url"))
                or row.get("available") is False or row.get("inStock") is False or row.get("stock")==0
                or row.get("condition","new")!="new" or row.get("usedPrice")
                or any(row.get(k) and not _mainland(row[k]) for k in ("originCountry","countryOfOrigin","shipsFrom","shipsFromCountry"))
                or row.get("quantity",quantity)!=quantity or row.get("currency","USD")!="USD"
                or not _fresh(row.get("checkedAt"),clock) or any(row.get(k) for k in
                   ("newShopper","onePerShopper","promotion","couponCode","conditionalPrice","conflict"))
                or source.get("linkChecks",{}).get(row["url"],{}).get("linkStatus") in ("blocked","invalid","dead")):
            continue
        sku_query=urlsplit(_check_url(row["url"])).query
        if sku_query and sku_query.partition("=")[2]!=str(row.get("sku") or ""):
            continue
        if row.get("expiresAt") and (boundary(row["expiresAt"]) or clock)<=clock:
            continue
        if row.get("variant") and (row.get("priceBasis")!="regular" or quantity!=1 and not row.get("_terms")):
            continue
        if any(opt["url"]==row["url"] and (_seller(opt).casefold()!=_seller(row).casefold()
               or not _mainland(opt["sellerCountry"])) for opt in options):
            continue
        proof=_proof(row,records,clock)
        if not proof:
            continue
        # Select only fields supplied by the matching offer. A quote from a
        # separate channel, an item page or a second option cannot fill a gap.
        result={k:row[k] for k in ("url","title","price","checkedAt","packQuantity","countBasis",
                "sku","variant","shopId","brand","gtin","mpn","expiresAt","originCountry","dutyTreatment",
                "dutyIncluded","taxIncluded","ddp","duty") if k in row}
        result.update(proof,marketplace="AliExpress",currency="USD")
        if row.get("priceBasis")=="regular" and row.get("sku") and quantity==1:
            result["priceBasis"]="regular"
        if "manufacturerEvidence" in result:
            result["manufacturerEvidence"]={k:v for k,v in result["manufacturerEvidence"].items()
                                            if k!="publishedOffers"}
        if not result.get("expiresAt"):
            result["expiresAt"]=(boundary(row["checkedAt"])+timedelta(hours=1)).isoformat()
        if row.get("_terms"):
            result.update(row["_terms"])
        elif row.get("variant") and row.get("sku") and quantity==1 and postal:
            checkout=_compare({**row,"store":proof["seller"],"shipsFrom":"China"},postal,clock,quantity)
            if checkout and checkout.get("postalCode")==postal and checkout["state"] in ("regular","delivered"):
                evidence={"recordUrl":row["url"],"recordLocator":"Checkout · SKU "+row["sku"],
                          "checkedAt":row["checkedAt"]}
                result.update(priceBasis="regular",shippingEstimate=checkout["shipping"],shippingPostalCode=postal,
                              freightEvidence=evidence,quantity=1,shippingLocator="AliExpress checkout · SKU "+row["sku"])
                if "tax" in checkout:
                    result.update(salesTax=checkout["tax"],taxEvidence=evidence)
                if "duty" in checkout:
                    result.update(duty=checkout["duty"],dutyEvidence=evidence)
                if checkout["state"]=="delivered":
                    result["total"]=checkout["total"]
                    result["checkoutVerified"]=True
        identity=(item_url(row["url"]),row.get("sku"),_key(row),result.get("shippingService"))
        stamp=boundary(result["checkedAt"])
        old=ranked.get(identity)
        if not old or old[0]<stamp:
            ranked[identity]=(stamp,result)
        elif old[0]==stamp and old[1]!=result:
            ranked[identity]=(stamp,None)
    eligible=[row for _,row in ranked.values() if row]
    # Multiple service levels for the same item may legitimately differ.
    # A contradictory goods price for a single SKU is a separate problem.
    costs={}
    for r in eligible:
        costs.setdefault((item_url(r["url"]),r.get("sku") or _key(r)),set()).add(r["price"])
    return sorted((r for r in eligible if len(costs[item_url(r["url"]),r.get("sku") or _key(r)])==1),key=lambda r:(
        r["role"]!="manufacturer","total" not in r,r.get("total",r["price"]),r["url"]))


def classify(source, references, postal, quantity, checked=None):
    """Store geography and fulfillment must both refer to the same AliExpress offer."""
    clock=boundary(checked or now())
    records=[r for r in references if isinstance(r,dict) and _fresh(r.get("checkedAt"),clock,24)
             and _check_url(r.get("url"))]
    options=list(_options(source,clock))
    ranked=_ranked(source,records,options,postal,quantity or 1,clock)
    # Make the store/dispatch history useful without reviving a past deal.
    seen={r["url"] for r in ranked}
    leads=[]
    for row in options:
        url=row["url"]
        if url in seen or source.get("linkChecks",{}).get(url,{}).get("linkStatus") in ("invalid","dead"):
            continue
        if not _mainland(row["sellerCountry"]) or any(other["url"]==url and
                (not _mainland(other["sellerCountry"]) or _seller(other)!=_seller(row)) for other in options):
            continue
        if any(ref.get("shipsFromCountry") not in (None,"CN") or
               (ref.get("sellerAddressCountry") or ref.get("manufacturerAddressCountry"))!="CN"
               for ref in records if _specific(row,ref)):
            continue
        ad=next((r for r in source.get("marketListings",[]) if r["url"]==url
                 and _seller(r).casefold()==_seller(row).casefold()),None)
        lead={k:row[k] for k in ("url","referenceUrl","title","checkedAt","priceDate","sellerCountry","shipsFrom")}
        lead.update(seller=_seller(row),variant=_variant(row),comparisonOnly=True)
        if row.get("shippingBanner"):
            lead.update(shippingBanner=row["shippingBanner"],shippingMethod=row.get("shippingMethod",""))
        if (ad and _fresh(ad.get("checkedAt"),clock,.25) and ad.get("currency","USD")=="USD"
                and type(ad.get("price")) in (int,float) and 0<ad["price"]<1e9
                and (not ad.get("expiresAt") or (boundary(ad["expiresAt"]) or clock)>clock)
                and not any(ad.get(k) for k in ("newShopper","conditionalPrice","onePerShopper",
                                                "promotion","conflict","couponCode"))
                and not any(opt.get("newShopper") and opt["url"]==url and opt["price"]==ad["price"]
                            for opt in options)):
            lead.update(askingPrice=ad["price"],askingCheckedAt=ad["checkedAt"])
        leads.append(lead)
        seen.add(url)
    return {"offers":ranked,"leads":leads[:20],"quantity":quantity or 1,"postalCode":postal}


def _comparison_duty(source, candidates, records, postal, quantity, clock):
    """Attach only a first-party ZIP declaration for the same live shipping service.

    Discovery identifies a store and SKU, never its duty status. A store
    registered outside mainland China remains a comparison, even under DDP.
    """
    if not postal or quantity not in (None,1) or not records:
        return
    from china_stores import _oregon_evidence, SPECIAL_PURCHASE_TAX
    state=_oregon_evidence(source.get("generalTax"),postal,clock)
    identities={(r["url"],sku) for r in candidates if r.get("sourceMethod")=="Omkar"
                and r.get("discoveryOnly") for sku in r.get("skus",())}
    def bind(row):
        sku=row.get("sku")
        aliases={row.get("url"),row.get("globalUrl") or row.get("url")}
        live_expiry=boundary(row.get("expiresAt"))
        if (row.get("sourceMethod")!="Omkar" or row.get("sellerCountry") in (None,"CN")
                or row.get("originCountry")!="CN" or row.get("shipsFrom")!="China"
                or row.get("shippingPostalCode") not in (None,postal)
                or row.get("shippingCountry")!="US" or not row.get("shippingMethod")
                or row.get("newShopper") is not False or row.get("quantity",1)!=1
                or row.get("currency")!="USD" or row.get("priceBasis") not in ("regular","standard-sale")
                or not live_expiry or live_expiry<=clock or not _fresh(row.get("checkedAt"),clock)
                or row.get("dutyIncluded") and not row.get("dutyBasis")
                or row.get("duty") not in (None,0)
                or any(row.get(k) for k in ("dutyExcluded","dutyConflict","taxConflict",
                                            "conflict","onePerShopper","couponCode","conditionalPrice","promotion"))
                or not all((url,sku) in identities for url in aliases)):
            return row
        refs=[ref for ref in records if item_url(ref.get("url")) in aliases
              and urlsplit(ref["url"]).query.partition("=")[2]==sku]
        if len(refs)!=1:
            return row
        ref=refs[0]
        if (ref.get("sellerAddressCountry")!=row["sellerCountry"] or ref.get("countryOfOrigin")!="CN"
                or _seller(ref).casefold()!=_seller(row).casefold() or not _specific(row,ref)
                or not _fresh(ref.get("checkedAt"),clock) or not ref.get("publishedOffers")):
            return row
        # A seller can publish several methods. Only the selected method
        # can corroborate this specific live price. An existing country
        # duty flag is not a ZIP quote and must still pass every check.
        options=[offer for offer in _published(refs,postal,1,clock,source.get("generalTax"),comparison=True)
                 if offer["_terms"]["shippingService"].casefold()==row["shippingMethod"].casefold()]
        if len(options)!=1:
            return row
        offer=options[0]
        terms=offer["_terms"]
        expires=boundary(offer.get("expiresAt"))
        if (not expires or expires<=clock or offer["price"]!=row.get("price")
                or not terms.get("dutyIncluded") or not terms.get("dutyEvidence")
                or terms["shippingService"]=="Published shipment"
                or terms.get("shippingEstimate")!=row.get("countryShipping")
                or not terms.get("taxEvidence")):
            return row
        # "Included" covers the charge, but does not publish its amount.
        # Never turn it into a zero tax record or add a second line to the total.
        bundled=terms.get("taxIncluded") is True
        tax=terms.get("salesTax")
        if bundled:
            if tax is not None or row.get("salesTax") not in (None,0):
                return row
        elif tax is None or row.get("salesTax",tax)!=tax:
            return row
        expected=Decimal(str(offer["price"]))+Decimal(str(terms["shippingEstimate"]))
        if expected+Decimal(str(0 if bundled else tax))!=Decimal(str(terms["total"])):
            return row
        if (state and not bundled and state.get("amount",0)!=tax
                and not SPECIAL_PURCHASE_TAX.search(offer["title"])):
            return {**row,"taxConflict":True,"shippingPostalCode":postal,"sellerDeclaration":terms}
        proof=terms["dutyEvidence"]
        declaration={**terms, "url":row["url"], "sku":sku, "seller":row["store"],
                     "price":row["price"], "variant":row["variant"], "currency":"USD",
                     "checkedAt":offer["checkedAt"], "expiresAt":min(expires,live_expiry).isoformat()}
        return {**row,"dutyIncluded":True,"dutyEvidence":proof,"shippingPostalCode":postal,
                "sellerDeclaration":declaration,"dutyBasis":f"Seller declaration · {postal} · {proof['recordLocator']}",
                "expiresAt":declaration["expiresAt"]}
    if identities:
        source["liveOptions"]=[bind(row) for row in source.get("liveOptions",())]


def expand_delivery(output,term,postal,quantity,listings,references,market,extra,deadline,refresh=False,*,competing=None):
    """Reconcile extra AliExpress declarations without borrowing another site's delivery quote."""
    from ali_reference_prices import more_sellers
    from ali_store_country import exclude_conflicts
    from ali_chart_catalog import _seller_identity
    from manufacturer_search import linked_ali_pages
    supplier=output["supplier"]
    has_quote=any(r.get("total") for r in supplier["chinaSourcing"]["offers"])
    if has_quote and not (supplier.get("liveOptions") or supplier.get("variantChecks") or supplier.get("skuChecks")):
        return
    try:
        batch=more_sellers(supplier,term,market,deadline,refresh)
    except Exception:
        # An inaccessible independent catalog cannot invalidate the primary prices.
        batch={"options":[],"candidates":[],"summary":{"optionSearchInterrupted":True}}
    if competing is not None:
        from ali_live_lookup import _keep_options
        try:
            additions,stats=competing.result(timeout=max(0,deadline-time.monotonic()-2.6))
            stats=dict(stats)
            for group in ("ddp","choice"):
                count=stats.pop("_"+group+"Count",None)
                if count is not None:
                    field=group+"Search"
                    supplier[field]={**supplier.get(field,{}),"candidates":count,
                                     "status":"completed" if count else "no-results"}
            for name in ("variantChecks","unavailableOptions"):
                observed=stats.pop("_"+name,[])
                if observed:
                    from ali_live_lookup import _references
                    merged={(r["url"],r["sku"]):r for r in [*supplier.get(name,()),*observed]
                        if supplier.get("linkChecks",{}).get(r["url"],{}).get("linkStatus") not in ("invalid","dead")}
                    supplier.update(_references(merged.values()))
            batch["summary"].update(stats)
            additions=[r for r in additions if not any(
                supplier.get("linkChecks",{}).get(url,{}).get("linkStatus") in {"invalid","dead","blocked"}
                for url in (r["url"],r["globalUrl"]))]
            if additions:
                # Merge fresh detail records first. The ID-only pass then binds
                # their seller terms in the same request as the original stores.
                supplier["liveOptions"]=_keep_options([*supplier.get("liveOptions",()),*additions])
                live=more_sellers(supplier,term,None,deadline,refresh)["candidates"]
                aliases={r["listingId"] for r in live}
                batch["candidates"]=live+[r for r in batch["candidates"]
                    if r.get("sourceMethod")!="Omkar" and r.get("listingId") not in aliases]
        except Exception:
            competing.cancel()
            batch["summary"]["alternativeInterrupted"]=True
    more={}
    deferred=False
    if extra is not None:
        remaining=max(0,deadline-time.monotonic())
        reserve=0
        if batch["candidates"]:
            import os
            if os.getenv("AISSISTLY_SEARXNG_URL","").strip():
                reserve=min(4.8,.75*remaining)
        try:
            more=extra.result(timeout=remaining-reserve)
        except TimeoutError:
            deferred=True
        except Exception:
            extra.cancel()
    elif not batch["candidates"]:
        return
    if more.get("delivery") and (more.get("searchesCompleted") or more.get("priorPagesAttempted")):
        output["additionalManufacturers"]=more
    # Work on copies because caches are shared by other products and destinations.
    refs=exclude_conflicts([dict(ref) for ref in [*references,*more.get("aliexpressReferences",())]])
    if batch["options"]:
        supplier["optionRecords"]=[*supplier.get("optionRecords",()),*batch["options"]]
    # Keep index prices and historic shipping banners completely outside the
    # primary calculation. The additional catalog IDs can identify matches,
    # but never provide missing charges to an unrelated supplier record.
    extra_ads=[r for r in batch["candidates"] if r.get("sourceMethod")=="OneFindMe" and not r.get("discoveryOnly")]
    temporary={**supplier,"listings":listings,
               "marketListings":[*supplier.get("marketListings",()),*extra_ads]}
    scope=supplier["chinaSourcing"] if has_quote and not more else classify(temporary,refs,postal,quantity)
    candidates=batch["candidates"]
    if candidates and not has_quote and any(row.get("total") for row in scope["offers"]):
        # The concurrent catalog check can itself resolve a delivery. Narrow
        # the one remaining lookup to cheaper exact SKUs at this destination.
        try:
            candidates=more_sellers({**temporary,"chinaSourcing":scope},term,None,deadline,refresh)["candidates"]
        except (OSError, RuntimeError, ValueError):
            candidates=[]
            batch["summary"]["optionSearchInterrupted"]=True
    if candidates:
        visited={r.get("recordUrl") for r in refs}
        for catalog in [output.get("manufacturers",{}),more]:
            visited.update(r.get("url") for field in ("offers","priceGuides","checkedCatalogs")
                           for r in catalog.get(field,()))
        # A final ID-specific search uses the time remaining in this request.
        # An unrelated DDP quote or a page indexed only by title cannot qualify.
        try:
            linked,stats=linked_ali_pages(term,candidates,deadline,visited)
        except (OSError, RuntimeError, ValueError):
            linked,stats=[],{"optionSearchInterrupted":True}
        batch["summary"].update(stats)
        if linked:
            refs=exclude_conflicts([*refs,*(dict(ref) for ref in linked)])
            scope=classify(temporary,refs,postal,quantity)
    if deferred:
        # Collect the concurrent factory search if it finished during SKU discovery.
        try:
            more=extra.result(timeout=max(0,deadline-time.monotonic()))
        except Exception:
            extra.cancel()
        if more.get("delivery") and (more.get("searchesCompleted") or more.get("priorPagesAttempted")):
            output["additionalManufacturers"]=more
        if more.get("aliexpressReferences"):
            refs=exclude_conflicts([*refs,*(dict(ref) for ref in more["aliexpressReferences"])])
            scope=classify(temporary,refs,postal,quantity)
    _comparison_duty(supplier,candidates,refs,postal,quantity,boundary(now()))
    supplier["chinaSourcing"]=scope
    seen={_seller_identity(_seller(row)) for field in ("listings","marketListings","storefrontOffers")
          for row in supplier.get(field,())}
    seen.update(_seller_identity(_seller(r)) for r in scope["offers"])
    # Link additional ads, one per store, without replacing the five lowest.
    others=[]
    for row in extra_ads:
        seller=_seller_identity(_seller(row))
        if not seller or seller in seen or not row.get("comparisonOnly"):
            continue
        if row.get("newShopper") or row.get("onePerShopper") or not row.get("expiresAt"):
            continue
        seen.add(seller)
        others.append({k:row[k] for k in ("url","title","price","checkedAt","expiresAt","seller","currency",
                                        "matchScope","sourceMethod","comparisonOnly") if k in row})
    supplier["deliverySearch"]={**batch["summary"],"additionalAds":others,
        "familySearchTerm":more.get("familySearchTerm"),
        "catalogPagesAttempted":more.get("pagesAttempted",0),
        "catalogPriorPagesAttempted":more.get("priorPagesAttempted",0),
        "catalogSearchesAttempted":more.get("searchesAttempted",0),
        "catalogSearches":more.get("searchesCompleted",0),
        "catalogInterrupted":extra is not None and not more.get("searchesCompleted"),
        "aliRecords":len({r["url"] for r in refs}),
        "checkedAt":now()}

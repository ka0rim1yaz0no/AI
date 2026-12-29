"""Bounded US shopping comparisons. An advertised amount is not a SKU quote."""
from datetime import timedelta
from decimal import Decimal
import re
import time

from ali_chart_catalog import _seller_identity
from ali_variant_tables import option_match, option_search_term
from aliexpress_offers import item_url
from evidence_prices import MODEL_CODE
from site_products import boundary
from sources import SourceError, now


_UNSAFE = re.compile(
    r"\b(?:assorted|used|auction|deposit|down payment|pre[- ]?order|refurbished|damaged|empty box|"
    r"renewed|reconditioned|second[ -]?hand|like new|preloved|accessory only|spare parts?|replacement|box only|only (?:box|toolbox|case)|sold out|out of stock|"
    r"parts only|damaged|defective|not working|pre[- ]owned|for repair only|open box|compatible with|sample only)\b",re.I)
_PARTS = re.compile(r"\b(?:cables?|covers?|adapters?|replacement|accessories|toolbox|toolboxes|"
                    r"holders?|tips?|lids?| inserts?|keycaps?|straps?|spares?|stickers?)\b",re.I)


def _matches_label(term,title):
    from product_prices import matches, pack_size, product_tokens, count_basis
    from retail_competitors import _model_matches
    if _UNSAFE.search(title) or not _model_matches(term,title):
        return False
    if matches(term,title):
        return True
    # Some titles append descriptive tags after a full product name, e.g.
    # "Compressible packing cubes, suitcase organizer, ...". Recheck the
    # head noun itself. Do not remove any requested or conflicting variation.
    if (MODEL_CODE.search(term) or len(product_tokens(term))<2 or any(c.isdigit() for c in term)
            or option_search_term(term).casefold()!=term.casefold() or _PARTS.search(title)
            or re.search(r"\b(?:only|fits?|for parts|instead of|bundle|combo|manual|filament|dispenser|charging dock)\b",title,re.I)):
        return False
    head,sep,_=title.partition(",")
    if not sep or not matches(term,head):
        return False
    count=pack_size(term,query=term)
    if count and (pack_size(title,query=term)!=count or count_basis(title,count)!=count_basis(term,count)):
        return False
    return True


def _binding(term,row,anchors):
    """Earlier evidence may identify a listing. Never carry forward its price."""
    from product_prices import product_tokens
    for prior in anchors:
        if (item_url(prior.get("url"))!=row["url"] or
                _seller_identity(prior.get("store",""))!=_seller_identity(row["store"])):
            continue
        # Item IDs can be repurposed, titles can be rewritten.
        if (not product_tokens(prior["title"])<=product_tokens(row["title"]) or
                not option_match(term,row["title"],prior["variant"])):
            continue
        return prior
    return None


def supplier_sample(term,items,anchors,clock):
    from product_prices import count_basis,money,pack_size
    result=[]
    for row in items:
        stamp=boundary(row.get("checkedAt"))
        if (not stamp or not timedelta()<=clock-stamp<timedelta(minutes=15)
                or row.get("currency")!="USD" or not item_url(row.get("url")) or not row.get("store")
                or row.get("price",0)<=0 or _UNSAFE.search(row["title"])):
            continue
        binding=_binding(term,row,anchors)
        if not binding and not _matches_label(term,row["title"]):
            continue
        qty=pack_size(row["title"],query=term)
        basis=count_basis(row["title"],qty)
        result.append({**row,"seller":row["store"],"matchScope":"knownListing" if binding else "title",
                       "priceBasis":"advertised","packQuantity":qty,"countBasis":basis,
                       "unitPrice":money(Decimal(str(row["price"]))/qty,".0001") if qty and basis=="piece" else None,
                       "expiresAt":(stamp+timedelta(minutes=15)).isoformat()})
    # On a specific model search, when the actual variant has been seen in a
    # store, an unsupported title-only match cannot undercut that comparison.
    if MODEL_CODE.search(term) and any(r["matchScope"]=="knownListing" for r in result):
        result=[r for r in result if r["matchScope"]=="knownListing"]
    return sorted(result,key=lambda r:(r["price"],r["url"]))


def _merge_retail(sources,market):
    from ebay_listings import capture_url
    for source in sources:
        if source.get("name")!="eBay":
            continue
        if market.get("similar") and not source["listings"]:
            source["similarListings"]=market["similar"][:5]
        if not market.get("ebay"):
            continue
        # The official feed has priority for duplicate eBay IDs. Never
        # transfer a shipping quote across different variations or sellers.
        direct=source["listings"]
        seen={link[0] for r in direct if (link:=capture_url(r["url"]))}
        extra=[dict(r, comparisonOnly=True) for r in market["ebay"] if r["listingId"] not in seen]
        if not extra:
            continue
        rows=sorted([*direct,*extra],key=lambda r:(r["price"],r["url"]))
        source.update(status="results",listings=rows,partial=True,checkedAt=extra[0]["checkedAt"],
                      reason="Includes asking prices from OneFindMe. Confirm condition, currency, availability and final charges on eBay.")
        if not direct:
            source.update(feed="OneFindMe",catalogScope="US-market",cached=False)


def merge_market(term,supplier,sources,market,anchors,deadline,refresh):
    from ali_reference_prices import _previous_skus
    from product_prices import check_supplier_rows
    _merge_retail(sources,market)
    # One store can time out while another still has a current SKU.
    live_urls={r.get("url") for r in supplier.get("liveOptions",())}
    prior=tuple(r for r in _previous_skus(term) if r["url"] not in live_urls) if market.get("items") else ()
    rows=supplier_sample(term,market.get("items",[]),[*anchors,*prior],boundary(now()))
    # A comparison service may repeat a welcome price without carrying over
    # the eligibility flag. Use both regional links when the shop supplied them.
    promos={(url,r.get("price")) for r in supplier.get("storefrontOffers",[])
            if r.get("newShopper") or r.get("onePerShopper") or r.get("conditionalPrice")
            for url in (r.get("url"),r.get("globalUrl")) if url}
    rows=[r for r in rows if (r["url"],r["price"]) not in promos]
    checks=supplier["linkChecks"]
    missing=[r for r in rows if r["url"] not in checks]
    if missing and time.monotonic()+.5<deadline:
        try:
            checks.update(check_supplier_rows(missing[:5],refresh,deadline))
        except (OSError,ValueError,RuntimeError,SourceError):
            pass
    # Keep the cheapest offer per store. Display separately from official
    # feed prices, customs, completed sales and automated profit calculations.
    sellers={}
    for row in rows:
        if checks.get(row["url"],{}).get("linkStatus") in ("dead","invalid"):
            continue
        key=_seller_identity(row["store"])
        if key:
            # An ad is still only a listing-level observation. Offer a
            # separate deep link if a single previously seen selection
            # matches the current listing, merchant and unchanged title.
            options={(r["sku"],r["variant"]) for r in prior
                     if r["title"]==row["title"] and _binding(term,row,[r])}
            if len(options)==1:
                sku,variant=options.pop()
                row["previousOption"]={"sku":sku,"variant":variant}
            elif len(options)>1 and len({variant for _,variant in options})==1:
                # Multiple SKU IDs can have identical display labels (e.g.
                # different warehouses). Keep these as navigation only.
                row["previousOptions"]=[{"sku":sku,"variant":variant}
                                        for sku,variant in sorted(options)]
            sellers.setdefault(key,row)
    if sellers:
        supplier["marketListings"]=list(sellers.values())[:5]
        supplier["marketSellerCount"]=len(sellers)

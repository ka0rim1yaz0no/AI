"""Collect supplier evidence separately from the consumer-price sample."""
from concurrent.futures import ThreadPoolExecutor, wait
from decimal import Decimal
import os
import time
from urllib.parse import urlsplit, parse_qs

from factory_market_links import discover_market, listing_url
from manufacturer_pricing import manufacturer_prices
from manufacturer_search import single_tier
from sources import now

PLATFORMS = ("shopify","amazon","ebay","tiktok","etsy")
INDEX = ThreadPoolExecutor(max_workers=12, thread_name_prefix="supplier-index")
STORES = ThreadPoolExecutor(max_workers=6, thread_name_prefix="supplier-store")


def market_target(url):
    for key in PLATFORMS:
        clean = listing_url(key,url)
        if not clean:
            continue
        if key == "amazon" and not {"m","smid","seller","offeringID.1","offerListingID"}.intersection(
                parse_qs(urlsplit(clean).query)):
            return None  # An ASIN by itself cannot identify the seller.
        return key, clean
    return None


def start(name, deadline, refresh=False):
    if os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","yes","true"}:
        return {}
    return {key:INDEX.submit(discover_market,key,name,deadline,refresh=refresh)
            for key in PLATFORMS}


def outcome(task, default):
    if task is None or not task.done() or task.cancelled() or task.exception() is not None:
        return default
    return task.result()


def store_tasks(name, rows, deadline):
    from factory_store_records import read_store_with_refs
    if os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","yes","true"}:
        return {}
    # Check different independent sellers. Do not retry a denied storefront.
    blocked = {urlsplit(row["url"]).hostname for row in rows
               if row.get("retailLinkStatus") in ("blocked","dead")}
    found = {}
    for row in rows:
        if deadline-time.monotonic() < .4 or len(found)>=3:
            break
        host = urlsplit(row["url"]).hostname
        if not host or host in blocked or host in found:
            continue
        found[host] = STORES.submit(read_store_with_refs,name,row,deadline)
    return found


def _checks(index, competitors, records, stores):
    from product_prices import NAMES
    catalog = {r["name"]:r for r in competitors}
    checks = []
    for key in PLATFORMS:
        market = catalog.get(NAMES[key], {})
        data = outcome(index.get(key), {})
        links = data.get("links",[])
        status = data.get("status", "timeout" if index else "offline")
        checks.append({"key":key, "name":NAMES[key], "searchUrl":market.get("searchUrl"),
            "checkedAt":data.get("checkedAt") or market.get("checkedAt") or now(),
            "indexStatus":status, "links":links, "catalogStatus":market.get("status","error"),
            "retailCount":len(market.get("listings",[])),
            "catalogCheckedAt":market.get("checkedAt"),
            "manufacturerRecords":sum(1 for row in records if row.get("marketKey")==key),
            **({"storefrontAttempts":len(stores)} if key=="shopify" else {})})
    return checks


def _add_prices(pricing, additional):
    """Keep unlike units, variants, tiers and terms separate in the result."""
    out = {}
    for part in ("offers","guides"):
        rows = [*pricing.get(part,[]), *additional.get(part,[])]
        unique = {}
        for row in rows:
            key = (row["url"],row.get("marketplaceUrl"),row["currency"],row.get("unit"),
                   row.get("packQuantity"),row["quantity"],row.get("incoterm"),row.get("variant"))
            unique.setdefault(key,row)
        out[part] = sorted(unique.values(),key=lambda r:(
            r["currency"],r["unit"],Decimal(r["priceLow"]),Decimal(r["goodsLow"]),r["url"]))
    return out


def finish(name, factory, competitors, index, quantity, deadline):
    """Index hits help navigation only. Prices and minimums require primary records."""
    from product_prices import NAMES
    factory = dict(factory)
    shopify = next((m for m in competitors if m["name"] == NAMES["shopify"]),{})
    rows = shopify.get("listings",[])
    if not rows:
        rows = outcome(index.get("shopify"),{}).get("links",[])
    stores = store_tasks(name,rows,deadline) if index else {}
    tasks = [*stores.values(),*index.values()]
    if tasks:
        _, incomplete = wait(tasks,timeout=max(0,deadline-time.monotonic()))
        for task in incomplete:
            task.cancel()
    extra = []
    guides = []
    refs = []
    for task in stores.values():
        records, notes, declarations = outcome(task, ([],[],[]))
        refs.extend(declarations)
        extra.extend(dict(row, marketKey="shopify") for row in records)
        guides.extend(dict(row,marketKey="shopify") for row in notes)
    if refs:
        factory["aliexpressReferences"] = [*factory.get("aliexpressReferences",()), *refs]
    for row in factory.pop("marketCatalog",[]):
        if market_target(row.get("marketplaceUrl")) == (row.get("marketKey"),row.get("marketplaceUrl")):
            extra.append(dict(row, platform=NAMES[row["marketKey"]]))
    # Never copy a retail amount, pack count or stated order quantity into an MOQ.
    offers = [tier for row in extra if row.get("manufacturerStatus")=="manufacturer-declared"
              and row.get("manufacturerAddressCountry")==row.get("countryOfOrigin")=="CN"
              and (tier:=single_tier(row,quantity))]
    pricing = manufacturer_prices(offers, guides, quantity)
    factory["directPricing"] = _add_prices(factory.get("directPricing") or {}, pricing)
    factory["marketChecks"] = _checks(index,competitors,pricing["offers"],stores)
    if offers or guides:
        factory["status"]="results"
        factory["offers"]=[*factory.get("offers",[]),*offers]
        factory["priceGuides"]=[*factory.get("priceGuides",[]),*guides]
    return factory

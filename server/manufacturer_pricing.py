"""Manufacturer merchandise comparisons. Shipping and duty are handled separately."""
from collections import defaultdict
from decimal import Decimal
import re
from urllib.parse import urlsplit

from delivered_offers import current_offer
from factory_delivery import _minimum_candidate, _tier_covers
from site_products import amount_key, boundary, exact_count
from sources import now


def _has_source(row, clock):
    if not all(isinstance(row.get(k), str) and row[k].strip() for k in
               ("supplier", "title", "url", "recordLocator", "checkedAt", "unit")):
        return False
    try:
        url = urlsplit(row["url"])
    except ValueError:
        return False
    if not (url.scheme == "https" and url.hostname and url.path.strip("/") and not url.username):
        return False
    if row.get("publishedDate"):
        published = boundary(row["publishedDate"])
        if not published or not -300 <= (clock-published).total_seconds() <= 90*86400:
            return False
    return bool(re.fullmatch("[A-Z]{3}", row.get("currency") or "") and current_offer(row, clock))


def _identity(row):
    return (row["url"], row["supplier"], row["title"], row.get("gtin"), row.get("modelKey"),
            row.get("variant"), row.get("unit"), row.get("packQuantity"), row.get("currency"),
            row.get("market"), row.get("incoterm"), row.get("marketplaceUrl"))


def _line(row, quantity, basis, low, high):
    return {**{k:row[k] for k in ("url","supplier","title","unit","currency","checkedAt","publishedDate",
                                  "recordLocator","manufacturerStatus","manufacturerUrl","supplierRoleEvidence",
                                  "terms","packQuantity","minOrderQuantity","incoterm","kind","market","variant",
                                  "minOrderEvidence","marketplaceUrl","marketKey","platform","tierMinQuantity",
                                  "manufacturerAddressCountry","countryOfOrigin","minimumBasis")
               if row.get(k) is not None},
            "quantity":quantity, "basis":basis, "priceLow":str(low), "priceHigh":str(high),
            "goodsLow":str(low*quantity), "goodsHigh":str(high*quantity)}


def manufacturer_prices(offers, guides, quantity):
    """Compare like items at an explicit quantity or each listing's own opening tier.

    A seller's statement that it owns a factory is weaker evidence than a named
    product manufacturer. Keep it with guides, outside the direct comparison.
    """
    clock = boundary(now())
    direct, guidance, comparisons = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in offers:
        if (not _has_source(row,clock) or row.get("promotion") or row.get("condition","new") != "new"):
            continue
        if (row.get("manufacturerStatus") == "manufacturer-declared" and row.get("manufacturerUrl")
                and "CN" in (row.get("countryOfOrigin"),row.get("manufacturerAddressCountry"))):
            direct[_identity(row)].append(row)
        elif row.get("manufacturerStatus") == "factory-owner-declared" and row.get("supplierRoleEvidence"):
            guidance[_identity(row)].append({**row, "priceLow":row.get("price"), "priceHigh":row.get("price")})
    for row in guides:
        if row.get("manufacturerStatus") in {"manufacturer-declared","factory-owner-declared"} and _has_source(row,clock):
            guidance[_identity(row)].append(row)
    for key, rows in direct.items():
        minimum, basis = _minimum_candidate(rows)
        if not minimum and all(row.get("standardUnitOffer") and not row.get("minOrderQuantity")
                               and not row.get("tierMinQuantity") for row in rows):
            minimum, basis = 1, "single-offer"
        if not minimum or (quantity is not None and quantity < minimum):
            continue
        units = quantity if quantity is not None else minimum
        covered = [r for r in rows if _tier_covers(r,units) and
                   (quantity is None or r.get("appliesToQuantity") is True)]
        amounts = {amount_key(r.get("price")) for r in covered}
        if len(amounts)!=1 or not (price := amounts.pop()) or price <= 0:
            continue
        row = covered[0]
        line = _line(row, units, "requested" if quantity is not None else basis, price, price)
        # A title alone cannot establish a common variant across factories.
        sku = row.get("gtin") or (row.get("modelKey") if row.get("brand") else None)
        identity = (sku, row.get("brand")) if sku else key
        terms = row.get("incoterm") or row["url"]
        group = (identity, units, row["currency"], row["unit"], row.get("packQuantity"), terms, row.get("market"))
        comparisons[group].append(line)
    winners = []
    for rows in comparisons.values():
        best = min(rows, key=lambda r:(Decimal(r["goodsLow"]),r["url"]))
        winners.append({**best, "supplierCount":len({r["supplier"].casefold() for r in rows})})
    ranges = []
    for key, rows in guidance.items():
        if key in direct:
            continue
        tiers = {exact_count(r.get("minOrderQuantity")) for r in rows}
        if not all(tiers):
            continue
        # A guide with a published floor does not guarantee a rate for any larger order.
        units = min(tiers) if quantity is None else quantity
        at_floor = [r for r in rows if exact_count(r.get("minOrderQuantity")) == units and _tier_covers(r,units)]
        prices = {(amount_key(r.get("priceLow")),amount_key(r.get("priceHigh"))) for r in at_floor}
        if len(prices)!=1:
            continue
        low, high = prices.pop()
        if low and high and 0 < low <= high:
            ranges.append(_line(at_floor[0],units,"published-guide",low,high))
    def sort_key(row):
        return (row["currency"],row["unit"],Decimal(row["priceLow"]),Decimal(row["goodsLow"]),row["url"])
    return {"offers":sorted(winners,key=sort_key)[:8], "guides":sorted(ranges,key=sort_key)[:8]}

"""Short-lived AliExpress Ad Center observations supplied by the operator.

The raw workbook stays off the server. A workbook has no verified ship-to
ZIP, checkout total or SKU selection. Only its US promotional item price
and named public listing metrics can be used in the price comparison.
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from affiliate_price_search import RESTRICTED_PRICE, _image


EXPORT_FILE = Path("/var/lib/aissistly/affiliate-export.json")
STORE_PAGE_FILE = EXPORT_FILE.with_name("affiliate-storefront.json")
OPTION_FILE = EXPORT_FILE.with_name("ali-variant-directory.json")
SOURCE = "Ad Center export"
PRICE_BASIS = "Discount Price (promotional)"
MAX_AGE = timedelta(hours=1)
MAX_BYTES = 2_000_000
MAX_ROWS = 2_000
FIELDS = {"productId", "title", "discountPrice", "sales180Day", "feedback", "imageUrl"}


def observation_time(stamp, *, max_age=MAX_AGE):
    """Never re-date observations when a report is reopened or refreshed."""
    if not isinstance(stamp, str) or len(stamp) > 40:
        raise ValueError("A timestamp with a timezone is required.")
    parsed = datetime.fromisoformat(stamp.removesuffix("Z") + ("+00:00" if stamp.endswith("Z") else ""))
    if parsed.tzinfo is None:
        raise ValueError("A timestamp with a timezone is required.")
    parsed = parsed.astimezone(timezone.utc)
    if not timedelta(0) <= datetime.now(timezone.utc) - parsed < max_age:
        raise ValueError("Only exports checked within the past hour are valid.")
    return parsed


def public_image(value):
    """Retain only public image paths, without query, fragment or credentials."""
    if not _image(value) or "\\" in value:
        return None
    uri = urlsplit(value)
    if (uri.hostname.endswith((".alicdn.com", ".aliexpress-media.com"))
            and re.fullmatch(r"/[\w/.-]+\.(?:jpe?g|png|webp|avif)", uri.path, re.I)):
        return f"https://{uri.hostname}{uri.path}"
    return None


def valid_record(record):
    if not isinstance(record, dict) or set(record) - FIELDS:
        return False
    title = record.get("title")
    identifier = record.get("productId")
    price = record.get("discountPrice")
    if (not isinstance(identifier, str) or not re.fullmatch(r"[1-9][0-9]{7,21}", identifier)
            or not isinstance(title, str) or not title.strip() or len(title) > 400
            or not title.isprintable() or RESTRICTED_PRICE.search(title)
            or re.search(r"https?://|www\.|<[^>]+>", title, re.I)
            or not isinstance(price, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})\.[0-9]{2}", price)
            or price == "0.00"):
        return False
    if "imageUrl" in record and (not record["imageUrl"] or public_image(record["imageUrl"]) != record["imageUrl"]):
        return False
    if "feedback" in record and (not isinstance(record["feedback"], str)
                               or not re.fullmatch(r"(?:100(?:\.0+)?|\d{1,2}(?:\.\d+)?)%", record["feedback"])):
        return False
    if "sales180Day" in record and (type(record["sales180Day"]) is not int
                                    or not 0 <= record["sales180Day"] < 10**13):
        return False
    return True


def distinct_records(records):
    """Don't rank two different prices or pack descriptions for one ID."""
    by_id, disputed = {}, set()
    for row in records:
        if valid_record(row):
            key = row["productId"]
            if key in by_id and row != by_id[key]:
                disputed.add(key)
            by_id[key] = row
    return [row for key, row in by_id.items() if key not in disputed]


def read_batch(path, *, max_age=MAX_AGE):
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            return None
        document = json.loads(data)
        if (not isinstance(document, dict) or set(document) != {"source", "market", "currency", "checkedAt", "records"}
                or document["source"] != SOURCE or document["market"] != "US" or document["currency"] != "USD"
                or not isinstance(document["records"], list) or len(document["records"]) > MAX_ROWS):
            return None
        checked = observation_time(document["checkedAt"], max_age=max_age)
    except (OSError, ValueError, OverflowError, RecursionError):
        return None
    return checked, document["records"]


def _latest(max_age):
    files = [EXPORT_FILE]
    folder = EXPORT_FILE.parent / "affiliate-exports"
    try:
        if folder.is_dir() and not folder.is_symlink():
            files.extend(sorted(folder.glob("*.json"),reverse=True)[:16])
    except OSError:
        pass
    latest = {}
    for path in files:
        batch = read_batch(path, max_age=max_age)
        if not batch:
            continue
        checked, records = batch
        for record in records:
            if not valid_record(record):
                continue
            key = record["productId"]
            if key not in latest or latest[key][0] < checked:
                latest[key] = (checked,record)
            elif latest[key] != (checked,record) and latest[key][0] == checked:
                latest[key] = (checked,None)
    return latest.values()


def recent_links(query):
    """After a promotion expires, keep only product identities as leads for up to a day."""
    from product_prices import matches
    links = []
    for checked, record in _latest(timedelta(days=1)):
        if record and matches(query, record["title"]):
            links.append({"url":f'https://www.aliexpress.com/item/{record["productId"]}.html',
                          "title":record["title"], "basis":"ad-center-item", "checkedAt":checked.isoformat()})
    return sorted(links,key=lambda row:row["checkedAt"],reverse=True)[:5]


def _retain_checkout(item, record, postal_code):
    """Keep partial freight separate from settled totals and city-only banners."""
    receipt = record.get("checkout")
    if (not isinstance(receipt, dict) or not item.get("sku")
            or receipt.get("sku") != item["sku"] or receipt.get("postalCode") != postal_code):
        return
    fields = set(receipt) - {"sku", "postalCode"}
    if (fields - {"shipping", "tax", "duty", "total"} or
            any(not isinstance(receipt[k], str) or
                not re.fullmatch(r"(?:0|[1-9][0-9]{0,7})\.[0-9]{2}", receipt[k]) for k in fields)):
        return
    if "shipping" in fields and receipt["shipping"] != record["shipping"]:
        return
    charges = fields & {"tax", "duty"}
    if "total" in fields:
        known = Decimal(record["price"]) + Decimal(record["shipping"])
        known += sum(Decimal(receipt[k]) for k in charges)
        if known != Decimal(receipt["total"]):
            return
        if len(charges) == 2:
            item["checkout"] = {"postalCode": postal_code,
                                **{k: float(receipt[k]) for k in ("tax", "duty", "total")}}
            return
    # An incomplete total matching the goods price does not confirm that a
    # city-wide free delivery banner applies to the buyer's ZIP.
    if item.get("priceBasis") == "regular" and "shipping" in fields:
        item["partialCheckout"] = {"sku": item["sku"], "postalCode": postal_code,
                                   "shipping": item["shipping"],
                                   **{k: float(receipt[k]) for k in charges}}


def option_directory(query):
    """Optional price-free identifiers. Missing files never prevent fresh discovery."""
    from ali_variant_tables import option_match
    try:
        if OPTION_FILE.is_symlink() or not OPTION_FILE.is_file():
            return []
        with OPTION_FILE.open("rb") as handle:
            raw=handle.read(MAX_BYTES+1)
        if len(raw)>MAX_BYTES:
            return []
        rows=json.loads(raw)
        if not isinstance(rows,list) or len(rows)>MAX_ROWS:
            return []
    except (OSError,ValueError,RecursionError):
        return []
    valid={}
    for row in rows:
        if (not isinstance(row,dict) or set(row)-{"title","variant","store","url","globalUrl","sku",
                                                  "sellerCountry","checkedAt"}
                or not all(isinstance(v,str) and v.isprintable() and 0<len(v)<=400 for v in row.values())
                or not all(row.get(k) for k in ("store","title","variant","url"))
                or not re.fullmatch(r"https://www\.aliexpress\.us/item/3256\d{12}\.html",row["url"])
                or "globalUrl" in row and not re.fullmatch(r"https://www\.aliexpress\.com/item/100\d{12,15}\.html",row["globalUrl"])
                or "sku" in row and not re.fullmatch(r"[1-9]\d{10,20}",row["sku"])
                or "sellerCountry" in row and not re.fullmatch(r"[A-Z]{2}",row["sellerCountry"])
                or not option_match(query,row["title"],row["variant"])):
            continue
        try:
            stamp=observation_time(row.get("checkedAt"),max_age=timedelta(days=90))
        except (ValueError,OverflowError):
            continue
        identity=(row["url"],row["variant"].casefold())
        old=valid.get(identity)
        if not old or old[0]<stamp:
            valid[identity]=stamp,row
        elif stamp==old[0] and old[1]!=row:
            valid[identity]=stamp,None
    return [r for _,r in valid.values() if r][:20]


def store_pages(query, postal_code, quantity, *, expired=False, identities=False, catalog_cards=False,
                listing_ids=False):
    """Recent seller page observations, kept apart from undated catalog/checkout data.

    No buyer data or URLs are accepted. The US listing number and optional global
    alias must have been observed on the same navigation, never inferred by arithmetic.
    The published delivery region is a city, not a street or ZIP-specific quote.
    """
    from product_prices import matches
    if quantity not in (None,1) or postal_code!="97201":
        return []
    try:
        if STORE_PAGE_FILE.is_symlink() or not STORE_PAGE_FILE.is_file():
            return []
        with STORE_PAGE_FILE.open("rb") as f:
            data = f.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:
            return []
        batch = json.loads(data)
        if (not isinstance(batch,list) or len(batch)>MAX_ROWS):
            return []
    except (OSError,ValueError,RecursionError):
        return []
    rows = {}
    for record in batch:
        if not isinstance(record,dict) or set(record)-{
            "usId","globalId","title","variant","store","checkedAt","price","shipping","city",
            "currency","eligibility","onePerShopper","quantity","pieces",
            "sku","promotionEndsAt","shippingMethod","checkout","shippingScope","shipsFrom",
            "sellerCountry","originCountry","storeNumber"}:
            continue
        # Public SKU detail pages can expose one freight banner across all
        # options. Keep these out of the selected-option and checkout feed.
        if record.get("shippingScope","option")!=("listing" if catalog_cards else "option"):
            continue
        try:
            checked=observation_time(record.get("checkedAt"), max_age=timedelta(days=90) if identities or listing_ids else
                                     timedelta(days=1) if expired or catalog_cards else MAX_AGE)
        except (ValueError,OverflowError):
            continue
        if (record.get("city")!="Portland, OR" or record.get("currency")!="USD" or record.get("quantity")!=1
                or record.get("eligibility") not in ("new shoppers","displayed","regular","public sale","public discount")
                or record.get("eligibility")=="public sale" and not record.get("promotionEndsAt")
                or record.get("eligibility") in ("public sale","public discount") and (record.get("onePerShopper") or catalog_cards)
                or record.get("shipsFrom") not in (None,"CN")
                or any(not re.fullmatch(r"[A-Z]{2}", str(record[k])) for k in ("sellerCountry","originCountry") if k in record)
                or "storeNumber" in record and not re.fullmatch(r"[1-9][0-9]{5,15}",str(record["storeNumber"]))
                or type(record.get("onePerShopper"))!=bool
                or type(record.get("pieces"))!=int or not 1<=record["pieces"]<=10000
                or not re.fullmatch(r"[1-9][0-9]{7,21}",str(record.get("usId",record.get("globalId") if catalog_cards else None)))
                or "globalId" in record and not re.fullmatch(r"[1-9][0-9]{7,21}",str(record["globalId"]))
                or any(not isinstance(record.get(k),str) or not re.fullmatch(r"(?:0|[1-9]\d{0,6})\.\d{2}",record[k])
                       for k in ("price","shipping")) or record["price"]=="0.00"
                or any(not isinstance(record.get(k),str) or not record[k].strip() or len(record[k])>320
                       or not record[k].isprintable() or re.search(r"https?:|www\.|[<>@]",record[k],re.I)
                       for k in ("title","store","variant"))):
            continue
        label = record["title"]
        from ali_variant_tables import option_match
        from product_prices import MODEL_CODE
        if MODEL_CODE.search(query):
            if not option_match(query,label,record["variant"]):
                continue
        elif not option_match(query,label,record["variant"]):
            from product_prices import PACK
            if (not PACK.search(query) or PACK.search(record["variant"]) or
                    not matches(query,label,{"quantity":record["pieces"]}) or
                    not option_match(PACK.sub(" ",query),label,record["variant"])):
                continue
        identifier = str(record.get("usId") or record["globalId"])
        domain="us" if "usId" in record else "com"
        item={"url":f"https://www.aliexpress.{domain}/item/{identifier}.html","title":label,
              "store":record["store"],"variant":record["variant"],"price":float(record["price"]),
              "pieces":record["pieces"],"shipping":float(record["shipping"]),"city":record["city"],
              "newShopper":record["eligibility"]=="new shoppers","onePerShopper":record["onePerShopper"],
              "checkedAt":checked.isoformat(),"expiresAt":(checked+MAX_AGE).isoformat()}
        if record.get("shipsFrom")=="CN":
            item["shipsFrom"]="China"
        # Three independent fields. Neither a store address nor the origin
        # field in Specifications establishes a dispatch warehouse.
        for field in ("sellerCountry","originCountry","storeNumber"):
            if field in record:
                item[field]=str(record[field])
        if record.get("eligibility") in ("public sale","public discount"):
            item["priceBasis"]="public-sale"
        if record.get("eligibility")=="regular" and not item["onePerShopper"]:
            item["priceBasis"]="regular"
        if record.get("globalId"):
            item["globalUrl"]=f'https://www.aliexpress.com/item/{record["globalId"]}.html'
        if "sku" in record:
            if not isinstance(record["sku"],str) or not re.fullmatch(r"[1-9][0-9]{10,20}",record["sku"]):
                continue
            item["sku"]=record["sku"]
        if "shippingMethod" in record and isinstance(record["shippingMethod"],str) and re.fullmatch(
                r"[A-Za-z0-9 .()+/-]{2,70}",record["shippingMethod"]):
            item["shippingMethod"]=record["shippingMethod"]
        if "promotionEndsAt" in record:
            try:
                end=datetime.fromisoformat(record["promotionEndsAt"])
                if end.tzinfo is None or end<=checked:
                    continue
                item["promotionEndsAt"]=end.astimezone(timezone.utc).isoformat()
                item["expiresAt"]=min(checked+MAX_AGE,end.astimezone(timezone.utc)).isoformat()
            except (TypeError, ValueError, OverflowError):
                continue
        if not catalog_cards:
            _retain_checkout(item, record, postal_code)
        key=(identifier,record["variant"].strip().casefold())
        previous=rows.get(key)
        if not previous or previous[0]<checked:
            rows[key]=(checked,item)
        elif previous[0]==checked and previous[1]!=item:
            rows[key]=(checked,None)
    clock=datetime.now(timezone.utc)
    if listing_ids:
        # Variant discovery only, never renew an old price or delivery quote.
        return [{k:row[k] for k in ("title","url","store","variant")}
                for _,row in rows.values() if row][:30]
    if catalog_cards:
        cards=[]
        for _,row in rows.values():
            if not row or not row.get("sku") or not row.get("shipsFrom"):
                continue
            row["listedShipping"]=row.pop("shipping")
            row["sourceMethod"]="AliExpress option check"
            row["comparisonOnly"]=True
            cards.append(row)
        return cards[:30]
    if identities:
        return [{k:row[k] for k in ("title","url","store","sku","globalUrl","variant")}
                for _,row in rows.values() if row and row.get("sku") and row.get("globalUrl")][:10]
    return sorted((row for checked,row in rows.values()
                   if row and (clock>=datetime.fromisoformat(row["expiresAt"]))==expired),
                  key=lambda r:("checkout" not in r,r["newShopper"],r.get("checkout",{}).get("total",
                                round(r["price"]+r["shipping"],2)),r["url"],r["variant"]))[:10]


def search_export(query):
    """Merge current batches across categories. An older price never beats a newer one for the same ID."""
    from product_prices import matches

    if not isinstance(query, str) or not query.strip():
        return None
    rows = []
    for checked,record in _latest(MAX_AGE):
        if record is None:
            continue
        title, listing_id = record["title"], record["productId"]
        if not matches(query, title):
            continue
        basis = {"sourceMethod": SOURCE, "priceBasis": PRICE_BASIS, "checkedAt": checked.isoformat(),
                 "expiresAt": (checked + MAX_AGE).isoformat()}
        row = {**basis, "title": title, "listingId": listing_id, "currency": "USD",
               "price": float(record["discountPrice"]), "url": f"https://www.aliexpress.com/item/{listing_id}.html"}
        if "imageUrl" in record:
            row["image"] = record["imageUrl"]
        if "feedback" in record:
            row["rating"] = record["feedback"] + " positive feedback"
        if "sales180Day" in record:
            row.update(recentSales=record["sales180Day"], recentSalesPeriod="Last 180 days")
        rows.append(row)
    if not rows:
        return None
    oldest = min(rows, key=lambda row:row["checkedAt"])
    return {"sourceMethod":SOURCE, "priceBasis":PRICE_BASIS, "checkedAt":oldest["checkedAt"],
            "expiresAt":oldest["expiresAt"], "status": "results", "rows": sorted(rows, key=lambda r:(r["price"],r["listingId"])),
            "reason": "AliExpress Ad Center export. Promotional item prices may depend on eligibility and variant. "
                      "Shipping, tax and duty are not confirmed."}

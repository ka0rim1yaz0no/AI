"""Compare equivalent, attributable market observations and written supplier offers."""
import csv
import io
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from statistics import median
from unicodedata import normalize
from urllib.parse import urlsplit, urlunsplit

from open_prices import sku_key
from product_grounding import result
from sources import now


BASE_FIELDS = {"platform", "variant", "pack_quantity", "pricing_currency", "price_basis", "source_locator"}
OFFER_HEADERS = BASE_FIELDS | {"seller_or_manufacturer","marketplace_country","permission_scope","wholesale_price","asking_price","completed_sale_price"}
UNRESOLVED_TERM = re.compile(r"^(?:n/?a|unknown|unspecified|not (?:specified|known|published|stated)|tbc|tbd|pending|varies|calculated at checkout|at checkout|未说明|未知|待核实)(?:\b|$)", re.I)
BASES = {"supplier quote": "Supplier quote", "wholesale quote": "Supplier quote",
         "asking price": "Asking price", "completed sale": "Completed sale"}
MARKETS = {"us": "US", "usa": "US", "united states": "US", "cn": "CN", "china": "CN", "mainland china": "CN"}
SELECT_QUOTE = re.compile(r"(?:use|select|choose|selecting) (?:supplier )?(?:offer|quote)\s*#?\s*(\d{1,3})(?: for ([\d,]+) (?:units?|pieces?))?[.!?]?", re.I)
OPTIONAL_FIELDS = ("legal_entity", "supplier_type", "manufacturing_location", "sample_price", "production_lead_time",
                   "availability", "incoterm", "named_place", "bulk_tier", "quote_validity", "certificates",
                   "supplier_verification", "shipping_to_zip_or_city", "buyer_shipping", "coupon_and_membership",
                   "tax_inclusion", "material", "weight", "dimensions", "color", "capacity", "condition",
                   "effective_start", "effective_end", "observation_period", "observation_date", "sale_date", "quote_date",
                   "product_id", "gtin_or_mpn", "permission_scope", "brand", "manufacturer", "model")


def key(value):
    return " ".join(normalize("NFKC", str(value or "")).casefold().split())


def number(value):
    raw = str(value or "")
    return Decimal(raw) if re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", raw) else None


def whole(value):
    return int(value) if re.fullmatch(r"[1-9]\d{0,7}", value or "") else None


def money(value, currency):
    places = 0 if currency == "JPY" else 2
    return format(value.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), "f")


def iso_day(value):
    try:
        return date.fromisoformat(value) if re.fullmatch(r"\d{4}-\d\d-\d\d", value or "") else None
    except ValueError:
        return None


def gtin(value):
    return sku_key(value) if re.fullmatch(r"(?:\d{8}|\d{12,14})", value or "") else None


def listing_id(row):
    if row.get("recordUrl") and row["basis"] == "Asking price":
        # Paths and variant query values can be case-sensitive. Ignore fragment navigation.
        url = urlsplit(row["recordUrl"])
        return urlunsplit((url.scheme.lower(), url.netloc.lower(), url.path, url.query, ""))
    return key(row["locator"])


def comparable_identity(row):
    barcode=gtin(row.get("gtin_or_mpn"))
    if barcode:
        return ("gtin",barcode)
    manufacturer=key(row.get("manufacturer") or row.get("brand"))
    model=key(row.get("model") or row.get("gtin_or_mpn"))
    if manufacturer and model:
        return ("manufacturer model", manufacturer, model)
    # A model-bearing variant can support a comparison. A retailer-local SKU alone
    # and a generic product name shared by multiple sellers cannot identify a common item.
    title=key(row["variant"])
    if re.search(r"(?<!\w)(?:[a-z]+-?\d+[a-z0-9-]*|model\s+[\w-]*\d[\w-]*)(?!\w)",title,re.I) and len(title.split())>1:
        return ("model in title", manufacturer, model, title)
    return None


def identifier_reply(payload, previous):
    """Resolve merchant-local codes only within the listing or supplied export that owns them."""
    match = re.fullmatch(r"(?:analy[sz]e\s+|look up\s+)?(ASIN|SKU|MPN|UPC|EAN|GTIN)(?:\s*[:#]\s*|\s+)([A-Z0-9][A-Z0-9._-]{1,39})",payload.get("query","").strip(),re.I)
    if not match:
        return None
    kind, code = match[1].upper(), match[2]
    stamp=now()
    if kind in ("UPC","EAN","GTIN"):
        if gtin(code):
            from conversation import product_look
            return product_look(payload,previous,{"name":kind+" "+code,"kind":"user-named","gtin":code})
        return result(payload,kind+" lookup","This barcode failed the GTIN length or check-digit validation. Check the digits on the package.",[],stamp,
                      "Verify the printed barcode before comparing offers.")
    comparison=(previous or {}).get("offerComparison") or {}
    target = "gtin_or_mpn" if kind=="MPN" else "product_id"
    matches=[r for r in comparison.get("records",[]) if key(r.get(target))==key(code) and
             (kind!="ASIN" or key(r.get("platform"))=="amazon")]
    if matches:
        report=result(payload,kind+" "+code,f"{len(matches)} supplied record(s) match {kind} {code}. The table retains each seller’s variant and terms.",[],
                      stamp,"Check the seller, product variant and terms of the chosen record.")
        report["offerComparison"]=summarize(matches,payload["direction"],as_of=stamp)
        report["productCandidates"]=[{"name":n,"kind":"user-provided offer"} for n in dict.fromkeys(r["variant"] for r in matches)]
        return report
    if kind=="ASIN" and re.fullmatch(r"[A-Z0-9]{10}",code.upper()):
        text="Amazon identifies this catalog item by ASIN "+code.upper()+". A dated listing or authorized seller record can establish its variant and price."
        report=result(payload,kind+" "+code,text,[],stamp,"Check the exact Amazon listing and seller.")
        report["sources"]=[{"title":"Amazon US catalog listing · "+code.upper(),"url":"https://www.amazon.com/dp/"+code.upper(),"evidenceRole":"guidance"}]
        return report
    text=(f"The available records do not identify {kind} {code}. A "+("manufacturer and model" if kind=="MPN" else "seller listing or authorized catalog record")+" would establish the product.")
    return result(payload,kind+" lookup",text,[],stamp,text)


def imported_record(raw, line, stamp):
    from evidence_prices import product_url
    basis = BASES.get(key(raw.get("price_basis")))
    fields = {"Supplier quote": "wholesale_price", "Asking price": "asking_price", "Completed sale": "completed_sale_price"}
    if basis is None:
        raise ValueError("choose supplier quote, asking price or completed sale for price_basis")
    amount = number(raw.get(fields[basis]))
    currency = raw.get("pricing_currency", "").upper()
    pack = whole(raw.get("pack_quantity"))
    if amount is None or amount <= 0 or not pack or currency not in ("USD", "CNY", "EUR", "GBP", "HKD", "JPY", "CAD", "AUD"):
        raise ValueError("the price for the stated basis, currency or positive pack quantity is missing or invalid")
    for field in ("variant", "platform", "source_locator", "seller_or_manufacturer", "marketplace_country"):
        if not raw.get(field):
            raise ValueError("missing "+field)
    captured = raw.get("capture_time", "")
    day = iso_day(captured)
    if not day and "T" in captured:
        from source_quality import instant
        timestamp = instant(captured)
        if timestamp and instant(stamp) and timestamp <= instant(stamp):
            day = timestamp.date()
    if not day or day > date.fromisoformat(stamp[:10]):
        raise ValueError("capture_time must identify a valid observation in the past or today")
    observed = day
    event = (raw.get("sale_date") or raw.get("observation_date")) if basis=="Completed sale" else (
        raw.get("quote_date") or raw.get("observation_date"))
    if basis == "Completed sale" and not event:
        raise ValueError("a completed sale requires the transaction's sale_date or observation_date")
    if event:
        observed = iso_day(event)
        if not observed or observed > day:
            raise ValueError("the transaction or observation date must be valid and on or before capture_time")
    market = MARKETS.get(key(raw["marketplace_country"]), raw["marketplace_country"].upper())
    authority = raw.get("permission_scope", "")
    if key(authority) not in {"authorized export", "own quote", "authorized capture", "own seller record"}:
        raise ValueError("permission_scope must identify an authorized export, own quote, authorized capture or own seller record")
    identifier = raw.get("gtin_or_mpn", "")
    if identifier.isdigit() and len(identifier) in (8, 12, 13, 14) and not gtin(identifier):
        raise ValueError("the supplied GTIN check digit is invalid; use product_id for a merchant SKU")
    url = raw.get("exact_listing_url", "")
    if url and not product_url(url):
        raise ValueError("exact_listing_url must identify a specific HTTP(S) record")
    today = date.fromisoformat(stamp[:10])
    for field in ("effective_start", "effective_end", "quote_validity"):
        if raw.get(field) and not iso_day(raw[field]):
            raise ValueError(field+" needs a date in YYYY-MM-DD format")
    start = iso_day(raw.get("effective_start"))
    ends = [iso_day(raw[f]) for f in ("effective_end", "quote_validity") if raw.get(f)]
    end = min(ends, default=None)
    if start and end and start > end:
        raise ValueError("effective dates are reversed")
    current = (not start or start <= today) and (not end or today <= end)
    current = current and (bool(end) if basis == "Supplier quote" else (today-observed).days <= 7)
    if basis != "Completed sale" and key(raw.get("availability")) in ("out of stock","out-of-stock","sold out","discontinued","unavailable"):
        current = False
    moq = whole(raw.get("moq"))
    if raw.get("moq") and not moq:
        raise ValueError("moq must be a positive number of individual units")
    record = {k: raw[k] for k in OPTIONAL_FIELDS if raw.get(k)}
    record.update(platform=raw["platform"], seller=raw["seller_or_manufacturer"], variant=raw["variant"],
                  country=market, pack=pack, amount=str(amount), currency=currency, basis=basis, moq=moq,
                  unitPrice=money(amount/pack, currency), recordUrl=url, locator=raw["source_locator"],
                  observed=observed.isoformat(), captured=captured, checked=stamp, status="user-provided", current=current, line=line)
    # A full-pack price only supports a minimum purchase rounded to whole offered packs.
    if moq and basis == "Supplier quote" and current:
        from research import tier_covers
        packs = (moq+pack-1)//pack
        if tier_covers(record.get("bulk_tier"), packs*pack):
            record["goodsAtMoq"] = money(amount*packs, currency)
            record["moqOrderUnits"] = packs*pack
    return record


def comparison_groups(records, destination):
    positions = {id(row):i for i,row in enumerate(records)}
    # Keep the underlying captures, but only the most recent observation of a listing
    # in a comparable segment contributes to its current range or median.
    grouped_listings = defaultdict(dict)
    for row in records:
        if row["basis"] == "Supplier quote" or row["country"] != destination or not row.get("pack"):
            continue
        # Unspecified tax, delivery, variant condition or coupon terms do not prove equal terms.
        terms = tuple(key(row.get(k)) for k in ("condition", "tax_inclusion", "coupon_and_membership", "buyer_shipping"))
        if any(not t or UNRESOLVED_TERM.search(t) for t in terms):
            continue
        identity = comparable_identity(row)
        if not identity:
            continue
        group = (key(row["variant"]), identity, row["country"], row["currency"], row["basis"], row["pack"], terms,
                 tuple(key(row.get(k)) for k in ("material", "weight", "dimensions", "color", "capacity", "shipping_to_zip_or_city")))
        if row["basis"] == "Asking price":
            offers = grouped_listings[group]
            ref = (key(row["platform"]), key(row["seller"]), listing_id(row))
            prior = offers.get(ref)
            if prior is None or row["observed"] > prior["observed"] or (
                    row["observed"] == prior["observed"] and (row.get("disputed") or not row["current"])):
                offers[ref] = row
        elif row["current"] and not row.get("disputed"):
            # A transaction locator represents one observation even if imported repeatedly.
            sales = grouped_listings[group]
            ref = (key(row["platform"]), key(row["seller"]), listing_id(row))
            sales.setdefault(ref, row)
    stats = []
    for observations in grouped_listings.values():
        members = [row for row in observations.values() if row["current"] and not row.get("disputed")]
        if not members:
            continue
        first = members[0]
        values = [Decimal(r["amount"])/r["pack"] for r in members]
        currency = first["currency"]
        stats.append({k: first[k] for k in ("variant", "country", "currency", "basis", "pack")} |
                     {"terms": {k:first.get(k) for k in ("buyer_shipping","shipping_to_zip_or_city","condition","tax_inclusion","coupon_and_membership") if first.get(k)},
                      "count": len(values), "low": money(min(values), currency), "median": money(median(values), currency),
                      "high": money(max(values), currency), "locators": [r["locator"] for r in members],
                      "recordIndexes": [positions[id(r)] for r in members],
                      "start": min(r["observed"] for r in members), "end": max(r["observed"] for r in members)})
    return stats


def summarize(records, direction, issues=(), as_of=None):
    unique = []
    seen = set()
    versions = defaultdict(list)
    today = iso_day((as_of or now())[:10])
    for original in records:
        row = dict(original)
        observed = iso_day(row.get("observed"))
        end = min((row[k] for k in ("quote_validity","effective_end") if row.get(k)), default=None)
        if (not observed or observed > today or end and end < today.isoformat() or
                row["basis"] != "Supplier quote" and (today-observed).days > 7):
            row["current"] = False
            row.pop("goodsAtMoq", None)
        ref = (listing_id(row), *(key(row.get(k)) for k in ("platform","seller","variant","observed","basis","pack","country",
               "currency","condition","bulk_tier","incoterm","named_place","coupon_and_membership","tax_inclusion",
               "buyer_shipping","shipping_to_zip_or_city","effective_start","effective_end","quote_validity","moq")))
        signature = (ref, tuple(sorted((k, str(v)) for k,v in row.items() if k not in ("line", "checked","locator"))))
        if signature in seen:
            continue
        seen.add(signature)
        versions[ref].append(row)
        unique.append(row)
    problems = list(issues)
    if any(row["basis"]!="Supplier quote" and row["current"] and not comparable_identity(row) for row in unique):
        problems.append("Some offers lack a shared product identifier or a model-specific variant. Their original prices remain visible individually.")
    for group in versions.values():
        if len({Decimal(row["amount"]) for row in group}) > 1:
            for row in group:
                row["disputed"] = True
                row.pop("goodsAtMoq", None)
            problems.append("Conflicting records for "+group[0]["locator"]+". Check the original terms and variant.")
    return {"records": unique, "groups": comparison_groups(unique, "CN" if direction == "US_CN" else "US"),
            "issues": problems}


def from_message(payload):
    query = payload.get("query", "")
    if not isinstance(query,str) or not any(term in query.casefold() for term in ("price_basis","source_locator","wholesale_price","seller_or_manufacturer")):
        return None
    lines = query.splitlines()
    for index, line in enumerate(lines):
        delim = "\t" if "\t" in line else ","
        header = [key(cell).lstrip("\ufeff") for cell in next(csv.reader([line], delimiter=delim))]
        if BASE_FIELDS <= set(header) or len(OFFER_HEADERS.intersection(header)) >= 3:
            break
    else:
        return None
    stamp = now()
    records, issues = [], []
    reader = csv.DictReader(io.StringIO("\n".join(lines[index+1:])), fieldnames=header, delimiter=delim, strict=True)
    try:
        if not BASE_FIELDS <= set(header):
            raise ValueError("Missing offer columns: "+", ".join(sorted(BASE_FIELDS-set(header)))+".")
        if len(set(header)) != len(header):
            raise ValueError("Column names must be unique.")
        for n, raw in enumerate(reader, 1):
            if n > 60:
                issues.append("Only the first 60 offers were read.")
                break
            try:
                if None in raw:
                    raise ValueError("unexpected extra columns")
                clean = {k: str(v or "").strip() for k,v in raw.items()}
                records.append(imported_record(clean, n, stamp))
            except ValueError as error:
                issues.append(f"Offer {n}: {error}.")
    except (csv.Error, ValueError) as error:
        issues.append(str(error))
    comparison = summarize(records, payload["direction"], issues, stamp)
    count = len(comparison["records"])
    answer = (f"Read {count} distinct offer record{'s' if count != 1 else ''}. "
              "The table shows the original price, price per item and documented order terms." if count else
              "No usable offers were found in the supplied table.")
    if comparison["issues"]:
        answer += " "+comparison["issues"][0]
    report = result(payload, "Supplier and marketplace comparison", answer, [], stamp,
                    "Confirm the selected offer, delivery to the destination and entry charges before committing funds.")
    report["offerComparison"] = comparison
    variants = list(dict.fromkeys(record["variant"] for record in comparison["records"]))
    report["productCandidates"] = [{"name":name, "kind":"user-provided offer"} for name in variants]
    if lines and SELECT_QUOTE.fullmatch(lines[0].strip()) and count:
        return select_quote({**payload,"query":lines[0].strip()},report)
    return report


def quote_refresh_query(records, selected, quantity):
    """Replay the attached export through the private parser when a saved report has no chat context."""
    def encode(rows, position):
        exported=[]
        for row in rows:
            item={k:row[k] for k in OPTIONAL_FIELDS if row.get(k)}
            basis=row["basis"]
            price_field={"Supplier quote":"wholesale_price", "Completed sale":"completed_sale_price","Asking price":"asking_price"}[basis]
            item.update(platform=row["platform"], seller_or_manufacturer=row["seller"], marketplace_country=row["country"],
                        variant=row["variant"], pricing_currency=row["currency"], price_basis=basis, pack_quantity=row["pack"],
                        source_locator=row["locator"], exact_listing_url=row["recordUrl"], capture_time=row["captured"],
                        moq=row.get("moq") or "", **{price_field:row["amount"]})
            exported.append(item)
        stream=io.StringIO()
        writer=csv.DictWriter(stream, sorted(set().union(*(r.keys() for r in exported))), lineterminator="\n")
        writer.writeheader()
        writer.writerows(exported)
        order=f" for {quantity} units" if quantity else ""
        return f"Use supplier offer {position+1}{order}\n"+stream.getvalue()
    query=encode(records, selected)
    return query if len(query)<=16000 else encode([records[selected]],0)


def select_quote(payload, previous):
    """Move only an explicitly selected, applicable written quote into order economics."""
    if not previous or previous.get("direction") != payload["direction"]:
        return None
    comparison = previous.get("offerComparison") or {}
    records = comparison.get("records") or []
    match = SELECT_QUOTE.fullmatch(payload.get("query","").strip())
    if not match or not records:
        return None
    stamp = now()
    index = int(match[1])-1
    qty = whole((match[2] or "1").replace(",", ""))
    row = records[index] if 0<=index<len(records) else {}
    from research import tier_covers
    expected_market = "CN" if payload["direction"] == "CN_US" else "US"
    ends = [row[k] for k in ("quote_validity","effective_end") if row.get(k)]
    reason = None
    if row.get("basis") != "Supplier quote":
        reason = "Select a numbered supplier quote from the table to model acquisition cost."
    elif row.get("disputed") or not row.get("current") or not ends or min(ends)<stamp[:10] or (row.get("effective_start") or "")>stamp[:10]:
        reason = "The supplier quote has conflicting terms or lacks validity for today."
    elif row["country"] != expected_market or row["currency"] not in ("USD","CNY"):
        reason = "The supplier market or currency falls outside this route’s supported cost model."
    elif not qty or not row["moq"] or qty<row["moq"] or qty % row["pack"] or not tier_covers(row.get("bulk_tier"),qty):
        reason = f"The order must cover the stated MOQ ({row.get('moq') or 'unpublished'} units), whole packs of {row['pack']} and the quoted quantity tier."
    if reason:
        report = result(payload,"Supplier quote selection",reason,[],stamp,reason)
        report["offerComparison"] = comparison
        if qty and row.get("basis")=="Supplier quote" and all(r.get("captured") for r in records):
            report["offerRefreshQuery"] = quote_refresh_query(records,index,qty if match[2] else None)
        return report
    from product_investment import estimate
    from conversation import estimate_state
    product = {"name":row["variant"],"kind":"user-provided offer"}
    state = estimate_state(payload,None,product)
    unit = Decimal(row["amount"])/row["pack"]
    formula = f"{row['currency']} {row['amount']} per pack ÷ {row['pack']} units, from {row['seller']}."
    record = {"label":"Supplier unit price","value":str(unit),"status":"user-provided","source":row["recordUrl"] or row["locator"],
              "recordLocator":row["locator"],"checkedAt":stamp,"observationDate":row["observed"],"expiry":min(ends),
              "variant":row["variant"],"country":row["country"],"currency":row["currency"],"unit":"per item","packMultiple":row["pack"],
              "shippingTerms":" ".join(filter(None,[row.get("incoterm"),row.get("named_place")])),
              "conditions":formula,"excerpt":formula}
    state["fields"]={"quantity":{"amount":str(qty),"currency":"units","text":str(qty),"assumed":match[2] is None},
                     "unitPrice":{"amount":str(unit),"currency":row["currency"],"text":formula,"quoteDate":row.get("quote_date") or "",
                                  "validUntil":min(ends),"moq":str(row["moq"]),"priceTier":row.get("bulk_tier",""),
                                  "packMultiple":row["pack"],"record":record}}
    report = estimate(payload,state,product,None,stamp,False)
    report["offerComparison"] = comparison
    report["offerRefreshQuery"] = quote_refresh_query(records,index,qty if match[2] else None)
    goods = money(Decimal(row["amount"])*(qty//row["pack"]),row["currency"])
    report["answer"] = f"Offer {index+1} from {row['seller']} covers {qty} units for {row['currency']} {goods} in quoted goods.\n\n"+report["answer"]
    # An unselected shipping leg or Incoterm never supplies a numerical freight charge.
    return report


def attach_live_comparison(report, as_of):
    if "offerComparison" in report or not report.get("investmentContext"):
        return
    from investment_checks import market_offer
    direction = report.get("direction")
    country, currency, markets = ("CN", "CNY", {"CN", "CHINA", "MAINLAND CHINA"}) if direction == "US_CN" else (
        "US", "USD", {"US", "USA", "UNITED STATES"})
    source_rows = [r for group in report.get("sections", []) for r in group.get("items", [])]
    records = []
    for row in source_rows:
        if row.get("priceRole") in ("county-catalog-price", "merchant-comparable-ask"):
            continue
        if (row.get("actionablePrice") is False or (row.get("quality") or {}).get("status") in
                ("expired","future","stale","historical","unverified")):
            continue
        match = market_offer(row, source_rows, currency, markets, as_of)
        if not match:
            continue
        _, observed, checked, amount, _, _, _ = match
        pack = whole(str(row.get("packQuantity") or row.get("packSize") or ""))
        records.append({"variant": row["variant"], "amount": str(amount), "pack": pack,
                        "unitPrice": money(amount/pack, currency) if pack else None, "currency": currency, "basis": "Asking price",
                        "platform": row.get("sourceName") or row["recordUrl"].split("/")[2],
                        "seller": row.get("seller") or "", "country": country, "recordUrl": row["recordUrl"],
                        "locator": row["recordLocator"], "status":"sourced", "current":True, "observed":observed.date().isoformat(),
                        "checked": checked.isoformat(), "condition":row.get("condition"), "tax_inclusion":row.get("taxTreatment"),
                        "coupon_and_membership":row.get("couponConditions"), "buyer_shipping":row.get("buyerShipping")})
    if records:
        report["offerComparison"] = summarize(records, direction, as_of=as_of.date().isoformat())

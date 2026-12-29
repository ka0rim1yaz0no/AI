"""Research workbench. Reuse the app's evidence, market adapters and arithmetic."""
import hashlib
import http.client
import json
import math
import os
import re
import threading
import time
import zlib
from collections import OrderedDict
from datetime import date, datetime, timezone
from urllib.parse import urlsplit

import conversation
import manufacturer_releases
import openai_provider
import product_investment
import research
import tradelane_openai as ai
from aliexpress_capture import CAPTURE_MARKER, capture_product_matches, current_capture_date, parse_capture, same_destination, without_capture
from aliexpress_offers import ITEM_PATH, item_url as aliexpress_item_url, lookup as aliexpress_lookup
from automatic_economics import is_exact_single_piece_goods
from competitor_analysis import attach_competitor_analysis
from delivery_scope import US_QUOTE_DESTINATION, named_delivery_prompt, portland_applies, requested_delivery
from evidence import annotate_report
from import_decision import current_delivery, scope_matches, supported_figure, unique
from site_products import boundary
from sources import SourceError, now
from trend_roundup import cn_date


enabled = ai.enabled
CACHE = OrderedDict()
CACHE_LOCK = threading.Lock()
CACHE_BYTES = 12 * 1024**2
CACHE_SECONDS = 3 * 3600
DELIVERY_RETRY_SECONDS = 5 * 60
HEADINGS = ai.HEADINGS
EXCLUDED = {"unverified", "date-unknown", "future", "expired", "directory"}
PRICE = {"marketplace-completed-sale", "municipal-completed-sale", "open-prices-receipt",
         "merchant-retail-ask", "us-source-retail-ask", "china-seller-ask", "china-wholesale-listing", "county-retail-ask",
         "merchant-checkout-delivered-price", "alternate-domestic-delivered-price"}
DEMAND = {"documented-completed-sales", "county-reported-sold-units", "municipal-sold-lots", "merchant-reported-sold-units"}
LANDED = ("completed-resale-projected-net", "merchant-delivered-landed-cost", "benchmark-one-unit-net",
          "benchmark-landed-cost-ceiling", "published-cost-resale-floor", "merchant-price-and-international-delivery",
          "exact-international-freight", "seller-prepaid-import-charges", "published-cost-subtotal",
          "buycn-freight-estimate", "us-beer-excise", "us-distilled-spirits-excise")
NAME_QUERY = re.compile(r"^(?:compare|find|give|how|what|which|why|can|is|are|do|does|show|sell|buy|"
                        r"analyse|analyze|check|estimate|tell|newest|best|latest|trending|use|and|yes|"
                        r"calculate|recommend|shipping|tax|margin|profit|freight|duty|try|my|its|their|"
                        r"would|could|should|will|any|where|when|who|list|more|update|research)\b", re.I)
PORTLAND_SHORTHAND = re.compile(r"(\b(?:to|into|in)\s+)Portland(\s+(?:so|and|with|including|for|before)\b|(?=\s*(?:[.?!;]|$)))", re.I)
DELIVERY_FOLLOWUP = re.compile(r"\b(?:ship(?:ping)?|freight|landed|duty(?:[- ]paid)?|import tax)\b", re.I)
RECHECK_DELIVERY = re.compile(r"\b(?:recheck|refresh|verify again|actual delivery|actual duty[- ]paid)\b", re.I)
ALIEXPRESS_SCOPE = re.compile(r"\s+(?:on|from|at|via)\s+AliExpress\b",re.I)
ALIEXPRESS_RECHECK = conversation.ALIEXPRESS_RECHECK
ALIEXPRESS_ONLY = re.compile(r"\b(?:Ali[ -]?Express(?:\s+|-)only|only\s+(?:(?:on|from|use|check|search)\s+)?Ali[ -]?Express)\b", re.I)
ALIEXPRESS_LOOKUP = re.compile(r"^(?:please\s+)?(?:only\s+)?(?:check|search|look on|recheck|try)\s+AliExpress(?:\s+(?:only|first))?\s+for\s+", re.I)
ALIEXPRESS_FIRST = re.compile(r"\bAliExpress\s+first\b", re.I)
OTHER_SELLERS = re.compile(r"\b(?:(?:other|alternative) (?:(?:free|live|verified) )*(?:sites|sellers|stores|marketplaces|sources)|competitors?|eBay|Amazon|Shopify|OpenELAB|Walmart|Made-in-China)\b", re.I)
ALIEXPRESS_PRICE_LEAD = re.compile(r"^(?:(?:please|can you)\s+)*(?:find|check|search(?: for)?|show|give|compare|what(?:'s| is))\s+"
                                  r"(?:me\s+)?(?:the\s+)?(?:(?:lowest|cheapest|best|current)\s+)?(?:(?:price|offer|deal)s?\s+(?:for|of|on)\s+)?",re.I)


class Cancelled(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def cache_get(key):
    with CACHE_LOCK:
        current = time.monotonic()
        for stale in [k for k, (until, _) in CACHE.items() if until <= current]:
            del CACHE[stale]
        entry = CACHE.get(key)
        if entry:
            CACHE.move_to_end(key)
    if entry:
        report = json.loads(zlib.decompress(entry[1]))
        report["cached"] = True
        return report


def cache_put(key, result):
    data = zlib.compress(json.dumps(result, ensure_ascii=False).encode(), level=1)
    if len(data) > 750_000:
        return
    # Earlier quote expiries or changes to the trading day end reuse sooner.
    now_dt = datetime.now(timezone.utc)
    ttl = CACHE_SECONDS
    if result.get("retryableDelivery"):
        ttl = min(ttl, DELIVERY_RETRY_SECONDS)
    started = boundary(result["checkedAt"]) or now_dt
    for group in result["report"].get("sections", []):
        for row in group.get("items", []):
            for when in (row.get("validUntil"),row.get("validThrough"),row.get("priceValidUntil"),row.get("expiresAt"),row.get("quoteExpiresAt"),
                         (row.get("quality") or {}).get("validUntil")):
                end = boundary(when,end=True) if when else None
                if end and started <= end <= now_dt:
                    return
                if end and end > now_dt:
                    ttl = min(ttl, (end - now_dt).total_seconds())
    with CACHE_LOCK:
        CACHE[key] = (time.monotonic() + ttl, data)
        CACHE.move_to_end(key)
        while len(CACHE) > 80 or sum(len(item[1]) for item in CACHE.values()) > CACHE_BYTES:
            CACHE.popitem(last=False)


def figures(report):
    return [row for group in report.get("sections", []) for row in group.get("items", []) if isinstance(row, dict)]


def day(raw):
    try:
        return date.fromisoformat(str(raw)[:10])
    except ValueError:
        return None


def citation(row, as_of):
    evidence = row.get("evidence") or {}
    url = row.get("recordUrl") or evidence.get("recordUrl")
    if not ai.safe_url(url) or not (row.get("recordLocator") or evidence.get("recordLocator")):
        return None
    policy = row.get("evidenceKind") == "applied-shipping-policy" or (
        row.get("publicationDate") and row.get("observationDateBasis") == "Publisher’s last update to these shipping terms")
    dates = (("publicationDate","published"),) if policy and row.get("publicationDate") else ()
    for field, label in (*dates,("periodEnd","period end"),("observationDate","observed"),("releaseDate","released"),
                         ("publicationDate","published"),("effectiveDate","effective"),("checkedAt","checked")):
        raw_date = row.get(field) or evidence.get(field)
        dt = cn_date(raw_date) if row.get("chartTiming") or row.get("unit") == "chart rank" else day(raw_date)
        if dt and dt <= as_of:
            title = str(row.get("sourceName") or evidence.get("publisher") or urlsplit(url).hostname)
            if policy and (review := day(row.get("checkedAt"))) and review <= as_of:
                title += " · checked " + review.isoformat()
            return {"url":url, "title":title,
                    "date":dt.isoformat(),"dateKind":label,"old":(as_of - dt).days > 90}
        if dt:
            return None
    return None


def row_citations(row, as_of):
    refs = []
    # Calculations link their actual operands, including freight and sale records from different publishers.
    for entry in [row, *(row.get("calculationInputs") or [])]:
        if isinstance(entry, dict) and (ref := citation(entry, as_of)) and ref not in refs:
            refs.append(ref)
    return refs


def row_paragraph(row, today):
    comparison = (row.get("comparisonOnly") or row.get("comparableExample")) and row.get("status")=="sourced" and row.get("priceRole") in PRICE
    if not supported_figure(row,allow_comparison=bool(comparison)):
        return None
    refs = row_citations(row, today)
    if not refs or row.get("status") not in {"sourced", "calculated", "estimated"}:
        return None
    if (row.get("quality") or {}).get("status") in EXCLUDED:
        return None
    value, label = row.get("value"), row.get("label")
    if value is None or not label:
        return None
    variant = str(row.get("variant") or "")
    qualifier = "Estimate under the published assumptions. " if row.get("conditional") or row.get("status") == "estimated" else ""
    if comparison:
        qualifier = "Comparison only. " + qualifier
    scope = str(row.get("conditions") or row.get("formula") or "")
    subject = f" ({variant})" if variant and variant != str(value) else ""
    return {"text":f"{qualifier}{label}{subject}: {value}." + (" " + scope if scope else ""), "citations":refs}


def source_checks(report, today):
    dossier = report.get("productEvidence") or (report.get("investmentContext") or {}).get("dossier") or {}
    charts = report.get("trendRoundup") or {}
    unavailable_charts = charts.get("unavailable") or []
    qualified_charts = {r.get("id","").split("--position-",1)[0] for r in charts.get("records",[])
                        if isinstance(r,dict) and r.get("id")}
    collections = [dossier.get("attempts"), report.get("costSourceChecks"), report.get("priceSourceChecks"),
                   (report.get("categoryShortlist") or {}).get("sourceAttempts"),
                   (report.get("launchResearch") or {}).get("attempts"),
                   (report.get("websiteScan") or {}).get("skipped")]
    results, seen = [], set()
    attempts = [r for group in collections if isinstance(group,list) for r in group if isinstance(r,dict)]
    for board in unavailable_charts:
        if not isinstance(board,dict) or board.get("id") in qualified_charts:
            continue
        scope = " · ".join(filter(None,(", ".join(board.get("marketplaces") or []),board.get("category"))))
        attempts.append({**board,"scope":scope,"status":board.get("status") or "chart not returned",
                         "reason":board.get("reason") or board.get("detail") or
                         "This lookup returned no fresh chart record"+(f" for {scope}." if scope else ".")})
    for row in attempts:
        reason = str(row.get("reason") or row.get("detail") or row.get("message") or "")
        status = row.get("status") or row.get("outcome") or row.get("kind")
        http = str(row.get("httpStatus") or "")
        if http in {"404","410"} or re.search(r"\b(404|410)\b", reason):
            status = "not found"
        elif http == "429" or re.search(r"\b429\b",reason):
            status = "rate limited"
        elif http in {"401","403"} or re.search(r"\b(401|403|captcha|paywall|login)\b", reason, re.I):
            status = "blocked"
        elif http.isdigit() and 500 <= int(http) <= 599:
            status = "publisher error"
        if http and http not in reason:
            reason = (f"HTTP {http}. " + reason).strip()
        if status in {"sourced","ok","opened","verified","checked","matched"}:
            continue
        url = row.get("url") if ai.safe_url(row.get("url")) else None
        title = str(row.get("sourceName") or row.get("title") or row.get("platform") or row.get("publisher")
                    or (urlsplit(url).hostname if url else None) or "Source check")
        key = (title, url, status, row.get("scope"))
        if key not in seen:
            results.append({"title":title,"sourceName":title,"url":url,"status":status or "outcome unrecorded",
                            "reason":reason or "The source check supplied no further detail.",
                            "checkedAt":row.get("checkedAt") or report.get("checkedAt")})
            seen.add(key)
    for row in figures(report):
        if (ref := citation(row,today)) and ref["old"] and (key := (ref["url"],ref["date"])) not in seen:
            results.append({"title":ref["title"],"sourceName":ref["title"],"url":ref["url"],"status":"old",
                            "reason":f"{ref['dateKind'].capitalize()} {ref['date']}. More than 90 days old.",
                            "checkedAt":row.get("checkedAt") or report.get("checkedAt")})
            seen.add(key)
    return results[:100]


def current_policy_operand(row, total, checked):
    """Only the live merchant's binding to this offer can carry older standing terms into its current total."""
    from delivered_offers import DELIVERED, FREIGHT, PREPAID, current_offer, fresh, same_publisher
    return (checked and total.get("priceRole")==DELIVERED and current_offer(total,checked)
            and row.get("evidenceKind")=="applied-shipping-policy" and row.get("priceRole") in {FREIGHT,PREPAID}
            and row.get("publicationDate")==row.get("observationDate") and day(row.get("publicationDate"))
            and day(row.get("checkedAt"))==day(total.get("checkedAt"))
            and row.get("status")=="sourced" and row.get("expiresAt") and fresh(row,checked)
            and same_publisher(row.get("recordUrl"),total.get("recordUrl"))
            and row.get("offerRecordUrl")==total.get("recordUrl") and row.get("offerRecordLocator")==total.get("recordLocator")
            and all(total.get(k) and row.get(k)==total[k] for k in ("seller","variantId","variant","route","postalCode","quantity")))


def seed_inputs(report):
    inputs, bindings = report.get("economicInputs") or {}, report.get("inputSources") or {}
    result = {"name":report.get("title"), "quantity":inputs.get("quantity") or 1,"sources":[]}
    today = day(report.get("checkedAt")) or datetime.now(timezone.utc).date()
    as_of = boundary(report.get("checkedAt"))
    def put(key, amount, record, explanation):
        try:
            amount = float(amount)
        except (TypeError, ValueError, OverflowError):
            return
        if not math.isfinite(amount) or amount < 0:
            return
        refs = []
        for operand in [record, *(record.get("calculationInputs") or [])]:
            if not isinstance(operand,dict) or not (ref := citation(operand,today)):
                if key=="landedTotal":
                    return
                continue
            if ref["old"] and not (key=="landedTotal" and current_policy_operand(operand,record,as_of)):
                return
            if key=="landedTotal" and operand.get("evidenceKind")=="applied-shipping-policy" and not current_policy_operand(operand,record,as_of):
                return
            ref={**ref,"checked":str(operand.get("checkedAt") or record.get("checkedAt") or report.get("checkedAt") or "")[:10]}
            if ref not in refs:
                refs.append(ref)
        if not refs and record.get("status") != "user-provided":
            return
        result[key] = amount
        for ref in refs or [{"date":today.isoformat(),"url":None}]:
            result["sources"].append({"field":key,"label":explanation,"url":ref["url"],"date":ref["date"],
                                      "dateKind":ref.get("dateKind"),"checked":ref.get("checked",today.isoformat())})
    for field, dest in (("unitPrice","unitPrice"),("sellingPrice","sellingPrice"),("freight","freight"),
                        ("insurance","insurance"),("sellingFee","marketplaceRate"),("dutyRate","dutyRate"),
                        ("entryChargeTotal","importChargeTotal")):
        binding = bindings.get(field) or {}
        if field not in inputs or not binding:
            continue
        if field not in ("sellingFee","dutyRate") and (binding.get("currency") or inputs.get("supplierCurrency","USD")) != "USD":
            continue
        put(dest,inputs[field],binding,binding.get("label") or field)
    state = report.get("investmentContext") or {}
    rows, checked, route = figures(report), boundary(report.get("checkedAt")), report.get("direction")
    selected, candidates = state.get("selected"), state.get("candidates") or []
    if (result["quantity"] != 1 or not checked or route not in ("CN_US","US_CN")
            or type(selected) is not int or not 0 <= selected < len(candidates)
            or state.get("quoteBlocker") or state.get("shipmentChargeBlocks")
            or any(c.get("material") for c in report.get("evidenceConflicts", []))):
        return result
    product = candidates[selected]
    if product.get("kind") == "photo category":
        return result
    if not state.get("fields") or set(state["fields"]) <= {"budget","quantity","target"}:
        if route == "CN_US" and (goods := unique(row for row in rows if is_exact_single_piece_goods(row, checked)
                                                 and scope_matches(row,product))):
            put("unitPrice",goods.get("amount"),goods,goods["label"])
        def name_key(text):
            return re.sub(r"[^\w]+","",str(text or "").casefold())
        applicable = (r for r in rows if not r.get("matchedSubject") or
                      name_key(product.get("name")) in {name_key(r["matchedSubject"]),name_key(r.get("variant"))})
        delivered = current_delivery(applicable,"merchant-delivered-landed-cost",route,product,checked)
        if delivered and delivered.get("currency") == "USD":
            put("landedTotal",delivered.get("amount"),delivered,delivered["label"] + " · published estimate for the cited destination")
            if "landedTotal" in result and delivered.get("matchedSubject") and delivered.get("variant"):
                result["name"]=delivered["variant"]
            from resale_economics import eligible_sale, observed_sale_time
            market = "US" if route == "CN_US" else "CN"
            matching = [r for r in rows if eligible_sale(r,delivered,market,checked) and
                        not any(ref["old"] for ref in row_citations(r,today))]
            if matching:
                sale = max(matching,key=lambda r:observed_sale_time(r,checked))
                put("sellingPrice",sale["amount"],sale,"Historical completed sale of this variant and condition · resale assumption")
        transfer_resale(report,product,delivered,checked,result,put)
    return result


def transfer_resale(report, product, landed, checked, result, put):
    """Transfer one transaction and its own modeled costs, including a named edition of a broad product."""
    from marketplace_fee_sources import MANA_POOL, PANGO_BOOKS, mana_pool_single_shipping, pango_buyer_paid_postage
    from resale_economics import (ALTERNATE_PROCEEDS, BENCHMARK_FEE, BENCHMARK_NET, BENCHMARK_POSTAGE,
                                  eligible_sale, observed_sale_time, same_catalog_item)
    if report["direction"] != "CN_US":
        return
    rows = figures(report)
    sales = [r for r in rows if r.get("priceRole") == "marketplace-completed-sale" and r.get("status") == "sourced"
             and r.get("saleState") == "completed" and r.get("saleMarketType") == "consumer-resale"
             and r.get("currency") == "USD" and r.get("priceBasis") == "item-only"
             and ((r.get("country") == "US" and r.get("transactionId")) or
                  (r.get("marketplace") == MANA_POOL and r.get("evidenceMode") == "publisher-api"
                   and r.get("marketplaceVariantId") and r.get("soldAt") and r.get("recordLocator")))
             and r.get("quantity") == 1 and r.get("packQuantity") == 1 and r.get("condition")
             and r.get("variant") and observed_sale_time(r,checked)
             and scope_matches(r,product) and row_citations(r,checked.date())]
    if landed:
        sales = [r for r in sales if eligible_sale(r,landed,"US",checked) or
                 (r.get("marketplace") == MANA_POOL and r.get("condition") == landed.get("condition") and
                  same_catalog_item(r,landed))]
    if not sales:
        return
    for section in report.get("sections",[]):
        group = section.get("items",[])
        basis = next((r for r in group if r.get("priceRole") in (ALTERNATE_PROCEEDS,BENCHMARK_NET)
                      and r.get("marketBasis") == "completed sale" and r.get("marketplace") in (MANA_POOL,PANGO_BOOKS)),None)
        if not basis:
            continue
        matched = [s for s in sales if all(s.get(k) == basis.get(k) for k in
                   ("recordUrl","recordLocator","marketplace","variant","observationDate"))]
        if len(matched) != 1:
            continue
        sale = matched[0]
        scenario = f"{sale['variant']}, {sale['condition']} · {basis['marketplaceName']} · historical sale scenario"
        if sale["marketplace"] == MANA_POOL and not sale.get("country"):
            scenario += " · US/Canada venue; the actual buyer country is unpublished. Models a US resale."
        put("sellingPrice",sale["amount"],sale,scenario)
        if "sellingPrice" not in result:
            return
        result["name"] = f"{sale['variant']} ({sale['condition']})"
        for role, field in ((BENCHMARK_FEE,"totalSellingFee"),(BENCHMARK_POSTAGE,"sellerShipping")):
            for r in group:
                if (r.get("priceRole") == role and r.get("variant") == sale["variant"] and r.get("marketplace") == sale["marketplace"]
                        and r.get("status") == "calculated" and r.get("currency") == "USD"):
                    # Date of the actual record remains attached even when a longer-lived
                    # fee policy was originally published over 90 days ago.
                    operand = next((c for c in r.get("calculationInputs",[]) if
                                    c.get("recordUrl") == r.get("recordUrl") and c.get("recordLocator") == r.get("recordLocator")), {})
                    # The scenario row also carries the resale observation date.
                    # A fee/postage schedule has its own checked/effective dates.
                    proof = {**r, "calculationInputs":[], "observationDate":None, **operand}
                    put(field,r.get("amount"),proof,f"{r['label']} · published schedule at this resale price")
                    break
        if sale["marketplace"] == MANA_POOL:
            shipping = mana_pool_single_shipping(checked,sale["amount"])
            if shipping:
                put("buyerShipping",shipping["amount"],shipping,"Buyer shipping credited to seller for this one-card sale")
        else:
            shipping = pango_buyer_paid_postage(checked)
            if shipping:
                put("buyerShipping",0,shipping,"Buyer-paid label remitted to PangoBooks; seller receives no shipping credit")
        return
    # Without a calculated scenario only transfer a sale when all candidates agree
    # on the physical edition/pack/condition and currency. Never splice its fees to an unrelated trade.
    variants = {(s["variant"],s["condition"],s.get("bundleKey"),s.get("gtin"),s.get("marketplace")) for s in sales}
    if len(variants) == 1 and "sellingPrice" not in result:
        sale = max(sales,key=lambda r:observed_sale_time(r,checked))
        put("sellingPrice",sale["amount"],sale,"Historical completed sale for this variant and condition · resale assumption")
        if "sellingPrice" in result:
            result["name"] = f"{sale['variant']} ({sale['condition']})"


def current_product(previous):
    context = (previous or {}).get("investmentContext") or {}
    products, selected = context.get("candidates") or [], context.get("selected")
    return products[selected] if type(selected) is int and 0 <= selected < len(products) else None


def aliexpress_only_report(payload, previous, *, photo_product=None):
    query = payload["query"].strip()
    has_capture = bool(CAPTURE_MARKER.search(query))
    prompt = without_capture(query).removesuffix("Pasted page text").strip()
    destination_match = US_QUOTE_DESTINATION.search(prompt) if payload["direction"] == "CN_US" else None
    destination = requested_delivery(prompt)
    if destination_match:
        destination = requested_delivery("Destination: " + destination_match["place"])
        prompt = (prompt[:destination_match.start()] + prompt[destination_match.end():]).strip()
    if destination and payload["direction"] == "CN_US" and portland_applies(destination):
        destination = "Portland, OR 97201"
    only = ALIEXPRESS_ONLY.search(prompt)
    past_ali = (previous or {}).get("sourceScope") == "aliexpress-only"
    capture_followup = has_capture and past_ali and re.fullmatch(r"(?:analyze this product listing[.!?]?)?",prompt,re.I)
    if not only and (has_capture and not capture_followup or OTHER_SELLERS.search(prompt)):
        return None
    sourcing = conversation.sourcing_plan(prompt) if only or past_ali else None
    same_scope = (past_ali and sourcing == {"query":""} and not conversation.SOURCE_LAST.search(prompt.rstrip(".?! "))
                  and not conversation.SOURCE_FIRST.match(prompt))
    exact = next((link for raw in research.URL.findall(prompt) if (link := aliexpress_item_url(raw.rstrip(".,)")))),None)
    recheck = ALIEXPRESS_RECHECK.fullmatch(prompt)
    lookup = ALIEXPRESS_LOOKUP.match(prompt)
    scope = ALIEXPRESS_SCOPE.search(prompt)
    preferred_recheck = recheck and previous and not past_ali and (previous.get("productEvidence") or {}).get("aliexpress")
    bare_listing = exact and research.URL.fullmatch(prompt)
    if not (only or same_scope or bare_listing or (recheck and not preferred_recheck) or capture_followup):
        return None
    prior_product = current_product(previous)
    past_sourcing = ((previous or {}).get("productEvidence") or {}).get("aliexpress") or {}
    past_links = tuple(row["recordUrl"] for row in past_sourcing.get("candidates", []) if aliexpress_item_url(row.get("recordUrl")))
    if photo_product:
        product = photo_product
    elif exact:
        name = prior_product["name"] if prior_product and exact in past_links else "AliExpress item " + ITEM_PATH.fullmatch(urlsplit(exact).path)[1]
        product = {"name":name,"kind":"user-supplied listing link","productUrl":exact}
    elif recheck or capture_followup or sourcing == {"query":""}:
        product = prior_product
    elif sourcing == {}:
        product = None
    else:
        text = (prompt[lookup.end():] if lookup else prompt[:scope.start()] if scope else ALIEXPRESS_ONLY.sub("", prompt)).strip(" ,:;.-")
        text = re.sub(r"^(?:for|use)\s+", "", text, flags=re.I)
        name = (conversation.market_price_subject(prompt) or conversation.named_command_subject(text)
                or conversation.catalog_subject(ALIEXPRESS_PRICE_LEAD.sub("",text)))
        if not name or re.fullmatch(r"(?:it|this|that)(?: (?:product|item|model))?|(?:on|from|use|check|test|search|recheck)",name,re.I):
            product = prior_product
        else:
            product = {"name":name,"kind":"user-named"}
    same_product = product and prior_product and product["name"].casefold() == prior_product["name"].casefold()
    if same_product and not destination:
        destination = (previous.get("investmentContext") or {}).get("deliveryDestination")
    quantity_field = product_investment.field_matches(prompt).get("quantity",{})
    requested_quantity = quantity_field.get("amount")
    ambiguous_quantity = bool(quantity_field and requested_quantity is None or
                              re.search(r"\b\d+\s+(?:or|to)\s+\d+\s+(?:units?|pieces?|pcs|items?)\b",prompt,re.I))
    quantity = int(product_investment.decimal(requested_quantity)) if requested_quantity else None
    if same_product and quantity is None and not (previous.get("investmentContext") or {}).get("quantityAssumed",True):
        quantity = (previous.get("economicInputs") or {}).get("quantity")
    direction = payload["direction"]
    stamp = now()
    report = {"kind":"trade","title":product["name"] if product else "AliExpress source check",
              "query":query,"direction":direction,"checkedAt":stamp,"sourceScope":"aliexpress-only",
              "sections":[],"sources":[],
              "investmentContext":{"candidates":[product],"selected":0,"deliveryDestination":destination} if product else {}}
    capture = None
    if product and has_capture:
        order_text = f"Destination: {destination}" if destination else prompt
        if ambiguous_quantity:
            capture = {"records":[],"complete":False,"issues":["Use one order quantity to match checkout evidence."]}
        else:
            capture = parse_capture(query,product,direction,as_of=stamp,quantity=quantity,order_text=order_text)
    elif same_product and recheck:
        prior_capture = previous.get("aliexpressCapture") or {}
        if (prior_capture.get("complete") and prior_capture.get("postalCode") and
                capture_product_matches(product,prior_capture["variant"],prior_capture["recordUrl"]) and
                (quantity is None or quantity == prior_capture.get("quantity")) and
                same_destination(destination,prior_capture["destination"],prior_capture["postalCode"]) and
                current_capture_date(prior_capture.get("capturedAt"),boundary(stamp),prior_capture.get("country"))):
            capture = prior_capture
    if capture:
        report["aliexpressCapture"] = capture
        if capture["records"] and capture.get("quantity"):
            quantity = capture["quantity"]
    captured_link = capture["recordUrl"] if capture and capture["records"] else ""
    sourcing = aliexpress_lookup(product or "",direction,as_of=stamp,refresh=True,storefront_only=True,
                                 order_text=captured_link,prior_links=past_links if same_product else ())
    report["productEvidence"] = {"aliexpress":sourcing,"attempts":sourcing["attempts"]}
    report["economicInputs"] = {"quantity":None if ambiguous_quantity else quantity or 1}
    report["investmentContext"]["quantityUnconfirmed"] = ambiguous_quantity
    report["investmentContext"]["quantityAssumed"] = quantity is None
    return report


def all_in_total(parts, currency):
    """Reconcile independently sourced components, including purchase tax and duty."""
    from competitor_analysis import TAX_LABEL
    from site_products import amount_key

    amounts = {}
    for part in parts:
        label = part.get("label", "")
        value = str(part.get("value", ""))
        amount = amount_key(value[len(currency)+1:].replace(",", "")) if value.startswith(currency + " ") else None
        if re.search(r"\b(?:dut(?:y|ies)|customs|import tax)\b", label, re.I):
            slot = "duty"
            if re.fullmatch(r"Included(?: in the item price| by seller| under eBay shipping policy)?", value, re.I):
                amount = 0
        elif TAX_LABEL.search(label):
            slot = "tax"
            if re.fullmatch(r"No general sales tax", value, re.I):
                amount = 0
        elif re.search(r"\b(?:shipping|freight|delivery)\b", label, re.I):
            slot = "freight"
        elif re.search(r"\b(?:price|merchandise|goods)\b", label, re.I):
            slot = "goods"
        elif re.search(r"\bfee(?:s)?\b", label, re.I):
            slot = "fees"
        elif amount is None:
            continue
        else:
            return None
        if slot in amounts or amount is None or amount < 0:
            return None
        amounts[slot] = amount
    if {"goods", "freight", "duty", "tax"} <= amounts.keys() and amounts["goods"] > 0:
        return sum(amounts.values())
    return None


def rank_delivered_matches(offers):
    """Rank comparable quotes within an exact package and keep distinct variants separate."""
    from collections import defaultdict
    from competitor_analysis import IN_STOCK, condition_of, key, pack_of, rank_rows, shared_identity, variant_key
    from product_variants import VARIANT_FIELDS, same_variant_details
    from site_products import amount_key

    groups = defaultdict(list)
    for offer in offers:
        condition, pack = condition_of(offer.get("condition")), pack_of(offer.get("packQuantity"))
        if not condition or not pack or key(offer.get("availabilityStatus")) not in IN_STOCK:
            continue
        scope = (offer["currency"], variant_key(offer), key(condition), pack, key(offer.get("bundleKey")),
                 key(offer.get("couponConditions")), tuple(key(str(offer.get(field) or "")) for field in VARIANT_FIELDS))
        groups[scope].append(offer)
    for group in groups.values():
        first = group[0]
        if not shared_identity(group) or not all(same_variant_details(
            first, row, require_sizing=not (first.get("gtin") and row.get("gtin"))) for row in group):
            continue
        best, _, count = rank_rows(group, lambda item: amount_key(item["amount"]), "deliveredPriceRank")
        for offer in group:
            if offer.get("deliveredPriceRank"):
                offer.update(comparableSellerCount=count, tiedForLowest=not best and offer["deliveredPriceRank"] == 1)
    return sorted(offers, key=lambda offer: offer.get("deliveredPriceRank", float("inf")))


def sourcing_comparison(report):
    """Compare verifiable delivered records at the same order scope."""
    from delivered_offers import DELIVERED, ROUTES, cash
    from delivery_scope import PORTLAND_ZIP, normalized_place, portland_applies, requested_delivery
    from evidence_prices import acceptable_model
    from open_prices import sku_key
    from product_variants import VARIANT_FIELDS
    from site_products import amount_key

    sourcing = (report.get("productEvidence") or {}).get("aliexpress")
    product = current_product(report)
    checked = boundary(report.get("checkedAt"))
    route = report.get("direction")
    if not (sourcing and product and checked and route in ROUTES):
        return None
    quantity = (report.get("economicInputs") or {}).get("quantity")
    state = report.get("investmentContext") or {}
    place = state.get("deliveryDestination") or requested_delivery(report.get("query"))
    target = ROUTES[route][1]
    postal = PORTLAND_ZIP if target == "US" and portland_applies(place) else ""
    if not postal and place:
        digits = 5 if target == "US" else 6
        postcodes = set(re.findall(rf"(?<!\d)\d{{{digits}}}(?!\d)", place))
        if len(postcodes) == 1:
            postal = next(iter(postcodes))
    destination = "Portland, OR 97201" if target == "US" and postal == PORTLAND_ZIP and portland_applies(place) else place or target
    result = {"destination": destination, "quantity": quantity,
              "offers": [], "requestedProduct": product["name"]}
    if not postal or quantity != 1 or product.get("kind") in {"photo category", "photo candidate"}:
        return result
    name = product["name"]
    found = {}
    for row in figures(report):
        variant = row.get("variant")
        if (row.get("postalCode") != postal or row.get("shipsFromCountry") != ROUTES[route][0]
                or not variant or not (row.get("seller") or row.get("sourceName"))
                or not current_delivery((row,), DELIVERED, route, product, checked)):
            continue
        if normalized_place(row.get("matchedSubject")) != normalized_place(name) and not acceptable_model(
                name, variant, published_brand=row.get("brand") or "", published_codes=[row.get("mpn") or ""]):
            continue
        components = row["calculationInputs"]
        if not all(part.get("status") == "sourced" and ai.safe_url(part.get("recordUrl")) and part.get("recordLocator")
                   for part in components):
            continue
        if all_in_total(components,row["currency"]) != amount_key(row["amount"]):
            continue
        seller = row.get("seller") or row["sourceName"]
        key = seller.casefold(), row["recordUrl"], row.get("variantId") or variant, row["currency"]
        found.setdefault(key, {})[row["value"]] = {"seller":seller,"variant":variant,"value":row["value"],
                  "amount":row["amount"],"currency":row["currency"],"checkedAt":row["checkedAt"],
                  "recordUrl":row["recordUrl"],"recordLocator":row["recordLocator"],"components":components,
                  "postalCode":row["postalCode"],"conditions":row.get("conditions"),"condition":row.get("condition"),
                  "gtin":sku_key(str(row.get("gtin") or "")),"mpn":row.get("mpn"),"brand":row.get("brand"),
                  "packQuantity":row.get("packQuantity"),"bundleKey":row.get("bundleKey"),
                  "availabilityStatus":row.get("availabilityStatus") or row.get("offerAvailability"),
                  "couponConditions":row.get("couponConditions"),"conditional":row.get("conditional") is True,
                  **{field: row[field] for field in VARIANT_FIELDS if row.get(field)}}
    offers = [next(iter(prices.values())) for prices in found.values() if len(prices) == 1]
    result["offers"] = rank_delivered_matches(offers)[:6]
    capture = report.get("aliexpressCapture") or {}
    if not capture.get("complete") or capture.get("postalCode") != postal or capture.get("quantity") != quantity:
        return result
    result["checkout"] = {"seller":capture["seller"],"variant":capture["variant"],"recordUrl":capture["recordUrl"],
                          "value":cash(capture["currency"],amount_key(capture["orderTotal"])),"components":capture["records"]}
    for offer in result["offers"]:
        barcode_matches = bool(offer["gtin"] and offer["gtin"] == capture.get("gtin"))
        model_matches = all(normalized_place(offer[key]) == normalized_place(capture.get(key)) != "" for key in ("brand", "mpn"))
        conflicting_barcode = offer["gtin"] and capture.get("gtin") and not barcode_matches
        if ((barcode_matches or model_matches) and not conflicting_barcode
                and normalized_place(offer["variant"]) == normalized_place(capture["variant"])
                and normalized_place(offer["condition"]) == normalized_place(capture["condition"]) != ""
                and offer["packQuantity"] == capture["packQuantity"] and offer["currency"] == capture["currency"]):
            difference = amount_key(capture["orderTotal"]) - amount_key(offer["amount"])
            offer["checkoutDifference"] = cash(offer["currency"],abs(difference))
            offer["checkoutRelation"] = "higher" if difference > 0 else "lower" if difference < 0 else "equal"
    return result


def attach_sourcing_comparison(report):
    attach_competitor_analysis(report)
    if comparison := sourcing_comparison(report):
        report["sourcingComparison"] = comparison


def merchant_leads(report, product):
    from completed_sale_records import exact_match
    from reviewed_offer_records import REVIEWED
    # An expired record can still point to its original product page. This
    # step reads only its identity and URL. Today's stock, price and terms are fetched anew.
    candidates = [r.get("recordUrl") for r in REVIEWED if exact_match(product,r,match_code=not r.get("bundleKey"))]
    candidates += [product.get("productUrl"),product.get("recordUrl")]
    candidates.extend(row.get("recordUrl") for row in figures(report)
                      if row.get("priceRole") in {"merchant-retail-ask", "ebay-browse-observation"} and scope_matches(row,product))
    return tuple(dict.fromkeys(url for url in candidates if ai.safe_url(url)))


def openelab_lead(urls):
    parsed = (urlsplit(url) for url in urls)
    matches = {url.geturl() for url in parsed if url.scheme == "https" and url.netloc == "openelab.com"
               and re.fullmatch(r"/products/[a-z0-9-]{1,180}/?", url.path)}
    return next(iter(matches)) if len(matches) == 1 else ""


def supplement_delivery(report):
    """Try a permitted merchant for a missing exact shipment. Keep every checkout scope intact."""
    from automatic_economics import add_published_costs
    from delivered_offers import DELIVERED
    from delivery_scope import PORTLAND_ZIP, allows_portland, portland_applies
    from resale_economics import add_completed_resale, add_public_resale_scenario
    from tradelane_ebay import duty_paid_lookup
    from tradelane_shipping import complete_portland_ddp, openelab_lookup
    state = report.get("investmentContext") or {}
    product = current_product(report)
    checked = boundary(report.get("checkedAt"))
    quantity = (report.get("economicInputs") or {}).get("quantity")
    if (not product or not checked or quantity != 1 or report["direction"] != "CN_US"
            or product.get("kind") in {"photo category","photo candidate"} or state.get("quoteBlocker")
            or state.get("shipmentChargeBlocks") or set(state.get("fields",{})) - {"budget","quantity","target"}
            or not allows_portland(report.get("query")) or not portland_applies(state.get("deliveryDestination"))
            or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"}):
        return
    rows = figures(report)
    urls = merchant_leads(report, product)
    scope = {"quantity":quantity, "postal_code":PORTLAND_ZIP}
    supplements, replaced = [], set()
    for row in rows:
        if row.get("priceRole") != DELIVERED or row.get("postalCode"):
            continue
        completion = complete_portland_ddp(row,product,report["direction"],as_of=report["checkedAt"],**scope)
        if completion["rows"]:
            replaced.add(id(row))
        if completion["rows"] or completion["attempts"]:
            supplements.append(completion)
    delivered_rows = [row for row in rows if row.get("postalCode") == PORTLAND_ZIP and
                      current_delivery((row,),DELIVERED,report["direction"],product,checked)]
    if not any(row.get("seller") == "OpenELAB" for row in delivered_rows):
        supplements.append(openelab_lookup(product["name"],report["direction"],product_url=openelab_lead(urls),**scope))
    if not any(urlsplit(row["recordUrl"]).netloc in {"ebay.com","www.ebay.com"} for row in delivered_rows):
        supplements.append(duty_paid_lookup(product,report["direction"],product_urls=urls,anchors=rows,**scope))
    attempts = [attempt for supplement in supplements for attempt in supplement["attempts"]]
    report.setdefault("costSourceChecks",[]).extend(attempts)
    records = [row for supplement in supplements for row in supplement["rows"]]
    if attempts and not delivered_rows and not any(r.get("priceRole") == DELIVERED for r in records):
        report["retryableDelivery"] = any(r.get("status") in {"blocked","unavailable","rate limited","timed out","publisher error"}
                                          for r in attempts)
    if not records:
        return
    if replaced:
        for section in report["sections"]:
            if "items" in section:
                section["items"] = [row for row in section["items"] if id(row) not in replaced]
    report["sections"].append({"title":"China supplier delivery to Portland, Oregon","items":records})
    for row in records:
        if ai.safe_url(row.get("recordUrl")) and all(s.get("url") != row["recordUrl"] for s in report["sources"]):
            report["sources"].append({"url":row["recordUrl"],"title":row["sourceName"],"recordLocator":row["recordLocator"],
                                      "checkedAt":row["checkedAt"],"evidenceRole":"record"})
    if not any(r.get("priceRole") == DELIVERED for r in records):
        return
    # Rebuild financial scenarios from the new acquisition evidence and existing independently checked sale/fee facts.
    report["sections"] = [s for s in report["sections"] if s["title"] not in {
        "Delivered purchase and resale threshold","Automatic import scenario","Completed resale and order economics",
        "Published delivered offer and resale scenario","Minimum resale price after selling fees"} and not (
        s["title"].startswith("One-unit ") and s["title"].endswith(" resale scenario"))]
    add_published_costs(report)
    add_completed_resale(report)
    if not any(row.get("priceRole") == "china-wholesale-listing" for row in rows):
        add_public_resale_scenario(report)


def local_report(payload, previous, photo_hint, external_photo):
    query = payload["query"].strip()
    if payload["direction"] == "CN_US":
        query = PORTLAND_SHORTHAND.sub(lambda m:m[1]+"Portland, OR 97201"+(";" + m[2] if m[2] else ""),query)
        payload = {**payload,"query":query}
    budget = payload.get("budget")
    budget_line = f"\nBudget: USD {budget:g}" if isinstance(budget,(float,int)) and not isinstance(budget,bool) and math.isfinite(budget) and budget > 0 else ""
    scenario = {**payload,"query":query+budget_line} if budget_line else payload
    if payload.get("image"):
        if not external_photo and (form:=conversation.photo_specification_report(scenario)):
            return form
        if external_photo:
            if photo_hint:
                photo = {"name":photo_hint, "mark":"", "modelLabel":"", "candidates":[], "question":""}
                return conversation.product_look({**scenario,"image":None}, None, product_investment.photo_category(photo))
            return {"kind":"general","title":"Product photo","answer":"","checkedAt":now(),"sources":[],"warnings":[
                "The photo did not establish a product identity. A close-up of the model label can narrow the search."]}
        # One local identification, followed by category-appropriate free market research.
        if doc := conversation.practice_response(payload):
            return doc
        warnings = []
        try:
            photo = research.inspect_product_image(payload["image"],question=query)
        except (SourceError, ValueError) as exc:
            if not product_investment.photo_caption(query):
                return {"kind":"general","title":"Product photo","answer":"","checkedAt":now(),"sources":[],"suppressDiscovery":True,
                        "warnings":[str(exc),"The photo did not establish the model. A close-up of its label would narrow the search."]}
            warnings.append(str(exc))
            photo = {"name":"","candidates":[]}
        photo = product_investment.prepare_photo(photo, query)
        state = conversation.estimate_state(scenario,None)
        state.update(photoIdentification=photo,choices=[{"name":name,"kind":"photo candidate"} for name in photo.get("candidates",[])])
        result = product_investment.photo_reply(scenario,state,{},photo,conversation.marketplace.chinese(query))
        result.setdefault("warnings",[]).extend(warnings)
        return result
    if manufacturer_releases.is_request(query):
        if launch := research.launch_report(payload,previous):
            return launch
    if plan:=conversation.product_plan_reply(payload,previous,budget_line=budget_line,include_bare=True):
        return plan
    if market := conversation.market_price_reply(payload, previous, budget_line=budget_line):
        return market
    from product_prices import price_subject
    if name := price_subject(query):
        return conversation.product_look(scenario, previous, {"name":name, "kind":"user-named"})
    subject_prompt, delivery = named_delivery_prompt(query,payload["direction"])
    if delivery and not requested_delivery(query):
        scenario = {**scenario,"query":scenario["query"] + "\nDestination: " + delivery}
    if "aliexpress" in query.casefold():
        lookup = ALIEXPRESS_LOOKUP.match(subject_prompt)
        recheck = ALIEXPRESS_RECHECK.fullmatch(subject_prompt)
        if lookup:
            subject = subject_prompt[lookup.end():].strip(" .,:;")
            name = conversation.named_command_subject(subject) or conversation.catalog_subject(subject)
            if name:
                return conversation.product_look(scenario,previous,{"name":name,"kind":"user-named"})
        if (recheck or ALIEXPRESS_FIRST.search(subject_prompt) and OTHER_SELLERS.search(subject_prompt)) and (chosen := current_product(previous)):
            if not conversation.changed_product_subject(subject_prompt,previous):
                return conversation.product_look({**scenario,"_freshSources":True},previous,chosen)
        exact = next((link for raw in research.URL.findall(query) if (link := aliexpress_item_url(raw.rstrip(".,)")))),None)
        if exact or CAPTURE_MARKER.search(query):
            fields = research.split_fields(query)
            supplied_name = research.value(fields,"product","product name","name","商品名称","产品名称")
            prompt = without_capture(query).removesuffix("Pasted page text").strip()
            asked = (conversation.named_command_subject(prompt) or conversation.catalog_subject(prompt)) if CAPTURE_MARKER.search(query) else ""
            name = asked or conversation.catalog_subject(supplied_name or "") or (
                "AliExpress item " + ITEM_PATH.fullmatch(urlsplit(exact).path)[1] if exact else "")
            if name:
                product = {"name":name,"kind":"user-supplied listing link","productUrl":exact} if exact else {"name":name,"kind":"user-named"}
                return conversation.product_look({**scenario,"query":prompt or name},previous,product)
        if hint := ALIEXPRESS_SCOPE.search(subject_prompt):
            subject = subject_prompt[:hint.start()].strip()
            label = ALIEXPRESS_PRICE_LEAD.sub("",subject)
            if re.fullmatch(r"(?:it|this|that)(?: (?:product|item|model))?",label,re.I) and (chosen := current_product(previous)):
                return conversation.product_look(scenario,previous,chosen)
            name = conversation.named_command_subject(subject) or conversation.catalog_subject(label)
            if name:
                return conversation.product_look(scenario,previous,{"name":name,"kind":"user-named"})
    if subject_prompt != query and not NAME_QUERY.match(subject_prompt):
        if name := conversation.catalog_subject(subject_prompt):
            return conversation.product_look(scenario,previous,{"name":name,"kind":"user-named"})
    if research.URL.fullmatch(query):
        # A link by itself should open the original listing before any seller search.
        # The optional competitor intent would route a bare link to a cost-intake form.
        payload = {**payload,"_competitorRequested":False}
        scenario = {**scenario,"_competitorRequested":False}
    if research.URL.search(query):
        if linked := conversation.product_link_request(payload, previous):
            return linked
    if (previous and (prior_product := current_product(previous))
            and DELIVERY_FOLLOWUP.search(query) and product_investment.keeps_product_context(query)
            and not conversation.changed_product_subject(query,previous)):
        return conversation.product_look({**scenario,"_freshSources":bool(RECHECK_DELIVERY.search(query))},previous,prior_product)
    if (previous and previous.get("websiteScan") and (linked_product := current_product(previous))
            and re.search(r"\b(?:shipping|freight|landed|profit|duty|tax|margin|cost)\b",query,re.I)
            and (product_investment.keeps_product_context(query) or len(query.split()) <= 4 and NAME_QUERY.match(query))
            and not conversation.changed_product_subject(query,previous)):
        return conversation.product_look(scenario,previous,linked_product)
    if "\n" in query:
        fields = research.split_fields(query)
        name = research.value(fields,"product","product name","name","title","商品名称","产品名称")
        if not name:
            m = re.search(r'"name"\s*:\s*"([^"\n]{2,140})"',query)
            name = m[1] if m else query.splitlines()[0].strip()
        if name and len(name) <= 160 and not NAME_QUERY.match(name) and not name.startswith("<"):
            return conversation.product_look(scenario, None, {"name":name,"kind":"user-named"})
        return research.generate({**scenario,"_routed":True})
    literal_name = bool(re.fullmatch(r"[\w\s,+#'’./×()\-]{2,170}",query) and len(query.split()) <= 23 and
                        not re.search(r"\b(?:how|should|would|can you|please|sell with|shipping to|is this|is it)\b|请问|多少|怎么|如何|哪款",query,re.I))
    if (not previous or not product_investment.keeps_product_context(query)) and (conversation.bare_name(query) or literal_name) and not NAME_QUERY.match(query):
        return conversation.product_look(scenario,None,{"name":query,"kind":"user-named"})
    if re.fullmatch(r"(?:best (?:product )?trends|(?:what(?:'s| is) )?trending(?: products)?)[?.! ]*",query,re.I):
        geo = "China" if payload["direction"] == "CN_US" else "the US"
        return conversation.respond({**payload,"query":f"Which physical products are trending in {geo} across different categories?"},None)
    if budget_line and re.search(r"what (?:should|could|to|can)|suggest|recommend",query,re.I) and not re.search(r"\$|\bUSD\b",query,re.I):
        from category_shortlist import analyze as shortlist
        if options := shortlist({**payload,"query":f"{query.rstrip('?')} with a USD {budget:g} budget?"},previous):
            return options
    result = conversation.respond(payload,previous)
    if previous and (chosen := current_product(previous)) and result.get("kind") == "general" and NAME_QUERY.match(query):
        return conversation.product_look(scenario,previous,chosen)
    return result


def answer_sections(report, today):
    """Preserve a direct answer and any supporting guidance without a purchase verdict."""
    refs=[ref for record in report.get("sources",[]) if (ref:=citation(
        {**record, "recordUrl":record.get("recordUrl") or record.get("url"),
         "sourceName":record.get("sourceName") or record.get("title")},today))]
    paragraphs=[{"text":part.strip(),"citations":[]} for part in report["answer"].split("\n\n") if part.strip()]
    if paragraphs: paragraphs[-1]["citations"]=refs
    return [{"title":("分析结果" if conversation.marketplace.chinese(report.get("query","")) else "Analysis"),
             "text":report["answer"],"paragraphs":paragraphs,"citations":refs}]


def build_sections(report, extracts, today):
    if report.get("answer") and (report.get("analystMethod") or report.get("knowledgeRecords")
                                 or report.get("kind")=="general" and not any(report.get(key) for key in
                                    ("investmentContext","trendRoundup","websiteScan","marketplace","launchResearch","productEvidence"))):
        return None,answer_sections(report,today)
    if ((report.get("investmentContext") or {}).get("photoIdentification") or {}).get("conflictingCaption"):
        return None,[{"title":HEADINGS[0],"paragraphs":[{"text":report["answer"],"citations":[]}],
                      "text":report["answer"],"citations":[]}]
    rows = figures(report)
    decision = report.get("importDecision") or {}
    status = decision.get("status")
    unresolved = any(item.get("material") for item in report.get("evidenceConflicts",[]))
    # A modeled gain using an asking price or benchmark alone cannot justify a Go.
    firm_net = any(r.get("priceRole") == "completed-resale-projected-net" and row_paragraph(r,today)
                   and not any(c["old"] for c in row_citations(r,today)) for r in decision.get("figures",[]))
    verdict = ("Pending verification" if unresolved else
               "Go" if status == "modeled-profit" and firm_net else
               "Avoid" if status in ("modeled-loss","break-even","over-cost-limit") else
               "Pending verification" if (not status or status=="pending") and not decision.get("figures")
               and not any(r.get("status")=="calculated" and r.get("source")=="Scenario calculation" and supported_figure(r) for r in rows)
               else "Test small")
    paragraphs = {label:[] for label in HEADINGS}
    def add(label, text, refs=None):
        paragraphs[label].append({"text":text,"citations":refs or []})
    decision_sources = [c for row in decision.get("figures",[]) for c in row_citations(row,today)]
    headline=decision.get("headline") or "Confirm the exact variant, a delivered acquisition price and a destination sale before committing a budget."
    if decision.get("figures"):
        main=decision["figures"][-1]
        if main.get("value") and main.get("label") and (main.get("source")=="Scenario calculation" or row_paragraph(main,today)):
            headline=f"{headline.rstrip('.')}. {main['label']} · {main['value']}."
    if decision.get("nextStep") and status in ("pending","over-cost-limit"):
        headline+=" "+decision["nextStep"]
    add(HEADINGS[0], f"{verdict}. " + headline, decision_sources[:8])
    picks = product_investment.candidate_rows(report)
    shortlist = report.get("categoryShortlist") or {}
    if shortlist:
        for p in picks[:5]:
            if ref := citation(p,today):
                add(HEADINGS[1],f"{p['name']}. {p.get('reason') or 'Candidate from the cited product record.'}",[ref])
    for row in rows:
        if row.get("priceRole") in DEMAND or row.get("unit") == "chart rank" or row.get("releaseDate"):
            if len(paragraphs[HEADINGS[1]]) < 6 and (line := row_paragraph(row,today)):
                paragraphs[HEADINGS[1]].append(line)
    if not paragraphs[HEADINGS[1]]:
        if photo := (report.get("investmentContext") or {}).get("photoIdentification"):
            mark = photo.get("modelLabel")
            guesses = ", ".join(photo.get("candidates") or [])
            add(HEADINGS[1],f"Photo observation: {photo.get('name') or 'identity uncertain'}." +
                (f" Possible model text: {mark}." if mark else "") +
                (f" Candidate matches to confirm: {guesses}." if guesses else "") +
                " A visual similarity alone does not identify the sellable variant.")
        elif scope := report.get("launchResearch"):
            makers = ", ".join(str(m) for m in scope.get("manufacturers",[]))
            add(HEADINGS[1],f"No dated exact-model launch qualified in {scope.get('targetMarket','the selected market')} "
                f"for {scope.get('category','the selected category')} from {scope.get('from')} through {scope.get('to')}."+
                (f" Manufacturer coverage: {makers}." if makers else ""))
        elif chart := report.get("trendRoundup"):
            add(HEADINGS[1],chart.get("coverageNote") or "The checked charts did not establish a current product-level ranking for this market.")
        elif topic := (report.get("productOverview") or {}).get("name") or report.get("title"):
            add(HEADINGS[1],f"{topic}. The checked records do not establish a dated sales trend for this scope.")
    elif scope := report.get("launchResearch"):
        add(HEADINGS[1],f"Launch dates checked for {scope['targetMarket']} from {scope['from']} through {scope['to']}.")
    price_rows = sorted((r for r in rows if r.get("priceRole") in PRICE), key=lambda r:"completed" not in r["priceRole"])
    for row in price_rows:
        if len(paragraphs[HEADINGS[2]]) < 4 and (line := row_paragraph(row,today)):
            paragraphs[HEADINGS[2]].append(line)
    cost_rows = list(decision.get("figures",[])) + sorted((r for r in rows if r.get("priceRole") in LANDED),
                                                           key=lambda r:LANDED.index(r["priceRole"]))
    for row in cost_rows:
        line = row_paragraph(row,today)
        if line and line not in paragraphs[HEADINGS[3]] and len(paragraphs[HEADINGS[3]]) < 5:
            paragraphs[HEADINGS[3]].append(line)
    # Keep explicitly supplied quote inputs and their computed totals visible even when no publisher
    # link accompanies the pasted text. The original input and formula remain inspectable in the table.
    for group in report.get("sections",[]):
        for row in group.get("items",[]):
            if group.get("title") == "Quoted scenario inputs" and row.get("status") == "user-provided":
                section = HEADINGS[2] if "price" in row["label"].lower() or "cost per purchased" in row["label"].lower() else HEADINGS[3]
                add(section, f"{row['value']} (your supplied assumption, {report['checkedAt'][:10]}).")
            elif group.get("title") == "Scenario calculations" and row.get("status") == "calculated" and supported_figure(row):
                add(HEADINGS[3], f"{row['label']}: {row['value']}. From your supplied inputs, {report['checkedAt'][:10]}. "
                    + str(row.get("formula") or ""))
    comp = report.get("competitorAnalysis") or {}
    if comp.get("sellerCount"):
        refs = []
        for group in comp["currencyGroups"]:
            for offer in group["offers"]:
                for r in (offer.get("landedRecord") or {}, offer):
                    if (ref := citation(r,today)) and ref not in refs:
                        refs.append(ref)
        if refs:
            add(HEADINGS[4],comp["summary"],refs[:12])
    for item in extracts:
        ref = item["citation"]
        ref["old"] = bool(day(ref["date"]) and (today-day(ref["date"])).days > 90)
        add(item["heading"],"Publisher excerpt — " + item["text"],[ref])
    next_step = decision.get("nextStep") or (report.get("decision") or {}).get("next") or shortlist.get("guidance")
    step_sources = []
    if (ceiling := next((row for row in rows if row.get("priceRole") == "benchmark-landed-cost-ceiling"
                         and row.get("marketBasis") == "completed sale" and row_paragraph(row,today)),None)):
        if any(check.get("status") == "requires-approved-api" for check in report.get("costSourceChecks",[])):
            next_step = ("The verified sale establishes a maximum landed purchase price of "
                         f"{ceiling['value']} per unit before packaging, returns and overhead. "
                         "This lookup found no current duty-paid offer to ZIP 97201. eBay’s automated delivery check requires configured Browse access.")
            step_sources = row_citations(ceiling,today)
    add(HEADINGS[5],next_step or "Compare a matched destination sale with the same variant’s delivered import cost and seller fees.",step_sources)
    defaults = {HEADINGS[2]:"A dated selling price for a matching transaction is still needed. Use the calculator to test an explicitly assumed resale price.",
                HEADINGS[3]:"The records do not support a full shipment cost and net profit. The calculator identifies the missing inputs and models explicit assumptions.",
                HEADINGS[4]:"A delivered-price comparison needs independent sellers quoting the same pack, shipping address and tax treatment."}
    for label, description in defaults.items():
        if not paragraphs[label]:
            add(label,description)
    for heading in paragraphs:
        unique_items = []
        for item in paragraphs[heading]:
            if item not in unique_items:
                unique_items.append(item)
        paragraphs[heading] = unique_items
    return verdict,[{"title":heading,"paragraphs":items,"text":"\n\n".join(p["text"] for p in items),
                     "citations":[c for p in items for c in p["citations"]]} for heading,items in paragraphs.items()]


def analyze(payload, previous=None, *, phase=None, cancelled=None, cache_owner=None):
    from analyst_model import direct_analysis
    from trade_knowledge import knowledge_answer
    from tradelane_index import select_sources
    def checkpoint(label):
        if cancelled and cancelled():
            raise Cancelled("Research stopped.")
        if phase:
            phase(label)
    checkpoint("research")
    prior = (previous or {}).get("report") if (previous or {}).get("kind") == "tradelane" else None
    if prior and prior.get("direction") != payload["direction"]:
        prior = None
    if not payload.get("image"):
        direct=knowledge_answer(payload) or direct_analysis(payload,prior)
        if direct:
            today=day(direct["checkedAt"])
            return {"kind":"tradelane","title":direct["title"],"query":payload["query"],"direction":payload["direction"],
                    "checkedAt":direct["checkedAt"],"recommendation":None,"report":direct,
                    "sections":answer_sections(direct,today),"calculatorInputs":None,"sourceChecks":source_checks(direct,today),
                    "warnings":direct.get("warnings",[]),"modelProvider":"local-analysis","cached":False}
    # Identify the pictured product first. A generic "find this" must never
    # run a marketplace lookup against an unrelated item from an earlier turn.
    photo_only = payload.get("image") and ALIEXPRESS_ONLY.search(payload["query"])
    if photo_only:
        with openai_provider.request_scope({"allowExternalAi":False}):
            report = local_report({**payload,"allowExternalAi":False},None,"",False)
        report.setdefault("sourceScope","aliexpress-only")
        report.setdefault("direction",payload["direction"])
    else:
        report = aliexpress_only_report(payload, prior) if not payload.get("image") else None
    if report and report.get("sourceScope") == "aliexpress-only":
        checkpoint("research")
        sections = []
        if report.get("suppressDiscovery") and report.get("answer"):
            sections = [{"title":HEADINGS[0],"paragraphs":[{"text":report["answer"],"citations":[]}]}]
        return {"kind":"tradelane","title":report["title"],"query":payload["query"],"direction":report["direction"],
                "checkedAt":report["checkedAt"],"sourceScope":report["sourceScope"],"sections":sections,"report":report,
                "calculatorInputs":None,"sourceChecks":source_checks(report,day(report["checkedAt"])),
                "warnings":report.get("warnings",[]),"modelProvider":"free-sources","cached":False}
    wants_ai = enabled() and payload.get("allowExternalAi") is True
    clock = datetime.now(timezone.utc)
    # Market-day results expire at local midnight in China and the US.
    key = (cache_owner, digest([payload["query"],payload["direction"],payload.get("budget"),payload.get("image"),
                               prior, payload.get("messages"), wants_ai, clock.date().isoformat(),
                               manufacturer_releases.local_day("China",clock).isoformat(),
                               manufacturer_releases.local_day("USA",clock).isoformat()]))
    refreshing = bool(ALIEXPRESS_RECHECK.fullmatch(payload["query"].strip()))
    if cache_owner and not refreshing and (hit := cache_get(key)):
        return hit
    subject = (current_product(prior) or {}).get("name", "")
    directory = select_sources((subject + " " + payload["query"]).strip(),payload["direction"], limit=15)[:15]
    extracts, warnings, extra_checks, leads, photo, answered = [], [], [], [], "", False
    if wants_ai:
        checkpoint("generating")
        try:
            reply = ai.ask(payload,subject,directory)
            photo, leads = ai.annotated_lines(reply)
            answered = True
        except (SourceError, OSError, http.client.HTTPException, ValueError) as exc:
            warnings.append(str(exc)[:240] if isinstance(exc,SourceError) else "OpenAI could not finish. Free public sources were checked.")
    checkpoint("research")
    # Disable the old general-chat external provider explicitly, even if the host enables it elsewhere.
    with openai_provider.request_scope({"allowExternalAi":False}):
        report = local_report({**payload,"allowExternalAi":False,"_tradelaneLiveRecords":True,"_competitorRequested":True},
                              prior,photo,answered and bool(payload.get("image")))
    checkpoint("research")
    report = report or {"kind":"general","title":"Product research","warnings":["The product identity is unresolved."]}
    report.setdefault("checkedAt",now())
    report.setdefault("direction",payload["direction"])
    report.setdefault("sources",[])
    report.setdefault("sections",[])
    if CAPTURE_MARKER.search(payload["query"]) and (product := current_product(report)):
        state = report.get("investmentContext") or {}
        quantity = None if state.get("quantityAssumed") else (report.get("economicInputs") or {}).get("quantity")
        if capture := parse_capture(payload["query"],product,report["direction"],as_of=report["checkedAt"],
                                    quantity=quantity,order_text=report.get("query","")):
            report["aliexpressCapture"] = capture
    from tradelane_pages import enrich
    enrich(report,payload)
    launch_scope = report.get("launchResearch")
    for heading, quote, url in (() if launch_scope else leads):
        checkpoint("research")
        try:
            candidate = current_product(report) or {}
            extracts.append(ai.check_extract(heading,quote,url,product=candidate.get("name","")))
        except (SourceError, ValueError, OSError) as exc:
            extra_checks.append({"title":urlsplit(url).hostname,"url":url,"status":"unconfirmed",
                                 "reason":str(exc)[:240],"checkedAt":now()})
    if report.get("kind") != "general":
        supplement_delivery(report)
        annotate_report(report,as_of=boundary(report["checkedAt"]) if launch_scope else None)
        attach_sourcing_comparison(report)
        product_investment.apply_import_decision(report)
    if launch_scope:
        today = manufacturer_releases.local_day(launch_scope["targetMarket"],report["checkedAt"],launch_scope.get("timezone"))
    else:
        today = (cn_date(report["checkedAt"]) if report.get("trendRoundup") else day(report["checkedAt"])) or clock.date()
    verdict, sections = build_sections(report,extracts,today)
    result = {"kind":"tradelane","title":report["title"],"direction":payload["direction"],"query":payload["query"],
              "checkedAt":report["checkedAt"],"recommendation":verdict,"sections":sections,"report":report,
              "calculatorInputs":seed_inputs(report),"sourceChecks":extra_checks + source_checks(report,today),
              "warnings":[*warnings,*report.get("warnings",[])],"modelProvider":"openai" if answered else "free-sources",
              "cached":False, "retryableDelivery":report.get("retryableDelivery",False)}
    checkpoint("research")
    if cache_owner and not warnings:
        cache_put(key,result)
    return result

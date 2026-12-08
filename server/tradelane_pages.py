"""Project the requested listing and explicitly dated chart evidence into TradeLane."""
from concurrent.futures import wait
from datetime import timedelta
from decimal import Decimal, InvalidOperation
import re
import time
from urllib.parse import unquote, urldefrag, urlsplit

import conversation
import trend_roundup as trends
from site_analysis import current_view, display_terms
from site_crawl import path_kind
from site_products import boundary


def same_page(left, right):
    if not left or not right:
        return False
    def key(url):
        parts = urlsplit(urldefrag(url)[0])
        return parts.scheme, parts.netloc.casefold(), parts.path.rstrip("/"), parts.query
    return key(left) == key(right)


def exact_product(scan, sections):
    seed = scan.get("seedUrl")
    page = next((p for p in scan["pages"] if same_page(p["url"], seed)), None)
    if not page or page["kind"] in {"home", "collection", "policy", "about"}:
        return None
    found = []
    for product in scan["products"]:
        if not any(same_page(url,seed) for url in product.get("pageUrls", [])):
            continue
        rows = next((s["items"] for s in sections if s.get("productId") == product["id"]), [])
        rows = [r for r in rows if same_page(r.get("recordUrl"),seed)]
        identity_urls = [r.get("value") for r in rows if r.get("field") == "canonicalUrl" or r.get("label") == "Declared product URL"]
        if product.get("productUrl"): identity_urls.append(product["productUrl"])
        address = urlsplit(seed)
        sku_matches = (not identity_urls and not address.query and path_kind(seed) == "product" and product.get("sku")
                       and unquote(address.path.rstrip("/").rsplit("/",1)[-1]) == product["sku"]
                       and any(r.get("field") == "sku" and r.get("value") == product["sku"] for r in rows))
        if not sku_matches and not any(same_page(u,seed) for u in identity_urls):
            continue
        if product.get("productUrl") and not same_page(product["productUrl"],seed):
            continue
        names = [r for r in rows if r.get("field") == "name" and r.get("recordLocator")]
        if names and product.get("name"):
            found.append((product, page, names[0]))
    return found[0] if len(found) == 1 else None


def direct_listing(report, payload):
    scan = report.get("websiteScan") or {}
    if not scan.get("pages") or scan.get("rankOnly"):
        return
    main = exact_product(scan, report["sections"])
    if not main:
        return
    product, page, name_row = main
    name = product["name"]
    candidate = {"name":name, "kind":"user-supplied listing link", "productUrl":page["url"],
                 "recordLocator":name_row["recordLocator"]}
    if product.get("sku"): candidate["sku"] = product["sku"]
    report["title"] = name
    report["investmentContext"] = conversation.estimate_state(payload, None, candidate)
    report["productOverview"] = {"name":name, "url":page["url"]}
    page_time, report_time = boundary(page.get("checkedAt")), boundary(report.get("checkedAt"))
    if (page.get("publicOfferPriceGated") or not page_time or not report_time
            or not timedelta(0) <= report_time - page_time <= timedelta(hours=24)):
        return
    amounts = {}
    for offer in product.get("offers", []):
        if not same_page(offer.get("recordUrl"),page["url"]) or not offer.get("recordLocator"):
            continue
        current = current_view(offer, boundary(report["checkedAt"]))
        if (offer.get("priceConflict") or offer.get("conditionalPrice") or offer.get("quantity") not in (None,"",1,"1")
                or current.get("validityStatus") in {"expired","future","conflicting-or-invalid"}
                or current.get("availabilityStatus") == "reported-unavailable"
                or offer.get("lowPrice") is not None or offer.get("highPrice") is not None
                or offer.get("type") == "AggregateOffer" or not re.fullmatch(r"[A-Z]{3}",offer.get("currency") or "")):
            continue
        try:
            price = Decimal(str(offer.get("price")))
        except (ValueError,InvalidOperation):
            continue
        if price.is_finite() and 0 < price <= Decimal("1e12"):
            amounts.setdefault((price,offer["currency"]),offer)
    if len(amounts) != 1:
        return
    (price,currency), offer = next(iter(amounts.items()))
    amount = format(price.quantize(Decimal(".01")) if price == price.quantize(Decimal(".01")) else price.normalize(),"f")
    checked = page["checkedAt"]
    report["sections"].insert(0,{"title":"Direct product listing","items":[{
        "label":"Listed asking price","value":f"{currency} {amount}","currency":currency,"amount":str(price),
        "priceRole":"merchant-retail-ask","status":"sourced","variant":name,"recordUrl":page["url"],
        "sourceName":urlsplit(page["url"]).hostname,"recordLocator":offer["recordLocator"],
        "observedValue":str(offer["price"]),"observationDate":checked[:10],"checkedAt":checked,
        "conditions":"Merchant's displayed asking price. "+display_terms(offer,False)+". Delivery, tax and completed sale price require separate records.",
        "availability":offer.get("availability"),"unit":"listed item","sku":product.get("sku"),
    }]})


def prior_record(row, today):
    end = trends.cn_date(row.get("periodEnd") or row.get("observationDate"))
    captured = trends.cn_date(row.get("checkedAt"))
    if (not end or not captured or not end <= captured <= today or not today-timedelta(days=90)<=end<today
            or not row.get("dateLocator") or not row.get("recordLocator") or row.get("digital")):
        return None
    for key in ("observationDate","publicationDate","periodStart","periodEnd"):
        if not row.get(key):
            continue
        stamp = trends.cn_date(row[key])
        if not stamp or stamp>captured or key=="periodStart" and stamp>end:
            return None
    if row.get("observationDate") and trends.cn_date(row["observationDate"]) < end:
        return None
    if row.get("platform") == "DiuJi" and any(trends.cn_date(row.get(key)) != end for key in ("chartUpdatedAt","rowUpdatedAt")):
        return None
    return end


def fallback_charts(report, payload):
    roundup = report.get("trendRoundup") or {}
    scope = roundup.get("scope") or {}
    if (roundup.get("records") or not scope.get("retailScope") or not scope.get("physicalOnly")
            or any(scope.get(key) for key in ("firstOnly","categories","candidate","requestedWindow","positions","topCount"))):
        return
    charts = trends.physical_charts(scope)
    # The normal chart lookup has already reopened these boards. Reuse its original
    # verified captures; the browser's check date cannot renew publisher observations.
    today = trends.cn_date(roundup.get("date"))
    if not today: return
    with trends.LOCK:
        finishing = [job for spec,_ in charts if (job := trends.IN_FLIGHT.get(spec["id"])) and not job.done()]
    if finishing:
        wait(finishing,timeout=2)
    with trends.LOCK:
        recent = [dict(saved[1]) for spec,_ in charts if (saved := trends.OBSERVATIONS.get(spec["id"]))
                  and 0 <= time.monotonic()-saved[0] < 86400]
    historical = not re.search(r"\b(?:today|currently|right now)\b|今日|今天|此刻", payload["query"], re.I)
    allowed = {trends.retail.MARKETS[p] for p in scope.get("platforms",[]) if p in trends.retail.MARKETS}
    candidates = []
    for _,row in trends.chart_items(recent,charts):
        market = trends.retail.market_of(row)
        if market not in allowed or row.get("digital") or trends.retail.excluded_row(row,scope.get("excludedCategories",())):
            continue
        day = today if trends.today_proof(row,today) else prior_record(row,today) if historical else None
        if day:
            candidates.append((day,{**row,"marketplace":market,"department":trends.retail.department_label(row)}))
    if not candidates: return
    latest = max(day for day,_ in candidates)
    picks = trends.shortlist([row for day,row in candidates if day==latest])[:6]
    current = latest == today
    timing = "today" if current else "historical"
    label = "Chart position" if current else "Prior chart position"
    rows = []
    for row in picks:
        conditions = f"{row['marketplace']} · {row['category']}. Publisher's observation dated {latest.isoformat()}. "
        conditions += " ".join(filter(None,(row.get("period"),row.get("signal"))))
        rows.append({"label":f"{label} #{row['rank']} · {row['metric']}","value":row["product"],
            "variant":row["product"],"country":"China","sourceName":row["platform"],"unit":"chart rank",
            "status":"sourced","recordUrl":row["chartUrl"],"recordLocator":row["recordLocator"]+"; "+row["dateLocator"],
            "observationDate":latest.isoformat(),"checkedAt":row["checkedAt"],"conditions":conditions,
            "channel":row["marketplace"],"chartTiming":timing})
    if current:
        roundup["records"] = [{**r,"timing":timing,"dateProof":trends.today_proof(r,today)} for r in picks]
        headline = f"The publisher dates these physical-product rankings to {latest.isoformat()} (China time)."
    else:
        roundup["priorRecords"] = [{**r,"timing":timing} for r in picks]
        headline = f"Today's rankings are unconfirmed. The most recent dated product observations found for this scope are from {latest.isoformat()} (China time)."
        report["title"]="Most recent verified physical-product chart observations in China"
    missing = sorted(allowed-{r["marketplace"] for r in picks})
    note = " Each position belongs to its publisher and category."
    if missing:
        note += " No qualifying record in this selection for " + ", ".join(missing) + "."
    roundup.update(summary=headline,coverageNote=note.strip())
    report["answer"] = headline + note
    report.setdefault("warnings",[]).append(headline+note)
    report["sections"].append({"title":"Current product rankings" if current else "Prior-period product rankings","items":rows})
    for row in rows:
        if not any(source.get("url") == row["recordUrl"] for source in report["sources"]):
            report["sources"].append({"title":row["sourceName"],"url":row["recordUrl"],"evidenceRole":"record","checkedAt":row["checkedAt"]})


def enrich(report, payload):
    if report.get("websiteScan"):
        direct_listing(report,payload)
    elif report.get("trendRoundup"):
        fallback_charts(report,payload)

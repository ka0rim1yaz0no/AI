"""Published cost references for the selected order. Each retains its own basis."""
import os
import re
import http.client
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal, InvalidOperation
from html import unescape
from urllib.parse import urlsplit

from reference_checks import federal_exchange
from sources import SourceError, now, read_public


SELLER_FEES = "https://www.ebay.com/sellercenter/selling/start-selling-on-ebay/seller-fees"
H10 = "https://www.federalreserve.gov/releases/h10/current/"
_locks = {key: threading.Lock() for key in ("fx", "ebay")}
_records = {}


def plain(fragment):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", fragment)).split())


def fee_schedule():
    def official(target):
        if urlsplit(target).scheme != "https" or urlsplit(target).hostname != "www.ebay.com":
            raise SourceError("The fee record redirected outside eBay US.")

    final, html = read_public(SELLER_FEES, guard=official, limit=850_000, until=time.monotonic()+5)
    if urlsplit(final).path.rstrip("/") != urlsplit(SELLER_FEES).path:
        raise SourceError("The requested eBay fee schedule did not open.")
    html = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", html, flags=re.S|re.I)
    text = plain(html)
    money = r"\$(\d+(?:,\d{3})*(?:\.\d{1,2})?)"
    order = re.search(r"For orders "+money+r" or less the per order fee is "+money+r",? for orders over "+money+r" the per order fee is "+money, text, re.I)
    if not order or order[1] != order[3]:
        raise SourceError("eBay did not expose both per-order tiers and their threshold.")
    stamp = now()
    base = {"recordUrl":final, "source":final, "sourceName":"eBay Seller Center", "checkedAt":stamp,
            "observationDate":stamp[:10], "country":"United States", "currency":"USD", "status":"sourced",
            "displayOnly":True, "channel":"eBay.com", "useForCost":False}
    rows = [{**base, "label":"eBay fixed charge per order", "unit":"USD per order", "quantity":"One order",
             "value":f"${order[2]} for orders up to ${order[1]}; ${order[4].rstrip('.')} above ${order[3]}",
             "recordLocator":"Fees 101 > Final value fees > per-order thresholds",
             "conditions":"Standard US schedule. Category exceptions apply. One order can contain multiple items."}]
    heading = ""
    for node in re.finditer(r"<(h2|table)\b[^>]*>(.*?)</\1>", html, re.S|re.I):
        if node[1].lower() == "h2":
            heading = plain(node[2])
            continue
        if heading not in ("Final value fees by product category", "Save on final value fees"):
            continue
        store = heading == "Save on final value fees"
        for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>", node[2], re.S|re.I):
            cells = [plain(cell) for cell in re.findall(r"<td\b[^>]*>(.*?)</td>", tr, re.S|re.I)]
            if len(cells)!=2 or ("Most categories" not in cells[0] and "Cell Phones" not in cells[0]):
                continue
            terms = re.fullmatch(r"([\d.]+)% on total amount of the sale up to \$([\d,]+) calculated per item ([\d.]+)% on the portion of the sale over \$([\d,]+)", cells[1], re.I)
            if not terms or terms[2]!=terms[4]:
                continue
            rows.append({**base, "label":("Eligible Store" if store else "Standard")+" · "+cells[0],
                         "value":f"{terms[1]}% up to ${terms[2]} per item, {terms[3]}% on the excess",
                         "quantity":"Scheduled tier per item", "unit":"Percent of total sale amount",
                         "storePhoneRow":"Cell Phones" in cells[0], "recordLocator":heading+" > "+cells[0],
                         "conditions":"Confirm the seller's plan and exact listing category. Total sale amount can include shipping and sales tax. International, promotion and optional charges require separate terms."})
    return rows


def fx_record():
    rate = federal_exchange()
    match = re.search(r"1 USD = ([\d.]+) CNY",rate["text"])
    if not match or Decimal(match[1]) <= 0:
        raise SourceError("The currency-pair observation was missing.")
    return [{"label":"CNY per USD reference rate","value":match[1]+" CNY per USD","rawRate":match[1],
             "source":rate["url"],"recordUrl":rate["url"],"sourceName":rate["provider"],
             "recordLocator":"H.10, China, P.R. / Yuan, "+rate["effectiveDate"],"status":"sourced",
             "publicationDate":rate["publishedDate"],"checkedAt":rate["checkedAt"], "observationDate":rate["effectiveDate"],
             "effectiveDate":rate["effectiveDate"], "country":"United States / China","currency":"CNY / USD",
             "quantity":"1 USD","unit":"CNY per USD","conditions":"Federal Reserve reference observation. A settlement bank or customs authority can use a different rate.",
             "displayOnly":True,"useForCost":False}]


def lookup(key, refresh):
    with _locks[key]:
        previous = _records.get(key)
        if previous and not refresh and time.monotonic() < previous[0]:
            return previous[1]
        try:
            rows = fee_schedule() if key=="ebay" else fx_record()
            result = (rows, None)
        except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, InvalidOperation) as exc:
            result = ([], str(exc)[:240])
        _records[key] = (time.monotonic() + (600 if result[0] else 30), result)
        return result


def add_cost_checks(report, payload):
    if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes"):
        return report
    state = report["investmentContext"]
    fields = state.get("fields",{})
    wants_fees = state.get("channel")=="eBay" and state.get("destination")=="USA" and state.get("goal")=="profit"
    checks = ["fx"]
    if wants_fees:
        checks.append("ebay")
    with ThreadPoolExecutor(max_workers=len(checks)) as pool:
        jobs = {k:pool.submit(lookup,k,bool(payload.get("_freshSources"))) for k in checks}
        results = {k:job.result() for k,job in jobs.items()}
    rows = []
    attempts = []
    name = report["description"]
    for key,(records,error) in results.items():
        url,title = (SELLER_FEES,"eBay US selling fees") if key=="ebay" else (H10,"Federal Reserve H.10")
        attempts.append({"sourceName":title,"url":records[0]["recordUrl"] if records else url,
                         "status":"unavailable" if error else "confirmed",
                         "checkedAt":records[0]["checkedAt"] if records else now(),
                         "reason":error or "Opened the publisher's table and matched the named row."})
        for row in records:
            if row.get("storePhoneRow") and not re.search(r"\b(phone|iphone|smartphone|huawei mate|galaxy s\d+)\b",name,re.I):
                continue
            rows.append({**row, "variant":name})
    report["costSourceChecks"]=attempts
    if not rows:
        return report
    sections = report.setdefault("sections",[])
    sections.append({"title":"Exchange rate and selling-cost references" if wants_fees else "Exchange rate reference","items":rows})
    sources = report.setdefault("sources",[])
    for row in rows:
        if not any(s.get("url")==row["recordUrl"] and s.get("recordLocator")==row["recordLocator"] for s in sources):
            sources.append({"title":row["sourceName"],"url":row["recordUrl"],"evidenceRole":"record",
                            "checkedAt":row["checkedAt"],"recordLocator":row["recordLocator"]})
    quote = fields.get("unitPrice",{})
    exchange = next((r for r in rows if r.get("rawRate")),None)
    if quote.get("currency")=="CNY" and not fields.get("fx") and exchange and not state.get("quoteBlocker"):
        try:
            amount = Decimal(quote["amount"])
            observation = date.fromisoformat(exchange["observationDate"])
            age = (date.fromisoformat(now()[:10])-observation).days
            if 0<=age<=14 and amount.is_finite() and amount>=0:
                usd = amount/Decimal(exchange["rawRate"])
                formula = f"CNY {amount} per unit ÷ {exchange['value']} = USD {usd:,.2f} per unit"
                row = {**exchange,"label":"Supplier quote at the published reference rate","value":f"USD {usd:,.2f}",
                       "formula":formula,"unit":"USD per quoted unit","currency":"USD","status":"calculated",
                       "conditions":quote.get("text","")+" · Indicative exchange only. Fees and the booked exchange rate can change the amount."}
                indicative=[row]
                explanation=formula+f" at the {observation} H.10 observation, before bank charges."
                units=Decimal(str((fields.get("quantity") or {}).get("amount") or "0"))
                if units.is_finite() and units>0 and units==units.to_integral_value():
                    goods=units*usd
                    order_formula=f"{units} × CNY {amount} = CNY {units*amount:,.2f} in goods, approximately USD {goods:,.2f}"
                    indicative.append({**row,"label":"Quoted goods at the reference rate","value":f"USD {goods:,.2f}",
                                       "unit":"USD per order","quantity":str(units),"formula":order_formula})
                    explanation+=" "+order_formula+"."
                    freight=fields.get("freight") or {}
                    if freight.get("currency") in ("USD","CNY") and "freight" not in state.get("shipmentChargeBlocks",()):
                        shipping=Decimal(str(freight["amount"]))
                        if shipping.is_finite() and shipping>=0:
                            shipping_usd=shipping if freight["currency"]=="USD" else shipping/Decimal(exchange["rawRate"])
                            subtotal=goods+shipping_usd
                            freight_formula=f"USD {goods:,.2f} goods + USD {shipping_usd:,.2f} freight ≈ USD {subtotal:,.2f}"
                            indicative.append({**row,"label":"Indicative goods and freight subtotal","value":f"USD {subtotal:,.2f}",
                                               "unit":"USD per order","quantity":str(units),"formula":freight_formula,
                                               "conditions":f"{quote.get('text','')} · {freight.get('text','')} · Covers goods and freight only."})
                            explanation+=" Including the quoted freight, the subtotal is approximately "+f"USD {subtotal:,.2f} before remaining import charges."
                sections.append({"title":"Indicative quote conversion","items":indicative})
                report["answer"] += "\n\n"+explanation
        except (ValueError, InvalidOperation, KeyError):
            pass
    return report

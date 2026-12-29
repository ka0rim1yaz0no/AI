"""Published cost references for the selected order. Each retains its own basis."""
import os
import re
import http.client
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from urllib.parse import urlsplit

from reference_checks import federal_exchange, reference_plan, vat_provision
from site_products import amount_key, boundary
from sources import SourceError, exact_tariff_line, now
from delivered_offers import DELIVERED, fresh
from marketplace_fee_sources import EBAY_STANDARD, MERCARI_FEES, observations as fee_observations
import cn_commercial
import oxo_us_tariff
import us_excise


SELLER_FEES = EBAY_STANDARD
H10 = "https://www.federalreserve.gov/releases/h10/current/"
HTS = "https://hts.usitc.gov/"
HTS_NUMBER = re.compile(r"\b(?:HTS(?:US)?|HS)(?:\s+(?:code|line|heading))?\s*[:#]?\s*(\d{4}(?:\.\d{2}){2,3}|\d{8}|\d{10})(?!\d|\.\d)",re.I)
_locks = {"fx": threading.Lock()}
_records = {}

MARKETS = {"USA": ("USD", {"US", "USA", "UNITED STATES"}),
           "China": ("CNY", {"CN", "CHN", "CHINA", "MAINLAND CHINA"})}
BREAK_EVEN = "Break-even ceiling at the observed price"
REMAINING_ALLOWANCE = "Remaining cost allowance at the observed price"
CHINA_GOODS = "Goods subtotal at the mainland China listed price"
UPFRONT_FIELDS = {"quantity", "unitPrice", "fx", "freight", "insurance", "entryChargeTotal", "entryChargeQuantity",
                  "fees", "dutyRate", "additionalRate", "taxRate", "moq", "tierMin", "tierMax"}


def market_offer(row, records, currency, markets, as_of, *, allow_unscoped_usd=False):
    """Verify the dated offer basis for an illustrative resale scenario."""
    if (row.get("crossBorderOffer") or row.get("alternativeBundle") or row.get("priceConflict")
            or row.get("appliedDiscount") or row.get("couponConditions")
            or row.get("comparisonOnly") and row.get("evidenceScope") in {"destination-retail", "retail-market-unconfirmed"}):
        return None
    role = row.get("priceRole")
    catalog = role == "county-catalog-price"
    example = role in {"merchant-comparable-ask", "merchant-photo-candidate-ask"}
    if not example and role not in ("merchant-retail-ask", "county-retail-ask", "county-catalog-price") and not (
        role == "ebay-browse-observation" and row.get("label") == "Asking price"
    ):
        return None
    if row.get("status") != "sourced" or row.get("currency") != currency or not all(
        row.get(key) for key in ("recordUrl", "recordLocator", "variant", "unit")
    ):
        return None
    try:
        url = urlsplit(row["recordUrl"])
        if url.scheme != "https" or not url.hostname or not url.path.strip("/") or url.username or url.password:
            return None
    except ValueError:
        return None
    observed = boundary(row.get("observationDate"), end=True)
    manual_same_day = role == "merchant-photo-candidate-ask" and row.get("checkedMethod") == "manual-storefront"
    if manual_same_day and row.get("checkedAt") != as_of.date().isoformat():
        return None
    checked = boundary(row.get("checkedAt"), end=not manual_same_day)
    if not observed or not checked or not -5 <= (as_of-checked).total_seconds()/60 <= 24*60:
        return None
    if not 0 <= (as_of.date()-observed.date()).days <= (30 if catalog else 7):
        return None
    starts, ends = boundary(row.get("effectiveDate")), boundary(row.get("expiresAt"), end=True)
    if row.get("effectiveDate") and (not starts or starts > as_of) or row.get("expiresAt") and (not ends or ends < as_of):
        return None
    if not catalog and row.get("availabilityStatus") in ("out-of-stock", "not-reconfirmed", "reported-unavailable"):
        return None

    country = str(row.get("country") or "").upper()
    delivery = None
    if not country:
        # A shipping destination on the same variant establishes a buyer market.
        delivery = next((item for item in records if item.get("priceRole") == "merchant-buyer-shipping"
                         and item.get("status") == "sourced" and item.get("recordUrl") == row["recordUrl"]
                         and item.get("variant") == row["variant"] and item.get("sku") == row.get("sku")
                         and str(item.get("country") or "").upper() in markets), None)
        country = str((delivery or {}).get("country") or "").upper()
    unscoped = allow_unscoped_usd and currency == "USD" and not country and role == "merchant-retail-ask"
    if country not in markets and not unscoped and (country or not example):
        return None

    value = str(row.get("value") or "")
    number = re.fullmatch(r"(?:USD|CNY) ([0-9]{1,12}(?:\.[0-9]{1,8})?|[0-9]{1,3}(?:,[0-9]{3}){1,3}(?:\.[0-9]{1,8})?)", value)
    amount = amount_key(number[1].replace(",", "")) if number and value.startswith(currency+" ") else None
    if amount is None or amount <= 0 or row.get("quantity") not in (None, 1, "1"):
        return None
    return catalog, observed, checked, amount, country, delivery, row


def usable_upfront_subtotal(report, as_of):
    state = report.get("investmentContext") or {}
    if state.get("quoteBlocker") or state.get("shipmentChargeBlocks") or "unitPrice" not in report.get("inputSources", {}):
        return None
    candidates = [row for section in report.get("sections", []) if section.get("title") == "Scenario calculations"
                  for row in section.get("items", [])
                  if row.get("label") in ("Known upfront subtotal", "Projected landed cash cost")
                  and row.get("status") == "calculated" and row.get("source") == "Scenario calculation"
                  and row.get("checkedAt") == report.get("checkedAt") and row.get("unit") == "USD" and row.get("formula")]
    if len(candidates) != 1:
        return None
    row = candidates[0]
    amount = re.fullmatch(r"USD (\d+(?:,\d{3})*\.\d{2})", str(row.get("value") or ""))
    if not amount:
        return None
    from evidence import annotate_report

    # Reuse the report's evidence audit before relying on a subtotal derived from order inputs.
    reviewed = annotate_report(deepcopy(report), as_of=as_of)
    excluded = {item.get("field") for item in reviewed.get("sourceQuality", {}).get("excludedInputs", [])}
    excluded.update(item.get("field") for item in reviewed.get("evidenceConflicts", []) if item.get("material", True))
    if excluded & UPFRONT_FIELDS or "unitPrice" not in reviewed.get("inputSources", {}):
        return None
    return Decimal(amount[1].replace(",", "")), row


def add_market_break_even(report):
    """Add a source-linked cost ceiling without setting price, charge or profit inputs."""
    state = report.get("investmentContext") or {}
    inputs = report.get("economicInputs") or {}
    fields = state.get("fields") or {}
    market = MARKETS.get(state.get("destination"))
    if not market or state.get("goal") == "landed-cost" or "sellingPrice" in inputs or "sellingPrice" in fields:
        return report
    as_of = boundary(report.get("checkedAt"))
    quantity = amount_key(inputs.get("quantity"))
    count = amount_key(inputs.get("sellable")) if "sellable" in inputs else quantity
    if not as_of or quantity is None or count is None or not 1 <= count <= quantity <= 999_999_999:
        return report
    if count != count.to_integral_value() or quantity != quantity.to_integral_value():
        return report
    if "sellable" in fields and "sellable" not in inputs:
        return report
    count = int(count)
    evidence = report.get("productEvidence") or {}
    records = [*evidence.get("observations", []), *evidence.get("facts", [])]
    currency, markets = market
    eligible = [record for row in records if (record := market_offer(row, records, currency, markets, as_of))]
    if not eligible:
        return report
    exact = [item for item in eligible if item[-1].get("priceRole") not in {"merchant-comparable-ask", "merchant-photo-candidate-ask"}]
    catalog, _, _, price, country, delivery, record = max(exact, key=lambda item: (not item[0], item[1], item[2])) if exact else eligible[0]
    example = record.get("priceRole") in {"merchant-comparable-ask", "merchant-photo-candidate-ask"}
    total = price * count

    def money(number):
        decimals = max(2, -number.normalize().as_tuple().exponent)
        return f"{currency} {number:,.{decimals}f}"

    observed = record["observationDate"][:10]
    label = "dated catalog price" if catalog else "observed asking price"
    assumption = f"If {'1 listed unit sells' if count == 1 else f'{count:,} listed units sell'} at {money(price)} each"
    formula = f"{count:,} × {money(price)} = {money(total)}"
    terms = (f"Example from the category: {record['variant']}. " if example else "") + (
             f"{assumption}, total costs cannot exceed {money(total)} to break even. "
             f"This uses the {label} from {observed}. The ceiling covers goods, freight, import charges and selling costs. "
             "Actual proceeds and individual costs remain unknown.")
    if example and not country:
        terms += " The listing does not establish the buyer market for this scenario."
    if delivery:
        terms += " The same product record publishes delivery to this buyer market."
    conditions = " ".join(filter(None, (terms, f"Source unit: {record['unit']}.", record.get("conditions"))))
    scenario = {**record, "label": BREAK_EVEN, "priceRole": "market-break-even", "value": money(total),
                "amount": str(total), "country": country or None, "quantity": count, "unit": "total order cost ceiling",
                "status": "calculated", "displayOnly": True, "useForCost": False, "actionablePrice": False,
                "formula": formula, "conditions": conditions}
    if example:
        scenario["comparableExample"] = True
    figures = [scenario]
    allowance_note = ""
    upfront = usable_upfront_subtotal(report, as_of) if not example and currency == "USD" else None
    published = None
    if not example and currency == "USD" and not upfront and report.get("direction") == "CN_US":
        local = {row["priceRole"]:row for section in report.get("sections", []) for row in section.get("items", [])
                 if row.get("priceRole") in ("published-cost-subtotal", "china-goods-scenario") and row.get("status")=="calculated"
                 and row.get("currency")=="USD" and amount_key(row.get("quantity"))==quantity
                 and (checked:=boundary(row.get("checkedAt"))) and -300<=(as_of-checked).total_seconds()<=86400
                 and amount_key(row.get("amount")) is not None}
        published = local.get("published-cost-subtotal") or local.get("china-goods-scenario")
    if upfront or published:
        if upfront:
            subtotal, row = upfront
        else:
            subtotal, row = Decimal(published["amount"]), published
        allowance = total-subtotal
        cost_basis = ("in listed goods and the standard federal excise scenario" if published and published["priceRole"]=="published-cost-subtotal"
                      else "at the mainland-listed goods price" if published else "in stated upfront costs")
        remaining = "freight, remaining import charges and selling fees" if published else "selling fees and other charges outside that subtotal"
        allowance_note = (f"After {money(subtotal)} {cost_basis}, {money(allowance)} remains for {remaining}." if allowance >= 0 else
                          f"The subtotal exceeds that ceiling by {money(-allowance)} before {remaining}.")
        remaining_row={**scenario, "label": REMAINING_ALLOWANCE, "value": money(allowance), "amount": str(allowance),
                       "unit": "remaining allowance per order", "formula": f"{money(total)} − {money(subtotal)} = {money(allowance)}",
                       "conditions": f"{terms} {allowance_note} {row['label']}: {row['formula']}."}
        if published and published.get("calculationInputs"):
            remaining_row["calculationInputs"]=published["calculationInputs"]
        figures.append(remaining_row)
    report.setdefault("sections", []).append({"title": "Automatic break-even scenario", "items": figures})
    report["answer"] = "\n\n".join(filter(None, (report.get("answer"), terms, allowance_note)))
    return report


def add_china_goods_scenario(report, exchange):
    """Calculate a retail purchase scenario from a current exact China offer and a dated reference rate."""
    inputs=report.get("economicInputs", {})
    state=report.get("investmentContext", {})
    if report.get("direction")!="CN_US" or not exchange or "unitPrice" in (state.get("fields") or {}):
        return
    quantity=amount_key(inputs.get("quantity"))
    as_of=boundary(report.get("checkedAt"))
    fx_day=boundary(exchange.get("observationDate"))
    rate=amount_key(exchange.get("rawRate"))
    if not as_of or not fx_day or not 0<=(as_of.date()-fx_day.date()).days<=14 or not rate or not quantity:
        return
    facts=report.get("productEvidence",{}).get("facts",[])
    for row in facts:
        if row.get("priceRole")!="china-seller-ask":
            continue
        offer=market_offer({**row,"priceRole":"merchant-retail-ask"},[],"CNY",{"CN"},as_of)
        if not offer:
            continue
        local=offer[3]*quantity
        usd=(local/rate).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
        formula=f"{quantity:,} × CNY {offer[3]:,.2f} ÷ {rate} CNY per USD = USD {usd:,.2f}"
        conditions=("Uses the exact mainland retail listing and the Federal Reserve reference rate for "
                    f"{fx_day.date().isoformat()}. Published retail price applies to the listed item. "
                    "The subtotal covers goods only. Freight, entry charges, resale costs, and actual exchange fees remain separate.")
        calc={**row,"label":CHINA_GOODS,"priceRole":"china-goods-scenario","status":"calculated","value":f"USD {usd:,.2f}",
              "amount":str(usd),"currency":"USD","unit":"goods subtotal for the stated quantity","quantity":str(quantity),
              "formula":formula,"conditions":conditions,"guidanceUrl":exchange.get("recordUrl"),"useForCost":False}
        report.setdefault("sections",[]).append({"title":"Automatic mainland retail cost scenario","items":[calc]})
        report["answer"]+="\n\n"+formula+". This is the goods subtotal at the published mainland retail price."
        return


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
            rows = fx_record()
            result = (rows, None)
        except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, InvalidOperation) as exc:
            result = ([], str(exc)[:240])
        _records[key] = (time.monotonic() + (600 if result[0] else 30), result)
        return result


def customs_record(code, url):
    try:
        if not code:
            record=vat_provision(url,include_rates=True)
            return [{**row,"sourceName":"PRC VAT Law","recordUrl":record["url"],
                     "displayOnly":True,"useForCost":False} for row in record["items"]],None
        classification=exact_tariff_line(code)
        rate_code=code
        record=classification
        if not record.get("generalRate") and code.count(".")==3:
            rate_code=code.rsplit(".",1)[0]
            record=exact_tariff_line(rate_code)
        if not record.get("generalRate"):
            raise SourceError("The exact line did not contain its own General rate. Check the parent provision.")
        return [{**record["row"],"label":"USITC published General column",
                 "value":record["generalRate"],"sourceName":"U.S. International Trade Commission",
                 "unit":"published tariff rate text","recordUrl":record["url"],"displayOnly":True,"useForCost":False,
                 "tariffLine":rate_code,"guidanceUrl":classification["url"] if rate_code!=code else None,
                 "recordLocator":f"HTS {rate_code} · General column · {record['description']}"}],None
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException) as exc:
        return [],str(exc)[:240]


def general_duty_example(row, customs_value):
    """Compute the General column on a stated basis without setting a tariff input."""
    text=row["value"].strip()
    percent=re.fullmatch(r"(\d{1,3}(?:\.\d{1,4})?)%",text)
    if customs_value.get("currency")!="USD" or not (percent or text.casefold()=="free"):
        return None
    try:
        basis=Decimal(str(customs_value.get("amount")))
    except InvalidOperation:
        return None
    if not basis.is_finite() or not 0<basis<1_000_000_000_000:
        return None
    rate=Decimal(percent[1]) if percent else Decimal(0)
    cost=(basis*rate/100).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    formula=f"USD {basis:,.2f} stated customs value × {rate}% General rate = USD {cost:,.2f}"
    return {**row,"label":"General-column duty scenario","value":f"USD {cost:,.2f}","status":"calculated",
            "amount":str(cost),"currency":"USD","unit":"USD per order","formula":formula,
            "conditions":"Uses the supplied customs value and cited General column. Other applicable duties, taxes and entry fees remain separate."}


def excise_record(report):
    try:
        return [us_excise.amount(report)], None
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, InvalidOperation) as exc:
        return [], str(exc)[:240]


def china_surcharge_record(report):
    try:
        return cn_commercial.references(report),None
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException, InvalidOperation) as exc:
        return [],str(exc)[:240]


def oxo_us_tariff_record(report):
    try:
        return oxo_us_tariff.references(report), None
    except (SourceError, OSError, ValueError, LookupError, http.client.HTTPException) as exc:
        return [],str(exc)[:240]


def add_cost_checks(report, payload):
    if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes"):
        return report
    from county_sales import eligible as county_alcohol
    from iowa_sales import eligible as iowa_alcohol

    state = report["investmentContext"]
    fields = state.get("fields",{})
    name = report["description"]
    channel = state.get("channel")
    wants_fees = (channel in (None, "eBay", "Mercari") and state.get("destination") == "USA"
                  and state.get("goal") == "profit" and not (county_alcohol(name) or iowa_alcohol(name)))
    fee_market = "mercari-us" if channel == "Mercari" else "ebay-us"
    fee_link, fee_title = (MERCARI_FEES, "Mercari US selling fees") if channel == "Mercari" else (SELLER_FEES, "eBay US selling fees")
    checks = ["fx"]
    query=payload.get("question") or payload.get("query","")
    codes={re.sub(r"[^\d]","",match[1]) for match in HTS_NUMBER.finditer(query)}
    customs_label="U.S. International Trade Commission"
    code=""
    customs_url=None
    declared_codes = []
    if state.get("destination") == "USA" and not codes and (checked_at := boundary(report.get("checkedAt"))):
        records = [row for section in report.get("sections", []) for row in section["items"]]
        if not any(row.get("priceRole") == DELIVERED and row.get("status") == "calculated" and fresh(row, checked_at) for row in records):
            candidates = [row for row in records if row.get("priceRole") == "merchant-us-tariff-code" and row.get("status") == "sourced"
                          and row.get("matchedProduct") == name and row.get("recordUrl") and row.get("recordLocator") and fresh(row, checked_at)]
            published = {re.sub(r"\D", "", row["value"]) for row in candidates}
            if len(published) == 1 and len(next(iter(published))) in {8, 10}:
                codes = published
                declared_codes = candidates
    if state.get("destination")=="USA" and len(codes)==1:
        digits=next(iter(codes))
        if not digits.startswith(("98","99")):
            code=f"{digits[:4]}.{digits[4:6]}.{digits[6:8]}"
            if len(digits)==10:
                code+="."+digits[8:]
            customs_url=HTS
    elif state.get("destination")=="China":
        customs_label="PRC VAT Law"
        customs_url=next((ref["url"] for ref in reference_plan("US_CN",["cn-duty"],query) if ref["id"]=="cn_vat"),None)
    check_excise=us_excise.eligible(report)
    check_cn_surcharge=state.get("destination")=="China"
    check_oxo_tariff=not codes and oxo_us_tariff.eligible(report)
    with ThreadPoolExecutor(max_workers=len(checks)+bool(customs_url)+check_excise+check_cn_surcharge+check_oxo_tariff) as pool:
        jobs = {k:pool.submit(lookup,k,bool(payload.get("_freshSources"))) for k in checks}
        if customs_url:
            jobs["customs"]=pool.submit(customs_record,code,customs_url)
        if check_excise:
            jobs["excise"]=pool.submit(excise_record,report)
        if check_cn_surcharge:
            jobs["cn_surcharge"]=pool.submit(china_surcharge_record,report)
        if check_oxo_tariff:
            jobs["oxo_us_tariff"]=pool.submit(oxo_us_tariff_record,report)
        results = {k:job.result() for k,job in jobs.items()}
    if wants_fees:
        reviewed = fee_observations(report.get("checkedAt") or now(), marketplace=fee_market)
        completed = [row for section in report.get("sections", []) for row in section["items"]
                     if row.get("priceRole") == "marketplace-completed-sale" and row.get("marketplace") == fee_market
                     and row.get("status") == "sourced" and row.get("sellerPlan")]
        exact = [(row.get("categoryId"), row["sellerPlan"]) for row in completed]
        selected = reviewed if fee_market == "mercari-us" else [row for row in reviewed
                    if row.get("categoryId") and (row["categoryId"], row["plan"]) in exact]
        selected = selected or [row for row in reviewed if row.get("generalReference")]
        results["selling_fees"] = (selected, None if selected else "The last reviewed fee schedule is outside its review window.")
    if declared_codes and (official := results.get("customs", ([], None))[0]):
        for row in official:
            row["calculationInputs"] = [{"label":r["label"], "recordUrl":r["recordUrl"], "value":r["value"],
                                         "recordLocator":r["recordLocator"], "checkedAt":r["checkedAt"], "variant":r["variant"]}
                                        for r in declared_codes]
    rows = []
    attempts = []
    for key,(records,error) in results.items():
        url,title = ((customs_url,customs_label) if key=="customs" else (us_excise.RATES,us_excise.TTB) if key=="excise" else
                     (cn_commercial.POLICY_INDEX,cn_commercial.PUBLISHER) if key=="cn_surcharge" else
                     (oxo_us_tariff.CHAPTER_99,oxo_us_tariff.PUBLISHER) if key=="oxo_us_tariff" else
                     (fee_link,fee_title) if key=="selling_fees" else (H10,"Federal Reserve H.10"))
        reason = ("Shows a dated publisher fee reference with its seller-plan and category conditions." if key == "selling_fees"
                  else "Opened the publisher's table and matched the named row.")
        attempts.append({"sourceName":title,"url":records[0]["recordUrl"] if records else url,
                         "status":"unavailable" if error else "confirmed",
                         "checkedAt":records[0]["checkedAt"] if records else now(),
                         "reason":error or reason})
        for row in records:
            rows.append(row if key in ("excise","cn_surcharge","oxo_us_tariff","selling_fees") else {**row, "variant":name})
    report["costSourceChecks"]=attempts
    if not rows:
        return report
    sections = report.setdefault("sections",[])
    customs_rows=[row for key in ("customs","excise","cn_surcharge","oxo_us_tariff") for row in results.get(key,([],None))[0]]
    reference_rows=[row for row in rows if not any(row["recordUrl"]==r["recordUrl"] and row["recordLocator"]==r["recordLocator"] for r in customs_rows)]
    if reference_rows:
        sections.append({"title":"Exchange rate and selling-cost references" if wants_fees else "Exchange rate reference","items":reference_rows})
    if customs_rows:
        sections.append({"title":"Official tax and tariff references","items":customs_rows})
        if code and results.get("customs",([],None))[0]:
            row=customs_rows[0]
            basis = "merchant’s published" if declared_codes else "supplied"
            scope=(f"the {basis} HTS line {code}" if row["tariffLine"]==code else
                   f"HTS subheading {row['tariffLine']}, the parent of the {basis} statistical line {code}")
            report["answer"]+=f"\n\nUSITC publishes {row['value']} in the General column for {scope}. The shipment amount still depends on classification, manufacture origin, entry date, Chapter 99 and any applicable trade order."
            if scenario:=general_duty_example(row,fields.get("customs",{})):
                sections[-1]["items"].append(scenario)
                report["answer"]+="\n\nThe General-column scenario is "+scenario["formula"]+". Other applicable duties, taxes and entry fees are separate."
        elif state.get("destination")=="China" and results.get("customs",([],None))[0]:
            report["answer"]+="\n\n"+customs_rows[0]["value"]+" The exact product VAT rate and any consumption tax still need the Chinese tariff line and entry date."
        if excise:=results.get("excise",([],None))[0]:
            report["answer"]+=f"\n\nThe standard federal excise scenario is {excise[0]['value']} for {excise[0]['quantity']} × {excise[0]['variant']}, before credits or refunds. See the source and formula in the tax row."
        if (surcharge:=results.get("cn_surcharge",([],None))[0]) and len(surcharge)==2:
            report["answer"]+=f"\n\nThe published U.S.-origin measure would add {surcharge[1]['value']} under the stated commercial import assumptions. Other entry charges remain separate."
    sources = report.setdefault("sources",[])
    for row in rows:
        if not any(s.get("url")==row["recordUrl"] and s.get("recordLocator")==row["recordLocator"] for s in sources):
            sources.append({"title":row["sourceName"],"url":row["recordUrl"],"evidenceRole":"record",
                            "checkedAt":row["checkedAt"],"recordLocator":row["recordLocator"]})
        sources.extend({"title":item["label"],"url":item["recordUrl"],"evidenceRole":"record",
                        "checkedAt":item["checkedAt"],"recordLocator":item["recordLocator"]} for item in row.get("calculationInputs",[]))
    quote = fields.get("unitPrice",{})
    exchange = next((r for r in rows if r.get("rawRate")),None)
    add_china_goods_scenario(report, exchange)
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

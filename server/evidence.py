"""Attach record-level provenance and quarantine incompatible numerical observations."""
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit, urlunsplit

from directory import directory_entries, raw_directory
from source_quality import COSTS, assess


FIELDS = {
    "unitPrice": ("supplier unit price", "unit price", "supplier price", "supplier base price"),
    "sellingPrice": ("comparable asking price", "listed asking price", "asking price", "selling price", "sale price"),
    "completedPrice": ("completed sale price", "sold price", "accepted offer"),
    "dutyRate": ("base duty", "base duty rate", "duty rate", "duty"),
    "additionalRate": ("additional duty", "additional tariff", "additional tariff rate"),
    "taxRate": ("import tax or vat", "import vat", "vat rate", "import tax", "tax rate", "vat"),
    "freight": ("selected freight cost", "freight", "freight cost", "shipping cost"),
    "insurance": ("insurance",), "fees": ("customs and entry fees", "customs fees", "other import fees", "fees"),
    "sellingFee": ("selling fee", "selling fee rate"), "fulfillment": ("fixed selling cost", "fulfillment"),
    "fx": ("exchange rate", "fx", "ecb reference cross-rate", "federal reserve h.10 reference cross-rate"),
    "moq": ("minimum order quantity", "moq"),
    "quantity": ("order quantity", "quantity"), "budget": ("cash budget", "budget"),
}
FIELD_BY_LABEL = {label: field for field, labels in FIELDS.items() for label in labels}
DIMENSIONS = {
    "observationDate": "Observation date", "effectiveDate": "Effective or quote date",
    "country": "Market or jurisdiction", "currency": "Currency", "unit": "Unit",
    "variant": "Product variant", "quantity": "Quantity or tier",
    "shippingTerms": "Shipping terms", "taxTreatment": "Tax treatment",
    "condition": "Product condition", "packSize": "Pack size", "channel": "Channel",
    "conditions": "Other conditions",
}
META_NAMES = {
    "country": ("country", "market", "jurisdiction", "destination market"),
    "variant": ("variant", "product variant", "model", "model number"),
    "quantity": ("quantity", "order quantity", "quantity tier"),
    "currency": ("currency",), "unit": ("unit",), "conditions": ("conditions", "applicable conditions"),
    "shippingTerms": ("shipping terms", "incoterm", "incoterms", "coverage"),
    "taxTreatment": ("tax treatment", "tax basis"), "condition": ("condition",),
    "packSize": ("pack size",), "channel": ("channel", "sales channel"),
    "effectiveDate": ("effective date", "quote date", "quoted on"), "observationDate": ("observation date", "sale date"),
    "publicationDate": ("publication date", "published date"),
    "validUntil": ("valid until", "valid through", "price valid until", "expires", "expiry", "quote expiry", "到期日", "有效期至"),
    "validFrom": ("valid from", "valid starting", "有效期从"),
    "period": ("observation period", "measurement period", "reporting period"),
    "recordLocator": ("record id", "record number", "record", "quote number", "evidence reference", "line", "sku"),
}
LINK_KEYS = ("source", "source url", "quote reference", "evidence source", "evidence url")
NUMBER = re.compile(r"(?<![\w.,])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?![\w.,])")


def text(value):
    return "" if value is None else str(value).strip()


def http_url(value):
    try:
        parts = urlsplit(text(value))
        if parts.scheme in ("https", "http") and parts.hostname and not parts.username and not parts.password:
            return urlunsplit(parts)
    except ValueError:
        pass
    return None


def query_blocks(query):
    """Keep repeated quotes as separate observations, including their own scope."""
    blocks, block = [], {}
    for line in (query or "").splitlines():
        match = re.fullmatch(r"\s*([\w][\w /()-]{0,48})\s*[:：=]\s*(.+?)\s*", line)
        if not match:
            if not line.strip() and block:
                blocks.append(block)
                block = {}
            continue
        key, value = match[1].strip().lower(), match[2].strip()
        if key in block and (key in FIELD_BY_LABEL or key in LINK_KEYS):
            blocks.append(block)
            block = {}
        block[key] = value
    if block:
        blocks.append(block)
    return blocks


def block_meta(block):
    return {field: next((block[key] for key in names if block.get(key)), None)
            for field, names in META_NAMES.items()}


def supplied_record(block, key, index, report, original=None):
    row = dict(original or {})
    raw = block[key]
    meta = block_meta(block)
    row.update({name: value for name, value in meta.items() if value})
    source = next((block[k] for k in LINK_KEYS if block.get(k)), row.get("source") or "User-supplied text")
    currency = re.search(r"\b(USD|CNY|RMB|EUR|GBP)\b", raw, re.I)
    row.update(value=raw, source=source, label=row.get("label") or key, status="user-provided",
               checkedAt=report.get("checkedAt"), excerpt=f"{key}: {raw}",
               recordLocator=meta["recordLocator"] or f"Supplied record {index} · {key}")
    row["currency"] = currency[1].upper() if currency else row.get("currency")
    if "%" in raw:
        row["unit"] = "%"
    elif not row.get("unit"):
        denominator = re.search(r"(?:/|\bper\s+)([a-z]+)\b", raw, re.I)
        if denominator:
            row["unit"] = denominator[1].lower()
    return row


def record_locator(row, document):
    for key in ("recordLocator", "recordId", "seriesId", "quoteNumber", "sku"):
        if row.get(key):
            return text(row[key])
    label, val = text(row.get("label")), text(row.get("value"))
    if "ECB reference" in label:
        return "ECB daily EUR reference observations for CNY and USD · " + text(row.get("effectiveDate"))
    if any(term in label.lower() for term in ("imports for hs", "exports for hs", "consumption growth")):
        return label
    if label == "Listed asking price" and document.get("offers"):
        offer = next((v for v in document["offers"] if text(v.get("name")) in val and text(v.get("price")) in val), None)
        if offer:
            return "Listing offer · " + (offer.get("name") or document.get("title", ""))
    if "announcement" in label.lower() and row.get("effectiveDate"):
        return val
    return None


def evidence_for(row, report, documents, starts, field=None, as_of=None):
    """Never supply a missing scope field from geography implicit in a listing URL."""
    source = text(row.get("source"))
    url = http_url(row.get("recordUrl")) or http_url(source)
    document = documents.get(url, {})
    status = row.get("status") or "unverified"
    meta = {key: row.get(key) for key in META_NAMES}
    locator = record_locator(row, document) or meta.get("recordLocator")
    if status == "user-provided":
        kind = "user-evidence"
        locator = locator or ("Supplied record · " + text(row.get("label") or "original input"))
    elif url and document and locator and document.get("evidenceRole")!="guidance" and (
            urlsplit(url).path.strip("/") or (document.get("websiteRecord") and row.get("siteField") and row.get("recordLocator"))):
        kind = "calculation" if status == "calculated" else "record"
    elif status == "calculated" and not url:
        kind = "calculation"
        locator = locator or row.get("conditions")
    elif url:
        kind = "directory" if url.rstrip("/") in starts or not urlsplit(url).path.strip("/") or document.get("evidenceRole")=="guidance" else "missing"
    else:
        kind = "missing"
    if kind in ("record", "calculation") and url:
        host = urlsplit(url).hostname or ""
        if host.endswith(("usitc.gov", "census.gov", "federalreserve.gov")):
            meta["country"] = meta["country"] or "USA"
        elif host == "comtradeapi.un.org":
            meta["country"] = meta["country"] or ("USA" if report["direction"] == "CN_US" else "China")
        if row.get("label") == "Listed asking price":
            meta["observationDate"] = meta["observationDate"] or text(document.get("checkedAt"))[:10] or None
            meta["variant"] = meta.get("variant") or None
    specific_url = url if kind not in ("directory","missing") else None
    if kind=="user-evidence" and url and (url.rstrip("/") in starts or not urlsplit(url).path.strip("/")):
        specific_url = None
    excerpt = row.get("excerpt")
    if not excerpt:
        excerpt = row.get("value") if kind=="user-evidence" else document.get("text") if kind in ("record","calculation") else None
    evidence = {**meta, "kind":kind, "source":(source if kind=="user-evidence" else document.get("title") or source) or None,
            "recordUrl":specific_url,
            "referenceUrl":url, "recordLocator":locator, "checkedAt":row.get("checkedAt") or document.get("checkedAt"),
            "product":report.get("title"), "status":"unverified" if kind in ("directory","missing") else status, "value":row.get("value"),
            "excerpt":excerpt}
    evidence["quality"] = assess(row,evidence,document,report,field,as_of)
    return evidence


def comparison_value(record):
    found = NUMBER.search(text(record.get("value")))
    if found:
        try:
            return Decimal(found.group().replace(",", ""))
        except InvalidOperation:
            pass
    return None


def needs_unit_conversion(field, evidence):
    """A pasted quote can state one price per case while the order is costed per item."""
    if field not in ("unitPrice","sellingPrice","fulfillment","freight","fees","insurance"):
        return False
    basis = re.sub(r"^(?:per\s+|/)", "", text(evidence.get("unit")).casefold()).strip()
    if not basis:
        return False
    if field in ("unitPrice","sellingPrice","fulfillment"):
        valid = {"unit","units","item","items","piece","pieces","pc","pcs","each","ordered unit","sellable unit"}
        pack = re.search(r"\d+", text(evidence.get("packSize")))
        if pack and int(pack.group())>1 and not re.search(r"(?:\bper\s+|/)(?:unit|item|piece|pc)\b", text(evidence.get("value")),re.I):
            return True
    else:
        valid = {"shipment","order","entire shipment","whole shipment","total shipment"}
    return basis not in valid


def conflicts_for(groups):
    conflicts = []
    for field, candidates in groups.items():
        records, seen = [], set()
        for rec in candidates:
            # A clearly expired or future term remains visible in its own row; it cannot dispute a current offer.
            if field in COSTS and (rec.get("quality") or {}).get("status") in ("expired","future","historical","stale"):
                continue
            value = comparison_value(rec)
            if value is None:
                continue
            identity = (value, rec.get("recordUrl"), rec.get("source"), *(text(rec.get(key)) for key in DIMENSIONS))
            if identity not in seen:
                records.append(rec)
                seen.add(identity)
        amounts = {(comparison_value(rec), *(text(rec.get(key)).casefold() for key in ("currency","unit","packSize"))) for rec in records}
        if len(amounts) < 2:
            continue
        differences = []
        for key, label in DIMENSIONS.items():
            values = list(dict.fromkeys(text(rec.get(key)) for rec in records if text(rec.get(key))))
            if len(values) > 1:
                differences.append({"field":key, "label":label, "values":values})
        material = field not in ("completedPrice",)
        label = FIELDS[field][0].capitalize()
        if field in ("dutyRate","additionalRate","taxRate"):
            next_fact = "Obtain the governing tariff line or notice for the manufacturing origin and entry date."
        elif field=="fx":
            next_fact = "Obtain the dated exchange rate for the payment or customs valuation, including its currency pair and fees."
        else:
            next_fact = "Obtain a dated matching record for this exact market, variant, quantity and order terms."
        conflicts.append({"id":"evidence-"+field, "field":field, "label":label, "records":records,
                          "differences":differences, "status":"different-basis" if differences else "unresolved",
                          "material":material, "reason":("Observed records differ in "+", ".join(d["label"].lower() for d in differences)+"."
                                                       if differences else "The records give different values with no established explanation."),
                          "next":next_fact})
    return conflicts


def annotate_report(report, *, as_of=None):
    if report.get("kind") == "general":
        return report
    entries = directory_entries()
    as_of = as_of or datetime.now(timezone.utc)
    starts = {entry["url"].rstrip("/") for entry in entries}
    documents = {source["url"]:source for source in report.get("sources", []) if source.get("url") and not source.get("previousVersion")}
    blocks = list(enumerate(query_blocks(report.get("query", "")), 1))
    groups = defaultdict(list)
    bound_records = {}
    for section in report.get("sections", []):
        for row in section.get("items", []):
            label = text(row.get("label")).lower()
            field = FIELD_BY_LABEL.get(label)
            matches = [(index, block, key) for index, block in blocks for key in FIELDS.get(field, (label,))
                       if key in block and text(block[key]) == text(row.get("value"))]
            attributed = row
            if matches and row.get("status") == "user-provided":
                index, block, key = matches[-1]
                attributed = supplied_record(block, key, index, report, row)
            ev = evidence_for(attributed, report, documents, starts, field, as_of)
            row["evidence"] = ev
            row["quality"] = ev["quality"]
            if ev["status"]=="unverified" and row.get("status") in ("sourced","calculated"):
                row["status"] = "unverified"
            if field and ev["kind"] in ("record","user-evidence","calculation") and not matches:
                groups[field].append(ev)
            for binding_key,binding in report.get("inputSources", {}).items():
                if binding.get("label")==row.get("label") and binding.get("value")==row.get("value"):
                    bound_records[binding_key] = (attributed,ev)
    excluded = {}
    old_withheld = (report.get("sourceQuality") or {}).get("excludedInputs",[])
    withheld = [dict(item) for item in old_withheld if isinstance(item,dict) and item.get("field") and
                item["field"] not in report.get("economicInputs",{}) and item["field"] not in report.get("inputSources",{})]
    for key, binding in list(report.get("inputSources", {}).items()):
        if key in bound_records:
            attributed, original = bound_records[key]
            ev = dict(original)
            document = documents.get(ev.get("recordUrl") or ev.get("referenceUrl"), {})
            ev["quality"] = assess(attributed,ev,document,report,key,as_of)
        else:
            ev = evidence_for(binding,report,documents,starts,key,as_of)
        binding["evidence"],binding["quality"] = ev,ev["quality"]
        if binding["evidence"]["kind"] in ("directory","missing"):
            excluded[key] = "has no attributable underlying record"
        elif needs_unit_conversion(key,binding["evidence"]):
            excluded[key] = "requires a documented unit or pack conversion"
        elif key in COSTS and not binding["quality"]["useForCurrentCost"]:
            excluded[key] = "needs a current applicable record. "+binding["quality"]["detail"]
        elif key in ("moq","tierMin","tierMax","includeFreight","includeInsurance","includeFees","includeDuty","includeAdditional","includeTax") and binding["quality"]["status"] in ("expired","future"):
            excluded[key] = "needs renewed order terms. "+binding["quality"]["detail"]
        if key in excluded:
            withheld.append({"field":key,**binding["quality"],"reason":excluded[key]})
            report.get("economicInputs", {}).pop(key, None)
            del report["inputSources"][key]
    for index, block in blocks:
        for key, raw in block.items():
            field = FIELD_BY_LABEL.get(key)
            if not field:
                continue
            row = supplied_record(block, key, index, report)
            groups[field].append(evidence_for(row, report, documents, starts,field,as_of))
    report["evidenceConflicts"] = conflicts_for(groups)
    inputs = report.get("economicInputs", {})
    for conflict in report["evidenceConflicts"]:
        if conflict["field"]=="fx" and "fx" not in inputs and inputs.get("supplierCurrency") in (None,inputs.get("currency","USD")):
            conflict["material"] = False
        if conflict["field"]=="sellingPrice" and "sellingPrice" not in inputs and all(r["kind"]=="record" for r in conflict["records"]):
            # Alternative retail offers are market observations until one is matched to this order.
            conflict["material"] = False
    report["directory"] = {"name":raw_directory()["name"], "reviewedOn":raw_directory()["reviewed_on"],
                           "sourceCount":len(entries)}
    material = [conflict for conflict in report["evidenceConflicts"] if conflict["material"]]
    for conflict in material:
        report.get("economicInputs", {}).pop(conflict["field"], None)
        report.get("inputSources", {}).pop(conflict["field"], None)
        if conflict["field"]=="unitPrice" and len({text(r.get("currency")).upper() for r in conflict["records"]})>1:
            for related in ("supplierCurrency","fx"):
                report.get("economicInputs", {}).pop(related, None)
                report.get("inputSources", {}).pop(related, None)
    unavailable = set(excluded).union(c["field"] for c in material)
    if unavailable.intersection(("moq","unitPrice","quantity","fx")):
        for group in report.get("sections", []):
            group["items"] = [row for row in group.get("items", []) if row.get("label")!="Goods cash at MOQ"]
    if excluded and not material:
        field = next(iter(excluded))
        label = FIELDS.get(field,(field,))[0]
        report["decision"] = {"verdict":"Pending verification", "reason":f"The {label} {excluded[field]}.",
                              "risk":"The missing figure could change the order economics.",
                              "next":f"Provide the exact dated record and applicable unit, pack size and conditions for the {label}."}
        if "answer" in report:
            report["answer"] = report["decision"]["reason"]+" "+report["decision"]["next"]
    if material:
        first = material[0]
        report["decision"] = {"verdict":"Pending verification", "reason":first["reason"],
                              "risk":"The "+first["label"].lower()+" can change the order economics.", "next":first["next"]}
        if "answer" in report:
            values = list(dict.fromkeys(text(record["value"]) for record in first["records"]))
            report["answer"] = f"The {first['label'].lower()} records give " + " and ".join(values[:4]) + ". " + first["reason"] + " " + first["next"]
    scan = report.get("websiteScan") or {}
    for row in scan.get("highlights",[]):
        if isinstance(row,dict):
            row["evidence"] = evidence_for(row,report,documents,starts,FIELD_BY_LABEL.get(text(row.get("label")).lower()),as_of)
            row["quality"] = row["evidence"]["quality"]
    counts = defaultdict(int)
    for section in report.get("sections",[]):
        for row in section.get("items",[]):
            counts[row["quality"]["status"]] += 1
    report["sourceQuality"] = {"assessedAt":as_of.isoformat(timespec="seconds"),"counts":dict(counts),
                               "recordCount":sum(counts.values()),"excludedInputs":withheld}
    from offer_comparison import attach_live_comparison
    attach_live_comparison(report, as_of)
    from competitor_analysis import attach_competitor_analysis
    attach_competitor_analysis(report)
    return report

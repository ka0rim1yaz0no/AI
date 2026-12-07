"""Read small, explicitly named research extracts without treating historic data as live offers."""
import csv
import io
import json
import re
from decimal import Decimal
from sources import now


def number(value):
    value=str(value or "").strip()
    if not re.fullmatch(r"-?(?:\d{1,14}|\d{1,3}(?:,\d{3}){1,4})(?:\.\d{1,8})?",value):
        raise ValueError("A required numeric column is missing or unreadable.")
    return Decimal(value.replace(",",""))


def table(text, columns):
    lines=text.strip().strip("`").splitlines()
    for index,line in enumerate(lines):
        sep="\t" if "\t" in line else ","
        header=next(csv.reader([line],delimiter=sep))
        if not columns.issubset({s.strip().lower() for s in header}):
            continue
        reader=csv.DictReader(io.StringIO("\n".join(lines[index:])),delimiter=sep,strict=True)
        rows=[]
        for raw in reader:
            if None in raw or any(v is None for v in raw.values()):
                raise ValueError("Every data row must match the header.")
            rows.append({k.strip().lower():v.strip() for k,v in raw.items()})
        if not rows or len(rows)>200 or any("" in row or len(row)!=len(header) for row in rows):
            raise ValueError("Supply up to 200 complete rows with one header.")
        return rows
    raise ValueError("Paste a dated CSV excerpt with columns "+", ".join(sorted(columns))+".")


def bls(q):
    rows=table(q,{"series_id","year","period","value"})
    series={r["series_id"] for r in rows}
    if len(series)!=1 or "" in series:
        raise ValueError("Supply observations for one identified BLS series.")
    dated={}
    for r in rows:
        if not re.fullmatch(r"\d{4}",r["year"]) or not re.fullmatch(r"M(?:0[1-9]|1[0-2])",r["period"],re.I):
            raise ValueError("A monthly comparison needs explicit year and M01–M12 observations.")
        stamp=r["year"]+"-"+r["period"][1:]
        val=number(r["value"])
        if val<=0 or stamp in dated:
            raise ValueError("Supply one positive index observation per month for this series.")
        dated[stamp]=val
    if len(dated)<2:
        raise ValueError("A price-index change needs two dated index values for the same series.")
    first,last=min(dated),max(dated)
    change=(dated[last]/dated[first]-1)*100
    name=next(iter(series))
    return f"In your extract, BLS series {name} moved from {dated[first]} index points in {first} to {dated[last]} in {last}, a {change:+.2f}% change. This measures index movement. A supplier price requires a dated quote.", [(name+" "+p,str(v),"index points",p,None) for p,v in sorted(dated.items())]


def baci(q):
    rows=table(q,{"t","k","i","j","v"})
    groups={(r["t"],r["k"].zfill(6)) for r in rows}
    if len(groups)!=1:
        raise ValueError("Compare one year and one six-digit HS category at a time using the same HS revision.")
    year,code=next(iter(groups))
    if not re.fullmatch(r"\d{4}",year) or not re.fullmatch(r"\d{6}",code):
        raise ValueError("Supply the year and six-digit commodity code.")
    parsed={}
    for r in rows:
        pair=(r["i"],r["j"])
        if pair not in (("156","842"),("842","156")):
            continue
        if pair in parsed:
            raise ValueError("Several records describe the same year, commodity and route. Confirm their HS revision and source edition.")
        v=number(r["v"])
        if v < 0:
            raise ValueError("Confirm the negative trade value in the supplied record.")
        parsed[pair]=v
    if not parsed:
        raise ValueError("Supply China (156) and USA (842) as exporter and importer for the selected route.")
    obs=[("China → USA" if exp=="156" else "USA → China",str(val),"thousand USD",year,"USD") for (exp,_),val in parsed.items()]
    figures=", ".join(f"{label} USD {number(value)*1000:,.2f}" for label,value,*_ in obs)
    return f"Your BACI extract for HS {code}, {year}, reports {figures}. These are bilateral goods values across the whole category. Omitted flows are unknown. A transaction price and SKU sales need separate records.",obs


def retail(q):
    rows=table(q,{"quantity","invoicedate"})
    required=({"invoiceno","unitprice"} if "invoiceno" in rows[0] else {"invoice","price"})
    if not required.issubset(rows[0]):
        raise ValueError("Supply InvoiceNo and UnitPrice, or Invoice and Price, with Quantity and InvoiceDate.")
    invoice_col,price_col=("invoiceno","unitprice") if "invoiceno" in rows[0] else ("invoice","price")
    sold=returned=Decimal(0)
    obs=[]
    for n,r in enumerate(rows,1):
        qty,price=number(r["quantity"]),number(r[price_col])
        if qty!=qty.to_integral_value() or price<0 or not r[invoice_col] or not r["invoicedate"]:
            raise ValueError("Verify each invoice number, date, unit count and nonnegative unit price.")
        if r.get("currency","GBP").upper()!="GBP":
            raise ValueError("Confirm the currency. Original UCI Online Retail II unit prices are in GBP.")
        cancelled=r[invoice_col].upper().startswith("C") or qty<0
        value=abs(qty)*price
        if cancelled:
            returned+=value
        else:
            sold+=value
        obs.append((f"Invoice {r[invoice_col]}, supplied row {n}",f"{qty} × GBP {price}","items × GBP per item",r["invoicedate"],"GBP"))
    return f"The supplied historical invoice rows show GBP {sold:,.2f} in positive sales and GBP {returned:,.2f} in cancellations or returns. Net merchandise value is GBP {sold-returned:,.2f} across these {len(rows)} rows. This sample cannot establish current market demand.",obs


def food(q):
    start=q.find("{")
    if start<0:
        raise ValueError("Paste one branded FoodData Central JSON record with its fdcId, gtinUpc, brandOwner or brandName, and description. Include the barcode and brand from your label separately.")
    try:
        row=json.JSONDecoder().raw_decode(q[start:])[0]
    except json.JSONDecodeError as exc:
        raise ValueError("Paste a complete FoodData Central JSON record.") from exc
    if not isinstance(row,dict):
        raise ValueError("Supply one branded food record at a time.")
    code=str(row.get("gtinUpc") or "")
    brand=str(row.get("brandName") or row.get("brandOwner") or "")
    identity=str(row.get("fdcId") or "")
    description=str(row.get("description") or "")
    if not re.fullmatch(r"\d{8,14}",code) or not re.fullmatch(r"\d+",identity) or not brand or not description:
        raise ValueError("The supplied food record needs a full barcode, brand, description and FDC ID.")
    label_code=re.search(r"(?:label barcode|barcode on label)\s*[:=]\s*(\d+)",q[:start],re.I)
    label_brand=re.search(r"(?:label brand|brand on label)\s*[:=]\s*([^\r\n]+)",q[:start],re.I)
    matched=label_code and label_brand and label_code[1]==code and label_brand[1].strip().casefold()==brand.casefold()
    finding="The label barcode and brand match the supplied record." if matched else "A match to your package is unconfirmed. Check the exact barcode and brand against the package."
    return f"The supplied FDC record {identity} identifies {description} from {brand}, barcode {code}. {finding} A retail price, sale or import approval requires its own evidence.",[(f"FDC {identity}",code,"barcode",row.get("publicationDate"),None)]


def dataset_result(payload):
    from product_grounding import result
    q=payload.get("query","")
    if re.search(r"\bBACI\b",q,re.I):
        title,reader="CEPII BACI trade values",baci
    elif re.search(r"\bBLS\b",q,re.I) and re.search(r"series|index|price|indices",q,re.I):
        title,reader="BLS price-index observations",bls
    elif re.search(r"\b(?:UCI.*retail|online retail II)\b",q,re.I):
        title,reader="UCI historical retail transactions",retail
    elif re.search(r"FoodData Central|\bFDC record\b",q,re.I):
        title,reader="Branded food identity",food
    else:
        return None
    stamp=now()
    try:
        answer,observations=reader(q)
    except (ValueError,csv.Error) as exc:
        return result(payload,title,str(exc),[],stamp,str(exc))
    items=[{"label":key,"value":val,"recordLocator":key,"source":"User-supplied extract","checkedAt":stamp,
            "status":"user-provided","observationDate":date,"unit":unit,"currency":currency,
            "conditions":"Scope is limited to the rows supplied in this conversation."}
           for key,val,unit,date,currency in observations]
    return result(payload,title,answer,[{"title":"Supplied records","items":items}],stamp,
                  "Confirm the original release and product scope before applying this evidence to an order.")

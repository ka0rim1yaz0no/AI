"""Calculate a carrier's supplied rate for its stated shipment and charging rules."""
import hashlib
import json
import re
from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP, localcontext

from sources import now


HEADER = re.compile(r"^\s*(?:freight (?:rate )?worksheet|carrier rate worksheet|运费计算表)\s*[:：]?\s*$",re.I|re.M)
MODES = {s.casefold():s for s in ("Express","Standard parcel","Air","Dropshipping","LCL","FCL")}
NUM = re.compile(r"\d{1,8}(?:\.\d{1,6})?")
LABS = {"origin":"ship-from location", "destination":"delivery location", "source":"authorized carrier record identifier",
        "rate":"rate and currency", "service":"quoted carrier service","mode":"transport mode","units":"purchased units",
        "date":"quote date", "expiry":"valid-through date","direction":"quote direction (CN_US or US_CN)",
        "scope":"door-to-door, port-to-port or named partial leg", "coverage":"base only or all-in freight",
        "cartons":"identical carton count","dimensions":"packed dimensions and unit","weight":"actual weight per carton and unit",
        "divisor":"carrier dimensional divisor","dimension rounding":"carrier dimension rounding rule",
        "weight rounding":"carrier billed-weight rounding rule","billing":"per carton or per shipment weight basis",
        "containers":"container count","equipment":"container type","kg per cbm":"quoted W/M conversion",
        "minimum wm":"minimum revenue tons or 0","minimum charge":"minimum shipment charge or 0",
        "conditions":"rate eligibility, included charges and exclusions"}


class Incomplete(ValueError):
    pass


def fields_from(text):
    fields = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([\w ]{2,30})\s*[:：=]\s*(.{1,350})\s*",line)
        if not match:
            continue
        key = match[1].strip().casefold()
        value = match[2].strip()
        if key in fields and fields[key] != value:
            raise Incomplete(f"The record contains different values for {key}.")
        fields[key] = value
    return fields


def number(raw, *, zero=False):
    if not NUM.fullmatch(raw):
        raise Incomplete("Use a nonnegative decimal number for each numeric field.")
    value = Decimal(raw)
    if value==0 and not zero:
        raise Incomplete("This measurement or rate must be positive.")
    return value


def count(raw):
    if not re.fullmatch(r"[1-9]\d{0,6}",raw):
        raise Incomplete("Use a positive whole number for cartons, containers and units.")
    return int(raw)


def day(raw):
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d",raw):
            return date.fromisoformat(raw)
    except ValueError:
        pass
    raise Incomplete("Use valid YYYY-MM-DD dates for this carrier rate.")


def rounding(text, unit):
    if text.casefold()=="exact":
        return lambda x:x
    parts = re.fullmatch(r"(up|nearest)\s+("+NUM.pattern+r")\s*"+unit,text,re.I)
    if not parts:
        raise Incomplete(f"Supply the carrier's rounding rule as exact, up N {unit}, or nearest N {unit}.")
    increment = number(parts[2])
    policy = ROUND_CEILING if parts[1].lower()=="up" else ROUND_HALF_UP
    return lambda value:(value/increment).to_integral_value(rounding=policy)*increment


def fmt(value):
    return format(value,"f").rstrip("0").rstrip(".") if "." in format(value,"f") else format(value,"f")


def calculate(text, active_direction, stamp=None):
    with localcontext() as ctx:
        ctx.prec=80
        return _calculate(text, active_direction, stamp)


def _calculate(text, active_direction, stamp):
    f = fields_from(text)
    stamp = stamp or now()
    today = day(stamp[:10])
    def need(key):
        if not f.get(key):
            raise Incomplete("Missing "+LABS.get(key,key)+".")
        return f[key]
    mode = MODES.get(need("mode").casefold())
    if mode is None:
        raise Incomplete("Choose Express, Standard parcel, Air, Dropshipping, LCL or FCL for the quoted service.")
    quote_route = need("direction").upper()
    if quote_route!=active_direction or active_direction not in ("CN_US","US_CN"):
        raise Incomplete("The quoted trade direction must match the selected trade direction.")
    origin, destination, service = need("origin"), need("destination"), need("service")
    if origin.casefold() == destination.casefold():
        raise Incomplete("The quoted shipment needs distinct origin and destination locations.")
    source, scope, conditions = need("source"), need("scope"), need("conditions")
    coverage = need("coverage").casefold()
    if coverage not in ("base only","all-in freight"):
        raise Incomplete("Use base only or all-in freight for the coverage stated by the carrier.")
    issued, expires = day(need("date")), day(need("expiry"))
    ship_day = day(f["ship date"]) if f.get("ship date") else today
    if issued>today or not issued<=max(today,ship_day)<=expires or ship_day<issued:
        raise Incomplete("The carrier rate is outside its documented issue and validity dates for this shipment.")
    units = count(need("units"))
    amount = re.fullmatch(r"(USD|CNY)\s+("+NUM.pattern+r")\s*/\s*(kg|lb|wm|container)",need("rate"),re.I)
    if not amount:
        raise Incomplete("Give the published USD or CNY rate per kg, lb, W/M unit (wm), or container.")
    currency, unit = amount[1].upper(), amount[3].casefold()
    rate = number(amount[2])
    observations = []
    if mode=="FCL":
        if unit!="container":
            raise Incomplete("The FCL worksheet needs the quoted rate per container and equipment type.")
        billed = Decimal(count(need("containers")))
        equipment = need("equipment")
        size = f"{fmt(billed)} × {equipment}"
    else:
        cartons = count(need("cartons"))
        dims = re.fullmatch(r"("+NUM.pattern+r")\s*[x×]\s*("+NUM.pattern+r")\s*[x×]\s*("+NUM.pattern+r")\s*(cm|in)",need("dimensions"),re.I)
        weight = re.fullmatch(r"("+NUM.pattern+r")\s*(kg|lb)",need("weight"),re.I)
        if not dims or not weight or (dims[4].lower(),weight[2].lower()) not in (("cm","kg"),("in","lb")):
            raise Incomplete("Use three packed dimensions in cm with kg, or inches with lb, for each identical carton.")
        axis = dims[4].lower()
        mass = weight[2].lower()
        actual = number(weight[1])
        round_axis = rounding(need("dimension rounding"),axis)
        l,w,h = (round_axis(number(x)) for x in dims.groups()[:3])
        if min(l,w,h)<=0:
            raise Incomplete("The rounded dimensions must remain positive.")
        size = f"{cartons} identical carton(s), {dims[0]}, {weight[0]} each"
        observations.append(("Actual shipment weight",f"{fmt(actual*cartons)} {mass}"))
        if mode=="LCL":
            if axis!="cm" or unit!="wm":
                raise Incomplete("The LCL worksheet needs cm, kg, and the published rate per W/M unit.")
            cbm = l*w*h*cartons/1_000_000
            wt = actual*cartons/number(need("kg per cbm"))
            billed = rounding(need("weight rounding"),"wm")(max(cbm,wt,number(need("minimum wm"),zero=True)))
            observations.append(("Packed volume",f"{fmt(cbm)} m³"))
        else:
            if unit!=mass:
                raise Incomplete("Match the rate's weight unit to the packed weight and dimensional divisor.")
            expected_unit=axis+"3/"+mass
            divisor = re.fullmatch(r"("+NUM.pattern+r")\s*"+re.escape(expected_unit),need("divisor").replace("³","3"),re.I)
            if not divisor:
                raise Incomplete("Include the quoted divisor and its units, for example cm3/kg or in3/lb.")
            dimensional = l*w*h/number(divisor[1])
            observations.append(("Dimensional weight per carton",f"{fmt(dimensional.quantize(Decimal('0.000001'),rounding=ROUND_HALF_UP))} {mass}"))
            round_weight = rounding(need("weight rounding"),mass)
            basis = need("billing").casefold()
            if basis not in ("per carton","per shipment"):
                raise Incomplete("Specify whether the carrier rounds per carton or per shipment.")
            larger = max(actual,dimensional)
            billed = round_weight(larger)*cartons if basis=="per carton" else round_weight(larger*cartons)
    if billed<=0:
        raise Incomplete("The carrier's rounding rule produced no positive billable quantity.")
    if ((f.get("min billable") and billed<number(f["min billable"],zero=True)) or
            (f.get("max billable") and billed>number(f["max billable"]))):
        raise Incomplete("The shipment is outside the rate's documented billable quantity tier.")
    observations.append(("Billable quantity",f"{fmt(billed)} {unit}"))
    minimum = number(need("minimum charge"),zero=True)
    base = max(billed*rate,minimum)
    freight_total = base
    components = []
    for field in ("fuel surcharge","origin handling","destination handling","last mile","transport surcharge"):
        raw = f.get(field)
        if not raw:
            continue
        if percentage:=re.fullmatch(r"("+NUM.pattern+r")\s*%\s+of base",raw,re.I):
            extra = base*number(percentage[1],zero=True)/100
        elif literal:=re.fullmatch(currency+r"\s+("+NUM.pattern+r")",raw,re.I):
            extra = number(literal[1],zero=True)
        else:
            raise Incomplete(f"{field.capitalize()} needs a {currency} shipment amount or a percentage explicitly applied to the base.")
        # Preserve the documented basis and full precision until the shipment currency is rounded.
        freight_total += extra
        components.append(field+" "+raw)
        observations.append((field.capitalize(),f"{currency} {fmt(extra)}"))
    cost = freight_total.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    # A partial transport leg can be compared but cannot supply all transport in landed cost.
    full = (coverage=="all-in freight" and scope.casefold()=="door-to-door" and
            f.get("included nonfreight","").casefold()=="none")
    formula = f"max({fmt(billed)} {unit} × {currency} {fmt(rate)}/{unit}, {currency} {fmt(minimum)} shipment minimum)"
    if components:
        formula+=" + "+" + ".join(components)
    formula+=f" = {currency} {cost}"
    quote = {"cost":str(cost),"units":units,"currency":currency,"size":size,"route":origin+" → "+destination,
             "scope":scope,"exclusions":conditions,"date":issued.isoformat(),"expiry":expires.isoformat(),"source":source,
             "delivery":f.get("transit","Unspecified"),"direction":active_direction,"serviceName":service,
             "status":"user-provided","checkedAt":stamp,"worksheet":True,"completeTransport":full,
             "rules":f,"observations":observations,"formula":formula,
             "ruleSignature":hashlib.sha256(json.dumps(f,sort_keys=True,ensure_ascii=False).encode()).hexdigest()}
    return mode,quote


def answer(payload):
    q = payload.get("query","")
    if not HEADER.search(q):
        return None
    stamp = now()
    try:
        mode, quote = calculate(q,payload["direction"],stamp)
    except Incomplete as exc:
        return {"kind":"general","title":"Freight rate worksheet","query":q,"direction":payload["direction"],
                "answer":"Freight worksheet: "+str(exc),"checkedAt":stamp,"sources":[],"warnings":[],"clarifications":[]}
    label = "Quoted freight calculation" if quote["completeTransport"] else "Quoted freight subtotal"
    rows = [{"label":name,"value":value,"status":"calculated","checkedAt":stamp,"recordLocator":quote["source"],
             "formula":quote["formula"] if name==label else None,"conditions":quote["route"]+" · "+quote["serviceName"]+" · "+quote["exclusions"],
             "source":"Calculation from user-provided carrier record","quantity":quote["units"],"effectiveDate":quote["date"]}
            for name,value in [*quote["observations"],(label,quote["currency"]+" "+quote["cost"])]]
    from product_grounding import result
    summary=label+" for "+quote["serviceName"]+" from "+quote["route"]+". "+quote["formula"]+". "+quote["exclusions"]
    if not quote["completeTransport"]:
        summary += " Remaining freight legs and surcharges require their own records."
    report=result(payload,"Freight worksheet · "+quote["serviceName"],summary,[{"title":"Carrier rate worksheet","items":rows}],
                  stamp,"Confirm the carrier record still applies to the shipment before using it in a landed total.")
    report["sections"].append({"title":"Supplied carrier record","items":[{"label":key.capitalize(),"value":value,
        "source":quote["source"],"status":"user-provided","recordLocator":quote["source"]+" · "+key,
        "effectiveDate":quote["date"],"expiry":quote["expiry"],"checkedAt":stamp,"shippingTerms":quote["scope"]}
        for key,value in quote["rules"].items()]})
    report["freightQuotes"]={mode:quote}
    report["economicInputs"]={"quantity":quote["units"],"currency":quote["currency"],"shippingOrigin":quote["rules"]["origin"]}
    return report

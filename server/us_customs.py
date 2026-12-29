"""Public US tariff evidence. A planning estimate never changes a merchant quote."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import html
import json
import logging
from pathlib import Path
import re
import threading
import time
from urllib.request import build_opener, HTTPRedirectHandler
from urllib.error import URLError
from urllib.parse import urlsplit

from site_products import boundary
from sources import now

ARCHIVE = "https://www.usitc.gov/harmonized_tariff_information/hts/archive/list"
USTR = "https://ustr.gov/themes/custom/ustr2021/tariff/hts_new.json"
CBP = "https://content.govdelivery.com/accounts/USDHSCBP/bulletins/421d887"
EXCEPTIONS = "https://content.govdelivery.com/attachments/USDHSCBP/2026/07/23/file_attachments/3723786/Forced%20Labor%20HTS%20LIST.pdf"
FEES = "https://www.govinfo.gov/content/pkg/FR-2026-07-31/html/2026-15530.htm"
ROUNDING = "https://www.ecfr.gov/current/title-19/chapter-I/part-159/subpart-A/section-159.3"
VALUATION = "https://www.ecfr.gov/current/title-19/chapter-I/part-152/subpart-E/section-152.102"
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="us-schedule")
_FILES = ThreadPoolExecutor(max_workers=3, thread_name_prefix="us-schedule-files")
_LOCK = threading.Lock()
_CACHE = None
LOG = logging.getLogger(__name__)


class _FixedEndpoint(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _read_once(url, limit):
    # Only fixed agency files. No seller URLs, search terms or addresses leave the server.
    with build_opener(_FixedEndpoint).open(url, timeout=9) as response:
        data = response.read(limit + 1)
        if response.status != 200 or len(data) > limit:
            raise ValueError("Unexpected agency response")
        return data


def _read(url, limit):
    # A single slow public file should not erase every user's tax scenario.
    # Retry only network timeouts, never an HTTP denial or invalid data.
    try:
        return _read_once(url,limit)
    except (TimeoutError,URLError) as error:
        if not isinstance(getattr(error,"reason",error),TimeoutError):
            raise
        return _read_once(url,limit)


def _edition(page, today):
    found = re.search(r'>(\d{4} HTS (?:Revision \d+|Basic Edition)) \(([A-Za-z]+ \d{1,2}, \d{4})\)'
                      r'.{0,1600}?href="(/sites/default/files/tata/hts/hts_[a-z0-9_]+_json\.json)"', page, re.S)
    if not found:
        raise ValueError("No dated USITC release")
    day = datetime.strptime(found[2], "%B %d, %Y").date()
    if not timedelta() <= today-day < timedelta(days=90):
        raise ValueError("USITC release needs review")
    return {"edition":found[1], "effective":day.isoformat(), "file":"https://www.usitc.gov"+found[3]}


def _index(rows, actions, exemptions):
    lines, parents, by_name, duties = {}, {}, defaultdict(set), defaultdict(list)
    for row in actions:
        code = str(row.get("HTS_id","")).zfill(8)
        if code.isdigit():
            duties[code].append(row)
    for row in rows:
        code = (row.get("htsno") or "").replace(".","")
        if not code.isdigit():
            continue
        label = html.unescape(re.sub("<[^>]+>", "", row.get("description") or "")).strip()
        general = (row.get("general") or "").strip()
        if len(code) == 8 and general:
            parents[code] = general
        if code.startswith("99") or len(code) != 10:
            continue
        lines[code] = (label, general or parents.get(code[:8], ""))
        # Build an inverted search index from the schedule, not a model or brand allowlist.
        for token in _words(label):
            if len(token) > 3:
                by_name[token].add(code)
    return dict(lines=lines, parents=parents, index=by_name, actions=duties,
                exemptions={k:set(v) for k,v in exemptions.items()})


def _download():
    stamp = datetime.now(timezone.utc)
    exceptions = _FILES.submit(_read, EXCEPTIONS, 650000)
    actions_file = _FILES.submit(_read, USTR, 6500000)
    meta = _edition(_read(ARCHIVE, 450000).decode(), stamp.date())
    schedule_file = _FILES.submit(_read, meta["file"], 24000000)
    data = json.loads(Path(__file__).with_name("cbp_exclusions.json").read_text(encoding="utf-8"))
    if (data["source"] != EXCEPTIONS or sha256(exceptions.result()).hexdigest() != data["sha256"]
            or set(data["headings"]) != {"9903.05.86","9903.05.87","9903.05.88","9903.05.89"}):
        raise ValueError("CBP changed the exception schedule")
    actions = json.loads(actions_file.result())
    rows = json.loads(schedule_file.result())
    if len(actions) < 9000 or len(rows) < 24000:
        raise ValueError("Incomplete tariff records")
    schedule = _index(rows, actions, data["headings"])
    return {**meta, **schedule, "checkedAt":now()}


def start():
    """One background refresh for all users. Briefly back off on an upstream failure."""
    global _CACHE
    with _LOCK:
        if _CACHE:
            started, task = _CACHE
            if not task.done() or time.monotonic()-started < (90 if task.exception() else 10800):
                return task
        task = POOL.submit(_download)
        _CACHE = time.monotonic(), task
        return task


def _words(text):
    return {w if w.endswith("ss") else w.removesuffix("s") for w in re.findall(r"[a-z]{3,}", text.lower())} - {
        "with","other","for","from","and","product","set","any","including","the","kit","type","part"}


def _generic_line(schedule, query):
    """Match short commodity names, including variants described by multiple statistical suffixes."""
    words = _words(query)
    if not words:
        return None
    hits = set()
    for word in words:
        for code in schedule["index"].get(word, ()):
            label = schedule["lines"][code][0]
            if (re.search(r"\b(?:other|parts?|except|not|excluding|valued|used for|solely|accessories)\b",label,re.I)
                    or re.match(r"(?:of|for|in|containing|with)\b",label,re.I)):
                continue
            # A heading can identify the whole article before giving examples.
            main = re.split(r",\s*including\b|\s*\(\d{3}\)", label, flags=re.I)[0]
            terms = _words(main)
            if (not terms or re.search(r"\b(?:and|or|for)\b",main,re.I)
                    or not terms <= words or len(words-terms)>2):
                continue
            if len(terms)==1:
                # Independent concordance for short names that could be a
                # material or part, e.g. "of flashlights" vs "flashlights".
                actions = schedule["actions"].get(code[:8], ())
                if len(actions)!=1 or not terms <= _words(actions[0].get("description","")):
                    continue
                if words-terms-{"electric","manual","portable","handheld","rechargeable","led"}:
                    continue
                if not re.search(r"\b[a-z]{4,}s\b",main,re.I):
                    continue
            hits.add(code)
    return next(iter(hits)) if len(hits)==1 else None


def _line(schedule, query, title):
    """Candidate only. Require exact model matching upstream and reject accessory collisions."""
    text = (query + " " + title).lower()
    supplied = re.search(r"\bhts(?:us)?[ #:-]*(\d{4}\.?\d{2}\.?\d{2}(?:\.?\d{2})?)\b", query, re.I)
    if supplied:
        key = supplied[1].replace(".","")
        hits = [k for k in schedule["lines"] if k.startswith(key)]
        return (hits[0], "User-specified tariff line") if len(hits)==1 else (None,None)
    if re.search(r"\b(?:spare|replacement|parts?|accessor(?:y|ies)|tips? only|keycaps?|covers?|"
                 r"compatible with|adapt(?:e|o)r for|cases? for|holders? for)\b",text):
        return None,None
    # Common merchandise classes need context beyond the short statistical suffix.
    rules = (
        (r"\bsoldering (?:iron|gun)s?\b", r"\b(?:gas|butane|tips?|stand|holder|sponge|heater|cleaner)s?\b",
         "8515110000", "Assumes the electric soldering iron is the main item in the kit"),
        (r"\b(?:computer|gaming|mechanical|usb|bluetooth|wireless) keyboards?\b",
         r"\b(?:piano|midi|switch|switches|barebones|key caps?|case|cover|keyboard kit)\b",
         "8471602000", "Complete computer keyboard, sold separately"),
        (r"\b(?:ceramic|stoneware|earthenware)(?: coffee)? mugs?\b",
         r"\b(?:bone china|porcelain|travel|pewter|lid|insulated|plastic|steel)\b",
         "6912004400", "Non-porcelain ceramic household mug without a pewter lid"),
    )
    for wanted, reject, key, reason in rules:
        if re.search(wanted, text):
            return (key,reason) if key in schedule["lines"] and not re.search(reject,text) else (None,None)
    matched = _generic_line(schedule, query)
    if matched:
        return matched, "Matched the product name to a single tariff description"
    return None,None


def _format(code):
    return ".".join(filter(None, (code[:4],code[4:6],code[6:8],code[8:])))


def _percent(value):
    if value.lower()=="free":
        return Decimal(0)
    found = re.fullmatch(r"(\d+(?:\.\d+)?)%", value)
    if found:
        return Decimal(found[1])


def _addon(schedule, code):
    line = schedule["parents"].get(code,"")
    match = re.fullmatch(r"The duty provided in the applicable subheading (?:plus|\+) (\d+(?:\.\d+)?%)",line,re.I)
    return _percent(match[1]) if match else None


def _rates(s, code, day):
    label, base = s["lines"][code]
    standard = _percent(base)
    actions = s["actions"].get(code[:8],[])
    if standard is None or len(actions)!=1 or day < "2026-07-24":
        return None
    action = actions[0]
    match = re.match(r"List ([1234]) .*?(\d+(?:\.\d+)?)% duties\b", action["action_description"], re.I)
    if not match or action.get("note") or "increasing" in action["action_description"].lower():
        return None
    rate = Decimal(match[2])
    heading = {"1":"99038801","2":"99038802","3":"99038803","4":"99038815"}[match[1]]
    if rate == 0 and match[1]=="4":
        heading = None
    elif _addon(s,heading)!=rate:
        return None
    excluded = [k for k,v in s["exemptions"].items() if code in v or code[:8] in v]
    if "9903.05.86" in excluded:
        forced = Decimal(0)
        forced_heading = "9903.05.86"
    elif excluded:
        # The remaining exceptions have specific end-use or article tests.
        return None
    else:
        forced = _addon(s,"99030531")
        forced_heading = "9903.05.31"
    if forced is None:
        return None
    return [
        ("General duty",_format(code),standard),
        ("China Section 301",_format(heading) if heading else "USTR List 4",rate),
        ("Section 301 · July 2026",forced_heading,forced),
    ]


def _cash(n):
    return n.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)


def _cost(price, shipping, tax, rates, day, *, covered=False, excluded=False):
    value = Decimal(str(price)).quantize(Decimal("1"),rounding=ROUND_HALF_UP)
    components = [{"name":name,"code":code,"rate":float(pct),"amount":float(_cash(value*pct/100))}
                  for name,code,pct in rates]
    duty = sum(Decimal(str(c["amount"])) for c in components)
    # A tariff schedule tells us what the duty could be. Only the terms of
    # this offer say whether the buyer still owes a separate duty payment.
    status="included" if covered else "separate" if excluded else "unknown"
    answer = dict(customsValue=int(value),components=components,duty=float(duty),dutyStatus=status,
                  rate=float(sum(r[2] for r in rates)))
    if covered:
        # The tariff may still apply to the seller. There is no separate
        # buyer amount to add when the merchant explicitly includes it.
        answer.update(duty=0.0, components=[{k:v for k,v in c.items() if k!="amount"} for c in components])
        duty=Decimal("0.00")
    if shipping is not None:
        answer["itemAndShipping"]=float(_cash(Decimal(str(price))+Decimal(str(shipping))))
    if shipping is not None and tax is not None:
        answer["beforeSeparateDuty"]=float(_cash(Decimal(str(price))+Decimal(str(shipping))+Decimal(str(tax))))
        with_duty = _cash(Decimal(str(price))+Decimal(str(shipping))+Decimal(str(tax))+duty)
        answer["withDuty"] = float(with_duty)
        # withDuty remains the tariff scenario for older reports. Keep
        # unconfirmed charges out of the default amount and seller order.
        answer["comparisonAmount"] = answer["beforeSeparateDuty"] if status=="unknown" else answer["withDuty"]
        if status=="unknown":
            answer["ifDutyExtra"]={"duty":float(duty),"total":float(with_duty)}
        # Conditional US automated informal entry only. Never charge this to every parcel.
        if not covered and "2026-10-01"<=day<"2027-10-01" and value<=2500:
            answer.update(entryFee=2.77, informalTotal=float(with_duty+Decimal("2.77")))
    return answer


def _money(value):
    return type(value) in (int,float) and 0 <= value <= 1e8 and _cash(Decimal(str(value))) == Decimal(str(value))


def _ali_options(supplier, postal, clock, query):
    """Keep ZIP, city and country observations in separate pools."""
    from ali_regular import _partial_checkout
    from ali_sourcing import _mainland, _fresh
    from ali_variant_tables import option_match
    from aliexpress_offers import item_url
    ranked = supplier.get("chinaSourcing",{}).get("offers",[])
    seen = {(item_url(r.get("url")),r.get("sku")) for r in ranked}
    locations={}
    sellers=defaultdict(set)
    for row in [*supplier.get("storefrontOffers",()),*ranked,*supplier.get("liveOptions",())]:
        if not _fresh(row.get("checkedAt"),clock):
            continue
        item=item_url(row.get("url"))
        seller=(row.get("seller") or row.get("store") or "").strip().casefold()
        if item and seller:
            sellers[item].add(seller)
            if row.get("sellerCountry"):
                locations[item,seller]=row["sellerCountry"]
    for row in ranked:
        if (len(sellers[item_url(row.get("url"))])==1 and row.get("priceBasis")=="regular"
                and row.get("role") in ("manufacturer","store")):
            yield row,row["role"],"zip"
    for row in supplier.get("liveOptions",()):
        item=item_url(row.get("url"))
        if (not item or len(sellers[item])!=1 or (item,row.get("sku")) in seen
                or row.get("sourceMethod")!="Omkar"
                or row.get("priceBasis") not in ("regular","standard-sale")
                or row.get("originCountry") not in ("CN",None)
                or not _mainland(row.get("shipsFrom")) or not row.get("variant")
                or not re.fullmatch(r"[1-9]\d{10,20}",str(row.get("sku","")))):
            continue
        if row.get("sellerCountry")=="CN":
            yield row,"store","country"
        # China dispatch does not establish where the shop is registered,
        # where the item was made or whether import duty is included.
        elif (row.get("newShopper") is False and row.get("shippingCountry")=="US"
                and row.get("shippingPostalCode") in (None,postal)
                and row.get("salesTax") is None and not row.get("taxConflict")
                and _money(row.get("countryShipping"))):
            yield row,"comparison-store","country"
    for row in supplier.get("storefrontOffers",()):
        basis=row.get("priceBasis")
        item=item_url(row.get("url"))
        if (len(sellers[item])!=1 or (item,row.get("sku")) in seen or basis not in ("regular","public-sale")
                or not row.get("variant") or row.get("sellerCountry")!="CN" or row.get("checkout")
                or row.get("originCountry") not in ("CN",None)
                or not option_match(query,row.get("title",""),row["variant"])):
            continue
        partial = _partial_checkout(row,postal)
        if (partial and "duty" in partial) or (row.get("partialCheckout") and not partial):
            continue
        if row.get("promotionEndsAt") and (boundary(row["promotionEndsAt"]) or clock)<=clock:
            continue
        city = postal=="97201" and row.get("city")=="Portland, OR" and not partial
        role = "store" if _mainland(row.get("shipsFrom")) else "store-location-only"
        yield ({**row,"shippingEstimate":partial["shipping"] if partial else None,
                "shippingPostalCode":postal if partial else None,
                "salesTax":partial.get("tax") if partial else None},role,"city" if city else "zip")
    # An independent record is never a checkout quote. It must identify the
    # same selected SKU and explicitly label the returning-buyer price.
    for row in supplier.get("skuChecks",()):
        stamp=boundary(row.get("trackedAt"))
        valid=boundary(row.get("trackedUntil"),True)
        if (row.get("sourceMethod")=="ChartBuy" and row.get("comparisonOnly") and row.get("trackedRegular")
                and stamp and valid and timedelta()<=clock-stamp<timedelta(days=7) and clock<valid
                and re.fullmatch(r"[1-9]\d{10,20}",str(row.get("sku","")))
                and row.get("variant") and option_match(query,row.get("title",""),row["variant"])
                and str(row.get("referenceUrl","")).startswith("https://www.chartbuy.com/products/")
                and row["referenceUrl"].endswith("-"+str(row.get("listingId"))+"-"+row["sku"])):
            country=locations.get((item_url(row.get("url")),(row.get("store") or "").strip().casefold()),row.get("sellerCountry"))
            yield {**row,"sellerCountry":country,"expiresAt":min(valid,stamp+timedelta(days=7),
                    boundary(row.get("expiresAt")) or valid).isoformat()},"tracker","country"


def _quotes(result, postal, clock):
    """AliExpress only. Never substitute an unrelated marketplace's prices or charges."""
    from product_prices import matches
    from ali_sourcing import _fresh, _mainland
    from ali_live_offers import _selected_match, _plug_text, _VOLTAGE
    from aliexpress_offers import _check_url
    supplier = result["supplier"]
    for row, role, scope in _ali_options(supplier,postal,clock,result["translatedQuery"]):
        title = row.get("title","")
        seller = row.get("seller") or row.get("store")
        url = row.get("url","")
        status = supplier.get("linkChecks",{}).get(url,{}).get("linkStatus")
        terms = (scope=="country" and role in ("store","comparison-store") and row.get("sourceMethod")=="Omkar"
                 and row.get("shippingPostalCode") in (None,postal) and bool(row.get("dutyBasis")))
        covered = terms and row.get("dutyIncluded") is True
        excluded = terms and row.get("dutyExcluded") is True
        if (not seller or not _check_url(url) or not _fresh(row.get("checkedAt"),clock)
                or row.get("condition","new") != "new" or row.get("usedPrice") is True
                or row.get("expiresAt") and (boundary(row["expiresAt"]) or clock)<=clock
                or row.get("currency","USD")!="USD" or not _money(row.get("price")) or not row["price"]
                or row.get("available") is False or row.get("inStock") is False or row.get("stock")==0
                or row.get("quantity",1)!=1 or row.get("shipsFromCountry") not in (None,"CN")
                or row.get("countryOfOrigin") not in (None,"China","CN")
                or row.get("shipsFrom") and not _mainland(row.get("shipsFrom"))
                or row.get("retailLinkStatus") in {"invalid","dead"}
                or status in {"invalid","dead"}
                or (status=="blocked" and scope=="zip")
                or any(row.get(k) for k in ("newShopper","promotion","conditionalPrice","couponCode",
                        "onePerShopper","conflict","dutyConflict","taxIncluded","ddp"))
                or row.get("dutyIncluded") and (not covered or excluded)
                or row.get("dutyExcluded") and not excluded
                or row.get("comparisonOnly") and role!="tracker"
                or row.get("duty") is not None or row.get("total") is not None
                or row.get("dutyTreatment") in ("included","domestic-conditional")
                or re.search(r"\b(?:DDP|tax included|dut(?:y|ies)[ -](?:paid|included))\b",title,re.I)):
            continue
        option = row.get("selectedOption") or row.get("variant") or ""
        selected=urlsplit(_check_url(url)).query
        if selected and selected.partition("=")[2]!=str(row.get("sku") or ""):
            continue
        requested = result["translatedQuery"]
        query = _plug_text(requested)
        selection = _plug_text(option)
        if option and not option.startswith("SKU ") and not _selected_match(
                query,title,selection):
            continue
        combined = title if option.lower() in title.lower() else title+" · "+option
        # A suffix such as "/ US plug" specifies a selection. The main
        # object matcher otherwise interprets it as a plug sold on its own.
        identity = combined if re.search(r"\bplug\b",requested,re.I) else re.sub(
            r"\s*/\s*(?:100V?\s*[-–]\s*240V\s+)?(?:US|EU|UK|AU) plug$", "", combined, flags=re.I)
        # After checking the selected SKU, keep its universal input annotation
        # from being read as a second model. Preserve the full evidence and
        # never strip a requested voltage, a fixed rating or a listing title.
        if (re.search(r"\bUS plug\b",query,re.I) and not _VOLTAGE.search(query)
                and not option.startswith("SKU ") and combined!=title):
            plain = re.sub(r"(^|/\s*)100\s*V?\s*-\s*240\s*V\s+(?=US plug$)",r"\1",selection,flags=re.I)
            if plain!=selection:
                identity = title+" · "+plain
        codes = re.findall(r"\b[a-z]{1,8}-\d+[a-z0-9]*(?:-[a-z0-9]+)+\b",requested,re.I)
        if any(not re.search(r"(?<![\w-])"+re.escape(c)+r"(?![\w-])",identity,re.I) for c in codes):
            continue
        if not matches(requested,identity,row):
            continue
        skip = row.get("shippingPostalCode")!=postal or not postal
        shipping = None if skip else row.get("shippingEstimate")
        if scope=="city":
            shipping=row.get("shipping")
        elif scope=="country":
            shipping=row.get("countryShipping") if row.get("shippingCountry")=="US" else None
        if not _money(shipping):
            shipping=None
        tax = None if skip else row.get("salesTax")
        if tax is not None and not _money(tax):
            continue
        yield {"title":combined,"url":url,"seller":seller,"price":row["price"],"platform":"AliExpress",
               "listingTitle":title, "dutyIncluded":covered,
               "dutyBasis":row.get("dutyBasis") if covered or row.get("dutyExcluded") else None,
               **{k:row[k] for k in ("dutyEvidence","dutyExcluded") if row.get(k)},
               "option":option,"checkedAt":row["checkedAt"],"role":role,"shipping":shipping,"scope":scope,
               "linkBlocked":status=="blocked",
               "priceBasis":row.get("priceBasis"),"originCountry":row.get("originCountry"),
               **{k:row[k] for k in ("promotionEndsAt","storeNumber","trackedAt","referenceUrl","sku","sellerCountry",
                    "variantSource","sourceMethod","locationCheckedAt") if row.get(k)},
               "service":row.get("shippingService") or row.get("shippingMethod"),
               "shippingLocator":row.get("shippingLocator"),"tax":tax,"taxSource":url if tax is not None else None,
               "expiresAt":min(boundary(row["checkedAt"])+timedelta(hours=1),
                               boundary(row.get("promotionEndsAt")) or clock+timedelta(hours=1),
                               boundary(row.get("expiresAt")) or clock+timedelta(hours=1)).isoformat()}


def assess(result, postal, quantity, schedule, at):
    from china_stores import _oregon_evidence
    from tradelane_shipping import SPECIAL_PURCHASE_TAX
    clock = boundary(at)
    supplier = result["supplier"]
    term = result["translatedQuery"]
    evidence = _oregon_evidence(supplier.get("generalTax") or result.get("chinaStores",{}).get("generalTaxEvidence"),postal,clock)
    day = at[:10]
    view = {"edition":schedule["edition"],"editionDate":schedule["effective"],"release":schedule["file"],
            "checkedAt":schedule["checkedAt"],"postalCode":postal,"quantity":quantity,"status":"classification",
            "archive":ARCHIVE,"actions":USTR,"notice":CBP,"exceptions":EXCEPTIONS,"fees":FEES,
            "rounding":ROUNDING,"valuation":VALUATION}
    candidates = []
    comparisons = []
    def identify(title):
        code, reason = _line(schedule,term,title)
        if not code:
            return None
        description, base = schedule["lines"][code]
        rates = _rates(schedule,code,day)
        line = {"hts":_format(code),"description":description,"classification":reason,"base":base,
                "lineUrl":"https://hts.usitc.gov/search?query="+_format(code)}
        if rates:
            line.update(components=[{"name":n,"code":c,"rate":float(v)} for n,c,v in rates],
                        rate=float(sum(r[2] for r in rates)))
        if not view.get("hts"):
            view.update(line,status="rates" if rates else "review")
        return line,rates

    identify("")
    if quantity == 1:
        for quote in _quotes(result,postal,clock):
            found = identify(quote["title"])
            if not found or not found[1]:
                continue
            line,rates = found
            if quote["tax"] is None and evidence and evidence.get("amount",0)==0 and not SPECIAL_PURCHASE_TAX.search(term+" "+quote["title"]):
                quote.update(tax=0,taxSource=evidence["recordUrl"],taxCheckedAt=evidence["checkedAt"])
            costs = _cost(quote["price"],quote["shipping"],quote["tax"],rates,day,covered=quote["dutyIncluded"],
                          excluded=bool(quote.get("dutyExcluded") and quote.get("dutyBasis")))
            if quote["role"]=="comparison-store":
                # Estimate only this exact SKU and service. Keep these out
                # of the preferred mainland seller and checkout rankings.
                if "withDuty" in costs:
                    comparisons.append({**quote,**line,**costs,"comparisonOnly":True,
                                        "originAssumed":quote.get("originCountry")!="CN"})
                continue
            candidates.append({**quote,**line,**costs})
    if comparisons:
        view["comparisonOffers"]=sorted(comparisons,key=lambda q:(
            q["dutyStatus"]=="unknown",q["comparisonAmount"],q["url"],q["sku"]))
    tracked=[r for r in candidates if r["role"]=="tracker"]
    if tracked:
        view["tracked"]=min(tracked,key=lambda r:("comparisonAmount" not in r,r.get("comparisonAmount",r["price"])))
    candidates=[r for r in candidates if r["role"]!="tracker"]
    if candidates:
        candidates.sort(key=lambda c:(c["priceBasis"]=="public-sale","withDuty" not in c,
                                      c["dutyStatus"]=="unknown",c["scope"]!="zip",c["role"]=="store-location-only",
                                      c.get("comparisonAmount",c["price"]),
                                      c["role"]!="manufacturer"))
        best = candidates[0]
        view.update({k:best[k] for k in ("hts","description","classification","lineUrl","base","components","rate")})
        view.update(status="estimate", quote=best)
        seen={best["seller"].casefold()}
        for other in candidates[1:]:
            seller=other["seller"].casefold()
            if (seller in seen or other["hts"]!=best["hts"] or "withDuty" not in other or
                    other["scope"]!=best["scope"] or other["option"].casefold()!=best["option"].casefold()):
                continue
            seen.add(seller)
            view.setdefault("otherOffers",[]).append(other)
            if len(seen)>=5:
                break
    elif not view.get("hts"):
        # A matching listing can identify the category even when its promotion cannot supply the price.
        from product_prices import matches
        from ali_variant_tables import option_match
        for row in [*supplier.get("liveOptions",()), *supplier.get("storefrontOffers",()), *supplier.get("skuChecks",()), *supplier.get("optionRecords",())]:
            if row.get("variant") and option_match(term,row.get("title",""),row["variant"]) and identify(row["title"]):
                break
            text = row.get("title","")+" "+row.get("variant","")
            if not re.search(r"\bplug\b",term,re.I):
                text=re.sub(r"\s*/\s*(?:US|EU|UK|AU) plug$", "", text, flags=re.I)
            if matches(term,text,row) and identify(text):
                break
    return view


def prepare_state_rule(result, postal, references):
    """Resolve the applicable state evidence before ranking seller delivery terms."""
    from china_stores import _general_tax, _oregon_evidence
    from tradelane_shipping import SPECIAL_PURCHASE_TAX
    supplier=result["supplier"]
    if (postal!="97201" or SPECIAL_PURCHASE_TAX.search(result.get("translatedQuery",""))
            or any(SPECIAL_PURCHASE_TAX.search(str(r.get("title",""))+" "+str(r.get("variant","")))
                   for key in ("storefrontOffers","optionRecords","liveOptions") for r in supplier.get(key,()))):
        return
    proof=result.get("chinaStores",{}).get("generalTaxEvidence")
    if not proof and (references or any(supplier.get(k) for k in ("storefrontOffers","skuChecks","liveOptions"))):
        try:
            proof=_general_tax(time.monotonic()+1.2)
        except Exception as error:
            LOG.warning("State sales tax check failed (%s)",type(error).__name__)
            return
    rule=_oregon_evidence(proof,postal,boundary(now()))
    if rule and rule.get("amount",0)==0:
        supplier["generalTax"]={"amount":0,"region":"Oregon",**rule}


def _state_rule(result, postal, at):
    """Sales tax is independent of whether a tariff classification is available."""
    from china_stores import _oregon_evidence
    from tradelane_shipping import SPECIAL_PURCHASE_TAX
    supplier = result["supplier"]
    proof = _oregon_evidence(supplier.get("generalTax") or
        result.get("chinaStores",{}).get("generalTaxEvidence"), postal, boundary(at))
    for field in ("liveOptions","variantChecks"):
        # Cached provider rows can be shared by concurrent lookups for other ZIPs.
        if field in supplier:
            supplier[field]=[dict(row) for row in supplier[field]]
    for row in [*supplier.get("liveOptions", ()),*supplier.get("variantChecks", ())]:
        row.pop("stateTaxRule", None)
        text = " ".join(str(s or "") for s in (result.get("translatedQuery"), row.get("title"), row.get("variant")))
        if (proof and _money(proof.get("amount",0)) and proof.get("amount",0)==0
                and proof.get("postalCode",postal)==postal and row.get("shippingCountry")=="US"
                and row.get("shippingPostalCode") in (None,postal)
                and row.get("originCountry") in (None,"CN") and row.get("countryOfOrigin") in (None,"CN","China")
                and row.get("title") and not SPECIAL_PURCHASE_TAX.search(text)
                and row.get("salesTax") is None and not row.get("taxIncluded") and not row.get("taxConflict")):
            row["stateTaxRule"] = {"postalCode":postal,"amount":0,"recordUrl":proof["recordUrl"],
                                   "checkedAt":proof["checkedAt"],"sourceName":proof["sourceName"]}


def _review_duties(result,postal,quantity,schedule,at):
    """Inspect every current selection independently, including non-ranking prices.

    An official schedule can price a scenario. It cannot substantiate a
    merchant's prepayment or a ZIP-specific shipment. No review is a quote.
    """
    from ali_live_offers import _selected_match, _plug_text
    from aliexpress_offers import item_url
    from ali_sourcing import _fresh
    from tradelane_shipping import TAX
    from delivery_scope import PORTLAND_ZIP
    supplier=result["supplier"]
    clock=boundary(at)
    term=result.get("translatedQuery","")
    for kind in ("liveOptions","variantChecks"):
        for row in supplier.get(kind,()):
            row.pop("dutyReview",None)
            if not postal or quantity!=1 or not term or not clock:
                continue
            welcome=kind=="variantChecks"
            expiry=boundary(row.get("expiresAt"))
            url=row.get("url")
            sku=row.get("sku")
            title,option=row.get("title"),row.get("variant")
            price=row.get("price")
            if (row.get("sourceMethod")!="Omkar" or not url or item_url(url)!=url
                    or not isinstance(sku,str) or not re.fullmatch(r"[1-9]\d{10,20}",sku)
                    or not row.get("store") or not title or not option
                    or not _fresh(row.get("checkedAt"),clock) or not expiry or expiry<=clock
                    or not _money(price) or not price or row.get("currency")!="USD"
                    or row.get("quantity",1)!=1 or row.get("newShopper") is not welcome
                    or welcome and (row.get("priceBasis")!="new-shopper" or not row.get("comparisonOnly"))
                    or not welcome and (row.get("priceBasis") not in ("regular","standard-sale")
                                        or row.get("comparisonOnly") or row.get("onePerShopper"))
                    or row.get("available") is False or row.get("inStock") is False or row.get("stock")==0
                    or row.get("condition","new")!="new" or row.get("shipsFrom")!="China"
                    or row.get("shippingCountry") not in ("US",None)
                    or row.get("shippingPostalCode") not in (None,postal)
                    or any(row.get(k) for k in ("conflict","couponCode","promotion","conditionalPrice","usedPrice"))
                    or supplier.get("linkChecks",{}).get(url,{}).get("linkStatus") in ("dead","invalid")
                    or not _selected_match(_plug_text(term),title,_plug_text(option))):
                continue
            included=bool(row.get("dutyBasis") and row.get("dutyIncluded") is True)
            separate=bool(row.get("dutyBasis") and row.get("dutyExcluded") is True)
            conflict=row.get("dutyConflict") or included and separate
            state="conflict" if conflict else "included" if included else "separate" if separate else "unknown"
            shipping=row.get("countryShipping") if row.get("shippingCountry")=="US" else None
            until=min(expiry,boundary(row["checkedAt"])+timedelta(hours=1))
            review={"status":state,"checkedAt":at,"expiresAt":until.isoformat(),"postalCode":postal,
                    "sku":sku,"seller":row["store"],"url":url,"sourceUrl":url+"?sku_id="+sku,
                    "price":price,"variant":option,"priceBasis":row["priceBasis"],
                    "service":row.get("shippingMethod"),"shipping":shipping if _money(shipping) else None,
                    "publicCheck":row.get("publicCheck","No seller description checked"),
                    "originAssumed":row.get("originCountry")!="CN"}
            row["dutyReview"]=review
            tax=row.get("stateTaxRule") or {}
            if (conflict or row.get("originCountry") not in (None,"CN")
                    or row.get("countryOfOrigin") not in (None,"CN","China") or row.get("taxConflict")
                    or row.get("shippingPostalCode") and row.get("duty") is not None):
                continue
            # Keep the dated state rule even when there is no matching HTS
            # line or the schedule cannot be opened. It proves only tax.
            if (postal==PORTLAND_ZIP and row.get("shippingCountry")=="US" and tax.get("postalCode")==postal
                    and _money(tax.get("amount")) and tax["amount"]==0 and _fresh(tax.get("checkedAt"),clock,24)
                    and tax.get("sourceName")=="Oregon Department of Revenue"
                    and str(tax.get("recordUrl")).casefold()==TAX.casefold()
                    and row.get("salesTax") is None and not row.get("taxIncluded")):
                review.update(tax=tax["amount"],taxSource=tax["recordUrl"])
            if not schedule:
                continue
            code,reason=_line(schedule,term,title+" "+option)
            rates=code and _rates(schedule,code,at[:10])
            if not rates:
                continue
            review.update(hts=_format(code),classification=reason,
                          lineUrl="https://hts.usitc.gov/search?query="+_format(code),
                          scheduleCheckedAt=schedule["checkedAt"],edition=schedule["edition"])
            if "tax" not in review or not row.get("shippingMethod") or not _money(shipping):
                continue
            costs=_cost(price,shipping,review["tax"],rates,at[:10],covered=included,excluded=separate)
            review.update({k:costs[k] for k in ("rate","customsValue","components","duty","withDuty")})


def finish(result, task, postal, quantity):
    if not task:
        return
    ranked = result["supplier"].get("chinaSourcing",{}).get("offers",[])
    has_quote=any("total" in r for r in ranked)
    schedule=None
    at=now()
    try:
        _state_rule(result, postal, at)
        schedule = task.result(timeout=1.25)
        if not has_quote:
            result["customs"] = assess(result,postal,quantity or 1,schedule,at)
    except Exception as error:
        LOG.warning("US schedule unavailable (%s)",type(error).__name__)
        if not has_quote:
            result["customs"] = {"status":"retry","archive":ARCHIVE}
    try:
        _review_duties(result,postal,quantity or 1,schedule,at)
    except (TypeError,KeyError,ValueError,AttributeError,ArithmeticError) as error:
        LOG.warning("Seller import terms could not be checked (%s)",type(error).__name__)

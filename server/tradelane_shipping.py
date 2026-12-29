"""Read one exact, physical OpenELAB variant and its published China-to-Oregon delivery terms."""
import json
import os
import re
import time
from threading import Lock
from datetime import datetime, timedelta
from decimal import Decimal
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qsl, urlencode, urlsplit

from checkout_merchants import USER_AGENT, _page_text, _retry_delay, fetch_record
from delivered_offers import (BUYER_EXCEPTION, DDP, PREPAID_AT_DOOR, SELLER_PAID, DELIVERED, FREIGHT, PREPAID,
                              cash, components, current_offer, fresh, same_publisher)
from delivery_scope import PORTLAND_ZIP
from evidence_prices import catalog_phrase
from marketplace_directory import record_restriction
from site_crawl import Robots, pace
from site_products import amount_key, boundary
from sources import SourceError, SourceHTTPError, clipped, now, products, read_public


STORE = "https://openelab.com"
POLICY = STORE + "/pages/shipping-order"
OREGON = "https://www.oregon.gov"
TAX = OREGON + "/dor/programs/businesses/Pages/Sales-Tax.aspx"
OREGON_GENERAL_TAX = re.compile(r"Oregon doesn['’]t have a general sales or use/transaction tax", re.I)
STREET_SCOPE = "contiguous united states street address"
SPECIAL_PURCHASE_TAX = re.compile(
    r"\b(?:alcohol(?:ic)?|beer|wine|spirits|whisk[ey]+|vodka|liqueur|brandy|rum|gin|cigarettes?|tobacco|"
    r"vapes?|vaping|nicotine|cannabis|marijuana|hemp|gasoline|diesel|fuel|automobiles?|vehicles?|motorcycles?|"
    r"suvs?|e[- ]?bikes?|bicycles?|precious metals?|deposit|excise)\b", re.I)
ELECTRONICS = re.compile(r"\b(?:soldering|robotics?|sensor|development board|dev board|microcontroller|"
                         r"oscilloscope|multimeter|electronics|lora|esp32|raspberry pi|iot|power supply|"
                         r"machine vision|lidar|camera module|display module|controller board|antenna)\b", re.I)
SPECIAL = re.compile(r"\b(?:e[- ]?bike|bicycle|vehicle|battery|batteries|deposit|excise|pre[- ]?order|"
                     r"refurbished|open[- ]box|used|backorder(?:ed)?|oversiz(?:e|ed)|freight only)\b", re.I)
ACCESSORY = re.compile(r"\b(?:accessor(?:y|ies)|replacement|spare|storage case|stand only|case only|tip only|"
                       r"compatible with|for use with|protective case|carrying case)\b", re.I)
MODEL = re.compile(r"(?<!\w)(?=[a-z\d-]*\d)[a-z\d]+(?:-[a-z\d]+)*(?!\w)", re.I)
KIT = re.compile(r"\b(?:kit|bundle|set)\b", re.I)
PUBLISHER = re.compile(r"\b(?:openelab|fnirsi|dfrobot|adafruit|pololu|seeed|m5stack|raspberry pi|esp32|"
                       r"waveshare|heltec|lilygo|robosense|livox|elegoo|hiwonder|mean well|elecrow)\b",re.I)
_shared = {}
_cache_lock = Lock()
_cooldown = {}


def _tokens(text):
    return set(re.findall(r"[a-z0-9]+", str(text).lower().replace("-", "")))


def _matches(query, title, brand, sku=""):
    if not query or not title or not brand or SPECIAL.search(query + " " + title):
        return False
    if _tokens(query) == _tokens(title) or _tokens(query) == _tokens(brand + " " + title):
        return True
    if ACCESSORY.search(title) and not ACCESSORY.search(query):
        return False
    requested = _tokens(query)
    if not _tokens(brand) <= requested:
        return False
    codes = {m[0].lower().replace("-", "") for m in MODEL.finditer(query)}
    actual = _tokens(title + " " + sku)
    if not codes or not codes <= actual:
        return False
    if KIT.search(query) and not (KIT.search(title) or re.search(r"\bwith\b.+(?:&|\band\b|\+)",title,re.I)):
        return False
    return requested - {"kit","bundle","set"} <= actual


def _candidates(records, query):
    if not isinstance(records,dict):
        return []
    result = []
    for item in records.get("resources",{}).get("results",{}).get("products",[])[:6]:
        if not isinstance(item,dict) or item.get("available") is not True:
            continue
        handle, title, brand = (item.get(k) for k in ("handle","title","vendor"))
        if (not all(isinstance(x,str) for x in (handle,title,brand)) or not re.fullmatch("[a-z0-9-]{1,180}",handle)
                or not _matches(query,title,brand)
                or not ELECTRONICS.search(title+" "+str(item.get("type","")))):
            continue
        result.append((handle,title,brand))
    return list(dict.fromkeys(result))


def _product_lead(url):
    """Use a listing URL as a locator. Never import a stored value or fetch an arbitrary URL."""
    if not isinstance(url,str) or len(url)>500:
        return None
    try:
        loc = urlsplit(url)
        fields = parse_qsl(loc.query,keep_blank_values=True,strict_parsing=True,max_num_fields=3)
    except ValueError:
        return None
    handle = re.fullmatch(r"/products/([a-z0-9-]{1,180})/?",loc.path)
    args = dict(fields)
    if (loc.scheme!="https" or loc.netloc!="openelab.com" or not handle or loc.fragment or len(args)!=len(fields)
            or args.keys()-{"country","currency","variant"} or args.get("country","US")!="US" or args.get("currency","USD")!="USD"
            or ("variant" in args and not re.fullmatch(r"[1-9]\d{0,18}",args["variant"]))):
        return None
    return handle[1],args.get("variant")


def _live_identity(page,handle,subject):
    matches = []
    for item in products(page.structured):
        name,brand = item.get("name"),item.get("brand")
        if not isinstance(name,str) or not isinstance(brand,dict) or not isinstance(brand.get("name"),str):
            continue
        if _matches(subject,name,brand["name"],str(item.get("sku") or "")) and ELECTRONICS.search(name+" "+str(item.get("category",""))):
            matches.append((handle,name,brand["name"]))
    if len(matches)!=1:
        raise SourceError("The supplied product page did not confirm this exact electronics model and package.")
    return matches[0]


def _variant(html, expected):
    # Shopify includes the current product and its variants in the product page's
    # analytics metadata. Parse the JSON without executing any merchant JavaScript.
    _,title,brand = expected
    start = re.search(r"\bvar meta\s*=\s*(?=\{\s*\"product\"\s*:)",html)
    if start:
        data = json.JSONDecoder().raw_decode(html,start.end())[0].get("product",{})
        variants = data.get("variants",[])
        if len(variants) == 1 and data.get("vendor") == brand:
            variant = variants[0]
            if (isinstance(variant,dict) and unescape(str(variant.get("name"))) == unescape(title)
                    and re.fullmatch(r"[A-Za-z0-9_. /-]{1,90}",str(variant.get("sku") or ""))
                    and type(variant.get("id")) is int and variant["id"] > 0 and type(variant.get("price")) is int
                    and variant["price"] > 0):
                return variant
    raise SourceError("The product did not identify one priced physical SKU and package.")


class _ItemLabels(HTMLParser):
    """Read the seller's visible labels across inline markup, outside shared page furniture."""
    _ignore = {"head", "header", "footer", "nav", "aside", "dialog", "script", "style", "noscript",
               "template", "svg", "cart-drawer", "product-recommendations"}
    _void = {"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}
    _block = {"article","br","dd","div","dl","dt","h1","h2","h3","hr","li","main","p","section","tr"}

    def __init__(self):
        super().__init__()
        self.ignored = []
        self.lines = []
        self.parts = []

    def flush(self):
        line = " ".join(" ".join(self.parts).split())
        self.parts.clear()
        if line:
            self.lines.append(line)

    def handle_starttag(self, tag, attrs):
        if not self.ignored and tag in self._block:
            self.flush()
        if tag in self._void:
            return
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.append(tag)
            return
        attr = dict(attrs)
        role = " ".join(str(attr.get(k) or "") for k in ("id","class","role"))
        if (tag in self._ignore or "hidden" in attr or attr.get("aria-hidden") == "true"
                or re.search(r"(?:display:\s*none|visibility:\s*hidden)",attr.get("style") or "",re.I)
                or re.search(r"\b(?:cart-drawer|cart-modal|popup|dialog|modal|footer|recommendations|related-products)\b",role,re.I)):
            self.ignored.append(tag)

    def handle_endtag(self, tag):
        if self.ignored:
            if tag == self.ignored[-1]:
                self.ignored.pop()
        elif tag in self._block:
            self.flush()

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def _confirm_dispatch(html, sku):
    doc = _ItemLabels()
    doc.feed(html)
    doc.close()
    doc.flush()
    lines = doc.lines
    # This merchant publishes the fields together following the selected SKU.
    # Older single-product templates only render the SKU in structured data.
    labels = [(i, m[1]) for i, line in enumerate(lines) if (m := re.fullmatch(r"SKU\s*:\s*(.+)",line,re.I))]
    if labels:
        if len(labels) != 1 or labels[0][1] != sku:
            raise SourceError("The visible seller SKU does not identify this one variant.")
        lines = lines[labels[0][0]+1:labels[0][0]+9]
    locations = []
    fees = []
    for i,line in enumerate(lines):
        if match := re.fullmatch(r"(?:📦\s*)?Location of the warehouse\s*[:：]\s*(.*)",line,re.I):
            value = match[1] or next(iter(lines[i+1:i+2]),"")
            locations.append((i,value.casefold()))
        if re.search(r"\bDuties\s*(?:&|and)\s*Customs Fees\b",line,re.I):
            if not re.fullmatch(r"Duties\s*(?:&|and)\s*Customs Fees Included[.]?",line,re.I):
                raise SourceError("The listing has ambiguous duty terms.")
            fees.append(i)
    if not locations or any(place!="china" for _,place in locations):
        raise SourceError("The product page did not assign the selected item solely to its China warehouse.")
    if not fees or not all(any(abs(i-j)<=3 for j in fees) for i,_ in locations):
        raise SourceError("The individual listing did not confirm the seller's included customs charges.")


def _priced_item(html, page, expected, variant):
    handle,title,brand = expected
    base = STORE + "/products/" + handle
    canonical = base + "?variant=" + str(variant["id"])
    _confirm_dispatch(html,variant["sku"])
    matching = []
    for item in products(page.structured):
        offer = item.get("offers")
        if (unescape(str(item.get("name"))) != unescape(title) or item.get("sku") != variant["sku"]
                or not isinstance(item.get("brand"),dict) or item["brand"].get("name") != brand
                or not isinstance(offer,dict) or offer.get("url") != canonical or offer.get("priceCurrency") != "USD"
                or not str(offer.get("availability","")).endswith("/InStock") or offer.get("@type") != "Offer"):
            continue
        price = amount_key(offer.get("price"))
        if price and price == Decimal(variant["price"]) / 100:
            matching.append((price,item,offer))
    if len(matching) != 1:
        raise SourceError("The USD offer did not agree with the selected current in-stock variant.")
    return matching[0]


def _published_freight(policy,price):
    if (not re.search(r"Global warehouse\s+Shenzhen, Guangdong, China",policy,re.I)
            or not re.search(r"Import duties and customs clearance fees are included in the price\.\s+"
                             r"Shipping and applicable sales tax are calculated at checkout",policy,re.I)):
        raise SourceError("The seller did not reconfirm China fulfillment and included duty and clearance.")
    section = re.search(r"2\.3 Global Warehouse\s*[—–-]\s*Contiguous United States\b(.*?)2\.4 Global Warehouse",policy,re.I)
    if not section:
        raise SourceError("The current contiguous-US shipping table could not be identified.")
    rows = re.findall(r"\bYunExpress\s+(?:(Over)\s+)?\$([\d,.]+)(?:\s*[-–—]\s*\$([\d,.]+))?\s+"
                      r"(Free|\$[\d,.]+)\s+\d+\s*[-–—]\s*\d+\s+business days\b",section[1],re.I)
    rates = set()
    for over,low,high,charge in rows:
        low = amount_key(low.replace(",",""))
        high = amount_key(high.replace(",","")) if high else None
        cost = Decimal(0) if charge.casefold() == "free" else amount_key(charge[1:].replace(",",""))
        if low is not None and cost is not None and ((over and price > low) or (high is not None and low <= price <= high)):
            rates.add(cost)
    if len(rates) != 1:
        raise SourceError("No single published YunExpress price tier covered this order value.")
    dated = re.search(r"Last updated:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})",policy,re.I)
    day = datetime.strptime(dated[1],"%B %d, %Y").date().isoformat() if dated else None
    return rates.pop(),day


def _robot(host,deadline):
    body = fetch_record(host+"/robots.txt",deadline)
    if not re.search(r"^\s*User-agent\s*:",body,re.I|re.M) or re.search(r"<html\b",body,re.I):
        raise SourceError("The publisher did not return recognizable public crawling rules.")
    robot = Robots(body)
    if host == STORE:
        robot.delay = max(2.0,robot.delay)
    return robot


def _shared_record(key, loader):
    # Four fixed public compliance/policy records only. Product stock and prices
    # always come from the product page in the current research run.
    with _cache_lock:
        entry = _shared.get(key)
        if entry and time.monotonic()-entry[0] < 1800:
            return entry[1]
    value = loader()
    with _cache_lock:
        _shared[key] = (time.monotonic(),value)
    return value


def _search(query,robot,deadline):
    url = STORE+"/search/suggest.json?"+urlencode({"q":query,"resources[type]":"product","resources[limit]":6})
    def guard(target):
        if target != url or not robot.allows(target) or record_restriction(target):
            raise SourceError("The merchant did not allow this public catalog lookup.")
        pace(STORE,max(.4,robot.delay),deadline)
    return json.loads(read_public(url,guard=guard,json_data=True,limit=200_000,until=deadline,user_agent=USER_AGENT)[1])


def openelab_lookup(subject, direction, *, quantity=1, postal_code=PORTLAND_ZIP, product_url="", deadline=None):
    result = {"rows":[],"attempts":[],"reason":""}
    if (direction != "CN_US" or postal_code != PORTLAND_ZIP or isinstance(quantity,bool) or quantity != 1
            or not isinstance(subject,str) or not catalog_phrase(subject) or not MODEL.search(subject)
            or not (PUBLISHER.search(subject) or ELECTRONICS.search(subject))):
        return result
    stamp = now()
    stop_at = time.monotonic() + 12
    deadline = stop_at if deadline is None else min(deadline, stop_at)
    if deadline <= time.monotonic():
        return result
    url = STORE

    def mark(status, reason):
        result["attempts"].append({"url":url,"sourceName":"Oregon Department of Revenue" if url.startswith(OREGON) else "OpenELAB",
                                   "checkedAt":stamp,"status":status,"reason":reason})

    try:
        if time.monotonic() < _cooldown.get(STORE,0):
            result["reason"]="The merchant requested a pause after rate limiting. Other free sources remain eligible."
            mark("blocked",result["reason"])
            return result
        url = STORE+"/robots.txt"
        robot = _shared_record(url,lambda: _robot(STORE,deadline))
        lead = _product_lead(product_url)
        candidate = None
        if lead:
            handle,requested_id = lead
        else:
            url = STORE+"/search/suggest.json"
            matches = _candidates(_search(subject,robot,deadline),subject)
            if len(matches) != 1:
                raise SourceError("The free catalog search did not identify one matching physical product and package.")
            candidate = matches[0]
            handle,requested_id = candidate[0],None
        base = STORE+"/products/"+handle
        url = base+"?country=US&currency=USD"
        if requested_id:
            url += "&variant="+requested_id
        html = fetch_record(url,deadline,robots=robot)
        page,_ = _page_text(html)
        candidate = candidate or _live_identity(page,handle,subject)
        variant = _variant(html,candidate)
        if requested_id and str(variant["id"])!=requested_id:
            raise SourceError("The reopened product did not confirm the selected seller variant.")
        url = base+"?country=US&currency=USD&variant="+str(variant["id"])
        price,item,offer = _priced_item(html,page,candidate,variant)
        expiry = (boundary(stamp)+timedelta(hours=12)).isoformat()
        if "priceValidUntil" in offer:
            offer_end = boundary(offer["priceValidUntil"],end=True)
            if not offer_end or offer_end < boundary(stamp):
                raise SourceError("The displayed offer has expired.")
            expiry = min(boundary(expiry),offer_end).isoformat()
        locator = f"Variant {variant['id']} · {variant['sku']} · price, availability and warehouse location"
        title = unescape(candidate[1])
        common = {"seller":"OpenELAB","sourceName":"OpenELAB","recordUrl":url,"recordLocator":locator,"checkedAt":stamp,
                  "observationDate":stamp[:10],"expiresAt":expiry,"status":"sourced","quantity":1,"currency":"USD",
                  "variant":title,"brand":candidate[2],"sku":variant["sku"],"variantId":str(variant["id"]),
                  "packQuantity":1,"route":"CN_US","shipsFromCountry":"CN","country":"US","postalCode":PORTLAND_ZIP,
                  "destinationRegion":"Portland, Oregon","orderCostId":"openelab-"+str(variant["id"])+"-97201",
                  "matchedSubject":subject,
                  "availabilityStatus":"reported-available","useForCost":False,"displayOnly":True}
        # A seller SKU and manufacturer part number are distinct identifiers.
        for key in ("mpn","gtin","gtin12","gtin13","gtin14"):
            if item.get(key):
                common["mpn" if key=="mpn" else "gtin"] = str(item[key])
        if str(offer.get("itemCondition","")).endswith("/NewCondition"):
            common["condition"]="new"
        if KIT.search(title) or re.search(r"\bwith\b",title,re.I):
            common["bundleKey"]="openelab:"+str(variant["id"])
        goods = {**common,"priceRole":"merchant-retail-ask","crossBorderOffer":True,"amount":str(price),
                 "value":cash("USD",price),"label":"OpenELAB China-warehouse price","unit":"USD per listed item",
                 "conditions":"Price and stock agree on the US storefront variant and the merchant’s physical SKU record."}
        result["rows"].append(goods)
        mark("opened","Reopened the exact in-stock China-warehouse USD offer.")
        url = POLICY
        policy,policy_checked = _shared_record(url,lambda: (_page_text(fetch_record(POLICY,deadline,robots=robot))[1],now()))
        freight,policy_date = _published_freight(policy,price)
        if policy_date and policy_date > stamp[:10]:
            raise SourceError("The shipping publication date is in the future.")
        terms = {**common,"recordUrl":POLICY,"offerRecordUrl":goods["recordUrl"],"offerRecordLocator":locator,
                 "checkedAt":policy_checked,"observationDate":policy_checked[:10]}
        if policy_date:
            terms.update(publicationDate=policy_date,observationDate=policy_date,
                         observationDateBasis="Publisher’s last update to these shipping terms")
        shipping = {**terms,"priceRole":FREIGHT,"label":"Published international shipping to Portland 97201",
                    "recordLocator":"§ 2.3 · Global Warehouse · contiguous US · YunExpress",
                    "amount":str(freight),"value":cash("USD",freight),"unit":"USD per order",
                    "conditions":"One in-stock China-warehouse shipment. Seller confirms final charges at checkout."}
        customs = {**terms,"priceRole":PREPAID,"label":"Import duty and customs clearance","unit":"one order",
                   "recordLocator":"§ 4 · Customs & Taxes","value":"Included in the item price",
                   "conditions":"The merchant includes import duties and customs clearance in the item price. The underlying tax amount is undisclosed."}
        result["rows"].extend((shipping,customs))
        mark("opened","Matched the contiguous-US shipping tier and included duty terms.")
        url = OREGON+"/robots.txt"
        if time.monotonic() < _cooldown.get(OREGON,0):
            result["reason"]="Oregon requested a pause after rate limiting. The seller records are retained."
            mark("blocked",result["reason"])
            return result
        tax_robot = _shared_record(url,lambda: _robot(OREGON,deadline))
        url = TAX
        tax_text,tax_checked = _shared_record(url,lambda: (_page_text(fetch_record(TAX,deadline,robots=tax_robot))[1],now()))
        if not OREGON_GENERAL_TAX.search(tax_text):
            raise SourceError("The current Oregon general sales tax treatment could not be confirmed.")
        tax = {**common,"sourceName":"Oregon Department of Revenue","recordUrl":TAX,"recordLocator":"About sales tax in Oregon",
               "label":"Oregon general purchase sales tax","priceRole":"merchant-purchase-local-tax","amount":"0",
               "value":"USD 0.00","unit":"USD per order","checkedAt":tax_checked,"observationDate":tax_checked[:10],
               "conditions":"Ordinary electronics delivered to Portland, OR 97201."}
        operands = components(goods,shipping,customs,tax)
        # These two standing merchant terms were reopened and actually applied to this
        # exact SKU and order value. Keep their publication dates and quote binding
        # on the calculation operands, even after the report is serialized.
        for operand,raw in zip(operands[1:3],(shipping,customs)):
            operand.update({key:raw[key] for key in ("publicationDate","priceRole","offerRecordUrl","offerRecordLocator",
                                                     "variantId","seller","route","postalCode","expiresAt") if key in raw})
            operand["evidenceKind"]="applied-shipping-policy"
        delivered = {**common,"priceRole":DELIVERED,"status":"calculated","conditional":True,"amount":str(price+freight),
                     "value":cash("USD",price+freight),"label":"Published duty-paid landed cost to Portland 97201","unit":"USD per order",
                     "formula":f"{cash('USD',price)} goods + {cash('USD',freight)} delivery + USD 0.00 Oregon general sales tax",
                     "conditions":"One exact item from the China warehouse to Portland, Oregon 97201. Duties and clearance are included. Published-rate scenario subject to final checkout.",
                     "calculationInputs":operands}
        from reviewed_offer_records import reviewed_postage_basis
        delivered.update(reviewed_postage_basis(goods, boundary(stamp)))
        result["rows"].extend((tax,delivered))
        mark("opened","Confirmed the destination’s general sales tax treatment for this electronics order.")
    except (SourceError, OSError, ValueError, TypeError, AttributeError, ArithmeticError) as exc:
        reason = clipped(exc,210)
        status = "blocked" if isinstance(exc,SourceHTTPError) and exc.status in (401,403,429) else "unavailable"
        if isinstance(exc,SourceHTTPError) and exc.status == 429:
            origin = OREGON if url.startswith(OREGON) else STORE
            with _cache_lock:
                _cooldown[origin]=max(_cooldown.get(origin,0),time.monotonic()+_retry_delay(exc.retry_after))
        result["reason"]=reason
        mark(status,reason)
    return result


def lookup_openelab(name, postal_code, quantity, deadline):
    """Return the reseller's exact public offer without promoting it to factory sourcing."""
    if os.getenv('AISSISTLY_OFFLINE', '').lower() in {'1', 'true', 'yes'}:
        return []
    records = openelab_lookup(name, 'CN_US', quantity=quantity, postal_code=postal_code, deadline=deadline)['rows']
    offers = [record for record in records if record.get('priceRole') == 'merchant-retail-ask']
    if len(offers) != 1:
        return []
    goods = offers[0]
    price = amount_key(goods.get('amount'))
    if price is None or price <= 0:
        return []

    def matched(role):
        rows = [row for row in records if row.get('priceRole') == role and
                all(row.get(key) and row[key] == goods.get(key) for key in
                    ('orderCostId', 'variantId', 'quantity', 'postalCode', 'route', 'currency', 'seller'))]
        return rows[0] if len(rows) == 1 else {}

    def evidence(row):
        return {'url': row['recordUrl'], 'locator': row['recordLocator'], 'checkedAt': row['checkedAt']}

    output = {'title': goods['variant'], 'supplier': goods['seller'], 'url': goods['recordUrl'],
              'checkedAt': goods['checkedAt'], 'currency': goods['currency'], 'goodsAmount': float(price),
              'manufacturerStatus': 'reseller-declared', 'unit': 'one listed package',
              'variantId': goods['variantId'], 'orderQuantity': goods['quantity'], 'postalCode': goods['postalCode'],
              'shipsFromCountry': goods['shipsFromCountry'], 'route': goods['route'],
              'expiresAt': goods['expiresAt'], 'goodsEvidence': evidence(goods)}
    shipping = matched(FREIGHT)
    duties = matched(PREPAID)
    taxes = matched('merchant-purchase-local-tax')
    delivered = matched(DELIVERED)
    freight, tax, total = (amount_key(row.get('amount')) for row in (shipping, taxes, delivered))
    if freight is not None and freight >= 0:
        output.update(shippingAmount=float(freight), shippingName='YunExpress', freightEvidence=evidence(shipping))
    if duties:
        output.update(importEvidence=evidence(duties), importTreatment='Included in the item price')
    if tax is not None and tax >= 0:
        output.update(purchaseTaxAmount=float(tax), taxEvidence=evidence(taxes))
    if duties and freight is not None and freight >= 0 and tax is not None and tax >= 0 and total == price + freight + tax:
        output.update(totalAmount=float(total), totalEvidence=evidence(delivered), conditional=delivered['conditional'],
                      conditions=delivered['conditions'])
    return [output]


def portland_ddp_inputs(receipt, subject, checked):
    from evidence_prices import acceptable_model
    from import_decision import calculated_amount, exact_amount, scope_matches
    from resale_economics import exact_record

    if (not isinstance(receipt, dict) or not checked or not isinstance(subject, dict)
            or subject.get("kind") in {"photo category", "photo candidate"}
            or receipt.get("priceRole") != DELIVERED or receipt.get("status") != "calculated"
            or receipt.get("route") != "CN_US" or receipt.get("country") != "US" or receipt.get("shipsFromCountry") != "CN"
            or receipt.get("postalCode") or receipt.get("importConflict") or receipt.get("currency") != "USD"
            or type(receipt.get("quantity")) is not int or receipt["quantity"] != 1
            or type(receipt.get("packQuantity")) is not int or receipt["packQuantity"] != 1
            or not (receipt.get("sku") or receipt.get("variantId"))
            or receipt.get("offerAvailability") != "reported-available" or not receipt.get("seller")
            or receipt.get("taxTreatment") != "Seller-paid under the published DDP terms"
            or not DDP.search(str(receipt.get("shippingTerms") or ""))
            or STREET_SCOPE not in {str(receipt.get(key) or "").strip().casefold()
                                    for key in ("destinationRegion", "destinationPostalScope")}
            or not current_offer(receipt, checked) or not exact_amount(receipt, checked)
            or not scope_matches(receipt, subject)):
        return None
    name, variant = subject.get("name"), receipt.get("variant")
    if (not isinstance(name, str) or not isinstance(variant, str) or SPECIAL_PURCHASE_TAX.search(f"{name} {variant}")
            or not acceptable_model(name, variant, published_brand=receipt.get("brand") or "",
                                    published_codes=[receipt.get("sku") or "", receipt.get("mpn") or ""])):
        return None

    # bind_delivery orders the proved merchandise, freight and DDP operands first.
    inputs = receipt.get("calculationInputs")
    if not isinstance(inputs, list) or len(inputs) < 3 or not all(
            isinstance(item, dict) and item.get("status") == "sourced" and exact_record(item) and fresh(item, checked)
            for item in inputs):
        return None
    goods, shipping, customs = inputs[:3]
    if (goods.get("recordUrl") != receipt.get("offerRecordUrl")
            or shipping.get("recordUrl") != receipt.get("recordUrl")
            or not all(same_publisher(item.get("recordUrl"), goods.get("recordUrl")) for item in inputs)
            or not all(item.get("variant") == variant and type(item.get("quantity")) is int and item["quantity"] == 1
                       and item.get("currency") == "USD" for item in (goods, shipping, customs))):
        return None
    declared = str(customs.get("conditions") or "")
    if (customs.get("value") != "Included by seller" or not (SELLER_PAID.search(declared) or PREPAID_AT_DOOR.search(declared))
            or BUYER_EXCEPTION.search(declared)):
        return None
    item_price, freight = calculated_amount(goods), calculated_amount(shipping)
    if item_price is None or item_price <= 0 or freight is None or freight < 0 or item_price + freight != amount_key(receipt["amount"]):
        return None
    return goods, item_price, freight


def complete_portland_ddp(receipt, subject, direction, *, quantity=1, postal_code=PORTLAND_ZIP, as_of=None):
    """Apply the Oregon purchase-tax record to an already validated, public one-unit DDP offer."""
    result = {"rows":[], "attempts":[], "reason":""}
    if direction != "CN_US" or type(quantity) is not int or quantity != 1 or postal_code != PORTLAND_ZIP:
        return result
    checked = boundary(as_of or now())
    if not (inputs := portland_ddp_inputs(receipt, subject, checked)):
        return result
    goods, item_price, freight = inputs
    quote_expiry = boundary(receipt["checkedAt"]) + timedelta(hours=12)
    for field in ("expiresAt", "priceValidUntil", "validUntil", "validThrough"):
        if value := receipt.get(field):
            quote_expiry = min(quote_expiry, boundary(value, end=True))
    if quote_expiry <= checked:
        return result

    deadline = time.monotonic() + 6
    url = OREGON + "/robots.txt"
    if time.monotonic() < _cooldown.get(OREGON,0):
        result["reason"] = "Oregon requested a pause after rate limiting. The seller records are retained."
        result["attempts"].append({"url":url, "sourceName":"Oregon Department of Revenue", "checkedAt":checked.isoformat(),
                                   "status":"blocked", "reason":result["reason"]})
        return result
    status = "opened"
    try:
        robot = _shared_record(url, lambda: _robot(OREGON, deadline))
        url = TAX
        tax_text, tax_checked = _shared_record(url, lambda: (_page_text(fetch_record(TAX, deadline, robots=robot))[1], now()))
        if not OREGON_GENERAL_TAX.search(tax_text):
            raise SourceError("The current Oregon general sales tax treatment could not be confirmed.")
        # Keep the earlier seller check intact. The DOR read has its own timestamp.
        order_id = receipt.get("orderCostId") or f"portland-ddp:{goods['recordUrl']}"
        tax = {"sourceName":"Oregon Department of Revenue", "seller":receipt["seller"], "recordUrl":TAX,
               "recordLocator":"About sales tax in Oregon", "label":"Oregon general purchase sales tax",
               "priceRole":"merchant-purchase-local-tax", "status":"sourced", "amount":"0", "value":"USD 0.00",
               "unit":"USD per order", "checkedAt":tax_checked, "observationDate":tax_checked[:10],
               "conditions":"One ordinary purchase delivered to a street address in Portland, Oregon 97201.",
               "currency":"USD", "country":"US", "quantity":1, "variant":receipt["variant"], "orderCostId":order_id,
               "postalCode":postal_code, "expiresAt":quote_expiry.isoformat()}
        scoped = {**receipt, "recordUrl":goods["recordUrl"], "source":goods["recordUrl"], "recordLocator":goods["recordLocator"],
                  "postalCode":postal_code, "destinationRegion":"Portland, Oregon", "orderCostId":order_id,
                  "matchedSubject":subject["name"], "expiresAt":quote_expiry.isoformat(), "conditional":True,
                  "label":"Published duty-paid landed cost to Portland 97201",
                  "formula":f"{cash('USD',item_price)} goods + {cash('USD',freight)} delivery + USD 0.00 Oregon general sales tax",
                  "conditions":"One exact item shipped from China to a Portland 97201 street address. The seller includes "
                               "duties and customs fees. Published rates are subject to final checkout.",
                  "calculationInputs":[*receipt["calculationInputs"], *components(tax)]}
        result["rows"].extend((tax, scoped))
        reason = "Confirmed Oregon general sales tax for the exact Portland shipment scope."
    except (SourceError, OSError, ValueError, TypeError) as exc:
        reason = clipped(exc,210)
        status = "blocked" if isinstance(exc,SourceHTTPError) and exc.status in (401,403,429) else "unavailable"
        if isinstance(exc,SourceHTTPError) and exc.status == 429:
            with _cache_lock:
                _cooldown[OREGON] = max(_cooldown.get(OREGON,0), time.monotonic() + _retry_delay(exc.retry_after))
        result["reason"] = reason
    result["attempts"].append({"url":url, "sourceName":"Oregon Department of Revenue", "checkedAt":checked.isoformat(),
                               "status":status, "reason":reason})
    return result

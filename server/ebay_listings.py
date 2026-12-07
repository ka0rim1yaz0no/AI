"""Bounded discovery of new listings on the U.S. eBay storefront."""
import json
import http.client
import re
import time
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit

from sources import Page, SourceError, clipped, discover as search_links, in_parallel, now, products, read_public


MARKET_ZONE = "America/Los_Angeles"
WEB = "https://www.ebay.com"
API = "https://api.ebay.com/buy/browse/v1/"
# A plain, empty newly-listed search may redirect to the department directory.
# Report the concrete departments sampled on every homepage run.
DEPARTMENTS = (("11700","Home & Garden"),("11450","Clothing, Shoes & Accessories"),("888","Sporting Goods"),
               ("26395","Health & Beauty"),("220","Toys & Hobbies"),("267","Books & Magazines"),
               ("1281","Pet Supplies"),("293","Consumer Electronics"))
DIRECTORY=WEB+"/n/all-categories"
CATEGORY_TERMS=(
    ("261030","fishing reels",r"\b(?:spinning|baitcasting|fishing) reels?\b|渔轮|鱼线轮|纺车轮"),
    ("158916","running shoes",r"\brunning shoes?\b|跑鞋"),("16034","camping equipment",r"\bcamping(?: equipment| gear)?\b|露营装备"),
    ("1281","pet carriers",r"\b(?:pet|dog|cat) carriers?\b|宠物(?:外出包|航空箱|背包)|猫包"),
    ("11700","furniture",r"\bfurniture\b|家具"),("26395","cosmetics",r"\b(?:cosmetics?|makeup)\b|化妆品|彩妆"),
    ("267","books",r"\bbooks?\b|图书|书籍"),("220","toys",r"\btoys?\b|玩具"),("11450","clothing",r"\b(?:clothing|fashion|apparel)\b|服装"),
    ("9355","smartphones",r"\b(?:smartphones?|cell phones?)\b|手机"),("293","electronics",r"\belectronics\b|电子产品"))
START = ("itemOriginDate", "listingStartDate", "listingStartTime", "itemStartDate")
CAPTURE_MARKER = re.compile(r"^[ \t]*eBay listing (?:capture|record)[ \t]*:?[ \t]*\r?$", re.I | re.M)
CAPTURE_MONEY = r"(\d{1,3}(?:,\d{3}){1,3}|\d{1,10})(?:\.(\d{1,2}))?"


def instant(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except ValueError:
        return None


def market_day(value):
    stamp = instant(value)
    if not stamp:return None
    from manufacturer_releases import local_day
    return local_day("USA",stamp,MARKET_ZONE).isoformat()


def listing_stamp(raw, checked):
    moment = instant(raw)
    if moment:
        return market_day(raw) if moment <= instant(checked) else None
    # A date-only listing-start field on the eBay US storefront is a calendar day.
    try:
        day = date.fromisoformat(raw) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw) else None
    except ValueError:
        day = None
    return day.isoformat() if day and day.isoformat() <= market_day(checked) else None


def item_link(value, base=WEB):
    if not isinstance(value,str) or not value:
        return None
    p = urlsplit(urljoin(base,value))
    match = re.fullmatch(r"/itm/(?:[^/]+/)?(\d{9,15})/?",p.path)
    if p.scheme in ("http","https") and p.netloc.lower() in ("ebay.com","www.ebay.com") and match:
        return match[1], WEB+"/itm/"+match[1]
    return None


def capture_url(value):
    try:
        if not value.startswith("https://") or any(c.isspace() for c in value):
            return None
        target = item_link(value)
        variants = parse_qs(urlsplit(value).query, keep_blank_values=True).get("var", [])
        if not target or variants and (len(variants) != 1 or not re.fullmatch(r"[1-9]\d{5,15}", variants[0])):
            return None
        return target[0], target[1] + ("?var=" + variants[0] if variants else "")
    except ValueError:
        return None


def capture_amount(value, currency):
    prefix = r"(?:USD\s+|US\s*\$\s*|\$?\s*)" if currency == "USD" else r"(?:USD\s+|US\s*\$\s*)"
    match = re.fullmatch(prefix + CAPTURE_MONEY, value, re.I)
    if not match:
        return None
    dollars, cents = match.groups()
    amount = Decimal(dollars.replace(",", "") + "." + (cents or "0"))
    return f"{amount:.2f}" if amount <= Decimal("1000000000") else None


def capture_count(value, maximum):
    if re.fullmatch(r"(?:\d{1,3}(?:,\d{3}){1,3}|\d{1,10})", value):
        n = int(value.replace(",", ""))
        if n <= maximum:
            return n
    return None


def captured_offer(text, *, as_of=None):
    """Parse an explicitly supplied listing record. This path never makes a network request."""
    marker = CAPTURE_MARKER.search(text)
    if not marker:
        return None
    stamp = as_of or now()
    result = {"itemId":None, "url":None, "name":None, "observationDate":None, "rows":[], "issues":[]}
    issues = result["issues"]
    if CAPTURE_MARKER.search(text, marker.end()):
        issues.append("Use one capture per listing so each figure stays attached to its item ID.")
        return result
    fields = {}
    for index, line in enumerate(text[marker.end():].splitlines(), text[:marker.end()].count("\n") + 1):
        if re.fullmatch(r"\s*end eBay listing (?:capture|record)\s*", line, re.I):
            break
        key, divider, value = line.partition(":")
        key, value = key.strip().casefold(), value.strip()
        if divider and value:
            fields.setdefault(key, {})[value] = index

    def field(key):
        entries = fields.get(key, {})
        if len(entries) > 1:
            issues.append(f"The capture has conflicting {key} values.")
        return next(iter(entries), "") if len(entries) == 1 else ""

    item = capture_url(field("item url"))
    name, condition, variant = (clipped(field(key), limit) for key,limit in (("product",200),("condition",60),("variant",100)))
    observed = field("capture date")
    checked_at = instant(stamp)
    moment = instant(observed)
    try:
        day = date.fromisoformat(observed) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", observed) else None
    except ValueError:
        day = None
    valid_date = checked_at and (moment <= checked_at if moment else day and day <= (checked_at + timedelta(hours=14)).date())
    if not item:
        issues.append("Include the exact HTTPS eBay item URL and its variant parameter when shown.")
    if not name or not condition or condition.casefold() in {"unknown", "unspecified", "n/a", "select"}:
        issues.append("Include the listing’s product title and its stated condition.")
    if not valid_date:
        issues.append("Include a valid capture date in YYYY-MM-DD format or a capture timestamp with its time zone.")
    if issues:
        return result
    item_id, url = item
    observation_date = observed[:10]
    result.update(itemId=item_id, url=url, name=name, observationDate=observation_date)
    currency = field("currency").upper()
    currency_matched = currency in {"", "USD"} and len(fields.get("currency", {})) <= 1
    pack_value = field("pack size")
    pack_size = capture_count(pack_value, 100000) if pack_value else None
    if pack_value and not pack_size:
        issues.append("Pack size must state how many pieces make up one listed unit.")
    dimensions = {"source":"User-provided eBay listing capture", "recordUrl":url, "listingUrl":url, "itemId":item_id,
                  "checkedAt":stamp, "observationDate":observation_date, "capturedAt":observed, "status":"user-provided",
                  "country":"USA storefront", "condition":condition, "unit":"listing unit", "packSize":pack_size,
                  "useForCost":False, "actionablePrice":False, "displayOnly":True}

    def row(key, label, value, role, conditions, **extra):
        line_no = next(iter(fields[key].values()))
        result["rows"].append({**dimensions, "label":label, "value":value, "priceRole":role,
                               "recordLocator":f"eBay item {item_id} · capture line {line_no} · {key}",
                               "conditions":conditions, "variant":f"{name} · {variant}" if variant else name, **extra})

    price = field("asking price")
    if price:
        amount = capture_amount(price, currency) if currency_matched else None
        if amount is not None and Decimal(amount) > 0:
            row("asking price", "Captured eBay asking price", "USD " + amount, "captured-ebay-ask",
                "Seller’s displayed offer in the dated capture. Accepted selling price, tax and current availability require separate evidence.",
                currency="USD", amount=amount)
        else:
            issues.append("The asking price needs one currency-qualified USD amount.")

    shipping = field("buyer shipping")
    if shipping:
        amount = None
        if currency_matched:
            amount = "0.00" if shipping.casefold() in {"free", "free shipping"} else capture_amount(shipping, currency)
        location = re.fullmatch(r"(?:US|USA|United States)\s+(\d{5}(?:-\d{4})?)", field("buyer destination"), re.I)
        quantity = capture_count(field("buyer quantity"), 100000)
        if amount is not None and location and quantity:
            row("buyer shipping", "Captured eBay buyer shipping to ZIP " + location[1], "USD " + amount,
                "captured-ebay-buyer-shipping", f"Displayed buyer delivery for {quantity} listed unit(s) to US ZIP {location[1]}. Import freight needs a separate carrier quote.",
                currency="USD", amount=amount, quantity=quantity, postalCode=location[1])
        else:
            issues.append("Buyer shipping needs an explicit amount or free shipping, a US destination ZIP and the number of listed units.")

    sold = field("listing sold")
    if sold:
        count = capture_count(sold, 2147483647)
        if count is not None:
            row("listing sold", "Captured eBay listing sold count", f"{count:,}", "captured-ebay-listed-sold",
                "Displayed count for the listing as a whole. The capture does not establish a measurement period, units sold by variant or paid prices.",
                quantity=count, variant=name)
        else:
            issues.append("Listing sold requires one exact count from the listing’s own quantity panel.")
    if not result["rows"]:
        issues.append("Copy the stated asking price, buyer shipping or listing sold count from the exact record.")
    return result


def access_guard(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc.lower() not in ("www.ebay.com","ebay.com"):
        raise SourceError("The discovery page redirected away from eBay US.")


def open_html(url, deadline):
    try:
        final, html = read_public(url,guard=access_guard,until=deadline,limit=3_500_000)
    except (OSError,UnicodeError,ValueError,http.client.HTTPException) as exc:
        raise SourceError(f"The eBay page could not be read ({type(exc).__name__}).") from exc
    parser=ListingPage()
    parser.feed(html)
    if re.search(r"captcha|robot check|pardon|access denied|security verification|verify your identity|checking your browser",parser.title,re.I):
        raise SourceError("eBay requires an interactive access check.")
    return final,parser


class ListingPage(Page):
    def __init__(self):
        super().__init__()
        self.items={}
        self.record_id=None
        self.heading=[]
        self.in_heading=False
        self.application=[]
        self.json_text=None
        self.result_links={}
        self.categories={}
        self.result_stack=[]

    def handle_starttag(self,tag,attrs):
        super().handle_starttag(tag,attrs)
        attrs=dict(attrs)
        if tag not in ("area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"):
            is_result=bool({"s-item","s-card"}.intersection((attrs.get("class") or "").split()))
            self.result_stack.append((tag,is_result or bool(self.result_stack and self.result_stack[-1][1])))
        if tag=="a":
            target=item_link(attrs.get("href"))
            if target:
                self.items.setdefault(target[0],target[1])
                if self.result_stack and self.result_stack[-1][1]:self.result_links.setdefault(target[0],target[1])
            link=urlsplit(urljoin(WEB,attrs.get("href") or ""))
            sub=re.fullmatch(r"/b/([\w%-]+)/([1-9]\d{0,6})(?:/[\w-]+)?/?",link.path)
            if link.scheme=="https" and link.netloc=="www.ebay.com" and sub:self.categories[sub[1].replace("-"," ").lower()]=sub[2]
        if tag=="link" and "canonical" in (attrs.get("rel") or "").lower().split():
            target=item_link(attrs.get("href"))
            if target: self.record_id=target[0]
        if tag=="h1": self.in_heading=True
        if tag=="script" and attrs.get("type")=="application/json": self.json_text=[]

    def handle_data(self,data):
        super().handle_data(data)
        if self.in_heading: self.heading.append(data)
        if self.json_text is not None: self.json_text.append(data)

    def handle_endtag(self,tag):
        for j in range(len(self.result_stack)-1,-1,-1):
            if self.result_stack[j][0]==tag:
                del self.result_stack[j:]
                break
        if tag=="h1": self.in_heading=False
        if tag=="script" and self.json_text is not None:
            raw="".join(self.json_text)
            self.json_text=None
            if len(raw)<=1_000_000:
                try:
                    self.application.append(json.loads(raw))
                except (ValueError,RecursionError):
                    pass
        super().handle_endtag(tag)

    def date_fields(self,item_id):
        pending=list(self.application)
        fields=[]
        for _ in range(20000):
            if not pending: break
            node=pending.pop()
            if isinstance(node,list):pending.extend(node)
            if not isinstance(node,dict):continue
            if str(node.get("itemId") or node.get("legacyItemId") or "")==item_id:
                fields.extend((key,str(node[key])) for key in START if node.get(key))
            pending.extend(v for v in node.values() if isinstance(v,(list,dict)))
        return fields


def mentioned_product(prompt):
    text=re.sub(r"https?://\S+"," ",prompt)
    patterns=(r"\b(?:which|what)\s+(?:new\s+)?([\w][\w -]{1,60}?)\s+(?:were |was |are )?(?:newly listed|released|launched|went on sale)\b",
              r"\b(?:newest|latest|newly listed)\s+([\w][\w -]{1,60}?)\s+(?:on|from|at)\s+eBay\b",
              r"(?:上架|首发|上市|发布)(?:了|的)?(?:哪些|什么)?([\u3400-\u9fff]{2,20}?)(?:有哪些|是什么|[？?]|$)",
              r"(?:什么|哪些)([\u3400-\u9fff]{2,16}?)(?:今天|今日)?(?:新上架|上市|首发)")
    for pattern in patterns:
        match=re.search(pattern,text,re.I)
        if not match:continue
        term=re.sub(r"\b(?:what|which|are|is|the|new|did|physical|product|products|items?|recently|today)\b"," ",match[1],flags=re.I)
        term=" ".join(term.split()).strip(" '")
        if term and not re.search(r"\b(?:ebay|newest|latest|on|launch|this|my|our|available|listings?)\b|^(?:商品|产品|新品|网站)$",term,re.I):return term
    return ""


def scope(req):
    parsed=urlsplit(req.get("url") or WEB)
    params=parse_qs(parsed.query)
    cat=(params.get("_sacat") or [""])[0]
    path=re.search(r"^/(?:b/[^/]+/(\d+)|sch/(\d+)(?:/|$))",parsed.path)
    if path: cat=path[1] or path[2]
    term=clipped(req.get("category") or (params.get("_nkw") or [""])[0],80)
    if re.fullmatch(r"[1-9]\d{0,6}",cat):
        return [(cat,term or "category "+cat,term)]
    for cid,english,pattern in CATEGORY_TERMS:
        if not re.search(pattern,term or req.get("prompt",""),re.I):continue
        term=term or english
        # Preserve a narrower keyword in full. Translate exact Chinese category aliases only.
        if re.fullmatch(pattern,term) and re.search(r"[\u3400-\u9fff]",term):term=english
        return [(cid,term,term)]
    return [("",term,term)] if term else [(cid,label,"") for cid,label in DEPARTMENTS]


def search_url(category, term):
    return WEB+"/sch/"+(category+"/" if category else "")+"i.html?"+urlencode({**({"_nkw":term} if term else {}),"_sop":"10"})


def attempt(url, status, reason):
    return {"url":url,"status":status,"reason":clipped(reason,260),"publisher":"eBay US"}


def record(product, item_id, url, field, raw, source, scope_name, checked):
    day=listing_stamp(raw,checked)
    if not day or day!=market_day(checked): return None
    name=clipped(product.get("name") or product.get("title"),200)
    if not name: return None
    brand=product.get("brand")
    if isinstance(brand,dict): brand=brand.get("name")
    return {"entity":name,"itemId":item_id,"url":source,"itemUrl":url,"period":day,
            "startTime":raw,"checkedAt":checked,"category":scope_name,"brand":clipped(brand,75) or None,
            "model":product_model(product),
            "recordLocator":f"eBay item {item_id} · {field} = {raw}","title":"eBay US seller listing start",
            "text":f"{name} · eBay item {item_id} · {field} {raw}"}


def product_model(product):
    return next((clipped(product[k],100) for k in ("model","mpn","gtin13","isbn")
                 if isinstance(product.get(k),str) and product[k].strip()),None)


def html_scope(category,label,term,checked,deadline):
    search=search_url(category,term)
    attempts=[]
    try:
        final,page=open_html(search,deadline)
        if urlsplit(final).path!=urlsplit(search).path or any(parse_qs(urlsplit(final).query).get(k)!=v for k,v in parse_qs(urlsplit(search).query).items()):
            raise SourceError("eBay returned a different search scope or sort order.")
        attempts.append(attempt(search,"opened","Opened newly listed search in "+label+"."))
    except SourceError as exc:
        return [],[attempt(search,"unavailable",exc)]
    candidates={}
    search_items=set(page.result_links)
    for block in page.structured:
        groups=block if isinstance(block,list) else [block]
        for group in groups:
            if not isinstance(group,dict) or group.get("@type")!="ItemList":continue
            for entry in group.get("itemListElement") or []:
                if not isinstance(entry,dict):continue
                value=entry.get("item") or entry
                link=item_link(value.get("url") or value.get("@id")) if isinstance(value,dict) else item_link(value)
                if link:search_items.add(link[0])
    for p in products(page.structured):
        target=item_link(p.get("url") or p.get("@id"))
        if target and target[0] in search_items: candidates.setdefault(target[0],(target[1],p))
    for item_id,url in page.result_links.items(): candidates.setdefault(item_id,(url,{}))
    if not candidates: attempts[0]["reason"]="The newly listed page exposed no identifiable item links."
    return read_items(candidates,search,label,checked,deadline,attempts,requested=("",label,term) if term else None)


def belongs_to_search(product,requested):
    category,_,keyword=requested
    if category and not keyword and str(product.get("categoryId") or "")!=category:
        return False
    if not keyword: return True
    words=lambda value:{w.removesuffix("s") for w in re.findall(r"\w+",str(value or "").casefold(),re.UNICODE)}
    target=words(keyword)
    taxonomy=product.get("category")
    if isinstance(taxonomy,str) and target.issubset(words(taxonomy)): return True
    name=product.get("name") or product.get("title","")
    accessories={"case","cover","sleeve","stand","strap","cable","skin","protector","adapter","replacement"}
    if words(name)&accessories-target: return False
    return bool(target and target.issubset(words(name)))


def read_items(candidates,search,label,checked,deadline,attempts,requested=None):
    found=[]
    for item_id,(url,summary) in list(candidates.items())[:2]:
        if time.monotonic()>=deadline: break
        try:
            final,detail=open_html(url,deadline)
            if not item_link(final) or item_link(final)[0]!=item_id or (detail.record_id and detail.record_id!=item_id):
                raise SourceError("The item URL or canonical listing identity changed.")
            specific=[]
            for p in products(detail.structured):
                target=item_link(p.get("url") or p.get("@id"))
                if target and target[0]==item_id: specific.append(p)
            if not specific:
                all_products=list(products(detail.structured))
                if len(all_products)==1 and not (all_products[0].get("url") or all_products[0].get("@id")):
                    specific=all_products
            if not specific and detail.heading: specific=[{"name":clipped(" ".join(detail.heading),180)}]
            if len(specific)!=1 or not specific[0].get("name"): raise SourceError("The exact product identity could not be confirmed on the item page.")
            p=specific[0]
            if requested and not belongs_to_search(p,requested):
                raise SourceError("The item page did not confirm the requested category or product identity.")
            values=[(key,str(p[key]),url) for key in START if p.get(key)]
            values.extend((key,raw,url) for key,raw in detail.date_fields(item_id))
            if summary.get("name") and clipped(summary["name"],200).casefold()==clipped(p["name"],200).casefold():
                values.extend((key,str(summary[key]),search) for key in START if summary.get(key))
            dates={listing_stamp(raw,checked) for _,raw,_ in values}
            precise={t for _,raw,_ in values if (t:=instant(raw))}
            if len(dates)!=1 or len(precise)>1 or None in dates or market_day(checked) not in dates:
                reason="The item identity was verified, but its seller listing-start date for "+market_day(checked)+" Pacific could not be established."
                attempts.append(attempt(url,"unverified",reason))
                brand=p.get("brand")
                found.append({"entity":clipped(p["name"],200),"itemId":item_id,"itemUrl":url,"period":None,"category":label,
                              "brand":clipped(brand.get("name") if isinstance(brand,dict) else brand,75),
                              "model":product_model(p)})
                continue
            field,raw,source=values[0]
            found.append(record(p,item_id,url,field,raw,source,label,checked))
            attempts.append(attempt(url,"opened","Verified the item ID, title and dated seller listing."))
        except SourceError as exc:
            attempts.append(attempt(url,"unverified",exc))
    return [r for r in found if r],attempts


def api_scope(api,category,label,term,checked):
    query=urlencode({**({"category_ids":category} if category else {}),**({"q":term} if term else {}),"sort":"newlyListed","limit":"5"})
    path="item_summary/search?"+query
    attempts=[]
    try:
        search,data=api(path)
        attempts.append(attempt(search,"opened","Official Browse API newly listed inventory in "+label+"."))
    except SourceError as exc:
        return [],[attempt(API+path,"unavailable",exc)]
    found=[]
    for item in (data.get("itemSummaries") or [])[:3]:
        if not isinstance(item,dict): continue
        raw=str(item.get("itemOriginDate") or "")
        ident=re.fullmatch(r"v1\|(\d{9,15})\|\d+",str(item.get("itemId","")))
        if not ident or listing_stamp(raw,checked)!=market_day(checked): continue
        detail_path="item/"+quote(ident[0],safe="")
        try:
            endpoint,detail=api(detail_path)
            target=item_link(detail.get("itemWebUrl"))
            if not target or target[0]!=ident[1] or detail.get("itemId")!=ident[0] or detail.get("title")!=item.get("title"):
                raise SourceError("The item record did not match the discovery ID and title.")
            if detail.get("itemOriginDate") and instant(detail["itemOriginDate"])!=instant(raw):
                raise SourceError("The sources give conflicting listing-start dates.")
            if term and not belongs_to_search(detail,("",label,term)):
                raise SourceError("The item did not establish the requested product identity.")
            model=next((a.get("value") for a in detail.get("localizedAspects",[]) if isinstance(a,dict) and a.get("name")=="Model"),None)
            found.append(record({**detail,"model":model},ident[1],target[1],"itemOriginDate",raw,endpoint if detail.get("itemOriginDate") else search,label,checked))
            attempts.append(attempt(endpoint,"opened","Confirmed the matching eBay item ID and title."))
            break
        except SourceError as exc:
            attempts.append(attempt(API+detail_path,"unverified",exc))
    return [r for r in found if r],attempts


def discover(req,api=None):
    checked=now()
    deadline=time.monotonic()+10
    def search(category,label,term):
        records,attempts=api_scope(api,category,label,term,checked) if api else ([],[])
        if not records:
            records,checks=html_scope(category,label,term,checked,deadline)
            attempts+=checks
        for entry in attempts:entry.update(category=label,categoryId=category or None)
        return records,attempts
    direct=item_link(req.get("url"))
    requested=scope(req)
    directory_checks=[]
    if not direct and len(requested)==1 and not requested[0][0] and requested[0][2]:
        keyword=requested[0][2]
        try:
            _,directory=open_html(DIRECTORY,min(deadline,time.monotonic()+3))
            hit=directory.categories.get(keyword.casefold())
            if hit:requested=[(hit,keyword,keyword)]
            directory_checks.append(attempt(DIRECTORY,"opened","Matched the requested department." if hit else "No exact department label matched; retained the full search term."))
        except SourceError as exc:directory_checks.append(attempt(DIRECTORY,"unavailable",exc))
    calls=[] if direct else [(search_url(cat,term),search,(cat,label,term)) for cat,label,term in requested]
    records,attempts=[],directory_checks
    for url,response,error in in_parallel(calls,workers=4):
        if error: attempts.append(attempt(url,"unavailable",error))
        else:
            rows,checks=response
            records.extend(rows); attempts.extend(checks)
    if direct:
        records,attempts=read_items({direct[0]:(direct[1],{})},None,"specified item",checked,deadline,[])
    elif not any(r.get("period") for r in records):
        # Search snippets are navigation only. A record is checked on eBay itself.
        term=requested[0][1] if len(requested)==1 else "products"
        query='site:ebay.com/itm/ '+term+' newly listed'
        try:
            from os import getenv
            engine="SearXNG" if getenv("AISSISTLY_SEARXNG_URL") else "DuckDuckGo"
            search_attempt={"publisher":engine,"status":"opened","reason":"Looked for exact eBay item URLs for "+term+"."}
            if engine=="DuckDuckGo":search_attempt["url"]="https://html.duckduckgo.com/html/?"+urlencode({"q":query,"kl":"us-en"})
            attempts.append(search_attempt)
            targets=[t for value in search_links(query,"en-US") if (t:=item_link(value))]
            excluded={r["itemId"] for r in records}
            candidates={key:(url,{}) for key,url in targets if key not in excluded}
            more,checks=read_items(candidates,None,"individually checked search matches",checked,time.monotonic()+5,[],
                                   requested=requested[0] if len(requested)==1 else None)
            records.extend(more);attempts.extend(checks)
            if not targets: search_attempt["reason"]="Discovery returned no exact eBay item-page URL for "+term+"."
        except (ValueError,SourceError,OSError) as exc:
            search_attempt.update(status="unavailable",reason=clipped(exc,220))
    unique={}
    for r in records:
        if r.get("period") or r["itemId"] not in unique: unique[r["itemId"]]=r
    return {"records":list(unique.values()),"attempts":attempts,"departments":[label for _,label,_ in requested] if not direct else ["specified item"],
            "currentDay":market_day(checked),"timeZone":MARKET_ZONE,"checkedAt":checked}

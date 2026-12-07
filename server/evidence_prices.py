"""Carry literal merchant asking prices into a scenario as display-only evidence."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import os
import re
import threading
import time
from datetime import date, datetime, timezone
from urllib.parse import parse_qs, urlencode, urlsplit

from cn_market_charts import ChartPage
from site_products import amount_key, boundary
from sources import SourceError, discover, now, read_public


def identity(value):
    return " ".join(str(value or "").casefold().split())


def product_url(value):
    if not isinstance(value,str) or len(value)>2000:return ""
    try:
        parts=urlsplit(value)
        if parts.scheme not in ("https","http") or not parts.hostname or parts.username or parts.password or not parts.path.strip("/"):return ""
        return value.split("#",1)[0].rstrip("/")
    except ValueError:return ""


def subject_name(subject):
    return str(subject.get("name") or subject.get("sku") or "") if isinstance(subject,dict) else str(subject or "")


def site_observations(report,subject,as_of):
    scan=report.get("websiteScan") or {}
    named=identity(subject_name(subject))
    target=product_url(subject_name(subject))
    if not named:return []
    matches=[p for p in scan.get("products",[]) if named in (identity(p.get("name")),identity(p.get("sku"))) or
             target and (target==product_url(p.get("productUrl")) or not p.get("productUrl") and p.get("sku") and
                         target==product_url(scan.get("seedUrl")) and target in {product_url(u) for u in p.get("pageUrls",[])})]
    if len(matches)!=1:return []
    item=matches[0]
    checked_pages={p.get("url"):p for p in scan.get("pages",[]) if p.get("url") and p.get("checkedAt")}
    disputed={(o.get("recordUrl"),o.get("recordLocator")) for c in scan.get("conflicts",[]) for o in c.get("offers",[])}
    rows=[]
    amounts=set()
    for o in item.get("offers",[]):
        url,locator=o.get("recordUrl"),o.get("recordLocator")
        if not url or not locator or url not in checked_pages or (url,locator) in disputed:continue
        # A category-page price or comparison-card snippet is insufficient for an exact SKU handoff.
        if product_url(url)!=product_url(item.get("productUrl") or scan.get("seedUrl")):continue
        stamp=o.get("observedAt") or checked_pages[url]["checkedAt"]
        moment=boundary(stamp)
        if not moment or not 0<=(as_of-moment).total_seconds()<=86400:continue
        if o.get("validityStatus") not in ("within-window","unknown") or o.get("conditionalPrice") or o.get("availabilityStatus")!="reported-available":continue
        if o.get("validityStatus")=="within-window" and not o.get("actionablePrice"):continue
        start=boundary(o.get("effectiveDate"));end=boundary(o.get("expiresAt"),True)
        if o.get("expiresAt") and (not end or end<as_of) or o.get("effectiveDate") and (not start or start>as_of):continue
        if o.get("sku") and item.get("sku") and identity(o["sku"])!=identity(item["sku"]):continue
        value=amount_key(o.get("price"))
        currency=str(o.get("currency") or "").upper()
        if value is None or value<=0 or not re.fullmatch("[A-Z]{3}",currency):continue
        amounts.add((value,currency))
        terms=[f"Retail asking price observed on the exact listing for {item['name']}.",
               f"Merchant reported availability at {stamp}."]
        if item.get("sku"):terms.append("SKU "+str(item["sku"])+".")
        if o.get("seller"):terms.append("Listed seller: "+str(o["seller"])+".")
        if o.get("expiresAt"):terms.append("Published offer end: "+str(o["expiresAt"])+".")
        else:terms.append("Offer expiration was unpublished.")
        terms.append("Pack, destination delivery and transaction price require separate evidence.")
        rows.append({"label":"Observed merchant asking price","value":f"{currency} {value:f}","amount":str(value),"currency":currency,
                     "unit":"listed offer","variant":item["name"],"sku":item.get("sku"),"source":url,"recordUrl":url,"recordLocator":locator,
                     "checkedAt":stamp,"observationDate":stamp[:10],"effectiveDate":o.get("effectiveDate"),"expiresAt":o.get("expiresAt"),
                     "status":"sourced","priceRole":"merchant-retail-ask","useForCost":False,"actionablePrice":False,
                     "conditions":" ".join(terms)})
    return rows[:1] if len(amounts)==1 else []


def original_product_urls(previous,subject):
    key=identity(subject_name(subject));links=[]
    direct=product_url(subject_name(subject))
    if direct:return [direct]
    for item in (previous.get("websiteScan") or {}).get("products",[]):
        if key in (identity(item.get("name")),identity(item.get("sku"))):
            links.append(product_url(item.get("productUrl")))
    for candidate in previous.get("productCandidates") or []:
        if candidate.get("kind")=="record" and identity(candidate.get("name"))==key:
            links.append(product_url(candidate.get("productUrl") or candidate.get("recordUrl")))
    return list(dict.fromkeys(v for v in links if v))[:2]


def discover_exact(subject):
    """Send only publicly recognizable model names to search; never send the conversation."""
    name=subject_name(subject).strip()
    if not shareable_model(name):return []
    hits=discover('"'+name+'" retail product price',"en-US")
    item_path=re.compile(r"/(?:products?|shop|items?|itm|dp|p)/|/[^/]+-p-\d+\.html$",re.I)
    return list(dict.fromkeys(u for raw in hits if (u:=product_url(raw)) and item_path.search(urlsplit(u).path)))[:2]


def retail_observations(previous,subject,direction,quantity=None,as_of=None):
    """An observation is evidence about one advertised offer, independent of the order quantity."""
    previous=previous or {}
    if previous.get("direction") not in (None,direction) or direction not in ("CN_US","US_CN"):return []
    clock=boundary(as_of or now())
    if not clock:return []
    rows=site_observations(previous,subject,clock)
    if rows:return rows
    if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes") or abs((clock-datetime.now(timezone.utc)).total_seconds())>300:return []
    from site_crawl import scan_site
    from site_analysis import assemble
    links=original_product_urls(previous,subject)
    if not links and any(identity(c.get("name"))==identity(subject_name(subject)) for c in previous.get("productCandidates",[])):
        try:links=discover_exact(subject)
        except (SourceError,ValueError,OSError,http.client.HTTPException):return []
    for url in links:
        try:
            batch=scan_site(url,max_pages=1,max_seconds=5,max_bytes=1600000)
            report=assemble({"query":url,"direction":direction},batch)
            rows=site_observations(report,subject,boundary(report["checkedAt"]) or clock)
            if rows:return rows
        except (SourceError,ValueError,OSError,http.client.HTTPException):continue
    return []


HUAWEI_GUIDE = "https://consumer.huawei.com/cn/support/content/zh-cn15967410/"
GIZTOP = "https://www.giztop.com/huawei-mate-60-pro.html"
XTECHZ = "https://www.xtechzplus.com/products/huawei-mate-60-pro-5g-dual-sim-12gb-512gb-china-version"
EBAY = "https://www.ebay.com/sch/i.html"
WEB_ERRORS = (SourceError, OSError, ValueError, UnicodeError, http.client.HTTPException)
MATE = re.compile(r"(?:huawei\s*|华为\s*)?mate\s*60\s*pro(?![+\w])", re.I)
SIZES = re.compile(r"(\d+)\s*(GB|TB)\b", re.I)
_retail_lock = threading.Lock()
_xtechz_last_seen = {}


def mate_subject(name):
    return bool(MATE.match(name) and not re.search(r"\b(?:plus|ultra|max|case|cover|screen|battery|charger)\b|保护|手机壳|电池",name,re.I))


def size_set(text):
    return {number + unit.upper() for number,unit in SIZES.findall(text)}


def fact(label,value,url,locator,stamp,role,conditions,**extra):
    return {"label":label,"value":value,"source":url,"recordUrl":url,"recordLocator":locator,
            "checkedAt":stamp,"observationDate":stamp[:10],"status":"sourced","priceRole":role,
            "useForCost":False,"actionablePrice":False,"conditions":conditions,**extra}


def fixed_record(url,deadline):
    from site_crawl import Robots, pace
    from sources import SourceHTTPError
    def same_record(target):
        if target.rstrip("/")!=url.rstrip("/"):
            raise SourceError("The source redirected away from the exact public record.")
    if url==XTECHZ:
        origin="https://www.xtechzplus.com"
        try:
            policy_url=origin+"/robots.txt"
            final,policy=read_public(policy_url,redirects=0,until=deadline,limit=512_000)
            if final!=policy_url or "<html" in policy[:300].lower():
                raise SourceError("The retailer's crawling policy was unavailable.")
            robots=Robots(policy)
        except SourceHTTPError as exc:
            if exc.status not in {404,410}:raise
            robots=Robots()
        if not robots.allows(url):raise SourceError("The merchant's robots policy disallows this product record.")
        pace(origin,robots.delay,deadline)
    return read_public(url,guard=same_record,until=deadline,limit=2_500_000)[1]


def launch_prices(name,body,stamp):
    root=ChartPage(body).root
    if not re.search(r"建议零售价\s*[（(]首发[）)]",root.text()):
        return []
    requested=size_set(name)
    rows=[]
    for table in root.elements("table"):
        if "价格（元）" not in table.text() or "开售时间" not in table.text():
            continue
        for tr in table.elements("tr"):
            cells=[td.text() for td in tr.elements("td")]
            for idx,cell in enumerate(cells[:-2]):
                model=re.fullmatch(r"HUAWEI\s+Mate\s*60\s+Pro\s+(\d+GB)\s*\+\s*(\d+[GT]B)",cell,re.I)
                if not model or not requested <= size_set(cell):
                    continue
                event=re.fullmatch(r"开售\s*[:：]\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s+\d{1,2}:\d{2}",cells[idx+1])
                if not event or not re.fullmatch(r"\d{1,6}(?:\.\d{1,2})?",cells[idx+2]):
                    continue
                day=date(*map(int,event.groups())).isoformat()
                if day>stamp[:10]:continue
                amount=cells[idx+2]
                rows.append(fact("Mainland China launch RRP","CNY "+amount,HUAWEI_GUIDE,
                                 f"建议零售价（首发） > {cell} > 预售/开售时间, 价格（元）",stamp,
                                 "historical-manufacturer-rrp","Huawei's suggested retail price at first sale in mainland China. Historical benchmark only.",
                                 currency="CNY",country="China",variant=cell,unit="handset",observationDate=day,effectiveDate=day))
    variants={r["variant"] for r in rows}
    return rows if len(rows)==len(variants) else []


def giztop_stock(name,body,stamp):
    root=ChartPage(body).root
    titles=[v.text() for v in root.elements("h1")]
    stock={v.text().casefold() for v in root.elements(css="stock")}
    sku=[v.text() for v in root.elements() if v.attrs.get("itemprop")=="sku"]
    if titles!=["Huawei Mate 60 Pro"] or sku!=["HWMT60PR"] or stock!={"out of stock"}:return []
    return [fact("Giztop stock check","Out of stock",GIZTOP,"h1 + [itemprop=sku] + .stock.unavailable",stamp,
                 "merchant-availability","Publisher-reported availability for the configurable handset page. Embedded price metadata cannot be used as a purchasable offer.",
                 variant=titles[0],sku=sku[0])]


def xtechz_offers(name,body,stamp):
    """Read explicit variant offers on this public retailer detail page; currency comes from each offer."""
    from sources import Page
    page=Page()
    page.feed(body)
    if re.search(r"captcha|robot check|access denied|security verification|verify you are human",page.title,re.I):
        raise SourceError("The retailer requires an interactive access check.")
    if re.search(r'<meta\b[^>]*name=["\x27]robots["\x27][^>]*content=["\x27][^"\x27]*(?:noindex|none)',body,re.I):return []
    if re.search(r"\b(?:refurbished|used|pre-owned|parts|damaged)\b|二手|翻新",name,re.I):return []
    if not mate_subject(name) or not size_set(name)<={"12GB","512GB"}:return []
    selected_color=re.search(r"\b(cyan|purple|silver|black|red|blue|green|white|gold|pink)\b",name,re.I)
    prefix="Huawei Mate 60 Pro 5G Dual SIM 12GB+512GB (China Version)"
    rows={}
    disputed=set()
    for script_index,node in enumerate(page.structured):
        if not isinstance(node,dict) or node.get("@type")!="Product" or identity(node.get("name"))!=identity(prefix):continue
        offers=node.get("offers") or []
        for index,offer in enumerate(offers if isinstance(offers,list) else [offers]):
            if not isinstance(offer,dict) or offer.get("@type")!="Offer":continue
            title=offer.get("name","")
            color=re.fullmatch(re.escape(prefix)+r"\s*-\s*(Cyan|Purple|Black|Silver)",title,re.I)
            if not color or selected_color and selected_color[1].lower()!=color[1].lower():continue
            sku=offer.get("sku","")
            link=offer.get("url","")
            if not re.fullmatch(r"XTM\d{5,9}",sku) or not re.fullmatch(re.escape(XTECHZ)+r"\?variant=\d{8,18}",link):continue
            raw=str(offer.get("price",""))
            if not re.fullmatch(r"(?:[1-9]\d{0,2}(?:,\d{3})*|[1-9]\d*)(?:\.\d{1,2})?",raw):continue
            amount=amount_key(raw.replace(",",""))
            end=offer.get("priceValidUntil","")
            if (offer.get("priceCurrency")!="SGD" or not amount or amount<=0 or
                not re.fullmatch(r"https?://schema.org/InStock",offer.get("availability","")) or
                not re.fullmatch(r"https?://schema.org/NewCondition",offer.get("itemCondition","")) or
                not re.fullmatch(r"\d{4}-\d{2}-\d{2}",end) or not boundary(end,True) or boundary(end,True)<boundary(stamp) or
                any(offer.get(k) for k in ("priceSpecification","eligibleQuantity","eligibleCustomerType","eligibleRegion","validFrom","availabilityStarts"))):
                disputed.add(sku);continue
            if sku in rows and (rows[sku]["amount"]!=str(amount) or rows[sku]["offerUrl"]!=link or rows[sku]["variant"]!=title):
                disputed.add(sku);continue
            locator=f'JSON-LD Product "{prefix}" [script {script_index+1}] > offers[{index}] (sku {sku}) > price, priceCurrency, availability, itemCondition, priceValidUntil'
            rows[sku]=fact("Singapore merchant retail asking price","SGD "+format(amount,",.2f"),XTECHZ,locator,stamp,
                           "merchant-retail-ask","XTECHZ+ reports the single handset in stock in new condition. Delivery destination, freight, taxes, wholesale terms and completed US sales are separate.",
                           amount=str(amount),unit="handset",sku=sku,variant=title,offerUrl=link,expiresAt=end,
                           condition="New",currency="SGD",country="Singapore merchant",availabilityStatus="reported-available")
    return [row for sku,row in rows.items() if sku not in disputed][:4]


def remember_xtechz(name,rows,stamp):
    """Only keep offers independently read by this process from the fixed retail page."""
    with _retail_lock:
        for sku,row in list(_xtechz_last_seen.items()):
            if acceptable_model(name,row["variant"]) and row["checkedAt"]<=stamp:
                _xtechz_last_seen.pop(sku,None)
        for row in rows:
            if row["sku"] not in _xtechz_last_seen or _xtechz_last_seen[row["sku"]]["checkedAt"]<=row["checkedAt"]:
                _xtechz_last_seen[row["sku"]]=dict(row)
        while len(_xtechz_last_seen)>8:
            oldest=min(_xtechz_last_seen,key=lambda sku:_xtechz_last_seen[sku]["checkedAt"])
            _xtechz_last_seen.pop(oldest)


def read_xtechz(name,deadline):
    body=fixed_record(XTECHZ,deadline)
    stamp=now()
    rows=xtechz_offers(name,body,stamp)
    remember_xtechz(name,rows,stamp)
    return rows,[]


def earlier_xtechz(name,stamp):
    clock=boundary(stamp)
    with _retail_lock:rows=list(_xtechz_last_seen.values())
    for row in rows:
        if (not acceptable_model(name,row["variant"]) or re.search(r"\bused|refurbished|二手|翻新",name,re.I) or
            not 0<=(clock-boundary(row["checkedAt"])).total_seconds()<86400 or boundary(row["expiresAt"],True)<clock):
            continue
        return {**row,"priceRole":"previous-merchant-observation","label":"Previously observed merchant asking price",
                "availabilityStatus":"not-reconfirmed","conditions":"The merchant previously reported this exact SKU and price at the cited check time. The new live request failed. Current availability and price are unknown."}
    return None


def acceptable_model(name,title):
    from manufacturer_releases import ACCESSORY, model_key, models, publishers
    if ACCESSORY.search(title):return False
    colors=re.findall(r"\b(?:black|white|cyan|silver|purple|blue|red|green|gold|pink)\b",name,re.I)
    if colors and not all(re.search(r"\b"+color+r"\b",title,re.I) for color in colors):return False
    if mate_subject(name):
        return bool(re.search(r"\b(?:huawei|华为)\s+mate\s*60\s*pro(?![+\w]|\s*(?:plus|max|ultra)\b)",title,re.I)
                    and size_set(name)<=size_set(title))
    brands=set(publishers(name,"China")+publishers(name,"USA"))
    for brand in brands:
        wanted={model_key(model) for model in models(name,brand)}
        found={model_key(model) for model in models(title,brand)}
        if wanted and wanted==found and size_set(name)<=size_set(title):return True
    return identity(name)==identity(title)


def shareable_model(name):
    """An external search receives only a short catalog identity, never a conversation."""
    if not re.fullmatch(r"[\w .'’#+()-]{2,85}",name) or len(name.split())>11:return False
    if re.search(r"\b(?:my|your|please|password|secret|account|email|invest|price|cost|profit|customer|order|ship|address)\b|密码|地址|账户|订单",name,re.I):return False
    from manufacturer_releases import models, publishers
    brands=set(publishers(name,"China")+publishers(name,"USA"))
    if mate_subject(name):brands.add("Huawei")
    for brand in brands:
        for model in models(name,brand):
            residue=re.sub(re.escape(model)," ",name,count=1,flags=re.I)
            residue=re.sub(re.escape(brand)," ",residue,flags=re.I)
            residue=re.sub(r"\b(?:\d+\s*[GT]B|black|white|silver|cyan|purple|blue|red|green|gold|new|used|refurbished|unlocked|RAM|ROM|5G)\b",
                           " ",residue,flags=re.I)
            if not residue.strip(" +-/#,()"):return True
    from product_grounding import category_hint
    return bool(category_hint(name))


def merchant_record(url,name,direction):
    from site_analysis import assemble
    from site_crawl import scan_site
    batch=scan_site(url,max_pages=1,max_seconds=5,max_bytes=1_700_000)
    report=assemble({"query":url,"direction":direction},batch)
    pages=report["websiteScan"]
    if not pages["pages"]:
        raise SourceError(next((x["reason"] for x in pages.get("skipped",[]) if x.get("reason")), "The retailer did not expose the product page."))
    clock=boundary(report["checkedAt"])
    matches=[p for p in pages["products"][:12] if (product_url(name) and
             (product_url(p.get("productUrl"))==product_url(name) or not p.get("productUrl") and p.get("sku") and
              name in p.get("pageUrls",[]) and len(pages["products"])==1)) or acceptable_model(name,p.get("name",""))]
    rows=[]
    for item in matches:
        rows.extend(site_observations(report,item.get("sku") or item["name"],clock))
        group=next((s for s in report["sections"] if s.get("productId")==item["id"]),{})
        for key in ("sku","model","mpn","brand"):
            fields=[r for r in group.get("items",[]) if r.get("field")==key and r.get("recordUrl")==url and r.get("recordLocator")]
            if not fields or len({r["value"] for r in fields})!=1:continue
            row=fields[0]
            rows.append(fact("Merchant product identification · "+key,str(row["value"]),url,row["recordLocator"],row["checkedAt"],
                             "merchant-product-identity","The opened product record publishes this identifier. Stock and pricing require separate offer fields.",
                             variant=item["name"],sku=item.get("sku")))
            break
    return rows[:8]


def ebay_completions(name,url,deadline):
    from ebay_listings import item_link, open_html
    final,page=open_html(url,deadline)
    params=parse_qs(urlsplit(final).query)
    if params.get("LH_Sold")!=["1"] or params.get("LH_Complete")!=["1"] or params.get("_nkw")!=[name]:
        raise SourceError("eBay did not return the requested completed and sold search.")
    rows=[]
    attempts=[]
    for detail_url in list(page.result_links.values())[:2]:
        rec=item_link(detail_url)
        if not rec or time.monotonic()>=deadline:break
        try:
            dest,detail=open_html(rec[1],deadline)
            title=" ".join(" ".join(detail.heading).split())
            if item_link(dest)!=rec or detail.record_id!=rec[0] or not acceptable_model(name,title):
                raise SourceError("The recorded item ID or exact product variant did not match.")
            # Use explicit transaction fields on the same opened item. An ended listing,
            # strikethrough ask, Best Offer flag or result-card price cannot establish proceeds.
            lines=[" ".join(p.split()) for p in detail.parts]
            def labelled(pattern):
                hits=[]
                for i,line in enumerate(lines):
                    m=re.fullmatch(pattern+r"\s*:\s*(.*)",line,re.I)
                    if m:hits.append(m[1] or (lines[i+1] if i+1<len(lines) else ""))
                return hits[0] if hits and len(set(hits))==1 else ""
            paid=re.fullmatch(r"(?:USD\s*|US\s*\$\s*)(\d{1,3}(?:,\d{3})*(?:\.\d{2})?|\d+(?:\.\d{2})?)",labelled(r"Sold for"))
            day=labelled(r"Sold on")
            condition=labelled(r"(?:Item )?Condition")
            stamp=now()
            if not paid or not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day) or not condition or re.search(r"best offer accepted", " ".join(lines),re.I):
                raise SourceError("The item did not expose one final sold amount, sale date and condition.")
            if re.search(r"\bnew\b",name,re.I) and not re.fullmatch(r"(?:brand )?new(?: with (?:box|tags))?",condition,re.I):
                raise SourceError("The sale condition differed from the requested new product.")
            if re.search(r"\b(?:used|refurbished)\b",name,re.I) and not any(v in condition.lower() for v in ("used","refurbished","pre-owned")):
                raise SourceError("The sale condition differed from the requested product.")
            age=(date.fromisoformat(stamp[:10])-date.fromisoformat(day)).days
            if not 0<=age<=90:raise SourceError("The sale fell outside the last 90 days.")
            rows.append(fact("eBay.com completed-sale observation","USD "+paid[1],dest,
                        f"eBay item {rec[0]} > Sold for, Sold on and Condition",stamp,"completed-marketplace-sale",
                        "One completed eBay.com item. Buyer destination, negotiated terms, tax and shipping require separate records. This observation alone cannot establish expected revenue.",
                        variant=title,condition=condition,channel="eBay.com",currency="USD",country="US storefront",unit="listing",observationDate=day))
            attempts.append(checked("eBay item",dest,"confirmed","One exact completed-item record matched."))
        except WEB_ERRORS as exc:
            attempts.append(checked("eBay item",rec[1],"unavailable",str(exc)))
    return rows,attempts


def checked(publisher,url,status,reason):
    return {"sourceName":publisher,"url":url,"status":status,"reason":str(reason)[:350],"checkedAt":now()}


def product_evidence(previous,subject,direction,quantity=None,as_of=None,marketplace=None,refresh=False):
    """Check current records and preserve each claim's role and exact opened source."""
    previous=previous or {}
    name=subject_name(subject).strip()
    stamp=as_of or now()
    dossier={"subject":name,"checkedAt":stamp,"observations":[],"facts":[],"attempts":[],"summary":[],"nextStep":""}
    if not name or direction not in ("CN_US","US_CN") or previous.get("direction") not in (None,direction):
        previous={}
        if not name or direction not in ("CN_US","US_CN"):return dossier
    clock=boundary(stamp)
    if not clock:return dossier
    if not refresh:dossier["observations"]=site_observations(previous,name,clock)
    ebay=direction=="CN_US" and identity(marketplace) in {"ebay","ebay.com","ebay us"}
    phone=mate_subject(name)
    dossier["nextStep"]=("Specify storage, color and new or used condition. " if phone else "")+(
        "Match a dated supplier quote for your quantity with an eBay Product Research export showing actual sold prices, accepted offers, sale dates, condition, shipping and buyer market."
        if ebay else "Match a dated supplier quote for your quantity with completed destination sales for the same variant and condition.")
    if os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"} or abs((clock-datetime.now(timezone.utc)).total_seconds())>300:
        return dossier
    deadline=time.monotonic()+9
    tasks=[]
    if phone:
        for label,url,reader in (("Huawei China purchase guide",HUAWEI_GUIDE,launch_prices),("Giztop",GIZTOP,giztop_stock)):
            tasks.append((label,url,"facts",lambda u=url,r=reader:(r(name,fixed_record(u,deadline),now()),[])))
    links=original_product_urls(previous,name)
    adafruit=re.fullmatch(r"Adafruit\s+(?:product|SKU|PID|#)\s*#?(\d{1,6})",name,re.I)
    if adafruit:links=["https://www.adafruit.com/product/"+adafruit[1]]
    if phone and size_set(name)<={"12GB","512GB"}:
        tasks.append(("XTECHZ+ Singapore",XTECHZ,"observations",lambda:read_xtechz(name,deadline)))
    if not links and shareable_model(name) and not phone and not dossier["observations"]:
        try:links=discover_exact(name)
        except WEB_ERRORS as exc:
            dossier["attempts"].append(checked("Public product-page discovery",None,"unavailable",str(exc)))
    if not dossier["observations"] or refresh:
        for url in links[:2]:
            tasks.append((urlsplit(url).hostname,url,"merchant",lambda u=url:(merchant_record(u,u if adafruit else name,direction),[])))
    if ebay and shareable_model(name):
        url=EBAY+"?"+urlencode({"_nkw":name,"LH_Sold":"1","LH_Complete":"1"})
        tasks.append(("eBay.com sold and completed listings",url,"facts",lambda u=url:ebay_completions(name,u,deadline)))
    def probe(task):
        label,url,key,read=task
        try:
            rows,details=read()
            reason="Verified the cited product-specific fields." if rows else (
                "No exact completed transaction with a final paid price, sale date and condition was verified." if label.startswith("eBay") else
                "The opened record did not establish the required fields for this product and variant.")
            return key,rows,[checked(label,url,"confirmed" if rows else "opened-no-match",reason),*details]
        except WEB_ERRORS as exc:return key,[],[checked(label,url,"unavailable",str(exc))]
    with ThreadPoolExecutor(max_workers=4) as pool:
        for key,rows,attempts in pool.map(probe,tasks):
            if key=="merchant":
                for row in rows:
                    dossier["observations" if row["priceRole"]=="merchant-retail-ask" else "facts"].append(row)
            else:dossier[key].extend(rows)
            dossier["attempts"].extend(attempts)
    historic=[r for r in dossier["facts"] if r["priceRole"]=="historical-manufacturer-rrp"]
    if historic:
        entries=[r["variant"].split(" Pro ")[-1]+" "+r["value"]+" ("+r["effectiveDate"]+")" for r in historic]
        dossier["summary"].append("Huawei’s mainland launch guide lists "+", ".join(entries)+". These are historical launch prices.")
    if any(r["priceRole"]=="merchant-availability" for r in dossier["facts"]):
        dossier["summary"].append("Giztop currently marks its Mate 60 Pro handset listing out of stock.")
    if dossier["observations"]:
        row=dossier["observations"][0]
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} displayed {row['value']} for {row['variant']}. That is a retail asking price.")
    elif any(r["priceRole"]=="merchant-product-identity" for r in dossier["facts"]):
        row=next(r for r in dossier["facts"] if r["priceRole"]=="merchant-product-identity")
        dossier["summary"].append(f"{urlsplit(row['recordUrl']).hostname} identifies {row['variant']} with {row['label'].split(' · ')[-1]} {row['value']}. A matching, available offer with a confirmed price is still needed.")
    if any(a["url"]==XTECHZ and a["status"]=="unavailable" for a in dossier["attempts"]):
        prior_offer=earlier_xtechz(name,now())
        if prior_offer:
            dossier["facts"].append(prior_offer)
            dossier["summary"].append(f"At {prior_offer['checkedAt']}, XTECHZ+ displayed {prior_offer['value']} for {prior_offer['variant']}. The latest check could not reconfirm that offer or stock.")
    if ebay:
        sales=[r for r in dossier["facts"] if r["priceRole"]=="completed-marketplace-sale"]
        if sales:
            row=sales[0]
            dossier["summary"].append(f"One eBay.com sale recorded {row['value']} for {row['variant']} ({row['condition']}, {row['observationDate']}).")
        elif any(a["sourceName"].startswith("eBay") for a in dossier["attempts"]):
            dossier["summary"].append("The public eBay.com completed-listing check yielded no verifiable paid amount for this item.")
    return dossier

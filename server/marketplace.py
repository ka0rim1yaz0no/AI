"""Answer marketplace questions with opened publications, listings or private tabular records."""
import csv
import io
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import ebay_auto
import ebay_listings
import ebay_bestsellers
from reference_checks import reference_plan
from sources import Page, SourceError, clipped, in_parallel, now, open_source, public


COLLECTED="https://pages.ebay.com/collected/"
WATCHLIST="https://pages.ebay.com/ebay-watchlist-trend-report/"
SELLER_GUIDE="https://www.ebay.com/help/selling/selling-tools/product-research?id=4853"
SELLER_RANK=re.compile(r"(?:\b(?:top(?:[ -]*(?:1|one|ranked))?|leading|biggest|largest|number[ -]*(?:one|1)|no\.?\s*1|highest[- ]selling)|#\s*1)\s+(?:(?:mainland|china[- ]based|chinese|ebay|rated)\s+){0,3}(?:sellers?|merchants?|stores?)\b|(?:榜首|第一名?|头部|销量最高)(?:的)?(?:中国)?(?:卖家|商家|店铺)|(?:卖家|商家)(?:排行榜|排名|第一)",re.I)
URL=re.compile(r"https?://[^\s<>\"，。]+",re.I)
EBAY=re.compile(r"(?<![a-z0-9_.])e[\s-]?bay(?:\.com)?(?![a-z0-9_])|易贝|亿贝",re.I)
NEW=re.compile(r"\b(?:latest|newest|newly listed|recently listed|launched|launches|released today|what(?:'s| is) new|new (?:items?|products?|listings?))\b|最新|新上架|新品|刚上架|今天上市|今日首发",re.I)
SOLD=re.compile(r"\b(?:most (?:bought|buy|sold|purchased|popular)|sold (?:the )?most|best[ -]?sell(?:ers?|ing)|top[ -]?(?:selling|seller)|sold counts?|units? sold|sales rank|highest sales)\b|热销|畅销|最热卖|买得最多|购买最多|销量|卖得最多",re.I)
TREND=re.compile(r"\b(?:trend(?:ing|s)?|popular|in demand|growing|growth|sales momentum)\b|趋势|流行|热门|增长",re.I)
CURRENT=re.compile(r"\b(?:today|current(?:ly)?|right now|as of now|top[ -]?1|number one|number 1|no\.?\s*1)\b|#\s*1|今天|今日|当前|现在|目前|榜首|第一名",re.I)
HISTORICAL=re.compile(r"\b(?:yesterday|historical|history|previously|last|past|during|was|were)\b|(?<!\d)20\d\d(?!\d)|历史|昨天|过去|上周|上月",re.I)
MARKET=re.compile(r"\b(?:marketplace|storefront|online store|website|site|retailer|catalog|catalogue)\b|网站|商城|店铺|平台",re.I)
FIELD=re.compile(r"^[\w /()-]{1,48}[:：=]\s*\S")
FOLLOW=re.compile(r"^(?:what (?:about|are|is|sold|was|is)|which|and |show|now |try |instead|then |那|再|什么|哪个|哪些|换成|销量|最新|趋势)",re.I)
HEADERS={
    "title":("title","product","product title","item","item title","product name","listing title","商品","商品名称","商品标题","产品名称","标题"),
    "sku":("sku","seller sku","variant sku","型号","货号"),
    "listing":("item id","item number","item #","listing id","商品编号","刊登编号","物品编号"),
    "record":("transaction id","order line id","record id","transaction number","交易编号","交易行号","订单行号"),
    "count":("quantity sold","units sold","sold quantity","net units sold","total sold","number sold","成交数量","售出数量","销售数量","净销量","销量"),
    "sale":("sale date","sold date","transaction date","date sold","sold on","成交日期","销售日期"),
    "listed":("listing date","listing start date","start date of listing","listed on","listing start time","item origin date","上架日期","刊登开始日期","上架时间"),
    "start":("period start","observation start","window start","统计开始","开始日期"),
    "end":("period end","observation end","window end","统计结束","结束日期"),
    "category":("category","category name","类别","类目","分类"),
    "market":("marketplace","market","site","storefront","市场","站点","平台"),
    "status":("status","transaction status","order status","payment status","状态","交易状态"),
    "condition":("condition","item condition","成色","商品状态"),
    "returns":("units returned","quantity returned","returned quantity","退货数量"),
    "seller":("seller","seller id","seller username","merchant","卖家","卖家编号","卖家账号"),
    "sellerCountry":("seller country","seller location","seller country of registration","merchant country","卖家国家","卖家所在地"),
    "buyerCountry":("buyer country","buyer location","buyer country of residence","买家国家","买家所在地"),
}
BY_HEADER={v:k for k,aliases in HEADERS.items() for v in aliases}
LISTING_URL=re.compile(r"^/(?:itm|p)/")
CATEGORY_TOP=re.compile(r"best[ -]?sell(?:er(?:s)?|ing)|top[ -]?(?:seller|selling)|\bsell(?:s)?\s+(?:the\s+)?(?:best|most)\b|(?:#\s*1|top\s*(?:1|one)|number\s*(?:1|one)|most[ -](?:sold|bought|purchased)|sales rank)\b|畅销|销量第一|卖得最多|最热卖",re.I)
MERCHANT=re.compile(r"\b(?:who(?:'s| is| are| ranks| sells| sold)|(?:which|what)\s+(?:eBay\s+)?(?:seller|vendor|store|merchant|shop)(?:\s|\?|$)|seller (?:account|user(?:name)?|ID)|merchant|top[ -]rated seller|store account)\b|哪(?:个|位|家)(?:卖家|商家|店铺)|卖家账号|卖家排名",re.I)
SPECIAL_PERIOD=re.compile(r"\b(?:today|tonight|yesterday|right now|currently|this (?:morning|week|month|quarter|year)|(?:last|past|previous) (?:\d+ )?(?:days?|weeks?|months?|quarter|year)|20\d\d(?:-\d\d-\d\d)?)\b|今天|今日|昨天|本周|本月|上周|上月|过去\d+天",re.I)
MARKET_SCOPE=re.compile(r"\b(?:mainland china|chinese|china|britain|united kingdom|uk|japan|canada|germany|australia|france|india|mexico|brazil|singapore|philippines|italy|spain|europe|worldwide|globally|global|united states|usa|us)\b|中国|英国|日本|加拿大|德国|澳大利亚|全球|美国",re.I)
SALES_MEASURE=re.compile(r"\b(?:by (?:net )?(?:units(?: sold)?|revenue|sales volume|transactions|orders)|units sold|net sales|gross sales|GMV|revenue|completed transactions)\b|按销量|销售额|净销量",re.I)
LISTING_ESTIMATE=re.compile(r"\b(?:by\s+)?estimated\s+(?:units? sold|sales(?: counts?)?|sold(?: counts?)?|quantity sold)\b|预估销量|估计销量",re.I)
LOCATION_FILTER=re.compile(r"\b(?:buyers?|seller location|item location|ships? to|shipping to|ships? from|domestic purchases?)\b|买家|发货地|收货地",re.I)


def category_plan(text,url="",old=None,with_export=False):
    """Route product-category ranks separately from sellers, pricing and private exports."""
    old=old or {}
    text,*details=ebay_bestsellers.ANALYSIS_TAIL.split(text,1)
    explicit=bool(EBAY.search(text) or re.match(r"https?://(?:[\w-]+\.)?ebay\.",url,re.I))
    wide=bool(old and re.search(r"\b(?:across (?:all (?:of )?)?(?:of )?(?:eBay|the marketplace|categories)|(?:all (?:of )?eBay|eBay[- ]wide|marketplace[- ]wide|site[- ]wide|overall|entire (?:site|marketplace)|whole (?:site|marketplace)))\b|整个(?:平台|易贝)|全站",text,re.I))
    referring=bool(re.search(r"\b(?:that|this|these|it|same (?:machine|product|item|model))\b|这款|上述",text,re.I) or any(str(r.get("product","")).casefold() in text.casefold() for r in old.get("records",[]) if r.get("product")))
    wide=wide and referring
    if with_export or not (explicit or old) or NEW.search(text) or (not wide and named_rank_question(text)):return None
    if MERCHANT.search(text) or re.search(r"\b(?:cost|profit|margin|valuation|importing|invest|export|spreadsheet|screenshot|sell for|selling price)\b|导出|截图|成本",text,re.I):return None
    listing_estimate=bool(LISTING_ESTIMATE.search(text))
    rank=bool(listing_estimate or CATEGORY_TOP.search(text) or ebay_bestsellers.ORDINAL.search(text) or
              SALES_MEASURE.search(text) and re.search(r"\b(?:best|top|highest|leader)\b|最高|第一",text,re.I))
    link=ebay_bestsellers.fixed_category(url)
    time=SPECIAL_PERIOD.search(text)
    place=MARKET_SCOPE.search(URL.sub("",text))
    host=urlsplit(url).hostname if url else None
    foreign_host=host and re.match(r"(?:www\.)?ebay\.(?!com$)",host,re.I)
    geography=host if foreign_host else place[0] if place else None
    measured=SALES_MEASURE.search(LISTING_ESTIMATE.sub(" ",text))
    rollup=re.fullmatch(r"(?:what (?:about|are)|show(?: me)?|and|any)?\s*(?:the )?(?:other|more|all) (?:types|machines|categories|options)(?: of machines)?[?!. ]*|其他(?:类型|机器|品类)",text,re.I)
    # Keep the subject's qualifiers. Removing just the conversational wrapper preserves brand, size and accessories.
    cleaned=re.sub(r"\b(?:when it comes to|as (?:for|regards)|in terms of|what about|how about|as for|please check|let['’]s try|(?:which\s+)?sell(?:s)?\s+(?:the\s+)?(?:most|best))\b"," ",text,flags=re.I)
    if listing_estimate:
        cleaned=re.sub(r"\bcompare\b"," ",LISTING_ESTIMATE.sub(" ",cleaned),flags=re.I)
    cleaned=SPECIAL_PERIOD.sub(" ",cleaned)
    cleaned=SALES_MEASURE.sub(" ",cleaned)
    if place:cleaned=MARKET_SCOPE.sub(" ",cleaned)
    pick=re.fullmatch(r"(?:the\s+)?(?:option|choice|category|number|rank|item|#)?\s*#?\s*(\d{1,3}|first|second|third|fourth|fifth)(?:\s+one)?[?!. ]*",text,re.I)
    n=1
    if old and pick:
        number=pick[1].lower()
        n=int(number) if number.isdigit() else ("first","second","third","fourth","fifth").index(number)+1
        if old.get("scopeKind") in ("broad","broad-machinery"):
            options=old.get("options") or old.get("categories") or []
            if not 1<=n<=len(options):return {**old,"invalidOption":n}
            cleaned=options[n-1];n=1
        else:cleaned=old.get("selection") or old.get("scope","")
    elif wide:cleaned=old.get("selection") or old.get("scope","")
    elif old and rollup:cleaned=old.get("parentScope") or ("machines" if old.get("machinery") else "products")
    scope=ebay_bestsellers.category_scope(cleaned,url or None)
    category=scope["scopeKind"]
    typ=scope.get("term","")
    # A generic seller question without an item category uses the merchant-account path.
    if SELLER_RANK.search(text) and category not in ("category","broad-machinery") and not re.search(r"\bmachines?|\bproducts?|\bitems?|机器|商品",text,re.I):return None
    contextual=bool(old and (not explicit or wide))
    if not (rank or link or contextual and (pick or rollup or category in ("category","broad-machinery") or time or place or measured)):
        return None
    if not rank and not link and not contextual:return None
    if contextual and not pick and not rollup and (time or place or measured) and category=="broad":
        cleaned=old.get("selection") or old.get("scope","")
        scope=ebay_bestsellers.category_scope(cleaned)
    if not pick:
        indicated=re.search(r"(?:#|rank\s*#?|number\s+|No\.\s*)(\d{1,3})\b",text,re.I)
        if indicated:n=int(indicated[1])
    dates=re.findall(r"\b20\d\d-\d\d-\d\d\b",text)
    period=" through ".join(dates[:2]) if len(dates)>1 else time[0] if time else old.get("requestedPeriod") if contextual else None
    geography=geography or (old.get("requestedGeography") if contextual else None)
    measure=measured[0] if measured else old.get("requestedMeasure") if contextual else None
    selection=scope["categories"][0] if scope["scopeKind"]=="category" else (scope.get("term") or "machines" if scope["scopeKind"]=="broad-machinery" else cleaned.strip())
    parentscope=(old.get("selection") if old.get("scopeKind") in ("broad-machinery","broad") else old.get("parentScope")) if contextual else None
    return {"selection":selection,"query":text,"listingEstimate":listing_estimate,"analysisRequest":details[0] if details else "",
            "scopeKind":scope["scopeKind"],"scope":scope.get("term") or selection,
            "categories":scope["categories"],"market":"eBay US","requestedGeography":geography,
            "requestedPeriod":period,"requestedMeasure":measure,"requestedRank":n,"url":url,
            "parentScope":parentscope,"wideConfirmation":wide,"referencedRecords":(old.get("referencedRecords") or old.get("records") or [])[:8] if wide else [],
            "locationFilter":bool(contextual and old.get("locationFilter")),
            "machinery":scope["scopeKind"]=="broad-machinery" or bool(re.search(r"\bmachin|机器|机械",selection,re.I)) or bool(contextual and old.get("machinery"))}


def seller_category(text,old):
    extracted=re.search(r"(?:sellers?|stores?|merchants?|vendors?|seller accounts?)\s+(?:(?:of|for|in|selling)\s+(?:the\s+)?)?(.+?)(?=\s+on\s+eBay|[?!]|$)",text,re.I)
    possibilities=[extracted[1] if extracted else "",re.sub(r"\b(?:who|which|what|seller(?:s| account)?|merchant|store|vendor|biggest|largest|has|have)\b"," ",text,flags=re.I)]
    for phrase in possibilities:
        if not phrase:continue
        subject=ebay_bestsellers.category_scope(MARKET_SCOPE.sub("",phrase))
        if subject["scopeKind"]=="category":return subject["categories"][0]
        if subject["scopeKind"]=="broad-machinery":return subject["term"]
    return (old.get("scope") or "") if old.get("scopeKind")=="category" and re.search(r"this (?:category|product)|those|that (?:category|machine)|among them",text,re.I) else ""


def chinese(query):
    return bool(re.search(r"[\u3400-\u9fff]",query))


def canonical_link(raw):
    raw=raw.rstrip(".,?!;:。），）)")
    if "://" not in raw:
        raw="https://"+raw
    try:
        p=urlsplit(raw)
        if p.scheme in ("http","https") and p.hostname and not p.username and not p.password and p.port in (None,80,443):
            return raw
    except ValueError:
        pass
    return ""


def header_names(line):
    delimiter="\t" if "\t" in line else ","
    cols=next(csv.reader([line],delimiter=delimiter),[])
    return delimiter,[BY_HEADER.get(v.strip().lstrip("\ufeff").casefold().replace("_"," ")) for v in cols]


def split_export(query):
    lines=query.splitlines()
    for i,line in enumerate(lines[:24]):
        delim,keys=header_names(line)
        if ("title" in keys or "seller" in keys) and ("count" in keys or "listed" in keys):
            name=lines[i-1].strip() if i and re.fullmatch(r"[^/\\\x00-\x1f]{1,120}\.(?:csv|tsv|txt)",lines[i-1].strip(),re.I) else ""
            prompt="\n".join(lines[:i-int(bool(name))]).strip()
            return prompt,name or "Pasted table",delim,keys,"\n".join(lines[i+1:])
    return query,None,None,[],None


def request(query, previous=None):
    prompt,name,delimiter,keys,data=split_export(query)
    first=prompt.split("\n\n",1)[0].strip()
    if URL.fullmatch(first) and len(prompt)<1400:
        first=prompt.strip()
    link=URL.search(first)
    domain=r"(?<![\w@./])(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/[\w./?=%&+-]*)?"
    bare=re.fullmatch(domain,first,re.I)
    if not bare and (MARKET.search(first) or re.search(r"analy[sz]e|research|summari[sz]e|分析",first,re.I)):
        bare=re.search(domain,first,re.I)
    url=canonical_link(link[0] if link else bare[0]) if link or bare else ""
    host=(urlsplit(url).hostname or "").lower() if url else ""
    ebay=(host=="ebay.com" or host.endswith(".ebay.com")) if host else bool(EBAY.search(first))
    old=(previous or {}).get("marketplace") or {}
    carry=not ebay and not url and old and (FOLLOW.search(first) or SOLD.search(first) or NEW.search(first) or TREND.search(first) or name)
    plan=category_plan(first,url,old.get("categoryRanking"),with_export=bool(name))
    if plan:
        carry=bool(old.get("categoryRanking") and not EBAY.search(first) and not url)
        return {"platform":"eBay","url":url,"category":plan.get("scope",""),"modes":["category-bestsellers"],"language":"zh" if chinese(first) else "en",
                "source":name,"delimiter":delimiter,"keys":keys,"data":data,"prompt":first,"carry":carry,"categoryRanking":plan}
    if carry:
        ebay=old["platform"]=="eBay"
        url=old.get("url","")
        host=urlsplit(url).hostname or ""
    modes=[k for k,p in (("sold",SOLD),("newest",NEW),("trend",TREND)) if p.search(first)]
    if ebay and (SELLER_RANK.search(first) or MERCHANT.search(first) and CATEGORY_TOP.search(first)):modes=["seller-rank"]
    if ebay and MERCHANT.search(first) and re.search(r"sell(?:s|ing)? (?:the )?most|most sales|highest sales|biggest|largest|highest[- ]selling",first,re.I):modes=["seller-rank"]
    if not modes and re.search(r"\brank(?:ing)?|(?:#|top\s*|number\s*|no\.?\s*)1\b|第一名|榜首",first,re.I):
        modes=["trend"]
    if re.search(r"most popular",first,re.I) and "sold" in modes:
        modes.remove("sold")
    strong_ebay=ebay and (bool(modes) or url or name or bool(re.fullmatch(r"\s*(?:analy[sz]e\s+)?(?:e[\s-]?bay(?:\.com)?|易贝|亿贝)[.?! ]*",first,re.I))
                          or bool(MARKET.search(first)) or bool(re.search(r"what (?:can you tell|do you know) .{0,16}ebay|分析.{0,5}(?:ebay|易贝|亿贝)",first,re.I)))
    general_url=url and (first==url or bare or MARKET.search(first) or modes or re.search(r"analy[sz]e|research|what is|describe|summari[sz]e|分析|看一下|这是什么",first,re.I))
    if not (strong_ebay or general_url or name):
        return None
    if re.search(r"tariff|landed|shipping quote|incoterm|import duties|VAT base|supplier registration|关税|到岸成本",first,re.I) and not modes:
        return None
    ebay=ebay or bool(data and re.search(r"eBay|易贝|亿贝",data,re.I))
    if not modes:
        modes=(["sold"] if name and "count" in keys else ["newest"] if name and "listed" in keys else
               ["listing"] if url and host and urlsplit(url).path.strip("/") and (not ebay or LISTING_URL.match(urlsplit(url).path)) else
               ["trend","newest","sold"] if ebay else ["listing"])
    scope_match=re.search(r"(?:category|类目|分类|类别)\s*[:：=]\s*([^\n?,，。]{2,70})",first,re.I)
    category=scope_match[1].strip() if scope_match else ""
    if not category:
        narrow=ebay_listings.mentioned_product(first) if ebay and "newest" in modes else ""
        if narrow:category=narrow
    if not category:
        product_phrase=re.search(r"(?:trending|newest|latest|most bought|most purchased|best[ -]selling)\s+([A-Za-z][A-Za-z -]{1,60}?)\s+(?:on|from)\s+eBay",first,re.I)
        if not product_phrase:
            product_phrase=re.search(r"\beBay\s+(?:for|in)\s+(?:the\s+)?([A-Za-z][A-Za-z -]{1,55}?)(?=\s+(?:over|during|in the last|today|right now)\b|[?.!,]|$)",first,re.I)
        if product_phrase:
            mentioned=re.sub(r"^(?:in|for|among)\s+","",product_phrase[1],flags=re.I)
            if not re.fullmatch(r"(?:items?|products?|listings?|things?)(?: right now)?|US|USA|the US|China|(?:this|the|my|that|our|your|a) (?:sales )?(?:file|table|sample|export|data|records?)",mentioned,re.I):
                category=mentioned
    for label,pattern in (("collectibles",r"collectibles|trading cards|宝可梦|收藏品|收藏卡"),("fashion",r"\bfashion\b|apparel|服装|时尚"),
                          ("electronics",r"\belectronics\b|电子产品"),("headphones",r"headphones|耳机"),("cameras",r"\bcameras?\b|相机")):
        if not category and re.search(pattern,first,re.I):
            category=label
    if url and not category:
        category=parse_qs(urlsplit(url).query).get("_nkw",[""])[0][:80]
    if not category and carry:
        category=old.get("category","")
    if modes==["seller-rank"]:
        category=seller_category(first,old.get("categoryRanking") or {}) or (scope_match[1].strip() if scope_match else "")
    return {"platform":"eBay" if ebay else host or "Marketplace","url":url,"category":category,"modes":modes,
            "language":"zh" if chinese(first) else "en","source":name,"delimiter":delimiter,"keys":keys,"data":data,
            "prompt":first,"carry":bool(carry)}


def date_text(raw):
    raw=raw.strip()
    if not re.fullmatch(r"\d{4}-\d\d-\d\d(?:[ T][0-9:.+-]+Z?)?",raw):
        return ""
    try:
        return date.fromisoformat(raw[:10]).isoformat()
    except ValueError:
        return ""


def normalized_rows(req):
    rows=[]
    bad=0
    seen=set()
    conflicting=set()
    by_id={}
    clock=ebay_listings.instant(req.get("checkedAt") or now())
    for line,values in enumerate(csv.reader(io.StringIO(req["data"]),delimiter=req["delimiter"]),2):
        if not any(v.strip() for v in values):
            continue
        if len(values)!=len(req["keys"]):
            bad+=1
            continue
        r={k:clipped(v,240) for k,v in zip(req["keys"],values) if k}
        if (not (r.get("title") or "seller-rank" in req["modes"] and r.get("seller")) or re.search(r"cancel|refund|returned|unpaid|pending|void|取消|退款|退货|未支付|待支付",r.get("status",""),re.I)):
            bad+=1
            continue
        zone=export_zone(r.get("market",""),req.get("platform"))
        today=export_day(clock,zone)
        for key in ("sale","listed","start","end"):
            value=r.get(key,"")
            instant=ebay_listings.instant(value)
            r[key]=export_day(instant,zone) if instant and zone else date_text(value)
            if r[key] and r[key]>today:
                r[key]=""
        raw_count=r.get("count","")
        raw_returns=r.get("returns","") or "0"
        qty=int(raw_count) if re.fullmatch(r"\d{1,9}",raw_count) else None
        returned=int(raw_returns) if re.fullmatch(r"\d{1,9}",raw_returns) else None
        r["count"]=qty-returned if qty is not None and returned is not None and returned<=qty else None
        if not r["listed"] and (r["count"] is None or not (r["sale"] or r["start"] and r["end"] and r["start"]<=r["end"])):
            bad+=1
            continue
        ident=tuple(sorted(r.items()))
        if ident in seen:
            bad+=1
            continue
        seen.add(ident)
        rid=r.get("record")
        if rid and rid in by_id:
            conflicting.add(rid)
        if rid: by_id[rid]=True
        r["line"]=line
        rows.append(r)
    valid=[r for r in rows if r.get("record") not in conflicting]
    return valid,bad+len(rows)-len(valid)


def export_zone(market,platform):
    key=re.sub(r"[\s._-]+"," ",market.casefold()).strip()
    if key in ("us","usa","united states","ebay us","ebay com","美国") or not key and platform=="eBay":
        return ebay_listings.MARKET_ZONE
    if key in ("china","cn","ebay cn","中国"):return "Asia/Shanghai"
    if key in ("uk","gb","ebay uk","united kingdom","英国"):return "Europe/London"
    return None


def export_day(clock,zone):
    if zone==ebay_listings.MARKET_ZONE:return ebay_listings.market_day(clock)
    if zone=="Asia/Shanghai":return clock.astimezone(timezone(timedelta(hours=8))).date().isoformat()
    if zone=="Europe/London":
        try:return clock.astimezone(ZoneInfo(zone)).date().isoformat()
        except ZoneInfoNotFoundError:
            # UK summer time runs from 01:00 UTC on the last Sunday in March to the same time in October.
            end_march=datetime(clock.year,3,31,1,tzinfo=timezone.utc)
            end_oct=datetime(clock.year,10,31,1,tzinfo=timezone.utc)
            summertime=end_march-timedelta(days=(end_march.weekday()+1)%7)<=clock<end_oct-timedelta(days=(end_oct.weekday()+1)%7)
            return clock.astimezone(timezone(timedelta(hours=int(summertime)))).date().isoformat()
    return clock.astimezone(timezone.utc).date().isoformat()


def table_results(req,report):
    zh=req["language"]=="zh"
    req["checkedAt"]=report["checkedAt"]
    rows,bad=normalized_rows(req)
    if req.get("chinaPurchase"):
        mainland={"cn","china","mainland china","中国","中国大陆"}
        rows=[r for r in rows if lower_location(r.get("buyerCountry")) in mainland and
              (req["chinaPurchase"]!="domestic" or lower_location(r.get("sellerCountry")) in mainland)]
    category=req["category"]
    if category:
        rows=[r for r in rows if category.casefold() in (r.get("category","")+" "+r["title"]).casefold()]
    bounds=re.findall(r"(?<!\d)(\d{4}-\d\d-\d\d)(?!\d)",req["prompt"])
    days=re.search(r"(?:past|last)\s+(\d{1,4})\s+days|(?:最近|过去)\s*(\d{1,4})\s*天",req["prompt"],re.I)
    if len(bounds)==2 and all(date_text(x) for x in bounds):
        start,end=bounds
    elif days:
        end=date.fromisoformat(report["checkedAt"][:10])
        start=(end-timedelta(days=max(0,int(days[1] or days[2])-1))).isoformat()
        end=end.isoformat()
    else:
        start=end=""
    if start:
        for r in rows:
            if r["sale"] and not start<=r["sale"]<=end: r["count"]=None
            elif r["start"] and not (start<=r["start"]<=r["end"]<=end): r["count"]=None
            if r["listed"] and not start<=r["listed"]<=end: r["listed"]=""
    source=req["source"]
    if bad:
        report["warnings"].append((f"有 {bad} 行重复、冲突、无效或未完成，已排除。" if zh else
                                   f"Excluded {bad} duplicate, conflicting, invalid or incomplete rows."))
    answers=[]
    observations=[]
    stamp=report["checkedAt"]
    def observation(label,val,records,period,unit,conditions):
        line_ids=", ".join(str(r["line"]) for r in records[:18])
        locator=f"{source}, row(s) {line_ids}"+(" and additional rows" if len(records)>18 else "")
        observations.append({"label":label,"value":val,"recordLocator":locator,"source":source,"status":"user-provided",
            "checkedAt":stamp,"effectiveDate":period,"unit":unit,"country":records[0].get("market") or None,"variant":records[0]["title"],
            "conditions":conditions,"quantity":sum(r.get("count") or 0 for r in records) if unit=="units sold" else None})
    # Separate marketplaces and category windows. Missing and named markets may not be pooled.
    markets={r.get("market") or "" for r in rows}
    if len(markets)>1:
        report["clarifications"].append("请选择一个站点再比较销量。" if zh else "Choose one marketplace or supply its filtered export to compare sales.")
    sold=[r for r in rows if r.get("count") is not None and (r["sale"] or r["start"] and r["end"])]
    if req.get("currentRank"):
        clock=ebay_listings.instant(stamp)
        days={export_day(clock,zone) for market in markets if (zone:=export_zone(market,req["platform"]))}
        if len(markets)!=1 or len(days)!=1:
            return ["需要确认站点和当地日期后才能核实今天的排名。" if zh else "Today’s ranking needs a single identified marketplace and local date."]
        current=days.pop()
        report["marketplace"].update(currentDay=current,marketTimeZone=str(export_zone(next(iter(markets)),req["platform"])))
        if "sold" in req["modes"]: sold=[r for r in sold if r["sale"]==current or r["start"]==r["end"]==current]
        elif not any(r["end"]==current for r in sold):sold=[]
        if not sold: return ["当前日期的销量或趋势未核实。" if zh else f"Today’s ranking is unverified. The supplied records did not establish the requested measure for {current}."]
    grouped=defaultdict(list)
    for r in sold:
        grouped[(r["title"],r.get("sku",""),r.get("condition",""))].append(r)
    periods={(r["start"],r["end"]) for r in sold if not r["sale"]}
    mismatched=len(periods)>1 or (periods and any(r["sale"] for r in sold))
    if "sold" in req["modes"] and grouped and len(markets)<=1 and not mismatched:
        low=min(r["sale"] or r["start"] for r in sold)
        high=max(r["sale"] or r["end"] for r in sold)
        sums={k:sum(r["count"] for r in rr) for k,rr in grouped.items()}
        highest=max(sums.values())
        winners=[k for k in sums if sums[k]==highest]
        def display(k):
            return " · ".join(v for v in k if v)
        leaders=", ".join(display(k) for k in winners[:4])
        msg=(f"在提供的销售记录中，{leaders} 的售出数量最高，为 {highest:,} 件。日期范围为 {low} 至 {high}，结果仅覆盖此表。"
             if zh else f"In the supplied records, {leaders} had the highest units sold ({highest:,}) from {low} through {high}. This ranking covers the supplied rows only.")
        if len(winners)>1:
            msg+=(" 排名并列。" if zh else " The lead is tied.")
        answers.append(msg)
        for k in sorted(sums,key=sums.get,reverse=True)[:8]:
            observation("销量" if zh else "Units sold",f"{display(k)} · {sums[k]:,}",grouped[k],low+" – "+high,"units sold","Sum of supplied dated rows for this title, SKU, condition and market.")
    elif "sold" in req["modes"] and mismatched:
        answers.append("销量覆盖不同统计窗口，请提供同一时段的记录。" if zh else "The supplied sales rows cover different reporting windows. Use the same window for each product before ranking units sold.")
    if "newest" in req["modes"]:
        listed=[r for r in rows if r["listed"]]
        if listed and len(markets)<=1:
            latest=max(r["listed"] for r in listed)
            matched=[r for r in listed if r["listed"]==latest]
            titles=", ".join(dict.fromkeys(r["title"] for r in matched[:4]))
            answers.append((f"此表中最近的上架日是 {latest}，商品为 {titles}。上架日期无法证明制造商首发日期。"
                            if zh else f"The newest listing date in the supplied rows was {latest}, for {titles}. A listing date does not establish a manufacturer launch."))
            for r in matched[:4]:
                observation("上架日期" if zh else "Listing date",r["title"],[r],latest,"listing","Listing start date in the supplied records.")
    if "trend" in req["modes"] and len(markets)<=1:
        # Comparable aggregate windows must be non-overlapping, equally long and contiguous.
        periods=sorted(periods)
        if len(periods)==2 and not any(r["sale"] for r in sold):
            (a,b),(c,d)=[tuple(date.fromisoformat(v) for v in pair) for pair in periods]
            if (b-a)==(d-c) and b+timedelta(days=1)==c:
                for k,rr in grouped.items():
                    by_period=defaultdict(int)
                    for r in rr: by_period[(r["start"],r["end"])]+=r["count"]
                    if set(by_period)!=set(periods): continue
                    before,after=(by_period[p] for p in periods)
                    change=after-before
                    txt=(f"{k[0]}：{a} 至 {b} 售出 {before} 件，{c} 至 {d} 售出 {after} 件，相差 {change:+d} 件。"
                         if zh else f"{k[0]} sold {before} units in {a}–{b} and {after} in {c}–{d} ({change:+d} units across the two supplied windows).")
                    answers.append(txt)
                    observation("销量变化" if zh else "Change in units sold",txt,rr,f"{a} – {d}","units","Difference between consecutive equal-length aggregate windows.")
                    if len(observations)>=8:break
    if observations:
        report["sections"].append({"title":"市场数据记录" if zh else "Marketplace observations","items":observations})
    return answers


def editorial_report(url,style):
    final,html=public(url)
    if urlsplit(final).hostname!="pages.ebay.com":
        raise SourceError("The report did not resolve to the eBay publisher.")
    page=Page()
    page.feed(html)
    parts=[clipped(v,1100) for v in page.parts if v.strip()]
    stamp=now()
    if style=="collectibles":
        for i,line in enumerate(parts):
            note=re.search(r"Rankings based on searches in eBay\.com[’']s Collectibles category from ([\w \-–—]+20\d{2})",line,re.I)
            heading=next((s for s in parts[max(0,i-3):i] if re.search(r"top \d+ most.searched collectibles",s,re.I)),None)
            if note and heading and len(parts)>i+3:
                terms=parts[i+1:i+4]
                if all(0<len(s)<55 and not re.search(r"[?!*:]",s) for s in terms):
                    period=note[1]
                    return dict(url=final,title="eBay Collected",checkedAt=stamp,entity=", ".join(terms),style="search",
                        period=period,scope="eBay.com Collectibles",unit="rank by searches",
                        recordLocator=heading+" · "+period,text="Top published search terms: "+", ".join(terms)+". "+line)
    else:
        for i,line in enumerate(parts):
            note=re.search(r"Rankings based on global eBay purchases from ([\w \-–—]+20\d{2})",line,re.I)
            if note and len(parts)>i+4 and parts[i+1].casefold()=="most purchased homegrown labels":
                terms=parts[i+2:i+5]
                if all(0<len(v)<55 and not re.search(r"[?!*:]",v) for v in terms):
                    return dict(url=final,title="eBay Watchlist Trend Report",checkedAt=stamp,entity=", ".join(terms),style="purchases",
                        period=note[1],scope="Global eBay purchases of American fashion labels",unit="rank by purchases of labels",
                        recordLocator=parts[i+1]+" · "+note[1],text="Top published American fashion labels by purchases: "+", ".join(terms)+". "+line)
    raise SourceError("The published metric, ranked entries and dated scope could not be matched.")


def add_editorial(report,record):
    zh=report["marketplace"]["language"]=="zh"
    terms,period=record["entity"],record["period"]
    if record["style"]=="search":
        msg=(f"在 {period} 期间，eBay.com 收藏品报告列出的前三个搜索词为 {terms}。这是搜索排名。"
             if zh else f"For {period}, eBay.com’s Collectibles report lists its top three search terms as {terms}. This measures searches.")
    else:
        msg=(f"在 {period} 期间，eBay 全球美国时装品牌购买榜列出的前三名为 {terms}。此榜单按品牌统计，未提供单品销量。"
             if zh else f"For {period}, eBay’s global ranking of purchased American fashion labels lists {terms} first. This is a brand ranking. The report gives no item-level unit counts for it.")
    row={"label":"发布的市场指标" if zh else "Published marketplace metric","value":msg,"source":record["url"],
         "status":"sourced","checkedAt":record["checkedAt"],"effectiveDate":period,"recordLocator":record["recordLocator"],
         "unit":record["unit"],"country":record["scope"],"variant":terms,"conditions":record["scope"]+" · "+record["unit"]}
    report["sources"].append(record)
    report["sections"].append({"title":"已公布的市场趋势" if zh else "Published marketplace trends","items":[row]})
    return msg


def analyze_listing(report,page):
    zh=report["marketplace"]["language"]=="zh"
    report["sources"].append(page)
    products=page.get("productDetails",[])
    offers=page.get("offers",[])
    title=products[0].get("name") if len(products)==1 else page["title"]
    report["title"]=clipped(title or page["title"],160)
    rows=[]
    summary=[]
    if len(products)==1:
        prod=products[0]
        ident=" · ".join(prod[k] for k in ("name","brand","sku","category","material") if prod.get(k))
        summary.append(("页面标注的商品为 " if zh else "The page identifies ")+ident+".")
        rows.append({"label":"页面商品详情" if zh else "Published product identity","value":ident,
            "recordLocator":"Product record "+str(prod.get("sku") or prod["name"]),"variant":prod["name"]})
    elif offers:
        summary.append(("页面标题为 " if zh else "The listing is titled ")+page["title"]+".")
    else:
        summary.append((f"我打开了“{page['title']}”。页面摘录：" if zh else f"I opened “{page['title']}”. The page says: ")+clipped(page.get("text"),210))
    for offer in offers[:3]:
        name=offer.get("name") or page["title"]
        price=f"{offer['currency']} {offer['price']}"
        expired=bool(date_text(offer.get("validUntil","")) and offer["validUntil"][:10]<page["checkedAt"][:10])
        detail=(f"{name} — {price}" + ("（显示的有效期已过）" if zh else " (displayed validity has expired)") if expired else f"{name} — {price}")
        summary.append(("页面所列要价：" if zh else "Published asking price: ")+detail+".")
        rows.append({"label":"挂牌要价" if zh else "Listed asking price","value":detail,"unit":"listed offer","currency":offer["currency"],
            "variant":name,"condition":offer.get("condition"),"recordLocator":"Published offer · "+str(offer.get("sku") or name),
            "validUntil":offer.get("validUntil"),"validFrom":offer.get("validFrom"),"publicationDate":page.get("publicationDate"),
            "conditions":"Seller asking price. Product condition, pack, stock, shipping, coupons and completed-sale price need separate confirmation."})
    for row in rows:
        row.update(source=page["url"],checkedAt=page["checkedAt"],observationDate=page["checkedAt"][:10],status="sourced")
    if rows:
        report["sections"].append({"title":"商品页面" if zh else "Product page","items":rows})
    return " ".join(summary)

def screenshot_evidence(image,report):
    from product_grounding import receipt_response
    zh=report["marketplace"]["language"]=="zh"
    draft=receipt_response({"query":"Transcribe the visible marketplace records.","image":image,"direction":report["direction"]})
    rows=draft["sections"][0]["items"]
    if not rows:
        raise SourceError("No reliable marketplace field could be transcribed.")
    lines=[row["value"] for row in rows]
    caution=("请核对截图中的商品、日期和单位，再使用这些数值。" if zh else
             "Please confirm the item, dates, units and decimal places against the image before using these values.")
    report["sections"].append({"title":"截图文字草稿" if zh else "Draft screenshot transcription","items":rows})
    return ("截图文字草稿，待核实：" if zh else "Unconfirmed text from the attached screenshot:")+"\n"+"\n".join("• "+s for s in lines)+"\n"+caution


def newest_public(req):
    api = ebay_auto.browse_record if ebay_auto.configured() else None
    return ebay_listings.discover(req,api)


def add_listings(report, batch, req):
    state=report["marketplace"]
    zh=state["language"]=="zh"
    state.update(currentDay=batch["currentDay"],marketTimeZone=batch["timeZone"],attempts=batch["attempts"],highlights=[],departments=batch.get("departments") or [])
    checked,day=batch["checkedAt"],batch["currentDay"]
    records=batch["records"]
    current=[v for v in records if v.get("period")==day]
    attempts=state["attempts"]
    answers=[]
    if current:
        current.sort(key=lambda v:ebay_listings.instant(v["startTime"]).timestamp() if ebay_listings.instant(v["startTime"]) else 0,reverse=True)
        examples=[]
        seen=set()
        for v in current:
            key=(v.get("brand","") or "",v.get("model") or v["entity"])
            key=tuple(x.strip().casefold() for x in key)
            if key not in seen:
                examples.append(v)
                seen.add(key)
        for v in examples[:5]:
            row={"label":"卖家上架日期" if zh else "Seller listing start","value":v["entity"],"variant":v["entity"],
                 "status":"sourced","source":v["url"],"recordUrl":v["url"],"recordLocator":v["recordLocator"],"checkedAt":checked,
                 "effectiveDate":day,"observationDate":day,"country":"USA","unit":"listing start",
                 "conditions":f"eBay US · {v['category']} · item {v['itemId']} · seller listing start {v['startTime']} · America/Los_Angeles."}
            state["highlights"].append(row)
            report["sources"].append({**row,"url":v["url"],"title":"eBay US listing start","text":v["text"],"evidenceRole":"record"})
            if v["itemUrl"]!=v["url"]:
                report["sources"].append({"url":v["itemUrl"],"title":v["entity"],"checkedAt":checked,"evidenceRole":"record",
                                          "recordLocator":"eBay item "+v["itemId"],"text":"Exact item identity confirmed."})
            answers.append((f"eBay 美国站商品 {v['itemId']}（{v['entity']}）在太平洋时间 {day} 上架。" if zh else
                            f"eBay US item {v['itemId']}, {v['entity']}, was listed on {day} Pacific."))
        answers.append("结果限于已核实的刊登记录。" if zh else "This covers the dated listings I could verify in the searches shown below.")
    else:
        answers.append((f"未能核实 eBay 美国站太平洋时间 {day} 的新上架记录。" if zh else
                        f"I couldn’t verify a new eBay US listing for {day} Pacific."))
    wants_launch=bool(re.search(r"launch|releas|首发|上市|发布",req["prompt"],re.I))
    if wants_launch and records:
        from manufacturer_releases import verify_listing_launches
        launch_records=[*(examples if current else []),*[v for v in records if v not in current]][:3]
        candidates=[{"title":v["entity"],"brand":v.get("brand"),"model":v.get("model")} for v in launch_records]
        try:
            launches=verify_listing_launches(candidates,market="USA",as_of=checked,attempts=attempts)
        except (SourceError,OSError,ValueError) as exc:
            attempts.append({"publisher":"Manufacturer","status":"unavailable","reason":clipped(exc,220)})
            launches=[]
        for i,row in launches:
            if not 0<=i<len(candidates) or row.get("effectiveDate")!=day: continue
            match=launch_records[i]
            if not match.get("period"):
                source=match["itemUrl"]
                state["highlights"].append({"label":"匹配的 eBay 商品" if zh else "Matching eBay item","status":"sourced",
                    "source":source,"recordUrl":source,"recordLocator":"eBay item "+match["itemId"],"value":match["entity"],
                    "unit":"listing identity","checkedAt":checked,"country":"USA","conditions":"Item identity confirmed. Seller start date is unverified."})
                report["sources"].append({"url":source,"title":match["entity"],"checkedAt":checked,"evidenceRole":"record",
                                          "recordLocator":"eBay item "+match["itemId"],"text":"Exact item identity confirmed."})
            state["highlights"].append(row)
            record_url=row.get("recordUrl") or row.get("source")
            report["sources"].append({"url":record_url,"title":row["value"],"text":row.get("launchExcerpt") or row.get("recordLocator"),
                                      "checkedAt":row.get("checkedAt"),"evidenceRole":"record"})
            answers.append((f"制造商确认 {row['value']} 于 {day} 在美国发布。" if zh else
                            f"The manufacturer confirms a US release for {row['value']} on {day}."))
    if wants_launch and not any(r.get("effectiveDate")==day and r.get("unit")!="listing start" for r in state["highlights"]):
        answers.append("尚无制造商记录能核实今天在美国首发的具体型号。" if zh else "A manufacturer record confirming a matching model’s US launch today remains unverified.")
    if not current:
        blocked=[a for a in attempts if a.get("reason") and a.get("publisher")=="eBay US"]
        if blocked:
            reason=next((a["reason"] for a in blocked if a.get("status")!="opened"),blocked[-1]["reason"])
            answers.append(("eBay 来源核对结果：" if zh else "eBay source check: ")+reason)
    if state["departments"]:
        answers.append(("核查范围：" if zh else "Search scope: ")+", ".join(state["departments"])+".")
    if state["highlights"]: report["sections"].append({"title":"刊登与发布证据" if zh else "Listing and launch evidence","items":state["highlights"]})
    report["blockedUrl"]=bool(attempts and all(a["status"] in ("unavailable","unverified") for a in attempts))
    state["status"]="opened" if state["highlights"] else "pending"
    return answers


def lower_location(value):
    return str(value or "").strip().casefold()


def seller_report(req,report,offline):
    state=report["marketplace"]
    zh=state["language"]=="zh"
    prompt=req["prompt"]
    china=bool(re.search(r"\bchin(?:a|ese)\b|中国|大陆",prompt,re.I))
    buyers=bool(re.search(r"\bbuyers?\b|\bship(?:ped|ping)? to\b|买家|消费者",prompt,re.I))
    domestic=china and bool(re.search(r"\bdomestic\b|境内交易|内销",prompt,re.I))
    label=("中国境内买卖双方" if zh else "mainland-China buyers and sellers") if domestic else (
        ("中国大陆买家" if zh else "mainland-China buyers") if buyers else ("中国大陆卖家" if zh else "mainland-China-based sellers")) if china else ("所选 eBay 站点卖家" if zh else "sellers on the specified eBay marketplace")
    category=req.get("category")
    if category:label+=f" · {category}"
    zone="Asia/Shanghai" if china else ebay_listings.MARKET_ZONE
    bounds=re.findall(r"(?<!\d)20\d{2}-\d\d-\d\d(?!\d)",prompt)
    day=export_day(ebay_listings.instant(report["checkedAt"]),zone)
    span=SPECIAL_PERIOD.search(prompt)
    undated_span=span and not bounds and not re.fullmatch(r"today|currently|right now|今日|今天",span[0],re.I)
    complete_date=(not bounds or len(bounds)==1 and date_text(bounds[0]) and bounds[0]<=day) and not undated_span
    target=bounds[0] if bounds and complete_date else day
    metric="net units sold"
    other_metric=bool(re.search(r"\brevenue|\bGMV\b|feedback|reviews?|top[ -]rated|销售额|好评|评分",prompt,re.I))
    state.update(entity="seller",geography="domestic" if domestic else "buyer-location" if buyers else "seller-location",
                 scope=label,currentDay=target,marketTimeZone=zone,attempts=[],highlights=[])
    report["referenceChecks"]=[]
    reason=(f"待核实。尚无可验证记录，可确定 {target}（{zone}）{label}的 eBay 第一名。" if zh else
            f"Pending verification. I could not establish a #1 eBay seller for {label} on {target} ({zone}).")
    if not complete_date:
        period=" through ".join(bounds) if bounds else span[0]
        state.update(currentDay=None,requestedPeriod=period)
        reason=f"待核实：未取得 {period} 期间 {label} 的可比卖家交易记录。" if zh else f"Pending verification. Comparable seller transactions for {label} during {period} are required."
    if req["source"] and complete_date and not other_metric:
        req["checkedAt"]=report["checkedAt"]
        raw,bad=normalized_rows(req)
        countries={"cn","china","mainland china","中国","中国大陆"}
        place=lambda r,key: r.get(key,"").strip().casefold() in countries
        # Interpret timezone-qualified transaction timestamps in the requested geography.
        lines=list(csv.reader(io.StringIO(req["data"]),delimiter=req["delimiter"]))
        qty_rows=[]
        for r in raw:
            if not r.get("record") or not r.get("seller") or not r.get("market") or r.get("count") is None:continue
            if category and (not r.get("category") or category not in [r["category"],*ebay_bestsellers.category_scope(r["category"])["categories"]]):continue
            if not re.fullmatch(r"paid|completed|complete|fulfilled|shipped|delivered|已付款|已完成|已发货",r.get("status",""),re.I):continue
            if china and ((not buyers or domestic) and not place(r,"sellerCountry") or (buyers or domestic) and not place(r,"buyerCountry")):continue
            source_row=dict(zip(req["keys"],lines[r["line"]-2]))
            val=source_row.get("sale","")
            ts=ebay_listings.instant(val)
            if ts and ts>ebay_listings.instant(report["checkedAt"]):continue
            observed=export_day(ts,zone) if ts else (date_text(val) if export_zone(r["market"],"eBay")==zone else "")
            if observed==target:qty_rows.append(r)
        if qty_rows and len({r["market"].casefold() for r in qty_rows})==1:
            totals=defaultdict(int)
            for r in qty_rows:totals[r["seller"]]+=r["count"]
            highest=max(totals.values())
            leaders=sorted(k for k,v in totals.items() if v==highest)
            if highest>0:
                chosen=", ".join(leaders[:5])
                reason=(f"在所提供的已完成交易中，{chosen} 以净售出 {highest} 件排在首位。范围为 {target} 的{label}；仅覆盖该导出文件。" if zh else
                        f"In the supplied completed transactions, {chosen} {'tied for first' if len(leaders)>1 else 'ranked first'} at {highest} net units sold. Scope: {label}, {qty_rows[0]['market']}, {target} ({zone}). This ranks only the supplied records.")
                row={"label":"已提供的卖家排名" if zh else "Seller rank in supplied records","value":chosen,"quantity":highest,"unit":metric,
                     "effectiveDate":target,"source":req["source"],"recordLocator":req["source"]+" · rows "+", ".join(str(r["line"]) for r in qty_rows if r["seller"] in leaders)[:200],
                     "country":label,"status":"user-provided","checkedAt":report["checkedAt"],"conditions":reason}
                state.update(status="supplied",highlights=[row])
                report["sections"]=[{"title":"卖家销量" if zh else "Seller sales", "items":[row]}]
        if bad:report["warnings"].append(f"{bad} invalid or conflicting source rows were excluded.")
    if not state["highlights"]:
        if not offline and not req["source"]:
            try:
                record=open_source(SELLER_GUIDE,"eBay Product Research")
                actual=urlsplit(record.get("url",""))
                if actual.hostname!="www.ebay.com" or actual.path!=urlsplit(SELLER_GUIDE).path:raise SourceError("eBay did not return the guidance page.")
                status="opened"
                report["sources"].append({"url":SELLER_GUIDE,"title":"eBay Product Research · methodology","evidenceRole":"guidance","checkedAt":record["checkedAt"]})
            except (ValueError,OSError,SourceError):status="unavailable"
            state["attempts"].append({"url":SELLER_GUIDE,"publisher":"eBay","status":status,"reason":"Seller and buyer location filters; the guide contains no marketplace-wide seller ranking."})
        if china:
            reason+=(" 卖家注册地、买家所在地和中国境内购买是不同范围。" if zh else
                     " A seller based in China can sell abroad. To study purchases within China, the records also need the buyer’s location.")
        reason+=(" 请提供获授权的带日期交易导出，包含卖家账号、所在地、成交时间及数量、退货和 eBay 站点。" if zh else
                 " An authorized transaction export can rank its covered sellers. Include seller ID and country, eBay marketplace, timestamp, completed transaction ID, units and returns.")
        if other_metric:reason+=(" 还需提供所请求指标的记录。" if zh else " Include the requested metric as well.")
    report["answer"]=reason
    report["decision"]={"verdict":"Supplied records only" if state["highlights"] else "Pending verification","reason":reason,
                        "next":"Confirm seller and buyer locations, marketplace and dated completed sales."}
    return report


def named_rank_question(text):
    """The candidate is the user's exact entity, with no implicit sales claim."""
    probes=(r"^(?:is|was|would)\s+(?:the\s+)?(.{2,110}?)\s+(?:be\s+)?(?:the\s+|a\s+)?(?:best[ -]seller|best[ -]selling(?: product| item)?|top[ -]selling(?: product| item)?|most (?:sold|bought|purchased)(?: product| item)?|number (?:one|1)|#\s*1)\b",
            r"^(?:did|does)\s+(?:the\s+)?(.{2,110}?)\s+(?:sell (?:the )?most|have the most sales)\b",
            r"^(?:请问)?(.{2,75}?)(?:今天|今日|当前|现在)?(?:是|算是)(?:今天|今日)?(?:最畅销|销量第一|第一名|销量冠军|最热销)")
    for pattern in probes:
        found=re.search(pattern,text.strip(),re.I)
        if found:
            name=found[1].strip("“”\"'「」《》 ?")
            if (re.fullmatch(r"it|this|that|there|this (?:item|product)|that (?:item|product)|它|它们|这款(?:商品|产品)?",name,re.I)
                    or re.search(r"https?://|[@\n]",name)):return ""
            return name
    return ""


def named_rank_report(req,report,previous,name,offline):
    state=report["marketplace"]
    old=(previous or {}).get("marketplace") or {}
    zh=state["language"]=="zh"
    inherited=old.get("geography") if old.get("platform")=="eBay" else None
    prompt=req["prompt"]
    clear_china=re.search(r"\bchin(?:a|ese)\b|中国|大陆",prompt,re.I)
    clear_us=re.search(r"\b(?:in|among|for) (?:the )?(?:United States|US|USA)\b|美国",prompt,re.I)
    china=bool(clear_china or not clear_us and inherited and old.get("marketTimeZone")=="Asia/Shanghai")
    geography=("buyer-location" if re.search(r"buyers?|买家",prompt,re.I) else inherited or "buyer-location") if china else "marketplace"
    label=(("中国大陆卖家" if zh else "mainland-China-based eBay sellers") if geography=="seller-location" else
           ("中国大陆买卖双方" if zh else "mainland-China buyers and sellers on eBay") if geography=="domestic" else
           ("中国大陆 eBay 买家" if zh else "eBay buyers in mainland China") if china else ("eBay 美国站" if zh else "eBay US"))
    zone="Asia/Shanghai" if china else ebay_listings.MARKET_ZONE
    day=export_day(ebay_listings.instant(report["checkedAt"]),zone)
    candidate={"name":name,"kind":"user-named"}
    state.update(modes=["product-rank"],entity="product",candidate=name,productCandidates=[candidate],geography=geography,
                 scope=label,currentDay=day,marketTimeZone=zone,attempts=[],highlights=[],status="pending")
    report.update(title=name,productCandidates=[candidate],referenceChecks=[])
    answer=(f"待核实。无法确认 {name} 于 {day} 在{label}范围内按成交件数排名第一。"
            if zh else f"I couldn’t verify that {name} was the best-selling product by units sold among {label} on {day}.")
    if not offline and not req.get("source"):
        target=ebay_listings.WEB+"/sch/i.html?"+ebay_listings.urlencode({"_nkw":name,"LH_Sold":"1","LH_Complete":"1"})
        try:
            final,_=ebay_listings.open_html(target,ebay_listings.time.monotonic()+5)
            parsed=urlsplit(final)
            expected=parse_qs(urlsplit(target).query)
            if parsed.path!="/sch/i.html" or any(parse_qs(parsed.query).get(k)!=v for k,v in expected.items()):
                raise SourceError("eBay returned another search scope.")
            status="opened"
            reason="Model-specific completed-listings search. It does not establish relative units across all products and locations."
        except (SourceError,OSError,ValueError) as exc:
            status="unavailable"
            reason=clipped(exc,200)
        state["attempts"]=[{"publisher":"eBay US","url":target,"status":status,"reason":reason,"category":name}]
    if req.get("source"):
        req["checkedAt"]=report["checkedAt"]
        raw,_=normalized_rows(req)
        data=list(csv.reader(io.StringIO(req["data"]),delimiter=req["delimiter"]))
        amounts=defaultdict(int)
        locators=defaultdict(list)
        markets=set()
        countries={"cn","china","mainland china","中国","中国大陆"}
        for row in raw:
            if not row.get("record") or not row.get("title") or not row.get("market") or row.get("count") is None:continue
            if not re.fullmatch(r"paid|completed|complete|shipped|fulfilled|delivered|已付款|已发货|已完成",row.get("status",""),re.I):continue
            if china and ((geography in ("seller-location","domestic") and lower_location(row.get("sellerCountry")) not in countries) or
                          (geography in ("buyer-location","domestic") and lower_location(row.get("buyerCountry")) not in countries)):continue
            source_row=dict(zip(req["keys"],data[row["line"]-2]))
            raw_date=source_row.get("sale","")
            instant=ebay_listings.instant(raw_date)
            if instant and instant>ebay_listings.instant(report["checkedAt"]):continue
            local=export_day(instant,zone) if instant else date_text(raw_date) if export_zone(row["market"],"eBay")==zone else ""
            if local!=day:continue
            key=tuple(lower_location(row.get(k)) for k in ("title","sku","condition"))
            amounts[key]+=row["count"];locators[key].append(str(row["line"]));markets.add(lower_location(row["market"]))
        matches=[k for k in amounts if lower_location(name) in k[:2]]
        if len(matches)==1 and len(amounts)>=2 and len(markets)==1:
            match=matches[0];quantity=amounts[match]
            rank=1+sum(n>quantity for n in amounts.values())
            tied=sum(n==quantity for n in amounts.values())>1
            placement=("并列" if zh and tied else "" if zh else "tied for " if tied else "")+str(rank)
            answer=(f"在所提供的交易记录中，{name} 售出 {quantity} 件，排名{placement}。仅涵盖 {day} 的{label}及该表中的 {len(amounts)} 个不同商品或规格。" if zh else
                    f"In the supplied completed transactions, {name} had {quantity} units and ranked {placement} among {len(amounts)} distinct items or variants. This covers only the supplied {day} records for {label}.")
            locator=req["source"]+" · product rows "+", ".join(locators[match][:20])+" · compared dated rows for "+str(len(amounts))+" item/variant groups"
            row={"label":"Supplied product sales rank","value":name,"source":req["source"],"recordLocator":locator,"checkedAt":report["checkedAt"],
                 "observationDate":day,"quantity":quantity,"unit":"units in supplied transactions","rank":rank,"status":"user-provided","conditions":answer}
            candidate.update(kind="record",recordLocator=locator,sourceRole="user-supplied-transactions")
            state.update(status="supplied",highlights=[row])
            report["sections"]=[{"title":"Product sales in supplied records","items":[row]}]
        else:
            answer+=(" 需要同站点、同日期、同地区的商品级已完成交易，才能计算此表内的名次。" if zh else
                     " The supplied records do not establish this model’s position against other items in the requested market and day.")
    else:
        answer+=(" 要核对名次，需比较同站点、同地区和同日的已完成交易，并区分具体规格。" if zh else
                 " Verification requires completed units for this model and competing products in the same marketplace, geography and day. Storage, condition and pack need to match.")
    report["answer"]=answer
    report["decision"]={"verdict":"Supplied records only" if state["highlights"] else "Pending verification","reason":answer,"next":"Compare date-matched, item-level completed sales."}
    return report


def listing_sample_scopes(plan):
    url=plan.get("url") or ""
    if (plan.get("requestedRank")!=1 or plan.get("requestedPeriod") or plan.get("requestedMeasure") or
        plan.get("wideConfirmation") or url.rstrip("/") not in {"","https://www.ebay.com","https://ebay.com"}):
        return []
    if re.search(r"\b(?:who|(?:all|across) of eBay|marketplace-wide|site-wide|revenue|transactions|completed|sold listings?)\b|成交价",plan["query"],re.I):
        return []
    scopes=[(ebay_bestsellers.BY_CATEGORY[label][0].split("/")[1],label,"")
            for label in plan["categories"] if label in ebay_bestsellers.BY_CATEGORY]
    if scopes:
        return scopes
    term=plan["scope"]
    if not re.fullmatch(r"[\w -]{3,70}",term) or len(term.split())>8:
        return []
    if re.search(r"[$€¥@]|\b(?:used|pre-owned|refurbished|below|under|over|between|dealers?|sku)\b",plan["query"],re.I):
        return []
    return [("",term,term)]


def add_listing_sample(report,batch,zh):
    market=report["marketplace"]
    records=batch["records"]
    market["attempts"].extend(batch["attempts"])
    if not records:
        return False
    checked=len(records)
    with_counts=sum("count" in row["sales"] for row in records)
    summary=(f"已核对 eBay 美国站 {checked} 条新品一口价刊登，其中 {with_counts} 条含销量预估。" if zh else
             f"I verified {checked} new fixed-price listings on eBay US. {with_counts} include eBay’s estimated number sold.")
    note=("eBay 未公布预估销量的统计窗口。可用带日期的 Product Research 导出核实成交。" if zh else
          "eBay does not disclose the sales window for these estimates. A dated Product Research export can establish completed sales for the period you need.")
    items=[]
    lines=[]
    rows=[]
    for label in batch["searched"]:
        group=sorted((r for r in records if r["category"]==label),key=lambda r:-r["sales"].get("count",-1))
        for r in group:
            evidence=ebay_auto.evidence_rows(r,zh)
            rows.extend(evidence)
            locator=r["itemId"]+" · title, itemId, itemWebUrl"
            report["productCandidates"].append({"name":r["product"],"productUrl":r["productUrl"],"recordUrl":r["recordUrl"],
                "recordLocator":locator,"checkedAt":r["checkedAt"],"category":label,"kind":"record"})
            number=len(report["productCandidates"])
            items.append({**r,"number":number,"evidence":evidence})
            details=" · ".join(f"{row['label']} {row['value']}" for row in evidence)
            lines.append(f"{number}. {r['product']} · {label} · {r['checkedAt'][:10]} · {details}")
            report["sources"].append({"url":r["recordUrl"],"title":r["product"],"recordLocator":locator,
                                      "checkedAt":r["checkedAt"],"evidenceRole":"record"})
    market["listingSample"]={"items":items,"summary":summary,"note":note,"searched":batch["searched"]}
    market["highlights"].extend(rows)
    report["sections"].append({"title":"eBay Browse listing observations","items":rows})
    report["answer"]+="\n\n"+"\n\n".join((summary,"\n".join(lines),note))
    return with_counts>0


def category_report(req,report,offline,*,allow_sample=True):
    plan=dict(req["categoryRanking"])
    state=report["marketplace"]
    zh=req["language"]=="zh"
    rank=plan.get("requestedRank",1)
    geo=plan.get("requestedGeography")
    foreign=geo and lower_location(geo) not in {"us","usa","united states","美国"}
    buyer_filter=LOCATION_FILTER.search(plan["query"])
    if buyer_filter:plan["locationFilter"]=True
    blocked_scope=foreign or plan.get("locationFilter")
    error=None
    result={"categories":plan.get("categories",[]),"records":[],"attempts":[],"scopeKind":plan["scopeKind"]}
    sample=None
    sample_requested=plan.get("listingEstimate")
    if not (blocked_scope or plan.get("invalidOption")) and 1<=rank<=10:
        lookup=plan["selection"] if rank==1 else f"rank {rank} in "+plan["selection"]
        def chart():
            return ebay_bestsellers.category_rank(lookup,url=plan.get("url") or None,offline=offline)
        scopes=listing_sample_scopes(plan) if allow_sample and not offline and ebay_auto.configured() else []
        if scopes:
            for source, data, failure in in_parallel([("chart",chart,()),("sample",ebay_auto.collect,(scopes,))],workers=2):
                if source=="chart":
                    if data: result=data
                    else: error=failure
                elif data: sample=data
        else:
            try:result=chart()
            except (SourceError,ValueError,OSError) as exc:error=clipped(str(exc),200)
    plan["scopeKind"]=result["scopeKind"]
    plan["categories"]=result.get("categories",[])
    broad=plan["scopeKind"] in ("broad","broad-machinery")
    scope=(plan["selection"] if plan.get("machinery") else "products across categories") if broad else (next(iter(plan["categories"]),None) or plan["scope"] or "requested product category")
    period=plan.get("requestedPeriod")
    records=[r for r in result.get("records",[]) if r.get("product") and r.get("productUrl") and r.get("chartUrl") and r.get("recordLocator") and
             ((r.get("rankType")=="publisher-rank" and r.get("rank")==rank) or (r.get("rankType")=="module-order" and r.get("position")==rank))]
    attempts=result.get("attempts",[])
    options=list(dict.fromkeys([r["category"] for r in records]+plan["categories"]))
    if plan.get("wideConfirmation"):
        names=", ".join(r["product"] for r in plan.get("referencedRecords",[])[:3] if r.get("product"))
        subject=names or ("该商品" if zh else "the selected product")
        intro=(f"无法确认 {subject} 在整个 eBay 平台的销量排名。" if zh else
               f"I could not verify {subject} as the #{rank} selling product across all of eBay"+(f" for {period}" if period else "")+". The category chart covers a narrower group of products.")
    elif plan.get("invalidOption"):
        intro=("请选择所列类目。" if zh else "Choose a category number from the preceding list.")
    elif blocked_scope:
        requested=geo or "the specified buyer/seller locations"
        intro=(f"无法根据 eBay 美国站的类目榜核实 {requested} 的排名。" if zh else
               f"I could not verify a {scope} product ranking for {requested}. eBay US category charts do not establish sales for that buyer, seller or storefront geography.")
    elif rank<1 or rank>10:
        intro=("可查询类目榜中的第 1 至 10 名。" if zh else "Choose a category rank from 1 through 10.")
    elif records:
        intro=(f"以下是 eBay 美国站各类目榜上显示的商品。" if zh else "eBay US publishes separate bestseller charts for these machine categories." if broad and plan.get("machinery") else
               "These are separate eBay US category charts." if broad else f"This is the product displayed on eBay US’s {scope} bestseller page.")
    else:
        intro=(f"目前未能从 eBay 美国站的原始榜单核实 {scope} 的商品排名。" if zh else
               f"I could not verify a product placement on the eBay US bestseller chart for {scope}.")
    descriptions=[]
    highlights=[]
    candidates=[]
    for i,r in enumerate(records,1):
        ordered=r["rankType"]=="publisher-rank"
        tag=f"eBay 类目第 {rank} 名" if zh and ordered else f"模块顺序 {rank}，无公布排名" if zh else (
            f"published rank #{rank}" if ordered else f"module position {rank}, unranked")
        descriptions.append(f"{i}. {r['category']} · {r['product']} ({tag})" if broad else f"{r['product']} · {tag}.")
        row={**r,"label":r["category"]+" · "+tag,"value":r["product"],"recordUrl":r["chartUrl"],"source":r["chartUrl"],
             "status":"sourced","variant":r["product"],"country":"USA","unit":"publisher category rank" if ordered else "module position",
             "conditions":r.get("conditions") or "A marketplace category display position. Unit sales and measurement window are undisclosed."}
        highlights.append(row)
        candidates.append({"name":r["product"],"kind":"record","category":r["category"],"productUrl":r["productUrl"],"chartUrl":r["chartUrl"],
                           "recordUrl":r["chartUrl"],"recordLocator":r["recordLocator"],"checkedAt":r.get("checkedAt")})
    notes=[]
    if broad:
        notes.append(("各类目分别排名，没有跨类目的销量总榜。" if zh else f"There is no single verified #{rank} across these categories."))
    if records:
        notes.append("eBay 未披露该榜的统计窗口或成交数量。" if zh else "eBay does not publish the measurement window or unit totals on these charts.")
    elif attempts:
        failure=next((a.get("reason") for a in attempts if a.get("reason")),None)
        if failure:notes.append(("查阅结果：" if zh else "Source check: ")+clipped(failure,220))
    elif error:notes.append(error)
    elif offline and not blocked_scope:notes.append("实时查询未启用。" if zh else "Live chart lookups are offline.")
    if period or plan.get("requestedMeasure"):
        measure=plan.get("requestedMeasure") or ("成交销量" if zh else "sales")
        notes.append((f"指定期间或指标的排名尚未证实：{period or ''} {measure}。" if zh else
                      f"The ranking by {measure}"+(f" for {period}" if period else "")+" is unverified. It requires comparable dated transaction records."))
    if sample_requested and not any("count" in row["sales"] for row in (sample or {}).get("records",[])):
        notes.append("刊登销量估计待核实。可提供带日期的 Product Research 导出。" if zh else
                     "Listing sales estimates are pending verification. A dated eBay Product Research export can supply comparable sales records.")
    if plan.get("analysisRequest") and records:
        notes.append("选择商品，估算进口成本和利润。" if zh else "Choose a product to estimate import cost and profit for its exact listing.")
    scope_note=" ".join(notes)
    if broad or plan.get("invalidOption"):
        if options:
            notes.append(("选择类目以进一步核对：" if zh else "Choose a category to narrow the check: ")+", ".join(f"{i}. {c}" for i,c in enumerate(options,1))+".")
    elif not records and not blocked_scope:
        notes.append("可提供确切类目榜链接或带日期的成交导出。" if zh else "An exact eBay category chart link or dated, category-matched completed-sales export would let me check further.")
    note=" ".join(notes)
    if not broad and not plan.get("invalidOption"):scope_note=note
    plan.update(scope=scope,options=options,records=records,attempts=attempts,intro=intro,note=note,scopeNote=scope_note)
    state.update(entity="product",category=scope,scope="eBay US · "+scope,categoryRanking=plan,attempts=attempts,highlights=highlights,
                 status="opened" if records and not period and not plan.get("requestedMeasure") and not plan.get("wideConfirmation") else "pending")
    if plan.get("wideConfirmation") and plan.get("referencedRecords"):
        candidates=[{"name":r["product"],"kind":"record","category":r["category"],"recordUrl":r["chartUrl"],"chartUrl":r["chartUrl"],
                     "recordLocator":r["recordLocator"],"productUrl":r["productUrl"],"checkedAt":r.get("checkedAt")} for r in plan["referencedRecords"] if r.get("chartUrl") and r.get("recordLocator") and r.get("productUrl")]
    report.update(title="eBay · "+scope,productCandidates=candidates,answer="\n\n".join(s for s in (intro,"\n".join(descriptions),note) if s),
                  sections=[{"title":"eBay category chart observations","items":highlights}] if highlights else [])
    report["sources"]=[{"title":"eBay US · "+r["category"],"url":r["chartUrl"],"checkedAt":r["checkedAt"],"evidenceRole":"record",
                        "recordLocator":r["recordLocator"]} for r in records]
    report["decision"]={"verdict":"Category chart observations" if state["status"]=="opened" else "Pending verification","reason":intro,"risk":note,"next":"Select a comparable category and measurement period."}
    if req.get("carry") and not plan.get("invalidOption") and not plan.get("wideConfirmation"):
        report["query"]=f"Check eBay rank {rank} best sellers for {plan['selection']}"+(f" in {geo}" if geo else "")+(f" {period}" if period else "")+(f" {plan['requestedMeasure']}" if plan.get("requestedMeasure") else "")
        if sample_requested:report["query"]+=" by estimated units sold"
    verified_sample=add_listing_sample(report,sample,zh) if sample else False
    if sample_requested:
        state["status"]="opened" if verified_sample else "pending"
    if verified_sample and (sample_requested or not records):
        state["status"]="opened"
        report["decision"].update(verdict="Listing sample observations",reason=state["listingSample"]["summary"])
    elif sample_requested:
        report["decision"]["verdict"]="Pending verification"
    if state["status"]=="opened":
        report["referenceChecks"]=[]
    return report


def estimate_ranked_item(payload, report):
    from product_investment import analyze as estimate, field_matches, selection_index

    plan=report["marketplace"]["categoryRanking"]
    details=plan.get("analysisRequest","")
    candidates=report.get("productCandidates",[])
    if not details or not candidates or not (field_matches(details) or re.search(
        r"\b(?:price|profits?|tax(?:es)?|shipping|(?:landed |import )?costs?)\b|价格|利润|税费|运费|成本",details,re.I
    )):
        return report
    choice=selection_index(details)
    number=choice if choice is not None else 1 if len(candidates)==1 else 0
    if not 1<=number<=len(candidates):
        return report
    channel=" for resale on eBay" if payload["direction"]=="CN_US" else ""
    query=f"Estimate import cost and profit for item {number} from the shortlist{channel}.\n{details}"
    estimate_report=estimate({**payload,"query":query},report)
    if not estimate_report or estimate_report.get("investmentContext",{}).get("selected")!=number-1:
        return report
    return {**estimate_report,"query":report["query"],"marketplace":report["marketplace"],
            "productCandidates":candidates,"sections":report["sections"]+estimate_report["sections"],
            "sources":report["sources"]+estimate_report["sources"],"inlineEstimate":estimate_report["answer"],
            "answer":report["answer"]+"\n\n"+estimate_report["answer"]}


def analyze(payload,previous=None):
    query=payload.get("question") or payload.get("query","")
    req=request(query,previous)
    if not req: return None
    if req["carry"] and not req["source"] and previous:
        prior=request(previous.get("query",""))
        if prior and prior["source"]:
            for key in ("source","delimiter","keys","data"): req[key]=prior[key]
            old_query=previous.get("query","")
            for i,line in enumerate(old_query.splitlines()):
                _,head=header_names(line)
                if "title" in head and ("count" in head or "listed" in head):
                    query=query+"\n\n"+prior["source"]+"\n"+"\n".join(old_query.splitlines()[i:])
                    break
    zh=req["language"]=="zh"
    platform=req["platform"]
    offline=os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","yes","true")
    stamp=now()
    historical=bool(HISTORICAL.search(req["prompt"]))
    explicit_now=bool(re.search(r"\btoday\b|right now|as of now|今天|今日|当前",req["prompt"],re.I))
    live_rank=bool(set(req["modes"]) & {"trend","sold"}) and (explicit_now or not historical and (
        bool(CURRENT.search(req["prompt"])) or not req["source"] and bool(TREND.search(req["prompt"]) or SOLD.search(req["prompt"]))))
    exposed={k:req[k] for k in ("platform","category","url","modes","language")}
    exposed.update(scope=req["category"] or platform,status="pending")
    if live_rank:
        exposed.update(currentDay=ebay_listings.market_day(stamp),marketTimeZone=ebay_listings.MARKET_ZONE)
    req["currentRank"]=live_rank
    china_purchase=platform=="eBay" and bool(set(req["modes"])&{"trend","sold"}) and bool(
        re.search(r"\b(?:in|within|from) (?:mainland )?china\b|\bchinese buyers\b|中国|国内|中国买家",req["prompt"],re.I))
    if china_purchase:
        req["chinaPurchase"]="domestic" if re.search(r"domestic|内销|国内交易",req["prompt"],re.I) else "buyers"
    report={"kind":"trade","title":platform+" · "+(req["category"] or ("市场研究" if zh else "Marketplace research")),
        "query":query,"direction":payload["direction"],"intent":"product","marketplace":exposed,"checkedAt":stamp,
        "description":"网站和市场数据" if zh else "Website and marketplace evidence",
        "sections":[],"sources":[],"warnings":[],"clarifications":[],"blockedUrl":False,
        "economicInputs":{},"inputSources":{},"referenceChecks":[],"referenceTopics":[]}
    if platform=="eBay":
        report["referenceChecks"]=reference_plan("CN_US",["selling-price"],"eBay Product Research")
    if req.get("categoryRanking"):
        ranked=category_report(req,report,offline,allow_sample=not payload.get("image"))
        return estimate_ranked_item(payload,ranked)
    candidate=named_rank_question(req["prompt"]) if platform=="eBay" else ""
    if candidate:return named_rank_report(req,report,previous,candidate,offline)
    if platform=="eBay" and "seller-rank" in req["modes"]:
        return seller_report(req,report,offline)
    answers=[]
    if payload.get("image"):
        try:
            answers.append(screenshot_evidence(payload["image"],report))
            exposed["status"]="transcription"
        except (SourceError,ValueError) as exc:
            report["warnings"].append(str(exc))
            answers.append("无法可靠读取截图，请粘贴商品名、数量、价格和日期。" if zh else "I couldn't read the screenshot reliably. Paste its item name, quantities, price and dates.")
    elif req["source"]:
        answers.extend(table_results(req,report))
        if not answers:
            answers.append("表中没有符合问题的带日期交易、上架或对比时段记录。" if zh else
                           "The supplied table did not establish the requested quantity ranking, listing date or time comparison.")
        if report["sections"]:
            exposed["status"]="supplied"
    else:
        calls=[]
        listing_request=platform=="eBay" and "newest" in req["modes"] and bool(NEW.search(req["prompt"]) or req["category"])
        def unavailable_listings(reason):
            plan=ebay_listings.scope(req)
            target=ebay_listings.item_link(req["url"])
            pages=[(target[1],"specified item")] if target else [(ebay_listings.search_url(c,t),label) for c,label,t in plan]
            attempts=[{**ebay_listings.attempt(url,"not checked" if offline else "unavailable",reason),"category":label} for url,label in pages]
            return {"currentDay":ebay_listings.market_day(stamp),"timeZone":ebay_listings.MARKET_ZONE,
                    "attempts":attempts,"departments":[label for _,label in pages],"checkedAt":stamp,"records":[]}
        if offline and listing_request:
            answers.extend(add_listings(report,unavailable_listings("Live eBay lookups are disabled in this runtime."),req))
        if not offline:
            if req["url"] and ("listing" in req["modes"] or platform!="eBay" or urlsplit(req["url"]).path.startswith("/itm/") and "newest" not in req["modes"]):
                calls.append(("page",open_source,(req["url"],req["category"])))
            if platform=="eBay":
                cat=req["category"].casefold()
                if not china_purchase and "trend" in req["modes"] and (not cat or re.search(r"collect|card|pok[eé]mon|收藏|宝可梦",cat,re.I)):
                    calls.append(("published",editorial_report,(COLLECTED,"collectibles")))
                if not china_purchase and ("trend" in req["modes"] or "sold" in req["modes"]) and (not cat or re.search(r"fashion|clothing|apparel|labels?|服装|时尚",cat,re.I)):
                    calls.append(("published",editorial_report,(WATCHLIST,"fashion")))
                if listing_request:
                    calls.append(("listings",newest_public,(req,)))
        for key,v,error in in_parallel(calls):
            if error:
                report["warnings"].append(f"{platform} · {key}: {error}")
                if key in ("page","listings"): report["blockedUrl"]=True
                if key=="listings":answers.extend(add_listings(report,unavailable_listings(error),req))
            elif key=="published":
                if live_rank and date_text(v.get("periodEnd") or v.get("observationDate") or "")!=exposed["currentDay"]:
                    answers.append(("eBay 公布的统计时段为 " if zh else "The published eBay measurement period was ")+v["period"]+
                                   ("，今天的排名尚未核实。" if zh else ". Today’s ranking remains unverified."))
                    report["sources"].append({"title":v["title"],"url":v["url"],"checkedAt":v["checkedAt"],"evidenceRole":"guidance"})
                else: answers.append(add_editorial(report,v))
            elif key=="page":
                answers.append(analyze_listing(report,v))
            elif key=="listings":
                answers.extend(add_listings(report,v,req))
        if answers and "attempts" not in exposed and report["sections"]:
            exposed["status"]="opened"
        if not live_rank and any(s.get("style") for s in report["sources"]) and re.search(r"this week|this month|本周|本月",req["prompt"],re.I):
            answers.insert(0,"当前请求时段的排名尚未核实，以下为已公布时段的数据。" if zh else "I couldn't verify a ranking for the requested current period. The published figures below cover their stated historical windows.")
        if offline: report["warnings"].append("实时查询未启用。" if zh else "Live lookups are offline.")
        if req["url"] and offline: report["blockedUrl"]=True
    if china_purchase and not req["source"]:
        answers.append("尚未核实中国大陆买家的 eBay 商品排名；需要带买家所在地、站点、日期和交易数量的记录。" if zh else
                       "The eBay product rank among mainland-China buyers is unverified. It needs completed sales with buyer location, storefront, date and units.")
    if "sold" in req["modes"] and not china_purchase and not (req["source"] and any("supplied records," in a or "销售记录中" in a for a in answers)):
        answers.append(("单品销量冠军尚未核实。请提供同一站点、类目和时段的销售记录，包含商品、成交日期、售出数量及退货。"
            if zh else "The most-bought item is unverified. Share completed sales from the same marketplace, category and period, with item, sale date, units sold and returns."))
    if "newest" in req["modes"] and "attempts" not in exposed and not any("newest listing date" in a or "newest dated listing" in a or "上架日" in a for a in answers):
        answers.append(("最新刊登需要商品链接和上架时间。请上传授权导出或截图；验证产品首发还需要制造商公告。"
            if zh else "For the newest listing, share a category and listings with item IDs and start dates. A manufacturer announcement is needed to verify a product launch."))
    if "trend" in req["modes"] and not answers:
        answers.append(("尚无该类目的可核实趋势。请提供同一地区的两个等长时段、指标和商品记录。"
            if zh else "I couldn't verify a trend for that category. Supply the metric and records for two comparable periods in the same marketplace."))
    if (report["blockedUrl"] and "attempts" not in exposed) or not answers:
        answers.append(("该页面未能提供可用记录。请粘贴描述、商品编号、价格及币种或上传标有日期的截图。"
            if zh else "The page did not expose a usable record. Paste the description, item ID and currency-qualified price, or upload a dated screenshot."))
        report["clarifications"].append(answers[-1])
    report["answer"]="\n\n".join(dict.fromkeys(answers))
    report["decision"]={"verdict":"Pending verification","reason":"所获记录的范围有限。" if zh else "The available evidence has a defined marketplace and period.",
                        "risk":"成交、搜索及刊登衡量不同的活动。" if zh else "Purchases, searches and new listings measure different activity.",
                        "next":"核实同一市场和时段的具体商品记录。" if zh else "Confirm the exact item and obtain dated, comparable records for the target market."}
    return report

"""Verify model-specific release events using public manufacturer records."""
import concurrent.futures
from datetime import date, datetime, timedelta, timezone
import http.client
import json
import re
import time
from urllib.parse import urlencode, urljoin, urlsplit
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cn_market_charts import ChartPage
from sources import Page, SourceError, discover, now, products, read_public


CN=timezone(timedelta(hours=8))
RECENT_LAUNCH_DAYS = 14
DAY_WINDOW = re.compile(r"\b(?:within (?:the )?(?:(?:last|past) )?|(?:last|past) )(\d{1,3}) days\b|(?:过去|最近)\s*(\d{1,3})\s*天", re.I)
TWO_WEEKS = re.compile(r"\b(?:within (?:the )?(?:(?:last|past) )?|(?:last|past) )(?:two|2) weeks\b|(?:过去|最近|近)(?:两|二|2)周", re.I)
PUBLISHERS={
    "Apple":{"China":"https://www.apple.com.cn/newsroom/rss-feed.rss","USA":"https://www.apple.com/newsroom/rss-feed.rss"},
    "UGREEN":{"both":"https://www.ugreen.com/blogs/news.atom"},
    "Huawei":{"China":"https://consumer.huawei.com/cn/press/events/"},
    "Samsung":{"both":"https://news.samsung.com/global/feed"},
    "LEGO":{"USA":"https://www.lego.com/en-us/aboutus/newsroom/press-releases"},
    "IKEA":{"USA":"https://www.ikea.com/us/en/newsroom/range-news/","China":"https://www.ikea.cn/cn/zh/newsroom/"},
    "Nike":{"USA":"https://about.nike.com/en/newsroom","China":"https://about.nike.com/zh-Hans/newsroom"},
    "e.l.f. Beauty":{"USA":"https://investor.elfbeauty.com/stock-and-financial/press-releases"},
    "Penguin Random House":{"USA":"https://www.penguinrandomhouse.com/books/new-releases/"},
    "Shimano":{"USA":"https://fish.shimano.com/en-US/news/news-listing.html"},
    "Haier":{"China":"https://www.haier.com/press-events/news/"},
}
FAMILIES={
    "Apple":r"iPhone\s*\d{1,2}(?:e)?(?:\s+(?:Pro Max|Pro|Plus|mini|Air))?|AirPods\s+(?:(?:Pro|Max)\s+)?\d{1,2}|Apple Watch\s+(?:Series|Ultra|SE)\s*\d{1,2}|(?:MacBook (?:Air|Pro)|iPad (?:Air|Pro))\s+(?:M\d{1,2}(?:\s+(?:Pro|Max|Ultra))?)",
    "Huawei":r"(?:HUAWEI\s+|华为\s*)?(?:Mate\s*(?:X\s*)?\d{1,3}|nova\s*\d{1,3}|Pura\s*\d{1,3}|WATCH\s+GT\s*\d{1,2}|MatePad\s+Pro\s*\d{1,2})(?:\s*(?:Pro Max|Pro\+|Pro|Ultra|Plus|Air|SE))?",
    "Samsung":r"(?:Samsung\s+)?Galaxy\s+(?:[SA]\d{1,3}|Z\s*(?:Fold|Flip)\s*\d{1,2}|Watch\s*\d{1,2}|Buds\s*\d{1,2})(?:\s+(?:Ultra|Plus|Pro|FE)|\+)?",
    "UGREEN":r"(?:UGREEN\s+)?(?:NASync|Nexode|Revodok|MagFlow)\s+(?:[A-Z]{1,6}\s*)?\d{1,6}[A-Z0-9]*(?:\s+(?:Pro|Plus|Max|Ultra))?",
    "LEGO":r"LEGO(?:®)?\s+(?:set\s*)?#?\d{5,6}",
    "Nike":r"(?:Nike\s+)?(?:Air Jordan|Air Max|Pegasus(?: Premium| Plus)?|Vomero(?: Plus| Premium)?|Vaporfly|Alphafly|LeBron|GT Cut|Ja|Sabrina)\s+\d{1,3}(?:\s+(?:Elite|Plus|Premium))?",
    "IKEA":r"(?-i:[A-ZÅÄÖÆØÜÉ][A-ZÅÄÖÆØÜÉ]{3,24})(?:\s*[\u4e00-\u9fff]{1,12})?\s*(?:desk lamp|pendant lamp|lamp|armchair|sofa|chair|table|desk|shelf|bed frame|cabinet|rug|vase|吊灯|台灯|扶手椅|沙发|餐桌|书桌|柜|花瓶)",
    "e.l.f. Beauty":r"(?:Power Grip(?: Dewy)? (?:Primer|Setting Spray)|Halo Glow (?:Liquid Filter|Highlight Beauty Wand|Skin Tint)|(?:Hydrating )?Camo (?:Concealer|Liquid Blush)|Glow Reviver Lip Oil)",
    "Penguin Random House":r"(?:ISBN(?:-13)?\s*[:#-]?\s*)?97[89]\d{10}",
    "Shimano":r"(?:Stella|Stradic|Vanquish|Talica|Exsence|Ultegra)\s+(?:SW\s+)?(?:\d{2,5}(?:[A-Z]{0,3})?(?:\s+[A-Z]{1,3})?|FD|FM)",
    "Haier":r"(?:BCD|XQG|EG|BD|SC|KFR)-?[A-Z0-9]{2,12}(?:[-/][A-Z0-9]{2,14}){0,3}|(?:Leader|统帅)\s*懒人(?:三滚筒洗衣机|冰立得冰箱)",
}
BRAND_WORDS={"Apple":r"\b(?:Apple|iPhone|iPad|MacBook|AirPods)\b|苹果","Huawei":r"Huawei|华为|MatePad|MateBook|Pura",
            "UGREEN":r"UGREEN|Nexode|Revodok|NASync|绿联","Samsung":r"Samsung|Galaxy|三星","LEGO":r"LEGO|乐高","Nike":r"\bNike\b|Air Jordan|耐克",
            "IKEA":r"\bIKEA\b|宜家","e.l.f. Beauty":r"\be\.l\.f\.?|\belf (?:beauty|cosmetics)\b","Penguin Random House":r"Penguin Random House|企鹅兰登|\bISBN(?:-13)?\b",
            "Shimano":r"\bShimano\b|禧玛诺","Haier":r"\bHaier\b|海尔"}
CATEGORIES=(
    ("footwear",r"\b(?:footwear|shoes?|sneakers?|trainers?)\b|运动鞋|跑鞋|球鞋|鞋履",("Nike",)),
    ("cosmetics",r"\b(?:cosmetics?|makeup|beauty|lipsticks?|concealers?|primers?)\b|化妆品|彩妆|口红|美妆",("e.l.f. Beauty",)),
    ("books",r"\b(?:books?|paperbacks?|hardcovers?|ISBN)\b|图书|书籍|纸质书",("Penguin Random House",)),
    ("furniture",r"\b(?:furniture|furnishings?|sofas?|chairs?|tables?|desks?|shelves|cabinets?)\b|家具|桌椅|沙发|书桌",("IKEA",)),
    ("lighting",r"\b(?:lights?|lighting|lamps?|lanterns?)\b|灯具|吊灯|台灯",("IKEA",)),
    ("toys",r"\b(?:toys?|building sets?|construction bricks?)\b|玩具|积木",("LEGO",)),
    ("phones",r"\b(?:phones?|smartphones?)\b|手机",("Apple","Samsung","Huawei")),
    ("headphones",r"\b(?:headphones?|earbuds?)\b|耳机",("Apple","Samsung")),
    ("laptops",r"\blaptops?\b|笔记本电脑",("Apple","Huawei")),
    ("watches",r"\b(?:watches|smartwatch(?:es)?)\b|手表",("Apple","Samsung","Huawei")),
    ("chargers",r"\b(?:chargers?|power banks?)\b|充电器|充电宝",("UGREEN",)),
    ("fishing reels",r"\b(?:fishing|spinning|baitcasting) reels?\b|渔轮|鱼线轮|纺车轮",("Shimano",)),
    ("appliances",r"\b(?:appliances?|refrigerators?|freezers?|washing machines?)\b|家电|冰箱|洗衣机|冷柜",("Haier",)),
)
RELEASE=re.compile(r"\b(?:new(?:est)? releases?|newly released|released? today|just released|(?:newly |just )?launched|launch(?:es)?|went on sale|hit stores|newest|latest (?:products?|models?|phones?|iPhone|releases?)|most recent (?:products?|launch|release))\b|新品|最新上市|刚上市|新发布|今日发售|今天.{0,12}(?:发布|上市|发售)",re.I)
NONDURABLE=re.compile(r"\b(?:software|firmware|film|movie|music|album|game release|ebooks?|audiobooks?|operating system|earnings|quarterly results)\b|系统更新|新电影|新专辑|有声书|电子书|财报",re.I)
EVENT=re.compile(r"\b(?:went|goes) on sale|\b(?:officially )?(?:launched|launches|released|arrived in stores|arrives in stores)\b|"
                 r"\b(?:available|availability) (?:beginning|starting|from|as of)|\b(?:began|started) (?:selling|shipping|sales)\b|"
                 r"\b(?:became available|now available|available today)\b|(?:(?:正式|首次|首批|开始|现已|今日|今天)(?:发售|上市|开售))",re.I)
PLANNED=re.compile(r"\bwill\b|\bupcoming\b|\bscheduled\b|\bexpected\b|\bplans? to\b|\bpre[- ]?orders?\b|"
                   r"将(?:于|在|正式|上市|推出|开售|发售)|即将|预计|预售|预订|预约|计划于|定于",re.I)
NOW_EVENT=re.compile(r"(?:\b(?:today|this day)\b|今天|今日)",re.I)
ACCESSORY=re.compile(r"\b(?:cases?|covers?|compatible|replacement|screen protectors?|tempered glass|housing|dummy|replica|mockup|empty (?:box|packaging)|box only|holders?|mounts?|straps?|skins?|bumper|lanyard|charging (?:dock|cable)|charger for|adapter for|accessor(?:y|ies))\b|适用于|保护壳|保护套|手机壳|钢化膜|模型机|空盒|配件",re.I)
NON_RELEASE=re.compile(r"\b(?:restock(?:ed)?|back in stock|refurbished|rereleased?|re-release|recall|firmware|software update|anniversary|price cut|look back|years? ago|released (?:a|the) (?:statement|report))\b|补货|重新上架|系统更新|周年|召回",re.I)
MONTHS={name.lower():i for i,name in enumerate(("","January","February","March","April","May","June","July","August","September","October","November","December")) if i}
MONTHS.update({k[:3]:v for k,v in list(MONTHS.items())})
MONTH_PATTERN="|".join(sorted(MONTHS,key=len,reverse=True))


def lower(text):
    return " ".join(str(text or "").replace("\xa0"," ").split()).casefold()


def instant(stamp=None):
    if isinstance(stamp,datetime):return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
    if isinstance(stamp,str) and len(stamp)>10:return datetime.fromisoformat(stamp.replace("Z","+00:00"))
    return datetime.now(timezone.utc)


def local_day(market,stamp=None,zone=None):
    if isinstance(stamp,date) and not isinstance(stamp,datetime):return stamp
    if isinstance(stamp,str) and len(stamp)==10:return date.fromisoformat(stamp)
    clock=instant(stamp)
    if market=="China":return clock.astimezone(CN).date()
    pacific=zone=="America/Los_Angeles"
    try:return clock.astimezone(ZoneInfo("America/Los_Angeles" if pacific else "America/New_York")).date()
    except ZoneInfoNotFoundError:
        # On Windows, an IANA database may be absent. US Eastern DST since 2007.
        yr=clock.year
        mar=datetime(yr,3,8,10 if pacific else 7,tzinfo=timezone.utc)
        nov=datetime(yr,11,1,9 if pacific else 6,tzinfo=timezone.utc)
        inside=mar+timedelta(days=(6-mar.weekday())%7)<=clock<nov+timedelta(days=(6-nov.weekday())%7)
        return clock.astimezone(timezone(timedelta(hours=(-7 if inside else -8) if pacific else (-4 if inside else -5)))).date()


def request_market(text,default):
    if re.search(r"\b(?:in|for|across) (?:mainland )?china\b|中国(?:大陆|市场)?|国内",text,re.I):return "China"
    if re.search(r"\b(?:in|for|across) (?:the )?(?:USA?|United States|U\.S\.?)\b|美国",text,re.I):return "USA"
    return default


def is_request(text):
    signal=RELEASE.search(text) or re.search(r"\b(?:new products? today|(?:new |recent )?product releases?|what(?:'s| is) new (?:today|in china)|new(?:ly)? released products?|(?:was|were|recently|just|newly|been) released)\b",text,re.I)
    if not signal and list_request(text):signal=re.search(r"\b(?:new|newly launched) (?:physical |consumer )?(?:products|items|models)\b",text,re.I)
    if not signal and re.search(r"\blatest\b",text,re.I):
        signal=any(re.search(p,text,re.I) for p in BRAND_WORDS.values()) or re.search(
            r"\b(?:cameras?|headphones?|laptops?|watches|chargers?|tablets?|gadgets?|toys?|appliances?|consoles?|bikes?|scooters?)\b",text,re.I)
    return bool(signal and not NONDURABLE.search(text) and not re.search(r"\b(?:launch (?:a|my|our) |before launch|product launch plan|launch strategy|latest (?:price|quote|earnings|supplier|firmware))\b",text,re.I))


def models(text,brand):
    if brand=="LEGO":
        identifiers=re.findall(r"(?:\b(?:LEGO(?:®)?|set(?: number| no\.?)?|model(?: no\.?)?|SKU)|乐高(?:套装)?)[\s:#-]*(\d{5,6})(?![\d.,])",text,re.I)
        return ["LEGO set "+s for s in dict.fromkeys(identifiers)]
    return list(dict.fromkeys(m.group().strip() for m in re.finditer(r"(?<![A-Za-z0-9])(?:"+FAMILIES[brand]+r")(?![A-Za-z0-9])",text,re.I)))


def model_key(name):
    return re.sub(r"^(?:samsung|huawei|华为|ugreen)\s*","",lower(name)).replace(" ","")


def publishers(question,market):
    brands=[b for b,p in BRAND_WORDS.items() if re.search(p,question,re.I)]
    return [b for b in brands
            if market in PUBLISHERS[b] or "both" in PUBLISHERS[b]]


def directory_url(brand,market):
    return PUBLISHERS[brand].get(market) or PUBLISHERS[brand]["both"]


def requested_terms(question):
    for pattern in (r"\b(?:newest|latest|which new|what new|which|what)\s+(?:new\s+)?([A-Za-z][\w '\-]{1,72}?)\s+(?:products?\s+)?(?:launched|released|went on sale|in (?:mainland |the )?(?:China|USA?)|today)\b",
                    r"\b(?:latest|newest|newly released)\s+([A-Za-z][\w -]{1,65}?)\s+(?:on|at|from)\b",
                    r"(?:中国(?:大陆)?|美国)?(?:今天|今日)?(?:最新|新上市|上市|发布|发售)(?:的)?([\u3400-\u9fff]{2,22}?)(?:有哪些|是什么|是哪些|[？?]|$)"):
        m=re.search(pattern,question,re.I)
        if m:
            text=re.sub(r"\b(?:physical|products?|items?|models?|new|newest|latest|were|was|is|are|the|any|most recent|releases?|today|launched|which)\b"," ",m[1],flags=re.I)
            return " ".join(text.split()).strip(" ?")
    return ""


def list_request(query):
    return bool(re.search(r"\b(?:list|several|multiple|different categories|across categories|give me (?:some|a few|\d+)|show me (?:some|a few|\d+))\b|\b(?:which|what) (?:new )?(?:products|items|models|books|releases)\b|列(?:表|举|出)|多款|多个|有哪些|哪些新品",query,re.I))


def list_limit(query):
    explicit=re.search(r"\b(?:list|show(?: me)?|give(?: me)?|find|up to|top)\s+(\d{1,2})\b|(?:列出|给我|展示)\s*(\d{1,2})\s*(?:个|款|种)",query,re.I)
    return max(1,min(12,int(explicit[1] or explicit[2]))) if explicit else 8


def category_filters(question):
    filters={}
    for part in re.split(r"\s+and\s+|\s+or\s+|[,、，]|以及|和|与",question,flags=re.I):
        for name,pattern,_ in CATEGORIES:
            hit=re.search(pattern,part,re.I)
            if not hit:continue
            prefix=re.split(r"\b(?:which|what|new|newest|latest|the|list|recent|include|including|for|across|of|\d+)\b|新品|列出|上市的|今天|最近",part[:hit.start()],flags=re.I)[-1].strip()
            if prefix and len(prefix)<35:
                filters[name]=(prefix+" "+hit[0]).strip()
    return filters


def term_ok(term, model, text):
    if not term:return True
    words=re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+",term.lower())
    content=(model+" "+text).lower()
    for w in words:
        if re.search(r"[\u3400-\u9fff]",w):
            if w not in content:return False
        else:
            stem=w[:-1] if len(w)>3 and w.endswith("s") else w
            if not re.search(r"(?<![a-z0-9])"+re.escape(stem)+r"(?:s|es)?(?![a-z0-9])",content):return False
    return True


def scope_for(country,question,as_of=None,*,default_days=1):
    market=request_market(question,country)
    today=local_day(market,as_of)
    historical=re.search(r"(?:\bas of\b|\bon\b|在|截至)\s*(20\d{2}-\d{2}-\d{2})",question,re.I)
    period=DAY_WINDOW.search(question)
    fortnight=TWO_WEEKS.search(question)
    end=today
    if historical:
        try:end=date.fromisoformat(historical[1])
        except ValueError:pass
    if period:
        days=min(366,max(1,int(period[1] or period[2])))
    elif fortnight:
        days=RECENT_LAUNCH_DAYS
    else:
        days=1 if historical else default_days
    if not historical and not period and not fortnight:
        if re.search(r"\btoday\b|今天|今日",question,re.I):days=1
        elif re.search(r"\bthis week\b|本周|这周",question,re.I):days=today.weekday()+1
        elif re.search(r"\b(?:past|last) seven days\b|\bpast week\b|近一周|过去一周",question,re.I):days=7
        elif re.search(r"\blast week\b|上周",question,re.I):end=today-timedelta(days=today.weekday()+1);days=7
    if period or fortnight:
        # Duration words are scope, never part of the requested category or model.
        question=DAY_WINDOW.sub(" ",TWO_WEEKS.sub(" ",question))
    names=publishers(question,market)
    exact=[m for brand in names for m in models(question,brand)]
    cat=next((s for p,s in (
        (r"iPhone","iPhone"),(r"AirPods","AirPods"),(r"iPad","iPad"),(r"MacBook","MacBook"),
        (r"\b(?:phones?|smartphones?)\b|手机","phones"),(r"headphones?|earbuds?|耳机","headphones"),
        (r"\blaptops?\b|笔记本","laptops"),(r"watches|watch|手表","watches"),(r"LEGO|乐高","LEGO sets")) if re.search(p,question,re.I)),None)
    families=[(c,bs) for c,pattern,bs in CATEGORIES if re.search(pattern,question,re.I)]
    family=families[0] if families else None
    if family and not cat:cat=family[0]
    if not cat:
        m=re.search(r"(?:latest|newest|recently released|most recent)\s+(.{2,55}?)(?=\s+(?:in|from|today|on|as of|this|during|within)\b|[?？]|$)",question,re.I)
        if m and not re.match(r"^(?:in|from|as of|today|on)\b",m[1].strip(),re.I) and not re.fullmatch(r"(?:(?:new|product|model|item|commercial) )*(?:product|model|item|release|launch)(?:es|s)?",m[1].strip(),re.I):cat=m[1].strip()
    if not cat and not exact:
        cleaned=re.sub(r"https?://\S+|20\d{2}-\d\d-\d\d|\b(?:what|which|what's|is|are|the|has|have|been|was|were|any|me|show|give|latest|most|recent|newest|new|products?|models?|items?|released?|launched?|launches|releases|today|available|in|from|as of|on|during|for|past|last|days?|mainland|China|Chinese|United States|USA?|manufacturers?|supplier|\d+)\b|今天|今日|中国大陆|中国|国内|什么|有哪些|哪些|新品|刚上市|上市|发布|发售|新款|最新|产品|的|在", " ",question,flags=re.I)
        residue=" ".join(w for w in re.findall(r"[\w\u3400-\u9fff-]{2,}",cleaned) if w.lower() not in {
            "physical","launch","their","anywhere","does","brand","brands","most","recent","it","and","of","please",
            "can","could","you","find","verify","verified","check","look","search","scan","research","actual"})[:75]
        cat=residue or None
    many=list_request(question) or (default_days==RECENT_LAUNCH_DAYS and bool(re.search(
        r"\b(?:newest|latest|recent|newly released) (?:physical |consumer )?(?:products|items|models|releases)\b",question,re.I)))
    if many and not family and not exact and cat:
        generic=re.sub(r"\b(?:please|can|could|you|list|show|give|me|find|physical|the|a|an|of|and|all|any|few|some|newly|recently|several|across|different|multiple|categories|category|consumer|number|top|one|two|three|four|five|six|ten|up to|which|what|new|newest|launch|launches|product|products|items|things|releases|were|that|this|week)\b|\d+|列出|举例|商品|各类|不同类别|几款|多个|一些|最近"," ",cat,flags=re.I)
        if not re.search(r"[a-zA-Z\u3400-\u9fff]",generic):cat=None
    if not names and not any(re.search(p,question,re.I) for p in BRAND_WORDS.values()):
        broad={"China":["IKEA","Nike","Huawei","Apple"],"USA":["Penguin Random House","IKEA","Nike","LEGO","e.l.f. Beauty","Apple"]}
        choices=list(dict.fromkeys(b for _,brands in families for b in brands)) if families else [] if cat else broad[market]
        names=[b for b in choices if market in PUBLISHERS[b] or "both" in PUBLISHERS[b]]
    qualifier=requested_terms(question) if family and not exact else ""
    if qualifier and qualifier.lower() in {family[0],family[0].rstrip("s"),"cosmetics","化妆品","家具","lighting","灯具",
            "footwear","shoes","鞋履","books","书籍","图书","鱼线轮","渔轮","家电","toys","玩具","phones","手机","headphones","耳机"}:
        qualifier=""
    if many and len(families)>1:
        cat=", ".join(c for c,_ in families)
    return {"category":exact[0] if exact else (cat or "physical products in the searched manufacturer newsrooms"),"categories":[c for c,_ in families],
            "categoryFilters":category_filters(question) if len(families)>1 else {},
            "listRequested":many,"limit":list_limit(question),"termFilter":qualifier,"from":(end-timedelta(days=days-1)).isoformat(),
            "to":end.isoformat(),"todayOnly":end==today and days==1,"targetMarket":market,"supplierCountry":country,
            "timezone":"Asia/Shanghai" if market=="China" else "America/New_York","manufacturers":names,
            "newsroom":", ".join(names)+" public manufacturer newsrooms","exactModels":exact,"future":end>today}


def dates(text,year=None):
    found=[]
    def add(y,m,d):
        try:found.append(date(int(y),int(m),int(d)))
        except (ValueError,TypeError):pass
    for m in re.finditer(r"(?<!\d)(20\d{2})[-./](\d{1,2})[-./](\d{1,2})(?!\d)",text):add(*m.groups())
    for m in re.finditer(r"(?:(20\d{2})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]",text):add(m[1] or year,m[2],m[3])
    for m in re.finditer(r"\b("+MONTH_PATTERN+r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:[,]?\s+(20\d{2}))?\b",text,re.I):
        add(m[3] or year,MONTHS[m[1].lower()],m[2])
    for m in re.finditer(r"\b(\d{1,2})\s+("+MONTH_PATTERN+r")\.?(?:\s+(20\d{2}))?\b",text,re.I):
        add(m[3] or year,MONTHS[m[2].lower()],m[1])
    return set(found)


def publication(doc,market,zone=None):
    values=[]
    for n in doc.elements("meta"):
        if (n.attrs.get("property") or n.attrs.get("itemprop") or n.attrs.get("name") or "").lower() in ("article:published_time","datepublished","citation_publication_date"):
            values.append(n.attrs.get("content",""))
    values.extend(n.text() for n in doc.elements(css="category-eyebrow__date"))
    values.extend(n.attrs.get("datetime","") for n in doc.elements("time") if n.attrs.get("itemprop")=="datePublished")
    result=set()
    for val in values:
        if re.match(r"^20\d{2}-\d\d-\d\dT",val) and re.search(r"Z|[+-]\d\d:\d\d$",val):
            try:result.add(local_day(market,val,zone))
            except ValueError:pass
        else:result.update(dates(val))
    if len(result)>1:raise SourceError("The manufacturer article has conflicting publication dates.")
    return next(iter(result),None)


def allowed(url,brand,market,index=False):
    origin=urlsplit(directory_url(brand,market)); p=urlsplit(url)
    if p.scheme!="https" or p.netloc!=origin.netloc or p.query or p.fragment:return False
    if index and url==directory_url(brand,market):return True
    shape={"Apple":r"/newsroom/20\d{2}/\d{2}/[\w-]+/?","Huawei":r"/cn/(?:press/(?:news|events)/[^?#]+|launch/[^?#]+)",
           "UGREEN":r"/blogs/news/[\w-]+/?","Samsung":r"/global/[\w%-]+/?","LEGO":r"/en-us/aboutus/news/20\d{2}/[\w-]+/[\w-]+/?",
           "Nike":r"/"+("zh-Hans" if market=="China" else "en")+r"/newsroom/releases/[\w%-]+/?",
           "IKEA":(r"/(?:cn/zh/)?newsroom/range-news/" if market=="China" else r"/us/en/newsroom/range-news/")+r"[\w%-]+-pub[0-9a-f]+/?",
           "e.l.f. Beauty":r"/stock-and-financial/press-releases/landing-news/20\d\d/[\w-]+/?",
           "Shimano":r"/en-US/news/news-listing/[\w-]+\.html","Haier":r"/press-events/news/20\d{6}_\d+\.shtml",
           "Penguin Random House":r"/books/\d+/[\w-]+/(?:97[89]\d{10}/?)?"}
    return bool(re.fullmatch(shape[brand],p.path))


def get_doc(url,brand,market,deadline,attempts):
    def guard(v):
        if not allowed(v,brand,market,True):raise SourceError("The record redirected outside its manufacturer newsroom.")
    try:
        final,body=read_public(url,guard=guard,limit=1_600_000,until=min(deadline,time.monotonic()+6))
        attempts.append({"url":final,"status":"opened","publisher":brand})
        return final,body
    except (OSError,ValueError,SourceError,http.client.HTTPException,UnicodeError) as exc:
        attempts.append({"url":url,"status":"unavailable","publisher":brand})
        raise SourceError("The public manufacturer record was unavailable.") from exc


def entries(body,brand,market,scope=None):
    root=directory_url(brand,market)
    if brand=="Penguin Random House":
        for book in structured_books(body):
            url=str(book.get("url") or book.get("@id") or "").rstrip("/")+"/"
            if scope and not scope["from"]<=str(book.get("datePublished") or "")<=scope["to"]:continue
            if allowed(url,brand,market):yield str(book.get("name","")),url
        return
    if brand in ("LEGO","IKEA","Nike","e.l.f. Beauty","Shimano","Haier"):
        for a in ChartPage(body).root.elements("a"):
            link=urljoin(root,a.attrs.get("href") or "")
            if allowed(link,brand,market) and a.text():yield a.text(),link
        return
    if brand=="Huawei":
        doc=ChartPage(body).root
        for n in doc.elements():
            val=n.attrs.get("data-config") or ""
            if '"newsList"' not in val:continue
            for e in json.loads(val).get("newsList",[])[:75]:
                path=next((v for k,v in e.items() if isinstance(v,str) and k in ("link","url","linkUrl","href") and v.startswith("/")),None)
                if path:yield str(e.get("title",""))+" "+str(e.get("desc","")),urljoin(root,path)
        return
    tree=ET.fromstring(body)
    for n in list(tree.findall("{*}entry"))+list(tree.findall(".//item")):
        title=n.findtext("{*}title") or ""
        link=next((e.get("href") or e.text or "" for e in n.findall("{*}link") if e.get("rel","alternate")=="alternate"),"")
        if allowed(link,brand,market):yield title,link


def market_evidence(sentence,market,url):
    cn=r"mainland China|\bChina\b|中国大陆|中国内地";us=r"United States|\bUSA\b|\bU\.S\.|\bUS\b|美国"
    sentence=re.sub(r"\b(?:made|manufactured|built|designed|assembled|headquartered) in (?:the )?(?:mainland China|China|United States|USA|US)\b|(?:中国大陆|中国|美国)(?:生产|制造|设计)", "", sentence, flags=re.I)
    if re.search(r"except|excluding|outside|除.{0,12}(?:外|以外)|不含",sentence,re.I):return False
    if re.search(cn if market=="China" else us,sentence,re.I):return True
    if re.search(r"worldwide|globally|全球(?:范围|零售|发售|上市|各地|市场|\s+Apple)",sentence,re.I) and not re.search(r"select markets|some countries|部分|多地",sentence,re.I):return True
    if re.search(cn+"|"+us+r"|\bUK\b|United Kingdom|Europe|Canada|India|Hong Kong|英国|香港|台湾|日本|欧洲|加拿大",sentence,re.I):return False
    return (market=="China" and (url.startswith("https://www.apple.com.cn/newsroom/") or url.startswith("https://consumer.huawei.com/cn/")))


def category_match(model,category):
    kinds={"phones":r"iPhone|Galaxy [SAZ]|Mate\s*(?:X|\d)|nova|Pura","headphones":r"AirPods|Galaxy Buds","laptops":r"MacBook|MateBook","watches":r"Watch"}
    kinds.update({"LEGO sets":"LEGO set ","toys":"LEGO set ","footwear":FAMILIES["Nike"],"cosmetics":FAMILIES["e.l.f. Beauty"],
        "furniture":r"armchair|sofa|chair|table|desk|shelf|bed frame|cabinet|扶手椅|沙发|餐桌|书桌|柜","lighting":r"lamp|吊灯|台灯","chargers":r"nexode|magflow",
        "fishing reels":FAMILIES["Shimano"],"appliances":FAMILIES["Haier"]})
    return category.startswith("physical products in the searched") or bool(re.search(kinds.get(category,re.escape(category)),model,re.I))


def structured_books(body):
    page=Page()
    page.feed(body)
    stack=list(page.structured)
    for _ in range(18000):
        if not stack:break
        node=stack.pop()
        if isinstance(node,list):
            stack.extend(reversed(node))
        if isinstance(node,dict):
            types=node.get("@type") or []
            if (types=="Book" or isinstance(types,list) and "Book" in types) and node.get("name") and node.get("workExample"):
                yield node
            else:
                stack.extend(v for v in node.values() if isinstance(v,(dict,list)))


def physical_editions(body,url,scope):
    rows=[]
    target={re.sub(r"\D","",x) for x in scope.get("exactModels",[])}
    for book in structured_books(body):
        if str(book.get("@id","")).rstrip("/")!=url.rstrip("/"):continue
        editions=book.get("workExample",[])
        for i,ed in enumerate(editions if isinstance(editions,list) else [editions]):
            if not isinstance(ed,dict):continue
            isbn=str(ed.get("isbn",""));kind=str(ed.get("bookFormat","")).rsplit("/",1)[-1]
            if kind not in ("Paperback","Hardcover","BoardBook") or not re.fullmatch(r"97[89]\d{10}",isbn):continue
            if sum(int(d)*(1 if j%2==0 else 3) for j,d in enumerate(isbn))%10 or target and isbn not in target:continue
            offer=(ed.get("potentialAction") or {}).get("expectsAcceptanceOf") or {}
            if ((offer.get("eligibleRegion") or {}).get("name")!="US" or offer.get("category")!="purchase" or
                str(offer.get("availability","")).rsplit("/",1)[-1]!="InStock" or (ed.get("publisher") or {}).get("name")!="Penguin Random House"):continue
            when=str(ed.get("datePublished") or "")
            try:day=date.fromisoformat(when)
            except ValueError:continue
            if offer.get("availabilityStarts")!=when or not scope["from"]<=when<=scope["to"] or day>local_day("USA",zone=scope.get("timezone")):continue
            title=str(book["name"])[:200]
            if not term_ok(scope.get("termFilter"),title,kind+" physical print book"):continue
            name=f"{title} · {kind} · ISBN {isbn}"
            excerpt=f"{name}. Publication date and US purchase availability start: {when}."
            rows.append({"label":"US print edition release","value":name,"variant":name,"isbn":isbn,"source":url,"recordUrl":url,
                "releaseDate":when,"effectiveDate":when,"publicationDate":when,"country":"USA","checkedAt":now(),
                "recordLocator":f"Book.workExample[{i}] ISBN {isbn} · datePublished · potentialAction.expectsAcceptanceOf.availabilityStarts / eligibleRegion",
                "launchExcerpt":excerpt,"excerpt":excerpt,"status":"sourced","conditions":"US publisher's physical edition and ISBN; individual editions can have different release dates."})
    return rows


def event_rows(body,url,brand,scope):
    market=scope["targetMarket"]
    if not allowed(url,brand,market):return []
    if brand=="Penguin Random House":return physical_editions(body,url,scope)
    doc=ChartPage(body).root
    headings=[h.text() for h in doc.elements("h1") if h.text()]
    if brand=="IKEA":
        headings=[h for h in headings if "家居官网" not in h]
        if not headings:headings=[h.text() for h in doc.elements("h2") if models(h.text(),brand)]
    if len(set(headings))!=1:return []
    canonical={urljoin(url,n.attrs.get("href","")).rstrip("/") for n in doc.elements("link") if "canonical" in (n.attrs.get("rel") or "").lower().split()}
    if canonical and canonical!={url.rstrip("/")}:return []
    pub=publication(doc,market,scope.get("timezone"))
    current=local_day(market,zone=scope.get("timezone"))
    if pub and pub>current:return []
    target={model_key(m) for m in scope.get("exactModels") or []}
    paragraphs=[(f"({tag})[{i}]",n.text()) for tag in ("h1","h2","p","li") for i,n in enumerate(doc.elements(tag),1) if 5<len(n.text())<1600]
    header_models={model_key(head) for head in models(headings[0],brand)}
    rows=[]
    for locator,para in paragraphs:
        for sentence in re.split(r"(?<=[。!?！;；])\s*|(?<=[a-z0-9]\.)(?=\s+[A-Z])",para):
            when=EVENT.search(sentence)
            if not when or PLANNED.search(sentence) or NON_RELEASE.search(sentence) or not market_evidence(sentence,market,url):continue
            if re.fullmatch(r"now available|available today|became available",when[0],re.I) and not re.search(r"launch|debut|release|introduc|arrives in stores|首次|首发|上市",headings[0],re.I):continue
            days=dates(sentence,pub.year if pub else None)
            if NOW_EVENT.search(sentence) and pub:days.add(pub)
            if len(days)!=1:continue
            day=next(iter(days))
            if not scope["from"]<=day.isoformat()<=scope["to"] or day>current:continue
            if pub and day>pub:continue
            matched=models(sentence,brand)
            for extra in scope.get("exactModels") or []:
                if (extra not in matched and re.match(r"^(?=.*[A-Z])(?=.*\d)[A-Z0-9-]{4,26}$",extra) and
                    re.search(r"(?<![\w-])"+re.escape(extra)+r"(?![\w-])",sentence,re.I) and extra.upper() in headings[0].upper()):
                    matched.append(extra)
            for model in matched:
                if target and model_key(model) not in target:continue
                choices=scope.get("issuerCategories") or [scope["category"]]
                if not target and not any(category_match(model,c) and term_ok((scope.get("categoryFilters") or {}).get(c),model,sentence) for c in choices):continue
                if not term_ok(scope.get("termFilter"),model,sentence):continue
                if header_models and model_key(model) not in header_models:continue
                if not header_models and not re.search(r"launch|release|arrive|available|on sale|发布|上市|发售|开售",headings[0],re.I):continue
                rows.append({"label":brand+" verified market release","value":model,"variant":model,"source":url,"recordUrl":url,
                             "releaseDate":day.isoformat(),"effectiveDate":day.isoformat(),"publicationDate":pub.isoformat() if pub else None,
                             "country":market,"checkedAt":now(),"recordLocator":f'{brand} manufacturer article · {locator} · "{model}" · "{when[0]}"',
                             "launchExcerpt":sentence[:1200],"excerpt":sentence[:1200],"status":"sourced",
                             "conditions":"Manufacturer's model-specific commercial release statement for "+market+". Article publication and sale dates are recorded separately."})
    return rows


def inspect_brand(brand,scope,provided,deadline):
    attempts=[]
    rows=[]
    market=scope["targetMarket"]
    if scope.get("listRequested") and len(scope.get("categories",[]))>1 and not scope["exactModels"]:
        eligible=[c for c,_,brands in CATEGORIES if c in scope["categories"] and brand in brands]
        if eligible:scope={**scope,"category":eligible[0],"issuerCategories":eligible,"termFilter":scope.get("categoryFilters",{}).get(eligible[0],"") if len(eligible)==1 else ""}
    exact=set(map(model_key,scope.get("exactModels") or []))
    links=list(dict.fromkeys(u for u in provided if allowed(u,brand,market)))[:4]
    try:
        if scope.get("explicitRecords"):
            listings=()
            links=[u for u in links if u in scope["explicitRecords"]]
        else:
            _,content=get_doc(directory_url(brand,market),brand,market,deadline,attempts)
            listings=entries(content,brand,market,scope)
        for desc,url in listings:
            if not allowed(url,brand,market) or url in links or NONDURABLE.search(desc):continue
            named=models(desc,brand)
            if brand not in ("LEGO","IKEA","Nike","e.l.f. Beauty","Penguin Random House"):
                if (exact and not exact.intersection(map(model_key,named))) or (not exact and not any(category_match(m,scope["category"]) for m in named)):continue
            elif exact and named and not exact.intersection(map(model_key,named)):continue
            links.append(url)
            if len(links)>=5:break
    except (SourceError,ValueError,ET.ParseError):pass
    for url in links:
        if time.monotonic()>=deadline:break
        try:
            final,article=get_doc(url,brand,market,deadline,attempts)
            rows.extend(event_rows(article,final,brand,scope))
        except (SourceError,ValueError):continue
    return rows,attempts


def lookup(scope,links=()):
    if scope.get("future"):return [],[]
    rows,attempts=[],[]
    deadline=time.monotonic()+12
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(inspect_brand,b,scope,links,deadline) for b in scope["manufacturers"]]
        for job in jobs:
            found,trail=job.result()
            rows.extend(found);attempts.extend(trail)
    unique={(r["source"],lower(r["value"]),r["releaseDate"]):r for r in rows}
    return sorted(unique.values(),key=lambda r:r["releaseDate"],reverse=True),attempts


def issuer_hosts(brand,attempts,deadline):
    """Wikidata P856 establishes possible issuer origins. No dates are taken from it."""
    base="https://www.wikidata.org/w/api.php?"
    def get(params):
        url=base+urlencode({**params,"format":"json"})
        def guard(link):
            if link!=url:raise SourceError("Directory endpoint changed.")
        _,body=read_public(url,guard=guard,json_data=True,limit=750000,until=deadline)
        return json.loads(body)
    query={"action":"wbsearchentities","search":brand,"language":"en","limit":"5"}
    try:
        data=get(query)
        matches=[r for r in data.get("search",[]) if isinstance(r,dict) and lower(r.get("label"))==lower(brand) and
                 re.search(r"manufacturer|manufacturing|company|\bbrand\b|publisher|maker",str(r.get("description","")),re.I) and
                 re.fullmatch(r"Q\d+",str(r.get("id","")))]
        if len(matches)!=1:return set()
        key=matches[0]["id"]
        info=get({"action":"wbgetentities","ids":key,"props":"claims"})
        trail={"publisher":"Wikidata","url":"https://www.wikidata.org/wiki/"+key,"status":"opened","reason":"Manufacturer identity directory; official website property P856."}
        attempts.append(trail)
        claims=(info.get("entities",{}).get(key,{}) or {}).get("claims",{}).get("P856",[])
        hosts=set()
        for claim in claims:
            if claim.get("rank")=="deprecated":continue
            value=claim.get("mainsnak",{}).get("datavalue",{}).get("value")
            if not isinstance(value,str):continue
            p=urlsplit(value)
            host=(p.hostname or "").removeprefix("www.").lower()
            if p.scheme in ("http","https") and "." in host and not re.search(r"(?:facebook|instagram|youtube|github|twitter|wikipedia|wikidata|linkedin|tiktok|weibo|amazon|ebay|taobao|tmall)\.\w+$",host):hosts.add(host)
        return hosts
    except (OSError,SourceError,ValueError,http.client.HTTPException):
        attempts.append({"publisher":"Wikidata","url":base+urlencode({**query,"format":"json"}),"status":"unavailable","reason":"The official manufacturer website could not be resolved."})
        return set()


def issuer_catalog_row(body,url,brand,model,market,day,*,start_day=None):
    """A matching issuer-owned SKU requires both a release date and market-scoped on-sale date."""
    page=Page();page.feed(body)
    records=[]
    countries={"USA":{"us","usa","united states"},"China":{"cn","china","中国","中国大陆"}}[market]
    for p in products(page.structured):
        owner=p.get("manufacturer") or p.get("brand") or ""
        owner=owner.get("name") if isinstance(owner,dict) else owner
        if lower(owner)!=lower(brand):continue
        ids=[str(p.get(k) or "").strip() for k in ("model","mpn","sku","gtin13","gtin14","isbn")]
        if lower(model) not in map(lower,ids):continue
        product_url=p.get("url") or p.get("@id")
        if not isinstance(product_url,str) or urljoin(url,product_url).split("#")[0].rstrip("/")!=url.rstrip("/"):continue
        release_day=p.get("releaseDate")
        if not release_day:continue
        try:
            valid_day=date.fromisoformat(release_day).isoformat()
        except (ValueError,TypeError):
            return None
        if valid_day!=release_day or not (start_day or day)<=release_day<=day:return None
        if not isinstance(p.get("name"),str) or not p["name"].strip():continue
        offers=p.get("offers") or []
        valid=[]
        for index,o in enumerate(offers if isinstance(offers,list) else [offers]):
            if not isinstance(o,dict):continue
            region=o.get("eligibleRegion")
            region=region.get("name") if isinstance(region,dict) else region
            if not isinstance(region,str) or lower(region) not in countries:continue
            if any(isinstance(o.get(k),str) and lower(o[k]) not in map(lower,ids) for k in ("sku","mpn","gtin13")):continue
            valid.append((index,o))
        if not valid or any(o.get("availabilityStarts")!=release_day or str(o.get("availability","")).rsplit("/",1)[-1]!="InStock" or
                            o.get("availabilityEnds") and str(o["availabilityEnds"])[:10]<day for _,o in valid):continue
        name=p["name"][:220]
        locator=f"Product {model} · releaseDate · offers[{valid[0][0]}].availabilityStarts, eligibleRegion and availability"
        statement=f"{brand} {name} ({model}) · official product release and {market} sale start {release_day}."
        records.append({"label":"Manufacturer catalog release","value":name,"variant":model,"source":url,"recordUrl":url,"country":market,
            "effectiveDate":release_day,"releaseDate":release_day,"publicationDate":None,"checkedAt":now(),"recordLocator":locator,"status":"sourced",
            "excerpt":statement,"launchExcerpt":statement,"conditions":"Exact issuer catalog identity and region-specific purchase availability start."})
    return records[0] if len(records)==1 else None


def catalog_candidate(candidate,market,day,attempts,*,start_day=None):
    brand=str(candidate.get("brand") or "").strip()
    model=str(candidate.get("model") or "").strip()
    if not (re.fullmatch(r"[\w .&'-]{2,55}",brand) and re.fullmatch(r"[\w.-]{3,40}",model) and
            re.search(r"\d",model) and not re.search(r"unbranded|generic|unknown|without brand|无品牌",brand,re.I)):return None
    deadline=time.monotonic()+7
    hosts=issuer_hosts(brand,attempts,deadline)
    if not hosts:return None
    def official(url):
        p=urlsplit(url)
        return p.scheme=="https" and not p.username and not p.password and (p.hostname or "").lower().removeprefix("www.") in hosts
    supplied=candidate.get("siteRecord") or ""
    links=[supplied] if supplied and official(supplied) else []
    if not links:
        domain=", ".join(sorted(hosts))
        attempts.append({"publisher":brand,"status":"discovery","reason":"Looked for the exact model on the verified official domain(s): "+domain+"."})
        try:findings=discover("site:"+sorted(hosts)[0]+" "+brand+" "+model,"en-US" if market=="USA" else "zh-CN")
        except (OSError,SourceError,ValueError,http.client.HTTPException):findings=[]
        for value in findings:
            if isinstance(value,str) and official(value):links.append(value)
    def guard(url):
        if not official(url):raise SourceError("The product moved outside the verified manufacturer's site.")
    for u in list(dict.fromkeys(links))[:2]:
        if time.monotonic()>=deadline:break
        try:
            url,body=read_public(u,guard=guard,limit=1600000,until=deadline)
            attempts.append({"publisher":brand,"url":url,"status":"opened","reason":"Opened the issuer catalog candidate for "+model+"."})
            match=issuer_catalog_row(body,url,brand,model,market,day,start_day=start_day)
            if match:return match
        except (OSError,SourceError,ValueError,http.client.HTTPException):
            attempts.append({"publisher":brand,"url":u,"status":"unavailable"})
    return None


def verify_listing_launches(candidates,market="USA",as_of=None,attempts=None,zone=None,*,start_day=None):
    """Return (original candidate index, verified manufacturer row) pairs; share source reads."""
    if market not in ("USA","China"):return []
    zone=zone or ("America/Los_Angeles" if market=="USA" else "Asia/Shanghai")
    day=local_day(market,as_of,zone)
    by_brand={}
    other=[]
    for i,candidate in enumerate(candidates[:3]):
        item=candidate if isinstance(candidate,dict) else {"title":candidate}
        title=str(item.get("title") or "")[:450]
        if not title or ACCESSORY.search(title):continue
        brand_field=str(item.get("brand") or "")
        brands=publishers(brand_field,market) if brand_field else publishers(title,market)
        if not brands and item.get("model") and brand_field:other.append((i,item))
        for brand in brands:
            named=models(title,brand)
            if item.get("model"):
                model=str(item["model"]).strip()
                specific=models(model,brand)
                if not specific and re.fullmatch(r"(?=.*[A-Z])(?=.*\d)[A-Z0-9-]{4,26}",model) and re.search(r"(?<![\w-])"+re.escape(model)+r"(?![\w-])",title,re.I):
                    named=specific=[model]
                if specific:named=[m for m in named if model_key(m) in set(map(model_key,specific))]
            if len({model_key(m) for m in named})!=1:continue
            by_brand.setdefault(brand,[]).append((i,named[0]))
    verified=[]
    for brand,items in by_brand.items():
        scope=scope_for(market,brand,day)
        scope.update(timezone=zone,exactModels=[m for _,m in items],manufacturers=[brand],
                     **({"from":start_day,"todayOnly":start_day==day.isoformat()} if start_day else {}))
        rows,trail=lookup(scope)
        if attempts is not None:attempts.extend(trail)
        for index,model in items:
            row=next((r for r in rows if model_key(r["value"])==model_key(model) or r.get("isbn") and r["isbn"]==re.sub(r"\D","",model)),None)
            if row:verified.append((index,row))
    for index,item in other[:1]:
        trail=attempts if attempts is not None else []
        try:matched=catalog_candidate(item,market,day.isoformat(),trail,**({"start_day":start_day} if start_day else {}))
        except (ValueError,OSError,SourceError,http.client.HTTPException):matched=None
        if matched:verified.append((index,matched))
    return verified


def verify_listing_launch(title,market="USA",as_of=None,brand=None,model=None,attempts=None):
    found=verify_listing_launches([{"title":title,"brand":brand,"model":model}],market,as_of,attempts)
    return found[0][1] if found else None

"""Compare recent, attributable China shopping charts without pooling unlike rankings."""
import http.client
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
import uuid
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

from product_grounding import result
from sources import SourceError, now
import retail_scope as retail
from retail_taxonomy import AMBIGUOUS_TRADE_NAMES


CHINA = timezone(timedelta(hours=8))
POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="public-chart")
RR_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rr-chart")
FOCUSED_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="category-chart")
LOCK = threading.Lock()
OBSERVATIONS, IN_FLIGHT, FAILURES = {}, {}, {}
CACHE_DB=None
REUSE_SECONDS, RETRY_SECONDS, WAIT_SECONDS = 180, 20, 7
TREND = re.compile(r"\b(?:trend(?:ing|s)?|most popular|popular|hottest|hot products?|top|no\.?\s*1|number (?:one|1)|best[ -]?sell(?:er|ing)s?|most (?:bought|sold|purchased)|sales rank(?:ings?)?|fastest.rising)\b|#\s*1|畅销|榜首|排行|第一|热门|爆款|最火|热销|趋势|销量|"+retail.COMMERCE.pattern, re.I)
OTHER_MARKET = re.compile(r"\b(?:hong kong|taiwan|singapore|philippines|canada|australia|korea|france|germany|mexico|indonesia|vietnam|united kingdom|thailand|malaysia|brazil|netflix|youtube|spotify)\b|\b(?:in|across|on|from|for)\s+(?:the\s+)?u\.?s\.?\b|香港|台湾|新加坡|菲律宾|韩国",re.I)
EXCLUDE = re.compile(r"https?://|\b(?:ebay|amazon|usa|united states|america[n]?|japan|uk|europe|india|worldwide|globally|suppliers?|launch(?:es|ed)?|newest|tariffs?|tax|shipping|duty|export file|music|songs?|movies?|celebrities|sports news|crypto|stocks?|tiktok usa)\b|美国|日本|欧洲|全球|关税|新品|新上市|供应商|影视|歌曲|新闻|明星|股市",re.I)
SALES = re.compile(r"\bbest[ -]?sell(?:ers?|ing)\b|\b(?:units? sold|sales|most (?:bought|buy|sold|purchased)|top[ -]selling)\b|销量|畅销|热销|买得最多")
FIRST = re.compile(r"#\s*1\b|\b(?:top\s*(?:one|1)|number\s*(?:one|1)|no\.?\s*1|first place|the (?:single )?top (?:trending )?(?:product|item))\b|第一名|榜首|销量第一", re.I)
PLATFORMS = {
    "jd":("jd.com","jd","jingdong","京东"),"tmall":("tmall","天猫"),"taobao":("taobao","淘宝"),
    "suning":("suning","苏宁"),"douyin":("douyin","抖音"),"pinduoduo":("pinduoduo","拼多多"),
    "dangdang":("dangdang","当当"),"kongfz":("kongfz","kongfuzi","孔夫子"),"winxuan":("winxuan","文轩"),
    "bookschina":("bookschina","books china","中图网"),"apple":("app store","apple app store","苹果应用商店"),
    "smzdm":("smzdm","什么值得买"),"manmanbuy":("manmanbuy","慢慢买"),"zol":("zol","中关村在线"),
    "renrenquan":("renrenquan","rrquan","人人券"),"steam":("steam","蒸汽平台"),
    "alibaba":("alibaba","1688","阿里巴巴"),"rednote":("rednote","xiaohongshu","小红书"),
}
GROUPS = {
    "books":("books","book","novels","fiction","图书","书籍","小说"),
    "apps":("apps","games","app","digital products","应用","游戏","软件"),
    "home":("home","household","homeware","furniture","furnishings","furnishing","家居","家具","百货"),
    "beauty":("beauty","cosmetics","skincare","makeup","美妆","护肤"),
    "food":("food","snacks","grocery","groceries","食品","零食","生鲜"),
    "fashion":("fashion","clothing","apparel","footwear","shoes","服装","服饰","鞋"),
    "tech":("electronics","gadgets","tech","technology","数码","电子"),
    "stationery":("stationery","pens","cultural goods","文创","文具"),"appliances":("appliances","appliance","家电"),"toys":("toys","toy","玩具"),
    "sports":("sport","sports","outdoor","户外","运动"),"phones":("smartphone","smartphones","phone","phones","手机"),
    "laptops":("laptops","laptop","笔记本"),"headphones":("headphones","headsets","耳机"),
}
FAMILIES={"pool loungers":("home","outdoor"),"artificial flowers":("home",),"smartwatches":("tech",),
          "shopping baskets":("household",),"end-of-bed benches":("furniture",),"decorative signs":("home",),
          "skating equipment":("sports",)}
GENERAL_ALIASES={word for group in (*PLATFORMS.values(),*GROUPS.values()) for word in group}
MONTH_NAME = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
ABSOLUTE_DAY = (rf"(?:20\d\d[-/]\d{{1,2}}[-/]\d{{1,2}}|{MONTH_NAME}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+20\d\d|"
                rf"\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH_NAME}\.?\s+20\d\d)")
REQUEST_PERIOD = re.compile(
    rf"\b(?:(?:as of|on|from|to|through|since|for|during|in)\s+)?(?P<day>{ABSOLUTE_DAY})\b"
    rf"|\b(?P<relative>yesterday|tomorrow|(?:last|previous|this|next)\s+(?:week|month|year)|(?:last|past|previous|next)\s+\d{{1,3}}\s+(?:days?|weeks?|months?)|\d{{1,3}}\s+days?\s+ago)\b"
    rf"|\b(?:during|in|for)\s+(?P<month>{MONTH_NAME}(?:\s+20\d\d)?|20\d\d)\b"
    rf"|\b(?:last|on|next)\s+(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b"
    r"|(?P<zhday>20\d\d年\d{1,2}月\d{1,2}日)|(?P<zhrelative>昨天|昨日|明天|上周|上星期|本周|这周|上个?月|本月|去年|今年|过去\d{1,3}天|近\d{1,3}天)", re.I)


def query_period(query):
    found = list(REQUEST_PERIOD.finditer(query))
    if not found:
        return query, None
    window = {"label": " – ".join(match[0].strip() for match in found)}
    if len(found) == 1:
        hit = found[0]
        raw = hit["day"] or hit["zhday"] or ""
        cleaned = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b|[,.]", "", raw)
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
            try:
                window["day"] = datetime.strptime(cleaned, fmt).date().isoformat()
                break
            except ValueError:
                continue
    return " ".join(REQUEST_PERIOD.sub(" ", query).split()), window


def norm(text):
    return unicodedata.normalize("NFKC",str(text or "")).casefold().replace("’","'").strip()


def has(text,words):
    return any(word in text if re.search(r"[\u3400-\u9fff]",word) else
               bool(re.search(r"(?<![a-z0-9])"+re.escape(word)+r"(?![a-z0-9])",text)) for word in words)


def catalog():
    import cn_market_charts, cn_retail_charts, cn_weekly_charts, cn_taoke_charts, cn_diuji_charts
    return [(chart,module.fetch_chart) for module in (cn_diuji_charts,cn_taoke_charts,cn_retail_charts,cn_market_charts,cn_weekly_charts) for chart in module.CHARTS]


def valid_row(row,spec):
    url=row.get("chartUrl","")
    url_ok=url==spec["url"] or bool(spec.get("recordUrlPattern") and re.fullmatch(spec["recordUrlPattern"],url))
    position=row.get("rank")
    rank_ok=type(position) is int and (1<=position<=1000 and type(row.get("sourcePosition")) is int and position==row["sourcePosition"]
                                       if spec.get("usesSourceRank") else position==1)
    return (url_ok and rank_ok and
            all(row.get(k) for k in ("product","chartTitle","recordLocator","checkedAt","metric")))


def dates_physical_rank(spec):
    # These chart formats publish neither an item observation date nor a dated window.
    return bool(retail.board_markets(spec)) and spec["platform"] not in ("TaoKeYi","RenRenQuan") and not (spec["platform"]=="JD" and spec.get("boardType"))


def enable_public_cache(path,warm=True):
    """Only server-verified catalog rows enter this table. It never receives a user's question."""
    global CACHE_DB
    charts=catalog()
    specs={s["id"]:s for s,_ in charts}
    try:
        with closing(sqlite3.connect(path,timeout=.5)) as db,db:
            db.execute("CREATE TABLE IF NOT EXISTS public_chart_v1 (id TEXT PRIMARY KEY, captured REAL NOT NULL, record TEXT NOT NULL)")
            db.execute("DELETE FROM public_chart_v1 WHERE captured < ?",(time.time()-86400,))
            for key,captured,body in db.execute("SELECT id,captured,record FROM public_chart_v1"):
                if key not in specs or not 0<=time.time()-captured<=86400:
                    continue
                try:
                    row=json.loads(body)
                    if not isinstance(row,dict) or not valid_row(row,specs[key]):
                        continue
                    if specs[key]["platform"] in {"DiuJi","ShenZhouTong"} and "additionalRows" not in row:
                        continue
                    age=time.time()-datetime.fromisoformat(row["checkedAt"].replace("Z","+00:00")).timestamp()
                    if 0<=age<=86400:
                        with LOCK: OBSERVATIONS[key]=(time.monotonic()-age,{**specs[key],**row})
                except (TypeError,ValueError,OverflowError):
                    continue
        CACHE_DB=path
    except sqlite3.Error:
        return
    if warm:
        # Warm once when the installation opens. Later lookups follow actual visitor demand.
        initial=[entry for entry in charts if dates_physical_rank(entry[0]) and entry[0].get("default",True)]
        threading.Thread(target=check_charts,args=(initial,),name="chart-warmup",daemon=True).start()


def persist(row):
    if CACHE_DB is None or row.get("skipPersistentCache"):
        return
    captured=datetime.fromisoformat(row["checkedAt"].replace("Z","+00:00")).timestamp()
    try:
        with closing(sqlite3.connect(CACHE_DB,timeout=.25)) as db,db:
            db.execute("INSERT INTO public_chart_v1 VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET "
                       "captured=excluded.captured,record=excluded.record WHERE excluded.captured>=public_chart_v1.captured",
                       (row["id"],captured,json.dumps(row,ensure_ascii=False)))
    except sqlite3.Error:
        pass  # A busy cache must never discard the live publisher result.


def _existing_scope(payload, previous):
    q=norm(payload.get("query"))
    if not q or len(q)>650 or "\n" in q or payload.get("image") or payload.get("attachment") or payload.get("marketFocus") or EXCLUDE.search(q) or OTHER_MARKET.search(q):
        return None
    prior=(previous or {}).get("trendRoundup") or {}
    named=[key for key,aliases in PLATFORMS.items() if has(q,aliases)]
    groups=[key for key,aliases in GROUPS.items() if has(q,aliases)]
    if not TREND.search(q) and not prior:
        return None
    narrowed=[]
    for spec,_ in catalog():
        aliases=[norm(a) for a in (spec["category"],*spec.get("aliases",())) if norm(a) not in GENERAL_ALIASES]
        if has(q,aliases):
            narrowed.append(spec["id"])
    follow=bool(prior and (named or groups or narrowed) and re.match(r"^(what about|how about|and\b|only\b|show|try|那|换|只看|仅|看看)",q))
    if not TREND.search(q) and not follow:
        return None
    # Geographic defaults apply to retail discovery, not arbitrary current-events questions.
    if not (named or has(q,("china","chinese","中国","国内")) or prior or
            re.search(r"what(?:'s|s| is| products? (?:is|are)) trending|trending (?:products?|items?)|^(?:trends?|trending|热门商品|什么最火)[?？!. ]*$",q)):
        return None
    if has(q,("history","how to","forecast","definition","how do","calculate","增长率怎么算")):
        return None
    only_tech=set(groups).issubset({"phones","laptops","headphones"})
    target=re.search(r"^(?:is|was|has)\s+(.+?)\s+(?:really\s+)?(?:the\s+)?(?:#\s*1|top\s*1|number (?:1|one)|no\.?\s*1|currently trending|trending|popular)\b",q)
    if not target:
        target=re.search(r"^(.{2,100}?)\s+(?:is|was)\s+(?:the\s+)?(?:#\s*1|top\s*1|number (?:1|one)|no\.?\s*1|trending)\b",q)
    candidate=target[1].strip() if target else None
    if candidate and re.match(r"^(?:what|which|who|how|where)\b",candidate):
        candidate=None
    if groups and only_tech and len(groups)==1 and not named and not SALES.search(q) and not prior and not candidate:
        return None  # The dedicated ZOL lookup handles a specifically requested device category.
    if not named and not groups and not (prior or has(q,("product","products","item","items","china","chinese","trending","中国","商品","产品","热门","国内","爆款"))):
        return None
    return {"platforms":named or (prior.get("scope",{}).get("platforms",[]) if follow and not named else []),
            "categories":groups or (prior.get("scope",{}).get("categories",[]) if follow and not groups else []),
            "chartIds":narrowed or (prior.get("scope",{}).get("chartIds",[]) if follow and not (groups or narrowed) else []),
            "salesOnly":bool(SALES.search(q)) or bool(follow and prior.get("scope",{}).get("salesOnly")),
            "reviewOnly":bool(re.search(r"\breview(?:s|ed)?\b|好评",q)),"repeatOnly":bool(re.search(r"\brepeat purchase|\brepurchase|复购",q)),
            "physicalOnly":bool(re.search(r"\b(?:import|importing|physical|ship)\b|实物|进口",q)),
            "candidate":candidate,"risingOnly":bool(has(q,("fastest rising","fastest-rising","上升最快"))),
            "differentWindow":bool(re.search(r"\b(?:last (?:year|month|week)|yesterday|in 20\d\d|this (?:year|month|week))\b|去年|上月|昨天|上周|本周|本月",q))}


def _scope_without_period(payload, previous):
    q=norm(payload.get("query"))
    if has(q,("china","chinese","taobao","tmall","jd","中国","淘宝","天猫","京东")):
        q=re.sub(r"\b(?:to|into) (?:the )?(?:u\.?s\.?a?\.?|united states)\b","",q)
    if retail.unsupported_area(q):
        return None
    if not q or len(q)>650 or "\n" in q or payload.get("image") or payload.get("attachment") or payload.get("marketFocus") or EXCLUDE.search(q) or OTHER_MARKET.search(q):
        return None
    legacy=_existing_scope({**payload,"query":q},previous)
    prior=((previous or {}).get("trendRoundup") or {}).get("scope") or {}
    if any(has(q,aliases) for name,aliases in PLATFORMS.items() if name not in retail.MARKETS) or (
        not TREND.search(q) and not prior.get("retailScope") and any(p not in retail.MARKETS for p in prior.get("platforms",[]))
    ):
        return legacy
    if has(q,("how to","forecast","definition","how do","how much","why","history","calculate","增长率怎么算")):
        return None
    if TREND.search(q) and not (legacy or prior or has(q,("china","chinese","中国","国内",*retail.MARKETS)) or re.search(r"trend|畅销|热门|爆款|热销",q)):
        return None
    scope=retail.parse(q,prior,bool(TREND.search(q)),bool(legacy and legacy.get("candidate")),catalog())
    if scope is None:
        return None
    return {**(legacy or {}), **scope,
            "positions":[int(n) for n in re.findall(r"(?:#|\bno\.?\s*)\s*(\d{1,3})\b",q)],
            "salesOnly":bool(SALES.search(q) or retail.COMMERCE.search(q) and re.search(r"shel(?:f|ves)|selling|sellers?|sales|buying|卖|抢购", q)) or bool(not TREND.search(q) and prior.get("salesOnly")),
            "reviewOnly":bool(re.search(r"\breview(?:s|ed)?\b|好评",q)),"repeatOnly":bool(re.search(r"\brepeat purchase|\brepurchase|复购",q))}


def scoped(payload, previous):
    query, window = query_period(norm(payload.get("query")))
    prior = ((previous or {}).get("trendRoundup") or {}).get("scope") or {}
    if window and prior and re.fullmatch(r"(?:what|how) about[?!. ]*|and[?!. ]*|那[呢？? ]*|[?!. ]*", query):
        scope = dict(prior)
    else:
        scope = _scope_without_period({**payload, "query": query}, previous)
    if window and scope is not None:
        scope = {**scope, "requestedWindow": window, "differentWindow": window.get("day") != cn_date(now()).isoformat()}
    return scope


def physical_charts(scope):
    import cn_retail_charts,cn_taoke_charts,cn_diuji_charts
    wanted={retail.MARKETS[k] for k in scope["platforms"] if k in retail.MARKETS}
    boards=[entry for entry in catalog() if dates_physical_rank(entry[0]) and retail.board_markets(entry[0]) & wanted]
    if scope.get("differentWindow"):
        return []
    def metric(spec):
        kind=spec["metricType"]
        return not ((scope.get("reviewOnly") and kind!="reviews") or (scope.get("repeatOnly") and kind!="repeat purchases") or
                    (scope.get("salesOnly") and kind!="sales") or (scope.get("risingOnly") and kind!="rising"))
    boards=[entry for entry in boards if metric(entry[0])]
    labels=scope["categories"]
    if not labels:
        return [entry for entry in boards if entry[0].get("default",True)]
    selected={}
    def add(entry,label):
        spec,fetch=entry
        if spec["id"] not in selected:
            selected[spec["id"]]=({**spec,"_forLabels":[]},fetch)
        selected[spec["id"]][0]["_forLabels"].append(label)
    for label in labels:
        matching=[entry for entry in boards if retail.exact_board(entry[0],label)]
        for entry in matching:
            add(entry,label)
        # A named department chart can be undated or unavailable. Also search
        # the other eligible boards for actual products in the requested family.
        direct={spec["id"] for spec,_ in matching}
        eligible=[entry for entry in boards if entry[0]["id"] not in direct]
        terms=retail.terms_for(label)
        for module in (cn_diuji_charts,cn_taoke_charts,cn_retail_charts):
            for entry in module.catalog_for_terms(terms,eligible):
                add(entry,label)
    return list(selected.values())


def chart_matches(spec,scope):
    if scope.get("differentWindow") or (scope.get("risingOnly") and spec["metricType"]!="rising"):
        return False
    if scope.get("chartIds") and spec["id"] not in scope["chartIds"]:
        return False
    if scope.get("reviewOnly") and spec["metricType"]!="reviews" or scope.get("repeatOnly") and spec["metricType"]!="repeat purchases":
        return False
    if scope.get("physicalOnly") and spec.get("digital"):
        return False
    platform=norm(" ".join([spec["platform"],*spec.get("merchantPlatforms",())]))
    affiliates=spec["platform"]=="RenRenQuan" and any(p in ("tmall","taobao") for p in scope["platforms"])
    if scope["platforms"] and not affiliates and not any(has(platform,PLATFORMS[p]) for p in scope["platforms"]):
        return False
    if scope["salesOnly"] and spec["metricType"]!="sales":
        return False
    if scope["categories"]:
        labels=norm(" ".join([spec["category"],*spec.get("aliases",()),*FAMILIES.get(spec["category"],())]))
        return any(has(labels,GROUPS[k]) for k in scope["categories"])
    return bool(spec.get("default",True) or scope["platforms"] or scope.get("chartIds"))


def observe(spec,fetch):
    try:
        row=fetch(spec)
        if not valid_row(row,spec):
            raise ValueError("Incomplete product rank")
        row={**spec,**row}
        row.pop("_readBatch",None)
        row.pop("_forLabels",None)
        started=row.pop("_readStartedAt",None)
        check_age=0
        if started:
            check_age=max(0,(datetime.fromisoformat(started.replace("Z","+00:00"))-
                             datetime.fromisoformat(row["checkedAt"].replace("Z","+00:00"))).total_seconds())
            if check_age>0:
                row["cached"]=True
        with LOCK:
            OBSERVATIONS[spec["id"]]=(time.monotonic()-check_age,row)
            FAILURES.pop(spec["id"],None)
        persist(row)
        return row
    except (SourceError, ValueError, OSError, http.client.HTTPException, KeyError, TypeError, AttributeError):
        with LOCK:
            FAILURES[spec["id"]]=time.monotonic()
        return None


def read_board_group(group, batch,started):
    # A publisher can expose dozens of category selectors in one document.
    # One worker reads that URL while other workers reach different publishers.
    for spec,fetch,job in group:
        try:
            job.set_result(observe({**spec,"_readBatch":batch,"_readStartedAt":started},fetch))
        except Exception as exc:
            logging.getLogger(__name__).warning("Chart %s failed during capture (%s)",spec["id"],type(exc).__name__)
            with LOCK:
                FAILURES[spec["id"]]=time.monotonic()
            job.set_result(None)


def check_charts(charts,force=False,marketplaces=()):
    jobs,records={},{}
    started=now()
    batch=("live-" if force else "reuse-")+cn_date(started).isoformat()+"-"+uuid.uuid4().hex
    offline=os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes")
    by_platform={}
    for spec,fetch in charts:
        by_platform.setdefault(spec["platform"],[]).append((spec,fetch))
    # Give each platform a slot before spending additional slots on its other categories.
    ordered=[batch[i] for i in range(max(map(len,by_platform.values()),default=0)) for batch in by_platform.values() if i<len(batch)]
    with LOCK:
        start=time.monotonic()
        # Keyword lookups operate on public products but have user-chosen keys.
        # Bound their completed entries and avoid persisting query-derived state.
        if len(IN_FLIGHT)>320 or len(OBSERVATIONS)>320 or len(FAILURES)>320:
            for key in list(IN_FLIGHT):
                if IN_FLIGHT[key].done():
                    del IN_FLIGHT[key]
            for key,(_,row) in list(OBSERVATIONS.items()):
                if row.get("skipPersistentCache"):
                    del OBSERVATIONS[key]
            FAILURES.clear()
        groups={}
        for spec,fetch in ordered:
            key=spec["id"]
            saved=OBSERVATIONS.get(key)
            if not force and saved and start-saved[0]<REUSE_SECONDS and cn_date(saved[1]["checkedAt"])==cn_date(now()):
                records[key]={**saved[1],"cached":True}
                continue
            if offline or (not force and start-FAILURES.get(key,float("-inf"))<RETRY_SECONDS):
                continue
            job=IN_FLIGHT.get(key)
            if job is None or job.done():
                job=Future()
                groups.setdefault(spec["url"],[]).append((spec,fetch,job))
                IN_FLIGHT[key]=job
            jobs[key]=job
        for group in groups.values():
            first=group[0][0]
            pool=RR_POOL if first["platform"]=="RenRenQuan" else FOCUSED_POOL if first.get("_forLabels") else POOL
            pool.submit(read_board_group,group,batch,started)
    if jobs:
        active=[r for r in records.values() if today_proof(r,cn_date(now()))]
        enough=(set(marketplaces).issubset({retail.market_of(r) for r in active}) if marketplaces else len({r["platform"] for r in active})>=2)
        complete,_=wait(jobs.values(),timeout=0 if not force and enough else WAIT_SECONDS)
        for key,job in jobs.items():
            if job in complete:
                row=job.result()
                if row:
                    records[key]=row
    unavailable=[]
    with LOCK:
        for spec,_ in charts:
            key=spec["id"]
            if key in records:
                continue
            saved=OBSERVATIONS.get(key)
            if saved and time.monotonic()-saved[0]<86400:
                records[key]={**saved[1],"cached":True,"liveUnavailable":True}
            unavailable.append({"id":key,"platform":spec["platform"],"category":spec["category"],"url":spec["url"],"marketplaces":sorted(retail.board_markets(spec))})
    return [records[s["id"]] for s,_ in charts if s["id"] in records],unavailable


def cn_date(value):
    try:
        if len(value)==10:
            return date.fromisoformat(value)
        parsed=datetime.fromisoformat(value.replace("Z","+00:00"))
        return parsed.astimezone(CHINA).date() if parsed.tzinfo else None
    except (TypeError,ValueError,AttributeError):
        return None


def date_status(row,today):
    # A rolling label without an independently anchored publication date is still undated.
    start=cn_date(row.get("periodStart"))
    end=cn_date(row.get("periodEnd") or row.get("observationDate"))
    if end and start and end<start:
        return "conflicting"
    if (start and start>today) or (end and end>today):
        return "future"
    if row.get("liveUnavailable"):
        return "previous"
    if end is None:
        return "rolling" if row.get("rollingHours") and row.get("period") else "undated"
    age=(today-end).days
    return "today" if age==0 else "recent" if age<=7 else "historical"


def today_proof(row,day):
    """A capture timestamp or an undated rolling label cannot date a publisher's numbers."""
    if date_status(row,day)!="today" or cn_date(row.get("checkedAt"))!=day:
        return None
    if row.get("platform")=="DiuJi" and any(cn_date(row.get(key))!=day for key in ("chartUpdatedAt","rowUpdatedAt")):
        return None
    # A publisher observation reporting a window ending later than that observation
    # cannot make yesterday's item current. A row locator alone is not a date locator.
    for field in ("observationDate", "periodStart", "periodEnd", "publicationDate"):
        value = row.get(field)
        if value and (cn_date(value) is None or cn_date(value) > day):
            return None
    if row.get("periodEnd") and row.get("observationDate") and cn_date(row["observationDate"]) < cn_date(row["periodEnd"]):
        return None
    basis = "publisher measurement period end" if row.get("periodEnd") else "publisher chart observation"
    locator = row.get("dateLocator")
    if not locator:
        return None
    return {"day":day.isoformat(),"basis":basis,"locator":locator}


def chart_items(records,charts):
    specs={spec["id"]:spec for spec,_ in charts}
    for saved in records:
        base={k:v for k,v in saved.items() if k!="additionalRows"}
        key=base["id"]
        yield key,base
        for extra in saved.get("additionalRows",()):
            spec=specs[key]
            if not isinstance(extra,dict) or not valid_row(extra,spec):
                continue
            row={**spec,**extra,"id":f"{key}--position-{extra['rank']}","cached":bool(base.get("cached")),
                 "liveUnavailable":bool(base.get("liveUnavailable"))}
            row.pop("_forLabels",None)
            yield key,row


def shortlist(rows):
    # Round-robin across source departments and merchants before filling a
    # department with more distinct products. Preserve the publisher's rank.
    groups={}
    for row in rows:
        group=(row.get("department") or row["category"],row["marketplace"])
        groups.setdefault(group,[]).append(row)
    unique={}
    kept=[]
    for index in range(max(map(len,groups.values()),default=0)):
        for group in groups.values():
            if index>=len(group):continue
            row=group[index]
            identity=(row["marketplace"],norm(row["product"]))
            if identity in unique:
                first=unique[identity]
                if (first["platform"]!=row["platform"] and row["chartUrl"]!=first["chartUrl"]):
                    first.setdefault("otherObservations",[]).append(row)
                continue
            if len(kept)>=40:continue
            kept.append(row)
            unique[identity]=row
    return kept


def analyze(payload,previous=None,*,saved_scope=None):
    scope=saved_scope if saved_scope is not None else scoped(payload,previous)
    if scope is None:
        return None
    query=payload.get("query","")
    prev_scope=((previous or {}).get("trendRoundup") or {}).get("scope") or {}
    expanded=bool(re.search(r"\b(?:list|shortlist|several|multiple|more|different products|across categories)\b|多个|清单|列表",norm(query)))
    multiple_ranks = any(position > 1 for position in scope.get("positions", []))
    scope={**scope,"firstOnly":not multiple_ranks and bool(scope.get("firstOnly") or FIRST.search(norm(query)) or
                                   (not TREND.search(norm(query)) and not expanded and prev_scope.get("firstOnly")))}
    zh=bool(re.search(r"[\u3400-\u9fff]",query)) and not re.search(r"\b(?:what|which|is the|in china|trending|give me)\b",query,re.I)
    # Rechecking a broad report saved before physical-product discovery uses today's default markets.
    if saved_scope is not None and not scope.get("retailScope") and not scope.get("platforms") and not scope.get("categories"):
        scope={**scope,"retailScope":True,"physicalOnly":True,"platforms":list(retail.MARKETS),"categories":[]}
    physical=scope.get("retailScope")
    window = scope.get("requestedWindow") or {}
    if window:
        # An explicit day that was current when the chat was saved stays that day on a later recheck.
        scope["differentWindow"] = window.get("day") != cn_date(now()).isoformat()
    if scope.get("differentWindow") and (window or saved_scope is not None):
        stamp = now()
        label = window.get("label") or ("指定时段" if zh else "the requested period")
        outlets = ", ".join(retail.MARKETS.get(p, p) for p in scope.get("platforms", [])) or ("中国" if zh else "China")
        categories = " / ".join(scope.get("categories", []))
        subject = " · ".join(part for part in (outlets, categories, scope.get("candidate"), label) if part)
        summary = (f"{subject}。目前没有已核实的该时段原始榜单。需要含统计日期、商品和名次的历史榜单或授权导出。" if zh else
                   f"{subject}. No verified chart for that period is available from this lookup. A publisher archive or authorized export covering that period, product and rank would establish the result.")
        report = result(payload, "指定时段的商品排名" if zh else "Product ranking for the requested period", summary, [], stamp, summary)
        report["trendRoundup"] = {"date": cn_date(stamp).isoformat(), "policyVersion": "publisher-today-v1",
                                  "scope": scope, "summary": summary, "requestedWindow": window, "records": [], "unavailable": [],
                                  "excludedRecords": 0, "chartsChecked": 0}
        return report
    charts=physical_charts(scope) if physical else [entry for entry in catalog() if chart_matches(entry[0],scope)]
    requested_markets=[retail.MARKETS[p] for p in scope["platforms"]] if physical else []
    records,unavailable=check_charts(charts,bool(payload.get("_freshSources")),requested_markets)
    merchants=[p for p in scope["platforms"] if p in ("tmall","taobao")]
    if physical:
        wanted={retail.MARKETS[p] for p in scope["platforms"]}
        requested_labels={spec["id"]:spec.get("_forLabels",[]) for spec,_ in charts}
        unique={}
        for key_id,row in chart_items(records,charts):
            marketplace=retail.market_of(row)
            if marketplace not in wanted or row.get("digital") or retail.excluded_row(row,scope.get("excludedCategories",())):
                continue
            if (row.get("itemType") or {}).get("matchedText") in AMBIGUOUS_TRADE_NAMES:
                row={k:v for k,v in row.items() if k!="itemType"}
            key=(marketplace,row["chartUrl"],row["recordLocator"],row.get("signalValue"),row["rank"],row["checkedAt"])
            if key not in unique:
                unique[key]={**row,"marketplace":marketplace,"department":retail.department_label(row),"matchesCategories":[]}
            for label in requested_labels[key_id]:
                if label not in unique[key]["matchesCategories"]:
                    unique[key]["matchesCategories"].append(label)
        records=list(unique.values())
    elif merchants and "renrenquan" not in scope["platforms"]:
        records=[r for r in records if r["platform"]!="RenRenQuan" or any(has(norm(r.get("retailer")),PLATFORMS[p]) for p in merchants)]
    stamp=now()
    today=cn_date(stamp)
    if scope.get("candidate"):
        key=re.sub(r"[\W_]","",scope["candidate"])
        records=[r for r in records if key and key==re.sub(r"[\W_]","",norm(r["product"]))]
    top = re.search(r"\btop[\s-]+(\d{1,2})(?!\d)\b", norm(query))
    limit = int(top[1]) if top and 1 <= int(top[1]) <= 40 else None
    if saved_scope is not None and not limit:
        limit = scope.get("topCount")
    if limit:
        scope["topCount"] = limit
    accepted=[]
    for row in records:
        proof=today_proof(row,today)
        if (proof and (not scope["firstOnly"] or row["rank"]==1) and (not limit or row["rank"] <= limit)
                and (not scope.get("positions") or row["rank"] in scope["positions"])):
            accepted.append({**row,"timing":"today","dateProof":proof})
    excluded=len(records)-len(accepted)
    records=accepted
    def priority(r):
        end=cn_date(r.get("periodEnd") or r.get("observationDate"))
        # Quantified recent retail activity goes first; each row keeps its own metric and scope.
        group=0 if r.get("signal") and r["timing"] in ("today","rolling") else {"today":1,"recent":2,"rolling":3,"undated":4}.get(r["timing"],5)
        return (group,-end.toordinal() if end else 0)
    ordered=sorted(records,key=priority)
    if physical:
        ordered=shortlist(ordered)
    if limit and limit > 1:
        ordered = ordered[:limit]
    dated=[r for r in ordered if r["timing"] in ("today","recent")]
    title=("中国实物商品趋势" if zh else "Physical products trending in China") if physical else ("中国商品趋势" if zh else "Products trending in China")
    summary=(f"中国市场 · {today.isoformat()}。各榜单分别衡量其平台和品类。" if zh else
             f"China · {today.isoformat()} (China time). Each rank applies to its own platform and category.")
    if physical:
        countries="、".join(retail.MARKETS[p] for p in scope["platforms"]) if zh else ", ".join(retail.MARKETS[p] for p in scope["platforms"])
        category=" / ".join(scope["categories"])
        heading=category or ("跨品类实物商品" if zh else "Physical products across categories")
        summary=f"{heading} · {countries} · {today.isoformat()} (China time). "
        if scope.get("excludedCategories"):
            summary+=("已排除：" if zh else "Excluded categories: ")+", ".join(scope["excludedCategories"])+". "
        active=[r for r in ordered if r["timing"] in ("today","recent","rolling")]
        if active:
            summary+=("以下商品均有来源方今日的榜单记录。各名次仅限所列榜单。" if zh else "Each product below has a publisher observation dated today. Each rank applies to the named chart and its original category.")
        else:
            summary+=("有待核实。当前未能核实该范围内有日期的榜单或销量。请提供该品类有日期的榜单链接、截图或授权导出文件。" if zh else
                      "Pending verification. I found no qualifying publisher record dated today for this selection. A chart or authorized export showing today's date, product and rank would settle it.")
        if scope.get("candidate") or scope.get("firstOnly"):
            summary+=(" 全国第一名仍待核实。" if zh else " A nationwide No. 1 remains unverified.")
    elif dated:
        summary+=(" 以下按有日期的榜单列出，不能合并成全国第一。" if zh else " These are the latest dated signals I could verify. An overall No. 1 across China remains unverified.")
        if not any(r["timing"]=="today" for r in dated):
            summary+=(" 今天的新榜尚待核实。" if zh else " I found no chart update dated today for this scope.")
    elif any(r["timing"]=="rolling" for r in ordered):
        summary+=(" 以下商品来自平台的滚动榜单。全中国今日第一名有待核实。" if zh else
                  " These products lead the publishers’ rolling charts. Today's nationwide No. 1 remains pending verification.")
    else:
        summary+=(" 目前没有可核实的近期统计日期。今日趋势有待核实。" if zh else
                  " Pending verification. I couldn’t establish a current product leader from a dated chart in this scope.")
    if scope.get("candidate") and not dated:
        summary+=(f' 无法核实“{scope["candidate"]}”的当前排名。' if zh else f' I found no dated rank establishing “{scope["candidate"]}” as the leader.')
    sections,sources,lines=[],[],[]
    for r in ordered:
        timing=r["timing"]
        period=r.get("period") or ("未公布" if zh else "unpublished")
        placement=f'#{r["rank"]} · {r["metric"]}'
        channel=r.get("marketplace") or r["platform"]
        basis=f'{channel} · {r["category"]} · {placement}.'
        if channel!=r["platform"]:
            basis+=f' Published by {r["platform"]}.'
        note={"today":"Publisher dated this chart today","recent":"Most recent dated observation","undated":"Measurement date unverified","rolling":"Publisher gives a rolling window; exact cutoff unpublished",
              "previous":"Refresh unavailable; previous capture","historical":"Historical chart","future":"Future-dated chart","conflicting":"Conflicting dates"}[timing]
        row={"label":placement,"value":r["product"],"status":"sourced","source":r["chartUrl"],"recordUrl":r["chartUrl"],
             "recordLocator":r["recordLocator"],"checkedAt":r["checkedAt"],"country":"China","channel":channel,
             "variant":r["product"],"unit":"chart rank","period":r.get("period"),"periodStart":r.get("periodStart"),
             "periodEnd":r.get("periodEnd"),"observationDate":r.get("observationDate"),"publicationDate":r.get("publicationDate"),"conditions":basis+" "+str(r.get("detail") or ""),
             "excerpt":r.get("excerpt") or r["recordLocator"],"chartTiming":timing,"platform":r["platform"],"cached":bool(r.get("cached"))}
        if r.get("signal"):
            row["conditions"]+=" "+r["signal"]
        dated_on=r.get("periodEnd") or r.get("observationDate")
        detail=f'{basis} {note}'+(f' ({dated_on})' if dated_on else '')+f'. Window: {period}.'
        if r.get("signal"):
            detail+=" "+r["signal"]+"."
        if r.get("detail"):
            detail+=" "+r["detail"]
        r["displayDetail"]=detail
        items=[row]
        if r.get("displayPrice") and r.get("priceLocator"):
            items.append({**row,"label":"Displayed consumer offer","value":r["displayPrice"],"unit":"displayed offer","currency":None,
                          "recordLocator":r["priceLocator"],"excerpt":r["priceLocator"],
                          "conditions":r["offerCondition"]+". "+r["priceTerms"]})
        if r.get("shop") and r["platform"]=="DiuJi":
            items.append({**row,"label":"Published shop name","value":r["shop"],"unit":"shop name",
                          "recordLocator":r["recordLocator"].split(".n (")[0]+".shop","conditions":"Shop name shown by DiuJi. Legal entity and manufacturer identity pending verification."})
        for alt in r.get("otherObservations",()):
            alt_source=alt["chartUrl"]
            items.append({**row,"label":"Other publisher observation","value":alt["rank"],"platform":alt["platform"],
                          "unit":"chart rank","source":alt_source,"recordUrl":alt_source,"recordLocator":alt["recordLocator"],
                          "checkedAt":alt["checkedAt"],"period":alt.get("period"),"periodStart":alt.get("periodStart"),
                          "periodEnd":alt.get("periodEnd"),"observationDate":alt.get("observationDate"),"variant":alt["product"],
                          "publicationDate":alt.get("publicationDate"),"excerpt":alt["recordLocator"],
                          "conditions":f"{alt['platform']} · {alt['category']} · {alt['metric']}. {alt.get('signal') or ''} See each chart's period and coverage."})
            sources.append({"title":alt["chartTitle"],"url":alt_source,"evidenceRole":"record","publisher":alt["platform"],"checkedAt":alt["checkedAt"],"chartRecord":True})
        if r.get("signalLocator") and r.get("signalValue") is not None:
            items.append({**row,"label":r["signal"],"value":r["signalValue"],"unit":r["signalUnit"],
                          "recordLocator":r["signalLocator"],"excerpt":r["signalLocator"]})
        if r.get("dateLocator") and r.get("chartUpdatedAt"):
            items.append({**row,"label":"Publisher chart update","value":r["chartUpdatedAt"],"unit":"publisher timestamp",
                          "recordLocator":r["dateLocator"],"excerpt":r["dateLocator"],"conditions":"Timestamp attached to the publisher’s chart or snapshot. See the separate reporting window for the metric."})
        sections.append({"title":r["platform"]+" · "+r["category"],"items":items})
        sources.append({"title":r["chartTitle"],"url":r["chartUrl"],"evidenceRole":"record","publisher":r["platform"],
                        "checkedAt":r["checkedAt"],"text":row["excerpt"],"chartRecord":True})
        if r.get("productUrl") and r["productUrl"]!=r["chartUrl"]:
            if r.get("dealDateLocator") and r.get("dealDateCheckedAt") and r.get("dealPublishedAt"):
                items.append({"label":"Deal publication time","value":r["dealPublishedAt"],"source":r["productUrl"],
                              "recordUrl":r["productUrl"],"recordLocator":r["dealDateLocator"],"checkedAt":r["dealDateCheckedAt"],
                              "publicationDate":r["dealPublishedAt"],"country":"China","variant":r["product"],"status":"sourced",
                              "unit":"publisher timestamp","conditions":"Publication time of the linked deal. The chart cutoff is separate."})
                sources.append({"title":r["product"],"url":r["productUrl"],"evidenceRole":"record","checkedAt":r["dealDateCheckedAt"]})
            else:
                sources.append({"title":r["product"],"url":r["productUrl"],"evidenceRole":"guidance"})
        if timing in ("today","recent","rolling"):
            lines.append(f'**{r["product"]}** — {detail}')
        elif scope["platforms"] or scope["categories"] or scope.get("chartIds"):
            lines.append(f'{note} — {r["product"]}. {detail}')
    if not physical and (not charts or (not records and unavailable)):
        summary+=(" 可提供有日期的榜单链接或导出文件。" if zh else " Share a dated marketplace chart or an authorized export to check that scope.")
    if any(r["timing"] not in ("today","recent","rolling") for r in ordered):
        lines.append(("其他榜单的日期和记录见证据详情。" if zh else "Other chart observations and their date limitations are available under supporting charts."))
    report=result(payload,title,"\n\n".join([summary,*lines]),sections,stamp,
                  "Verify dated sales for the same category and market before placing an order.")
    report["sources"]=sources
    report["trendRoundup"]={"date":today.isoformat(),"policyVersion":"publisher-today-v1","excludedRecords":excluded,"scope":scope,"summary":summary,"records":ordered,"unavailable":unavailable,
                           "chartsChecked":len(charts)}
    if physical:
        complete={r["marketplace"] for r in ordered if r["timing"] in ("today","recent","rolling")}
        missing=[retail.MARKETS[p] for p in scope["platforms"] if retail.MARKETS[p] not in complete]
        if missing:
            report["trendRoundup"]["coverageNote"]=("待核实市场：" if zh else "Pending verification for ")+", ".join(missing)+(
                "。请提供该品类有今日日期的销量或榜单记录。" if zh else ". No matching publisher record qualified for today.")
            report["answer"]+="\n\n"+report["trendRoundup"]["coverageNote"]
        missing_labels=[c for c in scope["categories"] if not any(c in r["matchesCategories"] for r in ordered if r["timing"] in ("today","recent","rolling"))]
        if len(scope["categories"])>1 and missing_labels:
            note=("待核实品类：" if zh else "Categories pending verification: ")+", ".join(missing_labels)+"."
            report["trendRoundup"]["coverageNote"]=(report["trendRoundup"].get("coverageNote","")+" "+note).strip()
            report["answer"]+="\n\n"+note
        report["trendRoundup"]["searchedCategories"]=sorted({s["category"] for s,_ in charts})
        report["decision"]["next"]="Check the exact SKU, destination import requirements and a supplier quote before ordering."
    return report

"""Read the first model in a named ZOL/ZDC China consumer-technology chart."""
import os
import re
import threading
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from product_grounding import result
from sources import SourceError, now, public


BASE = "https://top.zol.com.cn/compositor/"
METHOD = "https://zdc.zol.com.cn/help/"
# English category, publisher category, directory ID, name of the popularity chart.
CATEGORIES = {
    "smartphone": ("手机", "57", "cell_phone", r"\b(?:(?:smart|cell|mobile)[ -]?)?phones?\b|智能手机|手机"),
    "laptop": ("笔记本电脑", "16", "notebook", r"\blaptops?\b|\bnotebooks?(?: computers?)?\b|笔记本(?:电脑)?"),
    "headphone": ("耳机", "223", "microphone", r"\b(?:headphones?|headsets?|earphones?)\b|耳机"),
}
LOCATION = re.compile(r"\b(?:china|chinese|prc)\b|中国|国内", re.I)
RANK = re.compile(r"(?:#\s*1\b|\bno\.?\s*1\b|\bnumber\s*(?:one|1)\b)|\b(?:top|trend(?:ing)?|hottest|popular|fastest[- ]rising|best[- ]sell(?:ing|er)|most[- ]sold)\b|榜首|排行|排名|第[一1]|热门|热度|最火|爆款|热销|趋势|人气|销量|最受欢迎", re.I)
RESTRICTED = re.compile(r"\b(?:sales|units sold|sold|purchases?|best[- ]sell(?:er|ing)|selling|transactions?|revenues?|nationwide|across all|every category|all categor(?:y|ies)|market share|brands?|newest|launch(?:ed|es)?|released|amazon|ebay|jd(?:\.com)?|taobao|tmall|alibaba|1688|douyin|tiktok|pinduoduo|xiaohongshu|baidu|weibo|google|globally|worldwide|yesterday|this week|this month|this year|last|past|weekly|monthly|quarter|today.s sales)\b|销量|销售|成交|交易额|全品类|全国|全网|品牌|新品|最新上市|京东|淘宝|天猫|抖音|拼多多|小红书|百度|微博|本周|本月|今年|上周|昨天|过去|近\d+天", re.I)
GENERIC_WORDS = set("a an the is are whats what which give show tell find name identify can could you please me us i want to know currently current right now today of for from in on china chinese prc and s as at by rank ranked ranking ranks first number one no 1 top most fastest rising hottest hot popularity popular trend trends trending product products items item model models consumer technology tech market markets this that it fastest leading latest get best there with about how thanks among buyers consumers import importing mainland domestic".split())
GENERIC_ZH = re.compile(r"中国产品|国内|中国|现在|目前|当前|今天|今日|请问|请|告诉我|给我|看看|查一下|查找|最受欢迎|受欢迎|最热门|热门|热度|排名|排行|第一名|第一|第1名|第1|榜首|趋势|爆款|最火|上升最快|人气|的|是|什么|哪一款|哪款|哪个|产品|商品|型号|消费电子|市场|那么|那|呢|吗|消费者|买家|进口")
FOLLOWUP = re.compile(r"^\s*(?:what about|how about|and|show me|what if|那|那么|看看|换成|换到|如果)", re.I)
OUTSIDE = re.compile(r"\b(?:tariffs?|dut(?:y|ies)|laws?|tax(?:es)?|vat|shipping|landed cost|companies|suppliers?|manufacturers?|cities|songs?|movies?|celebrities|inflation|athletes?|countries|news|sports?|e[ -]?bay)\b|关税|供应商|城市|歌曲|电影|明星|新闻|易贝|亿贝",re.I)
RANKED_ITEM = re.compile(r"\b(?:number\s*(?:1|one)|top|no\.?\s*1|product[s]?|items?|models?|phones?|smartphones?|laptops?|notebooks?|headphones?|headsets?|earphones?)\b|#\s*1|商品|产品|型号|第[一1]|榜首|手机|耳机|笔记本",re.I)
MAX_STALE = 24 * 60 * 60
CACHE = {}
CACHE_LOCK = threading.Lock()


def normalized(query):
    return unicodedata.normalize("NFKC", str(query or "")).casefold().replace("’", "'").strip()


def categories_in(query):
    return [key for key, values in CATEGORIES.items() if re.search(values[3], query, re.I)]


def matches(query, previous=None):
    query = normalized(query)
    if not query or "://" in query or len(query) > 650 or re.search(r"\b(?:[a-z0-9-]+\.)+[a-z]{2,}(?:/|\b)",query):
        return False
    if OUTSIDE.search(query):
        return False
    if LOCATION.search(query) and RANK.search(query) and RANKED_ITEM.search(query):
        # A product's own demand analysis uses the regular research pipeline.
        return bool(re.search(r"#\s*1|no\.?\s*1|number\s*(?:one|1)|\b(?:top|hottest|fastest|most|best|trending|popular)\b|榜首|第[一1]|排行|最火|最热|爆款|热销|最受欢迎",query))
    return bool(isinstance(previous, dict) and (previous.get("chinaTrend") or previous.get("pendingChart")) and (FOLLOWUP.search(query) or categories_in(query)) and len(query) < 100 and
                (RANK.search(query) or FOLLOWUP.search(query) or any(re.fullmatch(CATEGORIES[c][3]+r"[?？!。.]?",query) for c in categories_in(query))))


def requested_category(query, previous):
    if RESTRICTED.search(query) or re.search(r"\b(?:case|cover|accessor(?:y|ies)|android|apple|wireless|gaming|cheap|budget|under|over|earbuds?)\b|手机壳|配件|游戏本|蓝牙|无线|元以下",query):
        return None
    keys = categories_in(query)
    if len(keys) > 1:
        return None
    remaining = query
    for key in keys:
        remaining = re.sub(CATEGORIES[key][3]," ",remaining)
    remaining = GENERIC_ZH.sub("",remaining)
    if any(word not in GENERIC_WORDS for word in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", remaining)):
        return None
    old = (previous.get("chinaTrend") or previous.get("pendingChart") or {}) if isinstance(previous, dict) else {}
    return keys[0] if keys else old.get("category") if not LOCATION.search(query) else None


class Ranking(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.row = self.name = self.number = 0
        self.is_first = self.in_title = False
        self.anchor = None
        self.title, self.digits, self.candidates, self.winners = [], [], [], []
        self.header = 0
        self.headings = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        tokens = (attrs.get("class") or "").split()
        if tag == "title":
            self.in_title = True
        if tag == "div":
            self.depth += 1
            if "section__head" in tokens:
                self.header = self.depth
                self.headings.append([])
            if "rank-list__item" in tokens:
                self.row = self.depth
                self.is_first = False
                self.candidates, self.digits = [], []
            if self.row and "rank__number" in tokens:
                self.number = self.depth
                self.is_first = "number-n1" in tokens
            if self.row and "rank__name" in tokens:
                self.name = self.depth
        elif tag == "a" and self.name and self.row:
            self.anchor = [attrs.get("href") or "", []]

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.header:
            self.headings[-1].append(data)
        if self.number:
            self.digits.append(data)
        if self.anchor is not None:
            self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "a" and self.anchor is not None:
            href, texts = self.anchor
            self.candidates.append((" ".join("".join(texts).split()), href))
            self.anchor = None
        if tag != "div":
            return
        if self.depth == self.number:
            self.number = 0
        if self.depth == self.header:
            self.header = 0
        if self.depth == self.name:
            self.name, self.anchor = 0, None
        if self.depth == self.row and self.row:
            if self.is_first or "".join(self.digits).strip() == "1":
                # Preserve ambiguity or a missing href so a later row cannot silently replace it.
                self.winners.append(tuple(dict.fromkeys(self.candidates)))
            self.row = 0
        self.depth = max(0, self.depth - 1)


def extract(html, category, metric):
    parser = Ranking()
    parser.feed(html)
    parser.close()
    title = " ".join("".join(parser.title).split())
    category_zh, _, directory, _ = CATEGORIES[category]
    qualifier = "上升最快" if metric == "rising" else "热门"
    if category_zh not in title or qualifier not in title or len(parser.winners) != 1 or len(parser.winners[0]) != 1:
        raise ValueError("The publisher's chart heading or first row could not be verified.")
    name, link = parser.winners[0][0]
    parts = urlsplit(urljoin(BASE,link))
    if not name or len(name)>230 or parts.netloc.lower() != "detail.zol.com.cn" or parts.scheme not in ("http","https") or not re.fullmatch("/"+directory+r"/index\d+\.shtml",parts.path) or parts.query or parts.fragment:
        raise ValueError("The first chart row does not identify a verified model.")
    # Only date-range labels in the matching chart's own header describe its observation window.
    headings = [" ".join(" ".join(parts).split()) for parts in parser.headings]
    heading = next((h for h in headings if category_zh in h and qualifier in h),"")
    day = r"\d{4}[-年./]\d{1,2}[-月./]\d{1,2}日?"
    period = re.search(r"(?:统计周期|统计时间|数据区间|统计区间|时间范围)\s*[:：]?\s*("+day+r"\s*(?:至|到|—|–|~|～| - )\s*"+day+r"|(?:最近|近|过去)\s*\d{1,3}\s*(?:天|日|周|月))",heading)
    return {"product":name,"productUrl":"https://detail.zol.com.cn"+parts.path,"chartTitle":title[:250],
            "period":period[1] if period else None}


def chart_url(category, metric):
    _, code, directory, _ = CATEGORIES[category]
    return BASE + code + "/" + ("hit_wave" if metric == "rising" else directory) + ".html"


def absolute_window(period):
    parts = re.findall(r"(\d{4})[-年./](\d{1,2})[-月./](\d{1,2})日?",period or "")
    if len(parts)!=2:
        return None,None
    try:
        return tuple(date(*(int(v) for v in p)).isoformat() for p in parts)
    except ValueError:
        return None,None


def first_record(category, metrics, force=False):
    offline = os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","true","yes")
    for metric in metrics:
        url = chart_url(category, metric)
        with CACHE_LOCK:
            saved = CACHE.get(url)
        if not force and saved and time.monotonic()-saved[0] < 180:
            return {**saved[1],"cached":True}
        if offline:
            continue
        try:
            final, html = public(url)
            if final != url:
                continue
            record = {**extract(html,category,metric),"chartUrl":url,"category":category,"metric":metric,
                      "rank":1,"checkedAt":now(),"cached":False}
        except (SourceError, ValueError, UnicodeError):
            continue
        with CACHE_LOCK:
            CACHE[url] = time.monotonic(), record
        return record
    with CACHE_LOCK:
        for metric in metrics:
            saved = CACHE.get(chart_url(category,metric))
            if saved and time.monotonic()-saved[0] <= MAX_STALE:
                return {**saved[1],"cached":True,"liveUnavailable":True}
    return None


def analyze(payload, previous=None):
    query = normalized(payload.get("query"))
    if payload.get("image") or payload.get("marketFocus") or not matches(query,previous):
        return None
    zh = bool(re.search(r"[\u3400-\u9fff]",query))
    category = requested_category(query,previous)
    if category not in CATEGORIES:
        answer = ("这个范围需要对应品类、平台、时间段和指标的原始榜单。提供公开榜单链接，我可以核对第一名和具体型号。"
                  if zh else "I need a published ranking that covers this category, platform, period and metric to verify its No. 1 product. Share the chart link and I can check its first model and measurement period.")
        return result(payload,"中国商品排名" if zh else "China product ranking",answer,[],now(),answer)
    want_hot = bool(re.search(r"popular|popularity|hottest|人气|最受欢迎",query)) and not re.search(r"trend|rising|上升|趋势",query)
    rank = first_record(category, ["popular"] if want_hot else ["rising","popular"],force=bool(payload.get("_freshSources")))
    if not rank:
        answer = ("公开榜单暂时无法核实第一名。稍后重试，或提供可见排名和型号的榜单截图。"
                  if zh else f"I couldn’t verify the first model on ZOL’s {category} charts. Retry the lookup or share a chart screenshot that shows the rank and model.")
        report = result(payload,"中国商品排名" if zh else "China product ranking",answer,[],now(),answer)
        report["sources"] = [{"url":chart_url(category,"popular" if want_hot else "rising"),"title":"ZOL category ranking","evidenceRole":"guidance"}]
        return report
    rising = rank["metric"]=="rising"
    label = ("fastest-rising" if rising else "current popularity")
    zh_label = ("上升最快" if rising else "热门程度")
    name, stamp = rank["product"], rank["checkedAt"]
    displayed_time = stamp.replace("T"," ").split(".")[0].removesuffix("+00:00").removesuffix("Z")+" UTC"
    start, end = absolute_window(rank.get("period"))
    today = datetime.fromisoformat(now().replace("Z","+00:00")).astimezone(timezone(timedelta(hours=8))).date().isoformat()
    captured_day=datetime.fromisoformat(stamp.replace("Z","+00:00")).astimezone(timezone(timedelta(hours=8))).date().isoformat()
    timing="unknown" if not (start and end) else ("conflicting" if start>end else "future" if end>today else "historical" if end<today else "today")
    if timing!="today" or captured_day!=today or rank.get("liveUnavailable"):
        answer=(f"今日第一名有待核实。{today} 的当前榜单需要来源方明确的统计截止日期和具体排名。" if zh else
                f"Today's No. 1 remains unverified. I checked the ZOL {category} chart for {today} in China. A publisher measurement period ending today and an explicit first-place row are required.")
        report=result(payload,"中国商品排名" if zh else "China product ranking",answer,[],now(),answer)
        report["pendingChart"]={"category":category,"metric":rank["metric"],"chartUrl":rank["chartUrl"],"checkedAt":stamp,
                                "periodStart":start,"periodEnd":end,"measurementStatus":timing,"day":today}
        report["sources"]=[{"url":rank["chartUrl"],"title":"ZOL category chart checked","evidenceRole":"guidance","checkedAt":stamp}]
        return report
    rank={**rank,"periodStart":start,"periodEnd":end,"measurementStatus":"today"}
    if zh:
        window = f"榜单统计区间为{rank['period']}。" if rank["period"] else "榜单未公布统计区间。"
        answer = f"{name} 位列中关村在线（ZOL）页面所示的{CATEGORIES[category][0]}{zh_label}榜第 1 名。核对时间为 {displayed_time}。该榜衡量中国消费科技读者的网络关注度。{window}全国全品类销量需要独立的成交数据。"
    else:
        window = f"The publisher gives the measurement window as {rank['period']}." if rank["period"] else "Its measurement window is unpublished."
        answer = f"{name} ranks No. 1 on the {label} {category} chart displayed by ZOL, checked {displayed_time}. The chart measures online attention among China’s consumer-tech audience. {window} A nationwide sales ranking would require transaction data across categories."
    if not rising and not want_hot:
        answer += " 上升最快榜单暂时无法核实，此处引用热门榜。" if zh else " The fastest-rising chart was unavailable, so this figure describes current popularity."
    if rank.get("liveUnavailable"):
        answer += " 本次未能刷新，以上是最近一次核实的记录。" if zh else " The live refresh failed. This is the last verified observation."
    locator = "Rank № 1 · "+rank["chartTitle"]+" · "+name
    row = {"label":"榜单第一名" if zh else "Chart rank No. 1","value":name,"status":"sourced","source":rank["chartUrl"],
           "recordUrl":rank["chartUrl"],"recordLocator":locator,"checkedAt":stamp,"observationDate":end,"chartTiming":"today",
           "country":"China","variant":name,"unit":"chart rank","conditions":f"ZOL {category} {label} chart. Measurement window: {rank['period'] or 'unpublished'}.","excerpt":name}
    row.update(period=rank["period"],periodStart=start,periodEnd=end)
    report = result(payload,name,answer,[{"title":"排名依据" if zh else "Ranking evidence","items":[row]}],stamp,
                    "核对其他品类和实际销售数据。" if zh else "Compare this audience signal with verified sales in your target category.")
    report["chinaTrend"] = rank
    report["sources"] = [{"title":rank["chartTitle"],"url":rank["chartUrl"],"text":locator,"checkedAt":stamp,"evidenceRole":"record"},
                         {"title":name+" · ZOL product page linked by the chart","url":rank["productUrl"],"evidenceRole":"guidance"},
                         {"title":"ZDC · Research methodology","url":METHOD,"evidenceRole":"guidance"}]
    return report

"""First-party mainland storefront charts. Every result comes from a bounded live read."""
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from sources import SourceError, now, read_public


BOOKS_URL="https://www.bookschina.com/24hour/"
WX_BASE="https://www.winxuan.com/front/ranklist/category/"
APPLE_URL="https://rss.marketingtools.apple.com/api/v2/cn/apps/top-paid/10/apps.json"
CN_TIME=timezone(timedelta(hours=8))
CHARTS=[
    {"id":"bookschina-books-24h","platform":"BooksChina","category":"books","aliases":("books","book","图书","书籍","中图网"),"url":BOOKS_URL,"metricType":"sales","period":"last 24 hours"},
    {"id":"winxuan-books","platform":"Winxuan","category":"books","aliases":("books","book","图书","书籍","文轩网"),"url":WX_BASE+"1?type=default","metricType":"sales","categoryLabel":"图书畅销榜"},
    {"id":"winxuan-childrens-books","platform":"Winxuan","category":"children’s books","aliases":("children's books","children’s books","children books","kids books","parenting books","童书","童书育儿"),"url":WX_BASE+"10000","metricType":"sales","categoryLabel":"童书育儿"},
    {"id":"winxuan-cultural-goods","platform":"Winxuan","category":"cultural goods","aliases":("cultural goods","cultural merchandise","creative merchandise","文创","文创产品"),"url":WX_BASE+"90120","metricType":"sales","categoryLabel":"文创"},
    {"id":"apple-cn-paid-apps","platform":"Apple App Store China","category":"paid apps","aliases":("paid apps","paid applications","付费应用","付费软件","付费app"),"url":APPLE_URL,"metricType":"popularity","digital":True},
]


class Element:
    def __init__(self,tag="",attrs=()):
        self.tag=tag
        self.attrs=dict(attrs)
        self.children=[]
        self.classes=set((self.attrs.get("class") or "").split())

    def elements(self,tag=None,css=None):
        stack=[self]
        while stack:
            node=stack.pop()
            if (tag is None or node.tag==tag) and (not css or css in node.classes):
                yield node
            stack.extend(c for c in reversed(node.children) if isinstance(c,Element))

    def text(self):
        pieces=[]
        todo=[self]
        while todo:
            item=todo.pop()
            if isinstance(item,str):
                pieces.append(item)
            else:
                todo.extend(reversed(item.children))
        return " ".join("".join(pieces).split())


class ChartPage(HTMLParser):
    void={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}

    def __init__(self,body):
        super().__init__(convert_charrefs=True)
        self.root=Element()
        self.stack=[self.root]
        self.count=0
        self.feed(body)
        self.close()

    def handle_starttag(self,tag,attrs):
        self.count+=1
        if self.count>45_000 or len(self.stack)>110:
            raise ValueError("The chart markup exceeds the parser limit.")
        node=Element(tag,attrs)
        self.stack[-1].children.append(node)
        if tag not in self.void:self.stack.append(node)

    def handle_endtag(self,tag):
        for index in range(len(self.stack)-1,0,-1):
            if self.stack[index].tag==tag:
                del self.stack[index:]
                return

    def handle_data(self,value):
        if value.strip() and self.stack[-1].tag not in {"script","style"}:
            self.stack[-1].children.append(value)


def only(collection, why):
    choices=list(collection)
    if len(choices)!=1:
        raise ValueError("The chart does not identify one "+why+".")
    return choices[0]


def product_link(raw,chart,host,path):
    result=urljoin(chart,raw.strip()) if isinstance(raw,str) else ""
    parts=urlsplit(result)
    if parts.scheme!="https" or parts.netloc.lower()!=host or parts.query or parts.fragment or not re.fullmatch(path,parts.path):
        raise ValueError("The first row does not link to a matching first-party product.")
    return result


def winner(rows,title_class,number_class,spec,host,path):
    first=[]
    for row in rows:
        numbers=[node.text() for node in row.elements(css=number_class)]
        if not any(re.fullmatch(r"0*1",s) for s in numbers):
            continue
        if len(numbers)!=1:
            raise ValueError("The row declares inconsistent ranks.")
        title=only(row.elements(css=title_class),"product title")
        anchor=only(title.elements(tag="a"),"linked product title")
        name=anchor.text()
        if not name or len(name)>300 or "\ufffd" in name:
            raise ValueError("The chart product title could not be read.")
        first.append((name,product_link(anchor.attrs.get("href"),spec["url"],host,path)))
    return only(first,"first-ranked product")


def books_china(spec, body):
    root=ChartPage(body).root
    heading=only(root.elements(css="bookTopTit"),"retail chart header").text()
    if "畅销榜TOP1000" not in heading or "零售图书销售排行" not in heading or "不含淘书团产品" not in heading:
        raise ValueError("The publisher did not confirm its retail-book bestseller chart.")
    for css,label in (("timeItem","近24小时"),("discountItem","全部折扣")):
        group=only(root.elements(css=css),"filter group")
        active=only(group.elements("li","cur"),"selected filter").text()
        if active!=label:
            raise ValueError("The chart does not use the requested period and discount scope.")
    listing=only(root.elements(css="bookList"),"ranked product list")
    name,url=winner(listing.elements("li"),"name","num",spec,"www.bookschina.com",r"/\d+\.htm")
    return {"product":name,"productUrl":url,"chartTitle":"中图网 · 畅销榜TOP1000 · 近24小时",
            "recordLocator":"畅销榜TOP1000 > .bookList li containing .num = 01 > h2.name a; .timeItem li.cur = 近24小时",
            "metric":"BooksChina retail-book sales rank","period":"last 24 hours","periodLabel":"近24小时","rollingHours":24,
            "limitation":"BooksChina retail books only. Group-buy products are excluded. The retailer labels a rolling 24-hour window and does not publish an exact cutoff, unit count or market share."}


def winxuan(spec, body):
    root=ChartPage(body).root
    category=spec["categoryLabel"]
    crumbs=only(root.elements(css="bread"),"category breadcrumb")
    names=[node.text() for node in crumbs.elements("a","bread-item")]
    nav=only(root.elements(css="rank-top-nav"),"chart navigation")
    header=only(nav.elements("p","title"),"chart title").text()
    active=only(only(nav.elements("li","active"),"selected category").elements("a"),"selected category link")
    if names!=["文轩网","图书榜",category] or "图书畅销榜" not in header or "TOP100" not in header or active.text()!=category or urljoin(spec["url"],active.attrs.get("href","").strip())!=spec["url"]:
        raise ValueError("The merchant’s active category does not match this chart.")
    listing=only(root.elements(css="right-column"),"retailer chart body")
    name,url=winner(listing.elements(css="rank-item"),"book-title","rank-num",spec,"item.winxuan.com",r"/[0-9]+/?")
    return {"product":name,"productUrl":url,"chartTitle":"文轩网 · "+header+(" · "+category if category!="图书畅销榜" else ""),
            "recordLocator":".rank-top-nav-list li.active = "+category+"; .right-column .rank-item containing .rank-num = 1 > .product-desc .book-title a",
            "metric":"Winxuan category bestseller rank","period":None,
            "limitation":"This is the retailer’s published category position. The opened chart does not disclose an update timestamp, a measurement window, units sold or nationwide coverage."}


def apple(spec, body, stamp):
    feed=json.loads(body).get("feed")
    if (not isinstance(feed,dict) or feed.get("country")!="cn" or feed.get("author",{}).get("name")!="Apple" or feed.get("id")!=APPLE_URL
            or feed.get("title") not in ("付费 App 排行","Top Paid Apps") or not isinstance(feed.get("results"),list) or not feed["results"]):
        raise ValueError("Apple did not identify the Chinese paid-apps feed.")
    entry=feed["results"][0]
    if not isinstance(entry,dict) or entry.get("kind")!="apps" or not re.fullmatch(r"\d+",str(entry.get("id") or "")):
        raise ValueError("The first Apple chart row did not identify an application.")
    name=entry.get("name")
    if not isinstance(name,str) or not name.strip() or len(name)>250:
        raise ValueError("The first application has no usable title.")
    url=product_link(entry.get("url"),APPLE_URL,"apps.apple.com",r"/cn/app/(?:[^/]+/)?id"+str(entry["id"])+r"/?")
    published=parsedate_to_datetime(feed.get("updated",""))
    checked=datetime.fromisoformat(stamp.replace("Z","+00:00"))
    # A few seconds of clock skew are normal. A different future local date never qualifies.
    if (not published or not published.tzinfo or published>checked+timedelta(minutes=2)
            or published.astimezone(CN_TIME).date()>checked.astimezone(CN_TIME).date()):
        raise ValueError("The feed update time is missing, ambiguous or in the future.")
    return {"product":name.strip(),"productUrl":url,"chartTitle":"Apple App Store · 中国大陆 · "+feed["title"],
            "recordLocator":"feed.results[0].name and .url; feed.country = cn; feed.updated = "+feed["updated"],
            "metric":"Apple China storefront paid-app chart position","period":None,"publicationDate":published.astimezone(CN_TIME).date().isoformat(),
            "publisherUpdatedAt":published.isoformat(),
            "limitation":"Mainland China App Store digital applications only. Apple dates the feed response. The underlying rank calculation time, measurement window, downloads and revenue are undisclosed."}


def fetch_chart(spec):
    entry=only((c for c in CHARTS if c["id"]==spec.get("id")),"recognized chart specification")
    url=entry["url"]
    try:
        def expected(hop):
            if hop!=url:
                raise SourceError("The publisher redirected away from the named chart.")
        _,body=read_public(url,guard=expected,json_data=(url==APPLE_URL),limit=850_000,until=time.monotonic()+8)
        stamp=now()
        row=apple(entry,body,stamp) if url==APPLE_URL else books_china(entry,body) if url==BOOKS_URL else winxuan(entry,body)
        return {**row,"chartId":entry["id"],"chartUrl":url,"platform":entry["platform"],"category":entry["category"],
                "country":"China","rank":1,"value":1,"metricType":entry["metricType"],"checkedAt":stamp,"detail":row["limitation"]}
    except (OSError, TypeError, UnicodeError, AttributeError, LookupError, OverflowError) as exc:
        raise SourceError("The first-party chart could not be verified.") from exc

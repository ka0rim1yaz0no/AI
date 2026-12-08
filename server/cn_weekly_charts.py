"""Read Valve's published China weekly revenue chart and keep its dated permalink."""
import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser

from sources import SourceError, now, read_public


BASE="https://store.steampowered.com/charts/topsellers/CN/"
LATEST=BASE+"latest"
PERMALINK=re.escape(BASE)+r"\d{4}-\d{2}-\d{2}"
METHOD="https://partner.steamgames.com/doc/store/top_sellers"
CHARTS=[{"id":"steam-cn-weekly-revenue","platform":"Steam","category":"PC video games","digital":True,
         "metricType":"revenue","aliases":("video games","pc games","games","gaming","Steam","游戏","电子游戏","电脑游戏"),
         "url":LATEST,"recordUrlPattern":PERMALINK}]


class WeeklyPage(HTMLParser):
    def __init__(self,body):
        super().__init__(convert_charrefs=True)
        self.titles=[]
        self.docs=[]
        self.description=[]
        self.active=None
        self.feed(body)
        self.close()

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=="title":
            self.titles.append([]); self.active=self.titles[-1]
        elif tag=="script" and attrs.get("id")=="valve-ssr-data" and attrs.get("type")=="application/json":
            self.docs.append([]); self.active=self.docs[-1]
        elif tag=="meta" and attrs.get("name")=="description":
            self.description.append(attrs.get("content",""))

    def handle_endtag(self,tag):
        if tag in ("script","title"):self.active=None

    def handle_data(self,value):
        if self.active is not None:self.active.append(value)


def unique(items,description):
    found=list(items)
    if len(found)!=1:
        raise ValueError("Valve did not publish one unambiguous "+description+".")
    return found[0]


def chart_week(title):
    for pattern,fmt in ((r"[A-Za-z]+ \d{1,2}, \d{4}","%a, %B %d, %Y"),
                        (r"\d{1,2} [A-Za-z]+ \d{4}","%a, %d %B %Y")):
        label=r"[A-Za-z]{3}, "+pattern
        dates=re.fullmatch(r"Weekly Top Sellers - For ("+label+r") - ("+label+r")",title)
        if dates:
            bounds=tuple(datetime.strptime(raw,fmt).date() for raw in dates.groups())
            if any(d.strftime("%a")!=raw[:3] for d,raw in zip(bounds,dates.groups())):
                raise ValueError("The title's weekday does not match its calendar date.")
            return bounds
    raise ValueError("The chart must display both ends of its reporting week.")


def parse(body,permalink,stamp):
    if not re.fullmatch(PERMALINK,permalink):
        raise ValueError("The final record is not a dated Steam China chart.")
    page=WeeklyPage(body)
    title="".join(unique(page.titles,"chart title")).strip()
    if not any("products by revenue" in d.lower() for d in page.description):
        raise ValueError("The chart does not identify the revenue metric.")
    start,end=chart_week(title)
    local_day=datetime.fromisoformat(stamp.replace("Z","+00:00")).astimezone(timezone(timedelta(hours=8))).date()
    if start!=date.fromisoformat(permalink.rsplit("/",1)[-1]) or end-start!=timedelta(days=7) or end>local_day:
        raise ValueError("The published week is incomplete or disagrees with the permalink.")
    doc=json.loads("".join(unique(page.docs,"embedded chart record")))
    if doc.get("route")!="/charts/topsellers/:country?/:week?":
        raise ValueError("This is a different Valve ranking.")
    loaders=[json.loads(block) for block in doc["loaderData"] if isinstance(block,str)]
    weekly=unique((block["weekly"] for block in loaders if isinstance(block,dict) and isinstance(block.get("weekly"),dict)),"weekly dataset")
    if weekly.get("strCountryCode")!="CN" or datetime.fromtimestamp(weekly["rtWeekStart"],timezone.utc).date()!=start:
        raise ValueError("The dataset does not match the China chart and published week.")
    ranks=weekly["rgRanks"]
    first=unique((r for r in ranks if type(r.get("nRank")) is int and r["nRank"]==1),"first-place chart row")
    if not ranks or first is not ranks[0]:
        raise ValueError("First-place position conflicts with the published ordering.")
    # An app ID identifies an individual entry. Never substitute the next game for
    # a bundle, package, hardware item or name that the publisher didn't resolve.
    appid=first.get("itemKey",{}).get("appid")
    if type(appid) is not int or appid<1:
        raise ValueError("The chart leader does not identify a Steam application.")
    queries=json.loads(doc["renderContext"]["queryData"])["queries"]
    key=["StoreItem",f"app_{appid}","default_info"]
    game=unique((q["state"]["data"] for q in queries if q.get("queryKey")==key),"linked Steam store item")
    name=game.get("name")
    path=game.get("store_url_path","")
    if (game.get("id")!=appid or game.get("appid")!=appid or game.get("item_type")!=0 or game.get("type")!=0
            or game.get("success")!=1 or not isinstance(name,str) or not 1<=len(name.strip())<=240
            or not re.fullmatch(r"app/"+str(appid)+r"(?:/[^/\\?#\s]+)?/?",path)):
        raise ValueError("The chart leader could not be confirmed as the named game.")
    previous=first.get("nRankLastWeek")
    row={"product":name.strip(),"productUrl":"https://store.steampowered.com/"+path,"chartUrl":permalink,"chartTitle":title,
         "platform":"Steam","category":"PC video games","country":"China","rank":1,"metric":"China storefront weekly revenue rank",
         "recordLocator":f"#valve-ssr-data > weekly[strCountryCode=CN].rgRanks[0]: nRank=1, appid={appid}; StoreItem/app_{appid}/default_info.name",
         "dateLocator":"Dated China weekly chart permalink > title: Weekly Top Sellers > reporting week start and end",
         "periodStart":start.isoformat(),"periodEnd":end.isoformat(),"period":start.isoformat()+" to "+end.isoformat()+" (Valve weekly chart)",
         "methodologyUrl":METHOD,"checkedAt":stamp,
         "detail":"Valve ranks Steam China-region revenue and includes game purchases, DLC and in-game transactions. It does not publish unit sales or revenue amounts. This ranking covers Steam's regional storefront."}
    if type(previous) is int and previous>0:
        row["previousRank"]=previous
        row["signal"]=(f"Up from #{previous} in the preceding weekly chart" if previous>1 else "Also #1 in the preceding weekly chart")
    return row


def fetch_chart(spec):
    if spec.get("id")!=CHARTS[0]["id"]:
        raise ValueError("Unknown weekly chart.")
    def guard(url):
        if url!=LATEST and not re.fullmatch(PERMALINK,url):
            raise SourceError("Valve redirected away from the China weekly chart.")
    try:
        final,body=read_public(LATEST,guard=guard,limit=1_250_000,until=time.monotonic()+8)
        return parse(body,final,now())
    except (KeyError,TypeError,AttributeError,OverflowError,OSError,UnicodeError) as exc:
        raise SourceError("The dated China chart could not be verified.") from exc

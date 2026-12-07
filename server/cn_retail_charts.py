"""Verify product rows published by Chinese retail and shopping chart providers."""
import html as html_lib
from concurrent.futures import Future, TimeoutError as FutureTimeout
from datetime import datetime, timedelta, timezone
from functools import lru_cache
import http.client
import json
import re
import threading
import time
from urllib.parse import urljoin, urlsplit

from cn_market_charts import ChartPage, only
from cn_affiliate_boards import LABELS, SOLO_CHARTS, SOURCE_DEPARTMENTS, YUN_CHARTS, match_terms, normalized, physical_title, product_matches, solo_record, term_spec, yun_record
from retail_taxonomy import compatible_scope
from sources import Page, SourceError, now, read_public


JD_URL = "https://pro.m.jd.com/mall/active/2AtWT3nUsYKt9uXycPVMG8XAM9fA/index.html"
SMZDM_URL = "https://www.smzdm.com/top/"
RRQUAN_URL = "https://www.rrquan.com/rank/realtime"
JD_PENDING = {}
JD_LOCK = threading.Lock()
JD_BOARDS = (
    ("pool-loungers","pool loungers","泳池躺椅热卖榜","3128317","10",("pool loungers","pool chairs","泳池躺椅")),
    ("artificial-flowers","artificial flowers","仿真花好评榜","3870126","19",("artificial flowers","silk flowers","仿真花","假花")),
    ("smartwatches","smartwatches","智能手表好评榜","4970749","19",("smartwatch","smartwatches","smart watch","智能手表")),
    ("shopping-baskets","shopping baskets","购物篮好评榜","4971841","19",("shopping baskets","购物篮","购物筐")),
    ("car-curtains","car curtains","车载窗帘好评榜","3870493","19",("car curtains","vehicle curtains","车载窗帘")),
    ("bed-benches","end-of-bed benches","床尾凳复购榜","3995626","22",("end-of-bed benches","bed benches","bedroom benches","床尾凳")),
    ("decorative-signs","decorative signs","装饰挂牌复购榜","3991026","22",("decorative signs","decorative plaques","装饰挂牌")),
    ("skating-equipment","skating equipment","轮滑滑板装备好评榜","3870006","19",("skating equipment","roller skating gear","轮滑滑板装备")),
)
JD_METRICS = {"10":("sales","JD category hot-selling chart"),
              "19":("reviews","JD category favorable-review chart"),
              "22":("repeat purchases","JD category repeat-purchase chart")}
CHARTS = [{"id":"jd-"+key,"platform":"JD","category":category,"categoryLabel":title,"url":JD_URL,
           "aliases":aliases,"metricType":JD_METRICS[kind][0],"boardId":board_id,"boardType":kind,
           "default":key in ("pool-loungers","smartwatches")}
          for key,category,title,board_id,kind,aliases in JD_BOARDS]
CHARTS.append({"id":"smzdm-deals-12h","platform":"SMZDM","category":"shopping deals","url":SMZDM_URL,
               "aliases":("shopping deals","shopping bargains","good deals","什么值得买","精选好价","好价热榜"),
               "metricType":"popularity","period":"12 hours"})
RRQUAN_BOARDS = (
    ("all", "-1", "all coupon products", "全部", ("all coupon products", "全品类优惠券商品"), False),
    ("beauty", "3", "beauty", "美妆", ("beauty", "cosmetics", "makeup", "美妆", "化妆品"), True),
    ("household", "4", "household goods", "居家日用", ("household", "household goods", "home essentials", "居家日用", "日用品"), True),
    ("digital-appliances", "8", "electronics and appliances", "数码家电", ("electronics", "appliances", "数码家电", "家用电器"), False),
    ("food", "6", "food", "美食", ("food", "snacks", "美食", "食品", "零食"), False),
    ("womenswear","1","women’s clothing","女装",("women's clothing","womenswear","women's fashion","女装"),False),
    ("menswear","9","men’s clothing","男装",("men's clothing","menswear","men's fashion","男装"),False),
    ("footwear","5","footwear","鞋品",("footwear","shoes","鞋品","鞋子"),False),
    ("baby","2","baby goods","母婴",("baby","maternity","baby goods","母婴"),False),
    ("home-textiles","14","home textiles","家装家纺",("home textiles","bedding","家装家纺","床品"),False),
    ("culture-auto","7","cultural and automotive goods","文娱车品",("automotive","stationery","文娱车品","车品"),False),
    ("accessories","12","fashion accessories","配饰",("fashion accessories","配饰"),False),
    ("bags","11","bags and luggage","箱包",("luggage","bags","箱包"),False),
    ("outdoors","13","sports and outdoors","户外运动",("sports","outdoors","fishing","户外运动","户外","运动"),False),
    ("underwear","10","underwear","内衣",("underwear","内衣"),False),
)
for key, cid, category, label, aliases, default in RRQUAN_BOARDS:
    base={"id":f"renrenquan-{key}-2h", "platform":"RenRenQuan", "category":category,
                   "categoryLabel":label, "cid":cid, "url":RRQUAN_URL if cid=="-1" else f"{RRQUAN_URL}?cid={cid}",
                   "aliases":aliases, "metricType":"sales", "period":"last 2 hours", "default":default}
    CHARTS.append(base)
    for merchant in ("Taobao","Tmall"):
        CHARTS.append({**base,"id":f"renrenquan-{merchant.lower()}-{key}-2h","merchantOnly":merchant,
                       "merchantPlatforms":[merchant],"usesSourceRank":True,"physical":True,
                       "default":cid!="-1"})
RRQUAN_CHART_URLS=frozenset(spec["url"] for spec in CHARTS if spec["platform"]=="RenRenQuan")
CHARTS.extend(YUN_CHARTS)
CHARTS.extend(SOLO_CHARTS)
AFFILIATE_PUBLISHERS={"RenRenQuan","YunFangGe","ShenZhouTong"}
PUBLIC_PENDING={}
BATCH_DOCS={}
RECENT_DOCS={}
PUBLIC_LOCK=threading.Lock()


def shared_document(url,until,batch,reader=None):
    # A category follow-up can filter a recently opened public document again.
    # The original capture time travels with it. Explicit rechecks bypass this cache.
    batch=str(batch)[:100] if batch else None
    with PUBLIC_LOCK:
        stamp=time.monotonic()
        origin=(url,reader)
        for old_url in list(RECENT_DOCS):
            if stamp-RECENT_DOCS[old_url][0]>=120:
                del RECENT_DOCS[old_url]
        if batch and batch.startswith("reuse-") and origin in RECENT_DOCS:
            previous=RECENT_DOCS[origin][1]
            requested_day=re.match(r"reuse-(\d{4}-\d\d-\d\d)-",batch)
            captured_day=datetime.fromisoformat(previous[1].replace("Z","+00:00")).astimezone(timezone(timedelta(hours=8))).date().isoformat()
            if not requested_day or captured_day==requested_day[1]:
                return previous
        for key in list(BATCH_DOCS):
            if stamp-BATCH_DOCS[key][0]>30:
                BATCH_DOCS.pop(key)
        bucket=(origin,batch)
        saved=BATCH_DOCS.get(bucket) if batch else None
        active=saved[1] if saved else PUBLIC_PENDING.get(origin)
        owner=active is None
        if owner:
            active=PUBLIC_PENDING[origin]=Future()
        if batch and not saved:
            if len(BATCH_DOCS)>=48:
                BATCH_DOCS.pop(next(iter(BATCH_DOCS)))
            BATCH_DOCS[bucket]=(stamp,active)
    if owner:
        try:
            result=((reader or read_chart)(url,until),now())
            active.set_result(result)
            if batch:
                with PUBLIC_LOCK:
                    if len(RECENT_DOCS)>=24 and origin not in RECENT_DOCS:
                        RECENT_DOCS.pop(next(iter(RECENT_DOCS)))
                    RECENT_DOCS[origin]=(time.monotonic(),result)
        except Exception as exc:
            active.set_exception(exc)
        finally:
            with PUBLIC_LOCK:
                PUBLIC_PENDING.pop(origin,None)
    try:
        return active.result(timeout=max(0,until-time.monotonic()))
    except FutureTimeout as exc:
        raise SourceError("The published chart did not complete within the reader deadline.") from exc


def catalog_for_terms(terms,boards):
    terms=match_terms(terms)
    if not terms:
        return []
    return [(term_spec(spec,terms),fetch_chart) for spec,_ in boards
              if spec.get("platform") in AFFILIATE_PUBLISHERS and not spec.get("termFiltered")
              and compatible_scope(terms,SOURCE_DEPARTMENTS.get(spec.get("categoryLabel")))]


def clean(text):
    return " ".join(html_lib.unescape(text).split()) if isinstance(text,str) else ""


def read_chart(url,until=None):
    until=until or time.monotonic()+6
    def guard(candidate):
        if candidate != url:
            raise SourceError("The chart redirected away from its public record.")
    try:
        # Only the fixed, catalogued RRQuan boards receive a longer socket allowance.
        timing={"socket_timeout":8.5} if url in RRQUAN_CHART_URLS else {}
        final,page=read_public(url,guard=guard,limit=1_200_000,until=until,**timing)
    except (OSError,UnicodeError,ValueError,LookupError,http.client.HTTPException) as exc:
        raise SourceError("The public chart did not return a readable publisher document.") from exc
    if final!=url:
        raise SourceError("The publisher's original chart could not be verified.")
    return page


def read_jd_hub():
    # Several JD categories share the same published document. Combine simultaneous reads
    # without retaining the result after completion or changing the caller's refresh policy.
    with JD_LOCK:
        active=JD_PENDING.get(JD_URL)
        if active is None:
            active=Future()
            JD_PENDING[JD_URL]=active
            reader=True
        else:
            reader=False
    if reader:
        try:
            active.set_result(read_chart(JD_URL))
        except (SourceError,OSError,ValueError,UnicodeError) as exc:
            active.set_exception(exc)
        finally:
            with JD_LOCK:
                JD_PENDING.pop(JD_URL,None)
    try:
        return active.result(timeout=6.5)
    except FutureTimeout as exc:
        raise SourceError("The JD chart did not complete within the request time limit.") from exc


def chart_objects(source):
    script=re.search(r'<script\b[^>]*\bdata-type=["\']react_data["\'][^>]*>(.*?)</script\s*>',source,re.I|re.S)
    if not script:
        raise SourceError("The public JD page did not expose its chart records.")
    body=script[1]
    assignment=re.search(r"\bwindow\.__react_data__\s*=\s*",body)
    if not assignment:
        raise SourceError("The public JD page did not expose its chart data.")
    try:
        data,_=json.JSONDecoder().raw_decode(body,assignment.end())
        floors=data["activityData"]["floorList"]
    except (ValueError,KeyError,TypeError,RecursionError) as exc:
        raise SourceError("The JD chart data could not be read.") from exc
    if not isinstance(floors,list):
        raise SourceError("The JD ranking page has no readable chart sections.")
    for i,floor in enumerate(floors[:80]):
        if not isinstance(floor,dict):continue
        feeds=(floor.get("providerData") or {}).get("feedsList") if isinstance(floor.get("providerData"),dict) else None
        if isinstance(feeds,list):
            for j,card in enumerate(feeds[:90]):
                if isinstance(card,dict):
                    yield f"activityData.floorList[{i}].providerData.feedsList[{j}]",card


def visible_jd_first(source, title):
    # Require the same category, product headline and explicit first-place icon in the rendered page.
    doc=ChartPage(source).root
    names=set()
    for card in doc.elements(css="cross-rank-card-item"):
        if [heading.text() for heading in card.elements(css="goods-title")]!=[title]:
            continue
        for tile in card.elements(css="goods-item"):
            if any(tile.elements(css="top-icon-1")):
                names.add(only(tile.elements(css="info-bottom-title"),"first JD product headline").text())
    return names


def jd_record(spec,page):
    if not re.search(r"<title>\s*京东排行榜\s*</title>",page):
        raise SourceError("JD did not return the public ranking page.")
    winners={}
    for locator,card in chart_objects(page):
        if (str(card.get("rankId"))!=spec["boardId"] or str(card.get("rankType"))!=spec["boardType"]
                or card.get("rankChannelTitle")!=spec["categoryLabel"]):
            continue
        items=card.get("itemList")
        if not isinstance(items,list):continue
        for index,row in enumerate(items[:60]):
            if not isinstance(row,dict) or str(row.get("rankNum"))!="1":continue
            name=clean(row.get("title"))
            sku=str(row.get("itemId",""))
            if (not re.fullmatch(r"[1-9]\d{4,16}",sku) or not name or len(name)>270 or
                    str(row.get("rankId"))!=spec["boardId"] or str(row.get("rankType"))!=spec["boardType"]
                    or row.get("advertiseFlag") is not False):
                raise SourceError("The specific JD category leader or its SKU was ambiguous.")
            winners[(sku,name)]=f"{locator}.itemList[{index}]"
    if len(winners)!=1:
        raise SourceError("JD did not publish one unambiguous No. 1 for this category in this reading.")
    (sku,name),locator=next(iter(winners.items()))
    if visible_jd_first(page,spec["categoryLabel"])!={name}:
        raise SourceError("JD's displayed first product and category record did not match.")
    return {"product":name,"productUrl":None,"sku":sku,"chartTitle":spec["categoryLabel"],"chartUrl":JD_URL,
            "recordLocator":f"{spec['categoryLabel']} · rankId {spec['boardId']} · {locator}.rankNum=1 · SKU {sku}",
            "rank":1,"metric":JD_METRICS[spec["boardType"]][1],"checkedAt":now(),"period":None,
            "detail":"JD displayed a leading product in this specific category. It did not publish a measurement window, chart update date or exact sales volume here."}


def smzdm_record(page):
    doc=ChartPage(page).root
    if "什么值得买" not in only(doc.elements("title"),"SMZDM page title").text():
        raise SourceError("SMZDM did not return the public deals chart.")
    candidates=[]
    for section in doc.elements(css="ranking-section"):
        if not any(img.attrs.get("alt")=="好价热榜" for img in section.elements("img")):
            continue
        labels={node.text() for node in section.elements() if len(node.children)==1
                and isinstance(node.children[0],str) and re.fullmatch(r"\d{1,2}\s*小时",node.text())}
        if labels!={"12小时"}:
            continue
        for card in section.elements("article","ranking-card--goods"):
            badges=[img.attrs.get("alt") for badge in card.elements(css="ranking-badge") for img in badge.elements("img")]
            if badges!=["排行榜第1名"]:
                continue
            links={}
            for anchor in card.elements("a"):
                target=urljoin(SMZDM_URL,anchor.attrs.get("href") or "")
                parts=urlsplit(target)
                if (parts.scheme!="https" or parts.netloc!="www.smzdm.com" or
                        not re.fullmatch(r"/p/[1-9]\d{3,12}/?",parts.path) or parts.query or parts.fragment):
                    continue
                label=clean(anchor.attrs.get("title")) or clean(anchor.text())
                if not label:
                    label=next((clean(img.attrs.get("alt")) for img in anchor.elements("img") if img.attrs.get("alt")),"")
                if label and len(label)<=260:
                    links.setdefault(target,set()).add(label)
            if len(links)!=1:
                raise SourceError("The first deal did not identify one public SMZDM product record.")
            target,labels=next(iter(links.items()))
            if len(labels)!=1:
                raise SourceError("The chart supplied conflicting first-deal headlines.")
            seller=next((shop for shop in ("京东","天猫超市","天猫精选","天猫国际官方直营","苏宁易购","拼多多")
                         if any(node.text()==shop for node in card.elements())),None)
            candidates.append((next(iter(labels)),target,seller))
    name,target,seller=only(set(candidates),"SMZDM 12-hour top deal")
    record={"product":name,"productUrl":target,"chartTitle":"什么值得买 · 好价热榜",
            "chartUrl":SMZDM_URL,"recordLocator":"好价热榜 · 12小时 · the ranking-card--goods with badge 排行榜第1名 · "+target,
            "metric":"SMZDM 12-hour shopping-deal popularity","rank":1,"period":"12 hours","rollingHours":12,"checkedAt":now(),
            "detail":"This position describes the deal on SMZDM. The ranking does not give a transaction count, an all-China sales rank, or an exact end time."}
    if seller: record.update(retailer=seller,detail=record["detail"]+" The retailer named on this deal is "+seller+".")
    return record


def deal_date_evidence(record, page):
    """A dated offer post can identify its own publication time, never the chart's cutoff."""
    doc=ChartPage(page).root
    canonical={urljoin(record["productUrl"],n.attrs.get("href") or "") for n in doc.elements("link")
               if "canonical" in (n.attrs.get("rel") or "").lower().split()}
    headings={clean(h.text()) for h in doc.elements("h1")}
    if canonical!={record["productUrl"]} or headings!={record["product"]}:
        return None
    candidates=[]
    for node in doc.elements("meta"):
        field=next((f for f in ("property","itemprop","name") if node.attrs.get(f)),None)
        key=(node.attrs.get(field) or "").casefold()
        if key not in {"article:published_time","datepublished","citation_publication_date"}:continue
        candidates.append((node.attrs.get("content"),f'meta[{field}="{node.attrs[field]}"]@content'))
    structured=Page()
    structured.feed(page)
    for index,block in enumerate(structured.structured):
        graph=block.get("@graph") if isinstance(block,dict) else None
        nodes=graph if isinstance(graph,list) else (block if isinstance(block,list) else [block])
        for position,node in enumerate(nodes):
            if not isinstance(node,dict) or node.get("@type")!="Article":
                continue
            subject=node.get("mainEntityOfPage")
            subject=subject.get("@id") if isinstance(subject,dict) else subject
            if subject!=record["productUrl"] or clean(node.get("headline")) not in (record["product"],record["product"]+" 好价爆料"):
                continue
            if node.get("datePublished"):
                path=f"@graph[{position}]." if isinstance(graph,list) else (f"[{position}]." if isinstance(block,list) else "")
                candidates.append((node["datePublished"],f'script[type="application/ld+json"][{index}] {path}datePublished (Article)'))
    observations={}
    for raw,locator in candidates:
        value=clean(raw)
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?:[T ]\d\d:\d\d(?::\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?)?",value):
                return None
            stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
        except ValueError:
            return None
        if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone(timedelta(hours=8)))
        if stamp>datetime.now(timezone.utc):return None
        normalized=stamp.isoformat() if len(value)>10 else stamp.date().isoformat()
        observations[normalized]=locator
    return next(iter(observations.items())) if len(observations)==1 else None


def deal_publication(record,page):
    evidence=deal_date_evidence(record,page)
    return evidence[0] if evidence else None


def rrquan_count(tile):
    field=only(tile.elements("p","salesnum"),"two-hour sale count on the listing")
    value=only(field.elements("b"),"numeric two-hour sale count").text()
    if (not re.fullmatch(r"(?:\d{1,10}|\d{1,3}(?:,\d{3}){1,3})",value)
            or re.sub(r"\s+","",field.text())!="2小时热销"+value):
        raise SourceError("The chart did not state a comparable two-hour sale count on every displayed listing.")
    return int(value.replace(",","")),value


@lru_cache(maxsize=6)
def rrquan_items(page):
    doc=ChartPage(page).root
    if only(doc.elements("title"),"RenRenQuan chart title").text()!="实时销量榜":
        raise SourceError("RenRenQuan did not return its public sales chart.")
    active=only((n for n in doc.elements("a","type-item") if "active" in n.classes),"selected ranking period")
    category=only((n for n in doc.elements("a","item") if "active" in n.classes),"selected product category")
    if (active.attrs.get("href")!="/rank/realtime"
            or only(active.elements(css="tit"),"chart metric").text()!="实时销量榜"
            or only(active.elements(css="des"),"published chart window").text()!="近两小时热卖的商品"):
        raise SourceError("The selected board did not publish the expected two-hour reporting period.")
    box=only(doc.elements(css="datalist-box"),"public chart contents")
    listing=only(box.elements("ul","data-list"),"ordered sales list")
    tiles=[n for n in listing.children if getattr(n,"tag",None)=="li"]
    if len(tiles)<2 or not all({"goods-block","topsell"}.issubset(t.classes) for t in tiles):
        raise SourceError("The public board did not provide a comparable set of ranked product rows.")
    rows=[]
    for index,tile in enumerate(tiles):
        value,source_value=rrquan_count(tile)
        anchor=only(tile.elements("a","goods-title"),"chart listing title")
        name=anchor.text()
        product=anchor.attrs.get("href") or ""
        if (not 1<=len(name)<=270 or name!=clean(anchor.attrs.get("title"))
                or not re.fullmatch(r"/item/tb/[1-9]\d{3,13}",product)):
            raise SourceError("A displayed listing lacked a matching RenRenQuan item URL and title.")
        badges={"tag-tmall":"天猫","tag-chaoshi":"天猫超市","tag-taobao":"淘宝"}
        outlet={n.attrs.get("title") for n in tile.elements("i") for badge,label in badges.items()
                if badge in n.classes and n.attrs.get("title")==label}
        shops={a.text() for a in tile.elements("a","shopname") if a.text() and a.text()==a.attrs.get("title")}
        rows.append((index+1,value,source_value,name,product,next(iter(outlet)) if len(outlet)==1 else None,
                     next(iter(shops)) if len(shops)==1 else None))
    return category.attrs.get("href"),category.text(),rows


def rrquan_record(spec,page):
    category_link,category_name,rows=rrquan_items(page)
    if category_link!="?cid="+spec["cid"] or category_name!=spec["categoryLabel"]:
        raise SourceError("The selected category did not match the requested RenRenQuan chart.")
    merchant=spec.get("merchantOnly")
    terms=spec.get("matchTerms") or ()
    filtered=bool(merchant or terms)
    matches=[r for r in rows if (not merchant or LABELS.get(r[5])==merchant)
             and (not filtered or physical_title(r[3])) and product_matches(r[3],terms)]
    if not matches:raise SourceError("No physical product matched the requested title and marketplace on this board.")
    position,value,source_value,name,product,outlet,shop=matches[0]
    if not physical_title(name) or any(value<=r[1] for r in matches[1:]):
        raise SourceError("The first matching listing did not have a unique highest reported count in this scope.")
    location=f"实时销量榜 · {category_name} · ul.data-list > li.goods-block:nth-of-type({position})"
    row={"product":name, "productUrl":urljoin(RRQUAN_URL,product), "chartTitle":f"人人券 · 实时销量榜 · {spec['categoryLabel']}",
         "chartUrl":spec["url"], "rank":position,"sourceRank":position,"sourcePosition":position,"matchedRows":len(matches),
         "recordLocator":location+f' a.goods-title[href="{product}"]',
         "metric":"published position on RenRenQuan's two-hour affiliate coupon board" if filtered else "highest displayed two-hour sales count on RenRenQuan's affiliate coupon board",
         "checkedAt":now(), "period":"last 2 hours", "rollingHours":2,
         "signal":f"{value:,} sales reported in the last 2 hours", "signalValue":source_value,
         "signalUnit":"sales reported in 2 hours", "signalLocator":location+f' p.salesnum > b (2小时热销 {source_value})',
         "detail":f"The listing was at position {position} of {len(rows)} rows on the complete displayed board. "
                  f"{len(matches)} displayed rows met the requested filter. "
                  "The two-hour count covers this coupon board. Its exact cutoff was unpublished."}
    if outlet:
        row["retailer"]=outlet
        row["retailerLocator"]=location+f' i[title="{outlet}"]'
        row["detail"]+=" The listing names "+outlet+" as the marketplace."
    if shop:row["shop"]=shop
    return row


def fetch_chart(spec):
    base=spec.get("baseChartId") if spec.get("termFiltered") else spec.get("id")
    known=next((item for item in CHARTS if item["id"]==base),None)
    if known is None:
        raise ValueError("Unsupported retail chart.")
    if spec.get("termFiltered"):
        supplied=spec.get("matchTerms")
        if (not isinstance(supplied,(tuple,list)) or not 1<=len(supplied)<=22
                or not all(isinstance(t,str) and t==normalized(t) and 2<=len(t)<=85 and not re.search(r"https?://|[@\r\n<>]",t) for t in supplied)
                or known["platform"] not in AFFILIATE_PUBLISHERS):
            raise ValueError("Unsupported chart filter.")
        known=term_spec(known,tuple(supplied))
        if known["id"]!=spec["id"]:raise ValueError("The requested item terms changed.")
    deadline=time.monotonic()+(12 if known["platform"]=="RenRenQuan" else 8)
    if known["platform"] in AFFILIATE_PUBLISHERS:
        page,checked=shared_document(known["url"],deadline,spec.get("_readBatch"))
    else:
        page=read_jd_hub() if known["platform"]=="JD" else read_chart(known["url"],deadline)
        checked=None
    if known["platform"]=="JD":
        row=jd_record(known,page)
    elif known["platform"]=="RenRenQuan":
        row=rrquan_record(known,page)
    elif known["platform"]=="YunFangGe":
        row=yun_record(known,page)
    elif known["platform"]=="ShenZhouTong":
        row=solo_record(known,page)
    else:
        row=smzdm_record(page)
    if known["platform"]=="SMZDM" and time.monotonic()<deadline:
        try:
            publication=deal_date_evidence(row,read_chart(row["productUrl"],deadline))
        except (SourceError,ValueError):
            publication=None
        if publication:
            row.update(dealPublishedAt=publication[0],dealDateLocator=publication[1],dealDateUrl=row["productUrl"],dealDateCheckedAt=now())
            row["detail"]+=f" The linked deal post gives its own publication time as {publication[0]}. The chart's update time is undisclosed."
    if checked:row["checkedAt"]=checked
    return {**row,"chartId":known["id"],"platform":known["platform"],"category":known["category"],"country":"China","metricType":known["metricType"]}

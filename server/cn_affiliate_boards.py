"""Public JD affiliate chart records and literal product-title filters."""
import hashlib
import json
import re
import unicodedata
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from urllib.parse import urlsplit

from cn_market_charts import ChartPage, only
from product_grounding import catalog_index, comparable_kind
from retail_taxonomy import AMBIGUOUS_TRADE_NAMES, compatible_scope, family_ids, title_in_family
from sources import SourceError, now


YUN_URL = "https://fgeyun.com/jd-rank"
SOLO_BASE = "https://solotoken.cn/board"
PHYSICAL_CATEGORIES = (
    ("household","household goods","家居日用",("home","household","housewares","家居","家居日用")),
    ("appliances","electronics and appliances","数码家电",("appliances","electronics","gadgets","数码","家电")),
    ("beauty","beauty and personal care","个护美妆",("beauty","cosmetics","personal care","个护","美妆")),
    ("food","packaged food and drinks","食品酒水",("food","snacks","drinks","食品","零食","酒水")),
    ("fresh-food","fresh food","生鲜",("fresh food","produce","fruit","生鲜","水果")),
    ("fashion","fashion","时尚生活",("fashion","clothing","footwear","shoes","服饰","服装","鞋")),
    ("sports","sports and outdoors","运动户外",("sports","outdoor","户外","运动")),
    ("baby","baby goods","母婴",("baby","baby goods","母婴","婴儿")),
    ("pets","pet supplies","宠物用品",("pets","pet supplies","宠物","宠物用品")),
    ("toys","toys","玩具",("toys","toy","玩具")),
    ("auto","automotive supplies","汽车用品",("automotive","car accessories","汽车用品","车品")),
    ("cleaning","household cleaning supplies","家庭清洁",("cleaning supplies","household cleaning","家清","家庭清洁")),
    ("books","books and cultural goods","图书文娱",("books","cultural goods","图书","文创")),
)
YUN_CHARTS = [
    {"id":"yunfangge-jd-"+key+"-2h","platform":"YunFangGe","category":name,"categoryLabel":label,
     "aliases":aliases,"merchantPlatforms":["JD"],"url":YUN_URL,"metricType":"sales","usesSourceRank":True,
     "period":"2-hour hot-selling board","default":True,"physical":True,"boardTab":"hot2h","boardTitle":"2小时热销榜"}
    for key,name,label,aliases in PHYSICAL_CATEGORIES
]
YUN_CHARTS.append({"id":"yunfangge-jd-all-daily","platform":"YunFangGe","category":"all JD affiliate listings",
                   "categoryLabel":"全部","aliases":("京东联盟全品类",),"merchantPlatforms":["JD"],
                   "url":YUN_URL,"metricType":"sales","usesSourceRank":True,"default":False,
                   "boardTab":"today","boardTitle":"今日热销榜"})
SOLO_CATS={"food":"200001","cleaning":"200002","beauty":"200003","fresh-food":"200005",
           "appliances":"200006","household":"200007","fashion":"200008"}
SOURCE_DEPARTMENTS = {label: tuple(root for family in {
    "appliances":("electronics","appliances"),"cleaning":("home",),"household":("home",),
    "fresh-food":("food",),"auto":("automotive",)
}.get(key,(key,)) for root in family_ids(family)) for key,_,label,_ in PHYSICAL_CATEGORIES}
SOLO_CHARTS=[
    {"id":f"shenzhoutong-jd-{key}-24h","platform":"ShenZhouTong","category":name,"categoryLabel":label,
     "aliases":aliases,"merchantPlatforms":["JD"],"url":f"{SOLO_BASE}?category=rank-{SOLO_CATS[key]}&platform=jd-rank-24h&site=cn",
     "metricType":"sales","usesSourceRank":True,"default":True,"physical":True,"boardCategory":"rank-"+SOLO_CATS[key]}
    for key,name,label,aliases in PHYSICAL_CATEGORIES if key in SOLO_CATS
]
VIRTUAL=re.compile(r"代金券|购物券|购物卡|礼品卡|储值卡|充值|话费|电子书|电子票|门票|会员卡|会员年卡|会员月卡|会员季卡|"
                   r"虚拟|在线课程|视频课|音频课|网课|数字版|数字激活|下载版|电子兑换|兑换码|激活码|游戏点卡|"
                   r"服务券|上门(?:服务|维修|安装|清洗|家政)|保洁服务|套餐券|团购券|餐饮券|抵用券|"
                   r"外卖券|优惠券|立减金|免单资格|兑换资格|电子凭证|云存储会员|月度会员|电子卡密|其他家居日用|"
                   r"京东\s*e卡|电子(?:礼品)?卡(?:券|密)?|(?:vip|会员)\s*(?:月卡|季卡|年卡|周卡|订阅)|"
                   r"(?:游戏|手游)(?:点券|礼包码)|点券直充|流量(?:包|直充)|云(?:盘|存储)(?:扩容|空间包)|"
                   r"在线(?:心理|法律|健康|医疗)?(?:咨询|问诊)|软件(?:授权|激活|订阅)|授权序列号|"
                   r"\b(?:gift card|subscription|digital download|e-?book|voucher|virtual item|cleaning service)\b",re.I)
ACCESSORIES=re.compile(r"专用(?:保护套|收纳包|配件)|配件|替换装|替换件|替换头|备用零件|防尘罩|防尘套|保护套|维修配件|"
                       r"\b(?:accessory|accessories|replacement|spare part|case for|bag for|cover for)\b",re.I)
LABELS={"JD":"JD","京东":"JD","天猫":"Tmall","天猫超市":"Tmall","淘宝":"Taobao"}
# Search equivalents only. A result still needs the exact matched phrase in the published item headline.
TITLE_EQUIVALENTS=(
    ("pet carrier","pet carriers","宠物航空箱","宠物外出包","宠物运输箱","宠物外出背包"),
    ("fishing reels","fishing reel","鱼线轮","渔线轮","纺车轮"),
    ("phone","phones","mobile phone","mobile phones","cell phone","cell phones","手机","智能手机"),
    ("smartphone","smartphones","智能手机"),
    ("wireless earbuds","wireless earphones","无线耳机","真无线耳机"),
    ("electric kettle","electric kettles","电热水壶","电水壶","电烧水壶"),
)
PHONE_TERMS={"phone","phones","mobile phone","mobile phones","cell phone","cell phones","手机","智能手机","smartphone","smartphones"}
PHONE_ACCESSORIES=re.compile(r"手机(?:壳|膜|套|架|支架|挂绳|贴纸|保护|镜头膜|防窥|线材|支座|散热器|电池|数据线|充电线)|"
                            r"钢化膜|适用.{0,24}(?:手机壳|保护壳|充电线|支架)|\b(?:phone case|phone stand|phone mount|screen protector|charging cable)\b",re.I)


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC",str(text or "")).casefold().split())


def physical_title(name):
    return bool(name and not VIRTUAL.search(name))


def match_terms(value):
    values=[value] if isinstance(value,str) else value if isinstance(value,(list,tuple)) else []
    terms=[]
    for v in values[:10]:
        term=normalized(v) if isinstance(v,str) else ""
        if not 2<=len(term)<=85 or re.search(r"https?://|[@\r\n<>]",term):
            continue
        terms.append(term)
        known=catalog_index().get(term)
        if known:
            terms.extend([normalized(known["label"]),normalized(known["zh"])])
        for family in TITLE_EQUIVALENTS:
            if term in family:
                terms.extend(family)
    return tuple(dict.fromkeys(terms))[:22]


def product_matches(name, terms):
    if not terms:
        return True
    title=normalized(name)
    if PHONE_TERMS.intersection(terms) and PHONE_ACCESSORIES.search(title):
        return False
    accessory_noun=r"\b(?:cleaning (?:brush|kit|solution)|cooling pad|miniatures?|replicas?|cover|case|mount|holder|pouch|protector|repair kit|adapter|sleeve|strap|spare part)\b|清洁剂|清洗[剂液]|除垢剂|清洁刷|保护罩|防尘罩|替换头|模型玩具|笔记本散热器"
    if re.search(accessory_noun,title) and not any(re.search(accessory_noun,t) for t in terms):
        return False
    for term in terms:
        if term in AMBIGUOUS_TRADE_NAMES and "petroleum jelly" in terms:
            continue
        if re.search(r"[\u3400-\u9fff]",term):
            matched=term in title
        else:
            matched=bool(re.search(r"(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9])",title))
        if not matched and title_in_family(title,family_ids(term)):
            # A specific child category can establish a broad family from the title.
            # Keep the accessory/variant checks for these matches too.
            matched=True
        if (matched and not (ACCESSORIES.search(title) and not ACCESSORIES.search(term))
                and comparable_kind(term,title) not in ("accessory","variant-mismatch")):
            if re.search(r"\b(?:for|fits|compatible with|designed for|used with)\s+(?:an? |the )?"+re.escape(term)+r"\b",title):
                continue
            if re.search(re.escape(term)+r"(?:专用|适用|替换|保护套|收纳套|收纳盒|配套支架)",title):
                continue
            # In a compound such as "fishing reel cover" the item for sale
            # is the cover. Keep those items when the requested term is itself
            # the part, e.g. "fishing reel cover" or "cleaning brush".
            if re.search(re.escape(term)+r"\s*(?:cleaning (?:brush|kit|solution)|cover|case|mount|holder|pouch|protector|"
                         r"replacement|repair kit|adapter|filter|sleeve|strap|spare part)\b|"+
                         re.escape(term)+r"(?:清洁剂|清洗剂|除垢剂|清洁刷|保护罩|防尘罩|替换头|配件|专用套)",title):
                continue
            return True
    return False


def term_spec(spec, terms):
    suffix=hashlib.sha256(json.dumps(sorted(terms),ensure_ascii=False).encode("utf8")).hexdigest()[:18]
    return {**spec,"id":spec["id"]+"-match-"+suffix,"baseChartId":spec["id"],"matchTerms":terms,"termFiltered":True,
            "usesSourceRank":True,"skipPersistentCache":True}


@lru_cache(maxsize=2)
def yun_dataset(page):
    doc=ChartPage(page).root
    if (only(doc.elements("title"),"JD affiliate board title").text()!="京东热销榜_云方格"
            or only(doc.elements("h1"),"JD affiliate chart heading").text()!="京东热销榜"
            or "商品来自京东联盟" not in page or "数据更新时间" not in page):
        raise SourceError("The publisher did not identify its JD affiliate board and update field.")
    # Site's category filter preserves the array order and renders idx+1 as the displayed rank.
    if ("x.cat===curCat" not in page or "jd-rank" not in page or "(idx+1)" not in page):
        raise SourceError("The site's published ranking order could not be confirmed.")
    scripts=re.findall(r'<script\b(?=[^>]*\bid=["\']jdrank-data["\'])(?=[^>]*\btype=["\']application/json["\'])[^>]*>(.*?)</script\s*>',page,re.I|re.S)
    data=json.loads(only(scripts,"YunFangGe chart dataset"))
    if not isinstance(data,dict) or not isinstance(data.get("tabs"),list):
        raise SourceError("The public JD affiliate chart no longer provides its data.")
    return data


def yun_record(spec,page):
    data=yun_dataset(page)
    stamp=now()
    raw_date=data.get("updated")
    if not isinstance(raw_date,str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}",raw_date):
        raise SourceError("The publisher's chart-update field is missing or ambiguous.")
    updated=datetime.strptime(raw_date,"%Y-%m-%d %H:%M")
    today=datetime.fromisoformat(stamp).astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
    if updated>today:
        raise SourceError("The JD affiliate chart's reported update is in the future.")
    tab_index,tab=only(((i,t) for i,t in enumerate(data["tabs"]) if isinstance(t,dict) and t.get("id")==spec["boardTab"]
                        and t.get("name")==spec["boardTitle"]),"matching JD affiliate tab")
    items=tab.get("items")
    if not isinstance(items,list) or not 1<=len(items)<=400:
        raise SourceError("The publisher did not expose a bounded JD affiliate ranking.")
    terms=spec.get("matchTerms") or ()
    scoped=[]
    for index,item in enumerate(items):
        if not isinstance(item,dict):raise SourceError("The rank order contains an unreadable row.")
        if spec["categoryLabel"]!="全部" and item.get("cat")!=spec["categoryLabel"]:continue
        name=item.get("title")
        if not isinstance(name,str) or not 2<=len(name.strip())<=450:
            raise SourceError("A named chart row could not be verified.")
        if (not physical_title(name) or not compatible_scope(terms,SOURCE_DEPARTMENTS.get(item.get("cat")))
                or not product_matches(name,terms)):
            continue
        scoped.append((index,item))
    if not scoped:
        raise SourceError("The public chart contained no matching physical item in the requested scope.")
    index,item=scoped[0]
    name=item["title"].strip()
    sku=item.get("id")
    # JD Union referral tokens are unnecessary to identify or cite a row. Never emit them as a product URL.
    parts=urlsplit(item.get("link",""))
    if (not isinstance(sku,str) or not re.fullmatch(r"[A-Za-z0-9_-]{10,150}",sku) or
            parts.scheme!="https" or parts.netloc!="union-click.jd.com" or parts.path!="/jdc" or not parts.query):
        raise SourceError("The publisher's listing lacked a matching JD Union identity.")
    locator=f'script#jdrank-data.tabs[{tab_index}] "{spec["boardTitle"]}".items[{index}] · id={sku} · cat={item.get("cat","")}'
    window="publisher’s 2-hour hot-selling board" if spec["boardTab"]=="hot2h" else "publisher’s daily hot-selling board"
    detail=(f"YunFangGe attributes the listings to JD Union and labels its chart data update {raw_date}. "
            f"This item occupies position {index+1} in the full {len(items)}-item tab. "
            f"{len(scoped)} displayed physical listings matched the requested filter. "
            "The publisher does not disclose exact per-item sales in this reporting window, its cutoff, or a nationwide JD sales rank.")
    return {"product":name,"productUrl":None,"chartTitle":f"云方格 · 京东热销榜 · {spec['boardTitle']} · {spec['categoryLabel']}",
            "chartUrl":YUN_URL,"rank":index+1,"sourceRank":index+1,"sourcePosition":index+1,"recordLocator":locator,
            "retailer":"JD","metric":f"published position on YunFangGe's JD affiliate board ({spec['categoryLabel']})",
            "period":window,"observationDate":updated.date().isoformat(),"chartUpdatedAt":raw_date,"dateLocator":"script#jdrank-data.updated",
            "checkedAt":stamp,"detail":detail,"publisherItemId":sku,"categoryLabel":spec["categoryLabel"],"matchedRows":len(scoped)}


def embedded_rank_rows(page):
    groups=[]
    for code in re.findall(r"<script\b[^>]*>(.*?)</script\s*>",page,re.S|re.I):
        if "capturedAt" not in code or "__VINEXT_RSC_CHUNKS__.push(" not in code:continue
        for mark in re.finditer(r"self\.__VINEXT_RSC_CHUNKS__\.push\(\s*",code):
            payload,_=json.JSONDecoder().raw_decode(code,mark.end())
            if not isinstance(payload,str):continue
            for line in payload.splitlines():
                if not re.match(r"^[0-9a-f]+:[\[{]",line):continue
                pending=[json.loads(line.split(":",1)[1])]
                while pending:
                    node=pending.pop()
                    if isinstance(node,list):pending.extend(node)
                    elif isinstance(node,dict):
                        group=node.get("rows")
                        if isinstance(group,list) and group and all(isinstance(r,dict) and "target" in r for r in group):
                            groups.append(group)
                        if "children" in node:pending.append(node["children"])
    return only(groups,"embedded captured rank table")


@lru_cache(maxsize=4)
def solo_dataset(page,category,label):
    doc=ChartPage(page).root
    if ("神州通" not in only(doc.elements("title"),"publisher title").text()
            or not any("京东 · 24小时热销榜" in n.text() and "24 小时" in n.text() for n in doc.elements("h3"))):
        raise SourceError("The publisher did not identify a JD 24-hour board.")
    category_path=f"/board?platform=jd-rank-24h&site=cn&category={category}"
    if not any(a.attrs.get("href")==category_path and a.text()==label and "border-bottom" in (a.attrs.get("style") or "")
               for a in doc.elements("a")):
        raise SourceError("The captured board did not select the requested product category.")
    banner=only((n.text() for n in doc.elements("span","status-pill") if n.text().startswith("快照 ")),"displayed snapshot clock")
    table=only(doc.elements("table","rank-table"),"displayed rank table")
    headers=[h.text() for h in table.elements("th")]
    if headers[:5]!=["#","商品","价格","评分","评论数"]:
        raise SourceError("The chart's rank and review column labels could not be verified.")
    visible=list(table.elements("tr","row"))
    embedded=embedded_rank_rows(page)
    if not visible or len(visible)!=len(embedded) or len(visible)>250:
        raise SourceError("The published table and its captured records disagree.")
    out=[]
    for offset,(tile,item) in enumerate(zip(visible,embedded),1):
        cells=list(tile.elements("td"))
        src=item["target"]
        if (not isinstance(src,dict) or src.get("site")!="cn" or src.get("category")!=category
                or src.get("platformKey")!="jd-rank-24h" or len(cells)<5 or not cells[0].text().isdigit()
                or int(cells[0].text())!=offset):
            raise SourceError("The exact market, position or category did not match the publisher's raw record.")
        key=src.get("itemKey")
        if not isinstance(key,str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,155}",key) or item.get("key")!=key:
            raise SourceError("The chart did not identify the same JD Union item in both records.")
        url="https://jingfen.jd.com/detail/"+key+".html"
        title=only((a.text() for a in cells[1].elements("a") if a.attrs.get("href")==url),"matching JD product anchor")
        if not isinstance(item.get("title"),str) or title!=" ".join(item["title"].split()) or not 2<=len(title)<=450:
            raise SourceError("The product heading and captured item identity did not match.")
        captured=src.get("capturedAt","")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z",captured):
            raise SourceError("The captured chart row did not identify its observation time.")
        cn=datetime.fromisoformat(captured[:-1]+"+00:00").astimezone(timezone(timedelta(hours=8)))
        if banner!=cn.strftime("快照 %m/%d %H:%M"):
            raise SourceError("The publisher's visible and embedded snapshot times did not match.")
        out.append((offset,title,url,captured,cn))
    if len({r[3] for r in out})!=1:raise SourceError("The rows came from different publisher snapshots.")
    return out


def solo_record(spec,page):
    rows=solo_dataset(page,spec["boardCategory"],spec["categoryLabel"])
    checked=now()
    if rows[0][4]>datetime.fromisoformat(checked):raise SourceError("The publisher snapshot is in the future.")
    terms=spec.get("matchTerms") or ()
    if not compatible_scope(terms,SOURCE_DEPARTMENTS.get(spec["categoryLabel"])):
        raise SourceError("The published department does not support this product category.")
    matched=[r for r in rows if physical_title(r[1]) and product_matches(r[1],terms)]
    if not matched:raise SourceError("The category chart did not contain physical items matching the requested terms.")
    observations=[solo_observation(spec,rank,name,url,captured,local,len(rows),len(matched),checked)
                  for rank,name,url,captured,local in matched if local<=datetime.fromisoformat(checked)]
    if not observations:raise SourceError("No dated item could be verified on the JD chart.")
    lead,*others=observations
    lead["additionalRows"]=others
    return lead


def solo_observation(spec,rank,name,url,captured,local,page_size,matched,checked):
    loc=f"table.rank-table > tbody tr.row:nth-of-type({rank}) · td:nth-of-type(1) rank · td:nth-of-type(2) a · {url} · embedded target.category={spec['boardCategory']}"
    return {"product":name,"productUrl":url,"chartTitle":f"神州通 · 京东24小时热销榜 · {spec['categoryLabel']}",
            "chartUrl":spec["url"],"rank":rank,"sourceRank":rank,"sourcePosition":rank,"recordLocator":loc,"retailer":"JD",
            "metric":f"published position in ShenZhouTong’s snapshot of the JD affiliate {spec['categoryLabel']} chart",
            "period":"publisher-labeled 24-hour hot-selling chart","observationDate":local.date().isoformat(),
            "chartUpdatedAt":captured,"dateLocator":f"span.status-pill and embedded rank rows[{rank-1}].target.capturedAt",
            "checkedAt":checked,"matchedRows":matched,
            "detail":f"The publisher captured this JD category ranking at {local.isoformat()}. The displayed chart contains {page_size} rows. "
                     "Its review counts are separate from rank. Exact units sold, the measurement cutoff and nationwide coverage are undisclosed."}

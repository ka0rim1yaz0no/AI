"""Read physical listings and their original positions on DiuJi's public affiliate board."""
import http.client
import json
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache

from cn_affiliate_boards import match_terms, normalized, physical_title, product_matches, term_spec
from cn_retail_charts import shared_document
from sources import SourceError, read_public
from retail_taxonomy import compatible_scope, english_item_type, title_in_family


SURFACE="https://www.diuji.com/hot.html"
BASE="https://www.diuji.com/api/hot-rank?type=2h&tab="
BEIJING=timezone(timedelta(hours=8))
# The provider's visible tab labels and physical top-level Taobao taxonomy labels.
TABS={
    "all":("全部","all DiuJi affiliate products",("all coupon products",),()),
    "beauty":("美妆","beauty",("beauty","cosmetics","skincare","美妆","护肤"),("彩妆/香水/美妆工具","美容护肤/美体/精油","美发护发/假发","洗护清洁剂/卫生巾/纸/香薰")),
    "baby":("母婴","baby goods",("baby","baby goods","maternity","母婴","婴儿"),("婴童用品","童装/婴儿装/亲子装","玩具/童车/益智/早教/游乐设备","奶粉/辅食/营养品/零食","尿片/洗护/喂哺/推车床")),
    "food":("美食","food",("food","snacks","groceries","食品","零食","美食"),("零食/坚果/特产","咖啡/麦片/冲饮","水产肉类/新鲜蔬果/熟食","粮油米面/南北干货/调味品","茶","酒类")),
    "clothes":("服饰","clothing",("clothing","fashion","apparel","衣服","服装","服饰"),("女装/女士精品","男装","女鞋","流行男鞋","服饰配件/皮带/帽子/围巾","运动服/休闲服装")),
    "underwear":("内衣","underwear",("underwear","lingerie","内衣"),("女士内衣/男士内衣/家居服",)),
    "digital":("数码家电","electronics and appliances",("electronics","appliances","gadgets","数码","家电"),("3C数码配件","厨房电器","大家电","生活电器","影音电器","手机","电脑硬件/显示器/电脑周边")),
    "fun":("文娱","books and entertainment goods",("books","entertainment goods","文娱","图书","书籍"),("书籍/杂志/报纸","办公设备/耗材/相关服务","文具电教/文化用品/商务用品","乐器/吉他/钢琴/配件")),
}
MERCHANTS={"Taobao":0,"Tmall":1}
CHARTS=[
    {"id":f"diuji-{merchant.lower()}-{tab}-2h","platform":"DiuJi","category":category,"categoryLabel":label,"aliases":aliases,
     "url":BASE+tab+"&page=1","metricType":"sales","merchantPlatforms":[merchant],"merchantOnly":merchant,
     "boardTab":tab,"usesSourceRank":True,"physical":True,"physicalOnly":True,"period":"last 2 hours","default":True}
    for tab,(label,category,aliases,_) in TABS.items() for merchant in MERCHANTS
]
BY_ID={s["id"]:s for s in CHARTS}
ENDPOINTS={s["url"] for s in CHARTS}
# Require a concrete physical noun appropriate to the source category. A good category,
# picture, price or unit of measure alone does not establish a shippable product.
CLOTHING=r"羽绒服|外套|上衣|针织衫|爬服|哈衣|内衣|内裤|棉服|衬衫|短袖|裤|袜|裙|拖鞋|靴|运动鞋|皮带|围巾|手套|帽子|\b(?:shirt|jacket|dress)\b"
GOODS={
    "beauty":r"纹绣保鲜膜|面膜|眼霜|润肤|身体乳|护手霜|乳液|面霜|防晒霜|洁面|口红|粉底|香水|眼影|卸妆|洗发|护发素|牙膏|\b(?:body lotion|lipstick)\b",
    "food":r"巧克力|糖果|坚果|饼干|糕点|薯片|脐橙|牛奶|奶粉|咖啡|麦片|大米|茶叶|鸡蛋|果汁|面条|面包|速溶|大豆|酱油|火腿|牛肉|\b(?:chocolate|coffee|tea leaves)\b",
    "clothes":CLOTHING,"underwear":CLOTHING+"|文胸|背心|家居服|保暖衣",
    "baby":CLOTHING+r"|纸巾|面巾纸|纸尿裤|奶瓶|奶粉|婴儿车|推车|尿不湿|毛绒玩具|积木|玩偶|尿垫|\bbaby bottle\b",
    "digital":r"数据线|充电线|充电器|电源|干鞋器|烘鞋器|吸尘器|耳机|蓝牙音箱|手机壳|智能手机|电水壶|显示器|冰箱|路由器|电饭煲|\b(?:headphones|kettle|charging cable)\b",
    "fun":r"测试卷|试卷|套卷|书籍|纸质书|精装|平装|绘本|图书|钢笔|中性笔|打印机|钢琴|吉他|\bprinted book\b",
}
OTHER_CATEGORIES=((r"钓鱼|垂钓|户外",r"鱼线轮|渔线轮|纺车轮|鱼竿|钓竿|帐篷|露营椅|登山包|\bfishing reel\b"),
                  (r"宠物",r"宠物航空箱|宠物外出包|宠物运输箱|猫砂盆|猫抓板|犬粮|猫粮|\bpet carrier\b"),
                  (r"家居|家装|厨房|家纺|居家",r"杯子|保温杯|水杯|餐具|床单|枕套|沙发|收纳箱|抹布|水壶|纸巾|垃圾袋|保鲜膜|\bmug\b"))
TAB_FAMILIES = {"beauty":("hb-3",),"baby":("bt","aa-1","tg-5"),"food":("fb-1","fb-2"),
                "clothes":("aa",),"underwear":("aa-1",),"digital":("el","co","hg-9","hg-11-7"),
                "fun":("me-1","os","ae-2")}
OTHER_FAMILIES = ((r"宠物",("ap-2",)),(r"运动|体育|户外|垂钓|钓鱼",("sg",)),
                  (r"家居|厨房|家装|居家|家纺|园艺",("hg","fr")),(r"玩具",("tg-5",)),
                  (r"五金|工具",("ha",)),(r"汽车",("vp-1",)),(r"箱包",("lb",)),
                  (r"乐器|手工艺",("ae-2",)),(r"文具|办公",("os",)))
SERVICE=re.compile(r"预约|到店(?:体验|服务)|课程|学习账号|账号出租|线上代办|电子资料|电子版|网盘|激活|提货券|兑换券|券包|代充|游戏币|美容服务|优惠资格|储值|点卡")
TERM_TABS={
    "beauty":r"beauty|skincare|cosmetic|lotion|lipstick|makeup|美妆|护肤|面膜|口红|保鲜膜",
    "baby":r"baby|infant|stroller|婴儿|纸尿裤|奶瓶|母婴","food":r"food|snack|chocolate|coffee|水果|零食|巧克力|咖啡",
    "clothes":r"shirt|dress|clothing|apparel|jacket|羽绒服|上衣|裙子","underwear":r"underwear|lingerie|内衣|内裤",
    "digital":r"electronic|earbud|phone|cable|charger|kettle|earphone|耳机|手机|数据线|电水壶","fun":r"book|stationery|pen\b|图书|书籍|文具|试卷",
}


def catalog_for_terms(terms,boards):
    terms=match_terms(terms)
    if not terms:return []
    wanted={"all"}
    for tab,pattern in TERM_TABS.items():
        if any(re.search(pattern,t,re.I) for t in terms):wanted.add(tab)
        if len(wanted)>=3:break
    return [(term_spec(spec,terms),fetch_chart) for spec,_ in boards if spec.get("id") in BY_ID and spec["boardTab"] in wanted]


def read_chart(url,until):
    if url not in ENDPOINTS and url!=SURFACE:raise SourceError("Unknown DiuJi chart endpoint.")
    def guard(hop):
        if hop!=url:raise SourceError("The DiuJi chart redirected away from the named public endpoint.")
    try:
        final,body=read_public(url,guard=guard,json_data=url!=SURFACE,limit=400_000,until=until,socket_timeout=8)
    except (OSError,ValueError,UnicodeError,http.client.HTTPException) as exc:
        raise SourceError("The public DiuJi chart is unavailable.") from exc
    if final!=url:raise SourceError("The response did not come from the requested DiuJi endpoint.")
    return body


@lru_cache(maxsize=2)
def surface_tabs(html):
    required=("淘宝天猫","淘宝联盟","x.deal_id?'唯品会':(x.tmall?'天猫':'淘宝')","fmtSales(x.s2h)","d.items[0].ut",
              "const startRank=1;","rk=(i+startRank)","/api/hot-rank?type=")
    if not all(term in html for term in required):raise SourceError("The original board did not confirm its retailer, rank, time and sales labels.")
    return dict(re.findall(r'<button\b[^>]*\bdata-tab="([a-z]+)"[^>]*>([^<>]+)</button>',html))


def published_time(raw,checked):
    if raw in (None,""):return None
    if not isinstance(raw,str) or not re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d",raw):
        raise SourceError("The publisher's update date is ambiguous.")
    stamp=datetime.strptime(raw,"%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING)
    if stamp>checked:raise SourceError("The publisher's update is ahead of the page check.")
    return stamp


def matching_item(item,spec):
    if not isinstance(item,dict) or item.get("deal_id") or type(item.get("tmall")) is not int or item["tmall"]!=MERCHANTS[spec["merchantOnly"]]:
        return False
    tab=spec["boardTab"]
    cat=item.get("cat1")
    if not isinstance(cat,str) or not 1<=len(cat)<=120:return False
    source_tabs=[key for key in GOODS if (tab=="all" or tab==key) and cat in TABS[key][3]]
    patterns=[GOODS[key] for key in source_tabs]
    families=[family for key in source_tabs for family in TAB_FAMILIES[key]]
    if tab=="all":patterns.extend(nouns for labels,nouns in OTHER_CATEGORIES if re.search(labels,cat))
    if tab=="all":families.extend(family for labels,ids in OTHER_FAMILIES if re.search(labels,cat) for family in ids)
    title=item.get("n")
    short=item.get("sn") or ""
    if not isinstance(title,str) or not 2<=len(title.strip())<=450 or not isinstance(short,str) or len(short)>450:return False
    text=title+" "+short
    terms=spec.get("matchTerms") or ()
    return (physical_title(text) and not SERVICE.search(text)
            and (any(re.search(pattern,title,re.I) for pattern in patterns) or title_in_family(title,families))
            and compatible_scope(terms,families) and product_matches(title,terms)
            and isinstance(item.get("k"),str) and bool(re.fullmatch(r"[a-fA-F0-9]{32}",item["k"]))
            and type(item.get("s2h")) is int and 0<item["s2h"]<=1_000_000_000)


def extract(spec,body,checked_at,*,price_fields=False):
    doc=json.loads(body)
    if not isinstance(doc,dict) or doc.get("ok") is not True or type(doc.get("page")) is not int or doc["page"]!=1:
        raise SourceError("The requested first chart page is missing.")
    rows=doc.get("items")
    if not isinstance(rows,list) or not 1<=len(rows)<=100 or type(doc.get("size")) is not int or not len(rows)<=doc["size"]<=100 or type(doc.get("total")) is not int or doc["total"]<len(rows):
        raise SourceError("The publisher did not return a bounded first page of products.")
    if not all(isinstance(r,dict) for r in rows):raise SourceError("The chart positions could not be read consistently.")
    matches=[(index,r) for index,r in enumerate(rows) if matching_item(r,spec)]
    if not matches:raise SourceError("No positively identified physical listing matched this marketplace and product scope.")
    checked=datetime.fromisoformat(checked_at.replace("Z","+00:00"))
    board_update=published_time(rows[0].get("ut"),checked)
    observations=[]
    for index,item in matches:
        if sum(r.get("k")==item["k"] for r in rows)!=1:
            continue
        try:
            row=item_observation(spec,index,item,len(rows),doc["total"],len(matches),board_update,checked,checked_at)
        except (ValueError,SourceError):
            continue
        price=item.get("now")
        if price_fields and isinstance(price,str) and re.fullmatch(r"\d{1,8}(?:\.\d{1,2})?",price) and Decimal(price)>0:
            condition=item.get("c")
            if isinstance(condition,str) and len(condition)<=150:
                row.update(displayPrice=f"¥{Decimal(price):.2f}",priceLocator=f"items[{index}].now (k={item['k']}); hot.html 到手 price",
                           offerCondition=condition.strip() or "No discount condition displayed",
                           priceTerms="Consumer offer as displayed. Checkout eligibility, quantity, freight and ISO currency code unconfirmed.")
        observations.append(row)
    if not observations:raise SourceError("No unique, correctly dated listing could be identified on this chart.")
    lead,*others=observations
    lead["additionalRows"]=others
    return lead


def item_observation(spec,i,item,page_size,total,matched,board_update,checked,checked_at):
    rank=i+1; merchant=spec["merchantOnly"]; label=spec["categoryLabel"]
    item_update=published_time(item.get("ut"),checked)
    position=f'items[{i}] (k={item["k"]}; printed position {rank})'
    sales=item["s2h"]
    row={"product":item["n"].strip(),"productUrl":None,"shortTitle":item.get("sn"),"sourceCategory":item["cat1"],
         "platform":"DiuJi","country":"China","category":spec["category"],"chartId":spec["id"],"chartUrl":spec["url"],"chartPageUrl":SURFACE,
         "chartTitle":"丢记 · 2小时热推 · "+label,"rank":rank,"sourceRank":rank,"sourcePosition":rank,"matchedRows":matched,
         "recordLocator":position+".n (full title); .sn (display title); .cat1 = "+item["cat1"],"checkedAt":checked_at,
         "retailer":merchant,"retailerLocator":position+f'.tmall = {item["tmall"]}; hot.html retailer badge',
         "metric":"printed position on DiuJi's two-hour Taobao/Tmall affiliate chart","metricType":"sales",
         "period":"last 2 hours","rollingHours":2,"signal":f"{sales:,} sales reported in the last 2 hours",
         "signalValue":sales,"signalUnit":"sales reported in 2 hours","signalLocator":position+f".s2h = {sales}",
         "detail":f"DiuJi lists this {merchant} item at position {rank} on page 1 ({page_size} of {total} listings). "
                  "The count covers the publisher's two-hour affiliate sales signal. Equal counts can occupy different positions. "
                  "The exact measurement cutoff and marketplace-wide sales are unpublished."}
    row["department"]=next((TABS[key][1] for key in GOODS if item["cat1"] in TABS[key][3]),item["cat1"])
    families=[family for key in GOODS if item["cat1"] in TABS[key][3] for family in TAB_FAMILIES[key]]
    families.extend(family for pattern,ids in OTHER_FAMILIES if re.search(pattern,item["cat1"]) for family in ids)
    hint=english_item_type(row["product"],families)
    if hint:row["itemType"]=hint
    if isinstance(item.get("shop"),str) and item["shop"].strip():row["shop"]=item["shop"].strip()[:180]
    if board_update:row.update(chartUpdatedAt=board_update.isoformat(),publicationDate=board_update.date().isoformat(),dateLocator="items[0].ut (board update shown on hot.html)")
    if item_update:row["rowUpdatedAt"]=item_update.isoformat()
    times=[t for t in (board_update,item_update) if t]
    if times:
        # Neither a new header nor an absent timestamp can renew an older dated observation.
        row["observationDate"]=min(times).date().isoformat()
        row["dateLocator"]="; ".join(filter(None,[row.get("dateLocator"),f"{position}.ut (listing update)" if item_update else None]))
        row["detail"]+=" Board update: "+(board_update.isoformat() if board_update else "unpublished")+". Listing update: "+(item_update.isoformat() if item_update else "unpublished")+"."
    return row


def fetch_chart(spec):
    base=BY_ID.get(spec.get("baseChartId") if spec.get("termFiltered") else spec.get("id"))
    if not base:raise SourceError("Unknown DiuJi chart.")
    if spec.get("termFiltered"):
        terms=spec.get("matchTerms")
        if (not isinstance(terms,(tuple,list)) or not 1<=len(terms)<=22 or
                any(not isinstance(t,str) or not 2<=len(t)<=85 or normalized(t)!=t or re.search(r"https?://|[@\r\n<>]",t) for t in terms)):
            raise SourceError("Invalid DiuJi title filter.")
        base=term_spec(base,tuple(terms))
        if base["id"]!=spec.get("id"):raise SourceError("The requested product-title filter changed.")
    until=time.monotonic()+16; batch=spec.get("_readBatch")
    surface,_=shared_document(SURFACE,until,batch,read_chart)
    if surface_tabs(surface).get(base["boardTab"])!=base["categoryLabel"]:raise SourceError("The requested tab was not published on the current chart.")
    body,checked=shared_document(base["url"],until,batch,read_chart)
    price_fields=all(fragment in surface for fragment in ("到手","¥${Number(x.now).toFixed(2)}","需用券","x.c"))
    return extract(base,body,checked,price_fields=price_fields)

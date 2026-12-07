"""Verified rows from TaoKeYi's public two-hour affiliate sales chart."""
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urljoin

from cn_affiliate_boards import match_terms, normalized, physical_title, product_matches, term_spec
from cn_market_charts import ChartPage, only
from cn_retail_charts import shared_document
from sources import SourceError


URL = "https://www.tky.com/goods/ranking"
# The publisher's category tabs can be empty. These are explicit title filters
# on the published all-category list, so we retain its original position.
CATEGORIES = (
    ("all", "all physical products", (), ()),
    ("beauty", "beauty and personal care", ("beauty","cosmetics","personal care","美妆","个护"), ("眉笔","唇泥","口红","面膜","粉底","唇膏","洗面奶","防晒霜","卸妆","睫毛膏","护肤霜")),
    ("household", "household goods", ("home","household","home textiles","cleaning","家居","居家","日用"), ("抽纸","纸巾","洗衣液","洗衣凝珠","洗洁精","保鲜膜","垃圾袋","棉柔巾","被罩","被套","被芯","毛巾","牙刷")),
    ("food", "food and drinks", ("snacks","food","drinks","食品","零食","饮品"), ("酸奶","纯奶","牛奶","咖啡","曲奇","面包","方便面","麦片","燕麦","大米","果汁","食用油","鸡蛋","肉干","零食")),
    ("fashion", "clothing and footwear", ("clothing","fashion","footwear","shoes","服装","鞋","女装","男装"), ("棉袜","毛圈袜","跑步鞋","运动鞋","连衣裙","羽绒服","针织衫","保暖内衣","牛仔裤")),
    ("electronics", "consumer electronics", ("electronics","gadgets","appliances","数码","家电"), ("耳机","平板电脑","智能手表","蓝牙音箱","电动剃须刀","空气炸锅","路由器")),
)
CHARTS = [{"id":f"taokeyi-{merchant.lower()}-{key}-2h", "platform":"TaoKeYi", "category":label,
           "categoryLabel":label, "merchantPlatforms":[merchant], "merchantOnly":merchant,
           "aliases":aliases, "titleFilters":filters, "url":URL, "metricType":"sales",
           "period":"last 2 hours", "physical":True, "usesSourceRank":True, "default":key!="all"}
          for merchant in ("Tmall","Taobao") for key,label,aliases,filters in CATEGORIES]
PARSE_LOCK = threading.Lock()
MARKET_ICONS = {("ico_tmall","天猫"):"Tmall", ("ico_chaoshi","天猫超市"):"Tmall",
                ("ico_taobao","淘宝"):"Taobao"}


def catalog_for_terms(terms, boards):
    terms = match_terms(terms)
    merchants = {spec.get("merchantOnly") for spec,_ in boards if spec["platform"]=="TaoKeYi"}
    return [(term_spec(spec,terms),fetch_chart) for spec in CHARTS
            if terms and not spec["titleFilters"] and spec["merchantOnly"] in merchants]


def row_data(tile):
    box = only(tile.elements(css="choices_list_title"),"two-hour count")
    count = only(box.elements("span","choices_list_num"),"sales value").text()
    if not re.fullmatch(r"(?:[1-9]\d{0,8}|[1-9]\d{0,2}(?:,\d{3}){1,2})",count) or re.sub(r"\s+","",box.text())!="近2小时销量"+count+"件":
        return None
    rank = only(tile.elements(css="goods_ranking_index"),"displayed chart position").text()
    if not re.fullmatch(r"[1-9]\d{0,2}",rank):
        return None
    label = only(tile.elements(css="goods_item_title"),"product label")
    anchor = only(label.elements("a"),"product link")
    title = anchor.text()
    item = tile.attrs.get("data-id","")
    if (not re.fullmatch(r"[1-9]\d{0,13}",item) or anchor.attrs.get("href")!="detail?id="+item
            or not 2<=len(title)<=270 or not physical_title(title)):
        return None
    merchants = {merchant for icon in tile.elements(css="goods_ico_img")
                 for (cls,text),merchant in MARKET_ICONS.items()
                 if cls in icon.classes and icon.attrs.get("data-title")==text}
    if len(merchants)!=1:
        return None
    return int(rank),merchants.pop(),title,item,count


@lru_cache(maxsize=1)
def parse_board(page):
    doc = ChartPage(page).root
    tab = only((tab for tab in doc.elements("div","ranking_nav")
                for tab in tab.elements("li") if tab.attrs.get("data-id")=="0"),"sales chart tab")
    if (only(doc.elements("title"),"chart page title").text()!="实时销量排行榜-淘客易" or
            only(tab.elements("h4"),"chart heading").text()!="实时销量榜" or
            only(tab.elements("em"),"measurement window").text()!="近2小时销量排行榜"):
        raise SourceError("TaoKeYi did not return its public rolling sales chart.")
    listing = only(doc.elements("div","itemlist"),"ranked product list")
    tiles = list(listing.elements("li","choices_list"))
    if not 1<=len(tiles)<=150:
        raise SourceError("TaoKeYi did not return its ranked product listings.")
    seen = set()
    records = []
    for tile in tiles:
        try:
            row = row_data(tile)
        except ValueError:
            continue
        if row:
            if row[0] in seen:
                raise SourceError("Two products had the same displayed source position.")
            seen.add(row[0])
            records.append(row)
    return tuple(sorted(records))


def record_from_page(spec, page, checked):
    with PARSE_LOCK:
        rows = parse_board(page)
    for rank,market,title,item,count in rows:
        if market!=spec["merchantOnly"] or not product_matches(title,spec.get("matchTerms",())):
            continue
        if spec["titleFilters"] and not any(word in title for word in spec["titleFilters"]):
            continue
        locator = f'div.itemlist > li.choices_list[data-id="{item}"]'
        numeric = int(count.replace(",",""))
        return {"product":title,"marketplace":market,"retailer":market,"rank":rank,"sourceRank":rank,"sourcePosition":rank,
                "chartTitle":"淘客易 · 实时销量榜 · 近2小时销量排行榜","chartUrl":URL,
                "productUrl":urljoin(URL,"detail?id="+item),"period":"last 2 hours","rollingHours":2,
                "recordLocator":locator+f" .goods_ranking_index em = {rank}; .goods_item_title a",
                "metric":"displayed position on TaoKeYi’s two-hour affiliate sales chart",
                "signal":f"{numeric:,} units reported in the last 2 hours","signalValue":count,
                "signalUnit":"units reported in 2 hours","signalLocator":locator+" .choices_list_title .choices_list_num",
                "checkedAt":checked,"chartId":spec["id"],"platform":spec["platform"],"category":spec["category"],
                "country":"China","metricType":"sales","usesSourceRank":True,
                "detail":f"TaoKeYi identifies {market} on the product row. Position #{rank} belongs to the publisher’s all-category affiliate chart. The title matches the selected scope. The exact cutoff is unpublished."}
    raise SourceError("TaoKeYi did not show a ranked physical listing with the requested marketplace badge and title.")


def fetch_chart(spec):
    base = next((x for x in CHARTS if x["id"]==spec.get("baseChartId",spec.get("id"))),None)
    if base is None:
        raise ValueError("Unsupported TaoKeYi chart.")
    if spec.get("baseChartId"):
        terms = spec.get("matchTerms")
        if not isinstance(terms,(tuple,list)) or not 1<=len(terms)<=22 or not all(
            isinstance(t,str) and 2<=len(t)<=85 and normalized(t)==t and not re.search(r"https?://|[@\r\n<>]",t) for t in terms
        ):
            raise ValueError("Invalid TaoKeYi product filter.")
        base = term_spec(base,tuple(terms))
        if base["id"]!=spec.get("id"):
            raise ValueError("The TaoKeYi product filter changed.")
    page,checked = shared_document(URL,time.monotonic()+8,spec.get("_readBatch"))
    return record_from_page(base,page,checked)

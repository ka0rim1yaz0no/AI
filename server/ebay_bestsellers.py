"""Read eBay's own category bestseller charts and retain their published scope."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import os
import re
import time
from urllib.parse import unquote, urljoin, urlsplit

from cn_market_charts import ChartPage
from sources import SourceError, SourceHTTPError, now, read_public


ORIGIN = "https://www.ebay.com"
DIRECTORY = ORIGIN + "/n/all-categories"
# These are first-party category identifiers, never cached product winners.
CATEGORIES = (
    ("Sewing Machines & Sergers","Sewing-Machines-Sergers/3118/bn_7714181","sewing|sewing machine|sewing machines|sewing machinery|缝纫机"),
    ("Espresso & Cappuccino Machines","Espresso-Cappuccino-Machines/38252/bn_2711418","espresso|cappuccino|espresso machines?|espresso makers?|cappuccino machines?|espresso and cappuccino machines?|意式咖啡机"),
    ("Washing Machines","Washing-Machines/71256/bn_3241856","washing machines?|laundry machines?|washers?|洗衣机"),
    ("CNC Metalworking Machining Centers & Milling Machines","CNC-Metalworking-Machining-Centers-Milling-Machines/258084/bn_7115664185","cnc|cnc machines?|cnc mills?|cnc milling machines?|cnc metalworking machinery|数控铣床|数控机床|cnc铣床"),
    ("Rowing Machines","Rowing-Machines/28060/bn_1939049","rowing machines?|indoor rowers?|rowing|划船机"),
    ("Commercial Laser Engraving Machines","Commercial-Laser-Engraving-Machines/46744/bn_7115517385","(?:commercial )?laser engrav(?:ing machines?|ers?)|激光雕刻机"),
    ("3D Printers","3D-Printers/183063/bn_55162971","3d printers?|3d printing machines?|3d打印机"),
    ("Countertop Ice Makers","Countertop-Ice-Makers/122929/bn_3234053","countertop ice makers?|countertop ice machines?|台式制冰机"),
    ("Fishing Reels","Fishing-Reels/261030/bn_1972737","fishing reels?|渔轮|钓鱼轮"),
    ("Cell Phones & Smartphones","Cell-Phones-Smartphones/9355/bn_320094","cell phones?|smartphones?|mobile phones?|phones?|手机|智能手机"),
    ("Headphones","Headphones/112529/bn_879608","headphones?|耳机"),
    ("Consumer Electronics","Consumer-Electronics/293/bn_1865552","(?:consumer )?electronics|消费电子|电子产品"),
    ("Industrial Sewing Machines","Industrial-Sewing-Machines/26256/bn_16563205","industrial sewing(?: machin(?:es?|ery))?|commercial sewing machines?|工业缝纫机|工业用缝纫机"),
    ("Cordless Drills","Cordless-Drills/184655/bn_7893682","cordless drills?|充电电钻|无线电钻"),
    ("Angle Grinders","Angle-Grinders/42275/bn_7109852447","angle grinders?|角磨机"),
    ("Air Compressors","Air-Compressors/30506/bn_2313588","air compressors?|空气压缩机|空压机"),
    ("Power Tools","Power-Tools/3247/bn_2310272","power tools?|electric power tools?|电动工具"),
)
BY_CATEGORY = {name:(path,aliases) for name,path,aliases in CATEGORIES}
BOARD = re.compile(r"^/(t|b)/([A-Za-z0-9%-]+/[1-9]\d{0,6}/bn_\d{4,14})/?$")
PRODUCT = re.compile(r"^/p/(?:(?:[^/?#]+)/)?(\d{5,16})/?$")
MACHINE_SCOPE = re.compile(r"(?:(?:physical )?(?:machines?|machinery|machineries|machine products?)|机器|机械|机械设备|机床)")
INDUSTRIAL_SCOPE = re.compile(r"(?:(?:industrial|factory|manufacturing) (?:machines?|machinery|machineries|equipment)|工业(?:机器|机械|设备)|工厂设备)")
HARDWARE_SCOPE = re.compile(r"(?:hardware|(?:hardware|workshop) (?:machines?|machinery|equipment|tools?)|五金(?:机械|设备|工具)?)")
HARDWARE_CATEGORIES = ("Cordless Drills", "Angle Grinders", "Air Compressors", "CNC Metalworking Machining Centers & Milling Machines", "Commercial Laser Engraving Machines")
FITNESS_SCOPE = re.compile(r"(?:(?:fitness|gym|exercise) (?:machines?|machinery|equipment)|健身(?:机器|机械|器材|设备))")
ANALYSIS_TAIL = re.compile(
    r"\b(?:and|then)\s+(?:(?:give|show|include|calculate|estimate|check)(?: me)?\s+)?(?:its|the)\s+"
    r"(?=(?:complete\s+)?(?:price|profit|tax(?:es)?|shipping|(?:landed |import )?costs?|details|information)\b)", re.I)
FUNCTION_WORDS = re.compile(
    r"\b(?:what(?:'s)?|whats|which|how|about|specifically|specif(?:y|ic)|can|could|would|you|please|tell|me|i|want|to|know|show|give|find|are|is|was|"
    r"has|have|had|does|do|a|an|the|of|and|among|in|on|for|from|by|at|now|currently|right|today|yesterday|"
    r"this|last|past|week|month|year|during|within|days?|ebay(?:\.com)?|u\.s\.?a?\.?|us|usa|united states|american|"
    r"best[ -]?sell(?:er(?:s)?|ing)|best|bestselling|single|number|no|one|top|first|rank(?:ed|s|ing)?|most|"
    r"highest|popular|sold|sale[s]?|sell(?:s|ing)?|buy|bought|purchased|product[s]?|items?|category|categories|"
    r"marketplace|market|storefront|website|webpage|site|check|lists?|winners?|lead(?:s|ing)?|all|across|overall|globally)\b|#\s*\d+",
    re.I)
CHINESE_FILLER=re.compile(r"在|美国|易贝|亿贝|请问|请|告诉我|帮我|查询|查看|给我|是什么|什么|哪一个|哪个|哪种|有哪些|过去|目前|现在|今天|今日|最近|第一名?|榜首|销量最高|销量最好|卖得最好|卖得最多|最畅销|畅销榜|最热销|销量|畅销|销售|产品|商品|类目|分类|排行(?:榜)?|卖家|的|上")
FOREIGN = re.compile(r"\b(?:china|chinese|uk|united kingdom|britain|germany|german|europe|australia|canada|japan|worldwide|global(?:ly)?)\b|中国|英国|全球|加拿大|日本|澳大利亚|德国",re.I)
PARTS=re.compile(r"\b(?:replacement|spare parts?|parts only|accessor(?:y|ies)|for parts|parts for|housing|control board|wire connector|replacement motor|pump assembly|remote control|enclosure printed accent parts|end mill holder|hose|tablets?|cleaner for|needle plate|bobbin case|portafilter|gasket|foot pedal|seal kit|ball bearing|drive belt|repair kit|water filter|cable assembly)\b",re.I)
MACHINE_NAME = (r"sewing|serger|embroidery machine|quilting machine",r"espresso|cappuccino|coffee (?:machine|maker)|barista",
                r"wash(?:ing[ -]machine|er)|laundry machine",r"milling|mill(?:/drill)?[ -]machine|machining center|cnc (?:mill|router)",
                r"rowing|rower",r"engraver|laser (?:cut|engrav)",r"3d print",r"ice(?:-| )(?:maker|making|machine)")
TOOL_NAME = {"Cordless Drills": r"drill", "Angle Grinders": r"grinder", "Air Compressors": r"compressor|inflator"}
TOOL_PARTS = re.compile(r"\b(?:regulator|dipstick|grinding wheels?|discs? only|drill bits?|chuck|battery only|charger only)\b", re.I)
ORDINAL=re.compile(r"\b(?:rank(?:ed)?|number|no\.?)\s*#?\s*(\d{1,3})\b|#\s*(\d{1,3})\b|第\s*(\d{1,3})\s*名?",re.I)
CHALLENGE=re.compile(r"captcha|access denied|security measure|robot check|pardon our interruption|verify (?:you|your)|checking your browser|security verification",re.I)


def words(text):
    return " ".join(re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+",str(text).lower()))


def fixed_category(url):
    try:parts=urlsplit(url or "")
    except ValueError:return None
    if parts.scheme!="https" or parts.netloc.lower() not in {"www.ebay.com","ebay.com"} or parts.query:return None
    return BOARD.fullmatch(parts.path)


def category_scope(query,url=None):
    text=str(query or "")[:450]
    link=re.search(r"https?://[^\s<>]+",text)
    source=url or (link[0].rstrip("?.!,。") if link else "")
    text=re.sub(r"https?://[^\s<>]+"," ",text).strip()
    text=text.splitlines()[0] if text else ""
    text=ANALYSIS_TAIL.split(text,1)[0]
    text=re.sub(r"\b(?:when it comes to|in terms of|as (?:it )?relates to)\b"," ",text,flags=re.I)
    number=ORDINAL.search(text)
    rank=int(next(g for g in number.groups() if g)) if number else 1
    subject=ORDINAL.sub(" ",text)
    subject=re.sub(r"\btop[ -]+\d{1,3}\b"," ",subject,flags=re.I)
    normalized=words(FUNCTION_WORDS.sub(" ",CHINESE_FILLER.sub(" ",subject)))
    result={"scopeKind":"unresolved","term":normalized,"categories":[],"market":"eBay US","requestedRank":rank}
    if not 1<=rank<=10:
        result["reason"]="The live category check supports published positions 1 through 10."
        return result
    if FOREIGN.search(text):
        result["reason"]="The requested geography requires a separate market or buyer/seller-location record."
        return result
    board=fixed_category(source)
    if source and not board and source.rstrip("/") not in {ORIGIN,"https://ebay.com"}:
        result["reason"]="The supplied URL does not identify an unfiltered eBay US bestseller category."
        return result
    chosen=next((name for name,_,aliases in CATEGORIES if re.fullmatch(aliases,normalized,re.I) or words(name)==normalized),None)
    if board:
        path=board[2]
        label=next((name for name,slug,_ in CATEGORIES if slug==path),unquote(path.split("/")[0]).replace("-"," "))
        if normalized and normalized!=words(label) and chosen!=label:
            result["reason"]="The requested category or filter differs from the linked category."
            return result
        return {**result,"categories":[label],"scopeKind":"category","path":path,"linkedMode":board[1]}
    if chosen:
        return {**result,"scopeKind":"category","categories":[chosen]}
    if INDUSTRIAL_SCOPE.fullmatch(normalized):
        return {**result,"scopeKind":"broad-machinery","categories":[CATEGORIES[i][0] for i in (3,5,12)]}
    if HARDWARE_SCOPE.fullmatch(normalized):
        return {**result,"scopeKind":"broad-machinery","categories":list(HARDWARE_CATEGORIES)}
    if FITNESS_SCOPE.fullmatch(normalized):
        return {**result,"scopeKind":"broad-machinery","categories":["Rowing Machines"]}
    if MACHINE_SCOPE.fullmatch(normalized):
        return {**result,"scopeKind":"broad-machinery","categories":[x[0] for x in CATEGORIES[:5]]}
    if not normalized:
        return {**result,"scopeKind":"broad","categories":[CATEGORIES[i][0] for i in (0,1,4,8,9)]}
    return result


def checked(label,url,status,reason,stamp=None):
    return {"publisher":"eBay","sourceName":"eBay","category":label,"url":url,"status":status,"reason":reason,"checkedAt":stamp or now()}


def fetch_document(url,deadline):
    def guard(target):
        if target.rstrip("/")!=url.rstrip("/"):
            raise SourceError("eBay redirected away from the requested public category record.")
    _,body=read_public(url,guard=guard,until=deadline,limit=3_500_000)
    root=ChartPage(body).root
    if any(CHALLENGE.search(x.text()) for tag in ("title","h1") for x in root.elements(tag)):
        raise SourceError("eBay requested interactive access verification.")
    return root


def product_link(value):
    if not isinstance(value,str):return None
    parts=urlsplit(urljoin(ORIGIN,value))
    match=PRODUCT.fullmatch(parts.path)
    if parts.scheme=="https" and parts.netloc.lower() in {"ebay.com","www.ebay.com"} and match:
        return ORIGIN+"/p/"+match[1]
    return None


def one(nodes,message):
    found=list(nodes)
    if len(found)!=1:raise SourceError(message)
    return found[0]


def check_machine(name,title):
    machine_type=next((MACHINE_NAME[i] for i,row in enumerate(CATEGORIES[:8]) if row[0]==name),None)
    if name=="Industrial Sewing Machines":machine_type=MACHINE_NAME[0]
    if name in TOOL_NAME:
        machine_type=TOOL_NAME[name]
        if TOOL_PARTS.search(title):
            raise SourceError("The published entry is a hardware accessory or replacement part.")
    if machine_type and (PARTS.search(title) or not re.search(machine_type,title,re.I)):
        raise SourceError("The published entry did not identify a complete machine of the requested type. The whole-machine rank is unconfirmed.")


def product_record(name,title,link,chart,locator,kind,rank,position):
    if not link or not 3<=len(title)<=300 or "\ufffd" in title or not title.strip():
        raise SourceError("The displayed product lacks a readable name or an exact eBay catalog record.")
    check_machine(name,title)
    return {"product":title,"productUrl":link,"category":name,"chartUrl":chart,"recordUrl":chart,"recordLocator":locator,
            "rank":rank if kind=="publisher-rank" else None,"position":position,"rankType":kind,"checkedAt":now(),
            "period":None,"metric":"Published eBay US category bestseller rank" if kind=="publisher-rank" else "Display order in eBay’s Best selling module",
            "market":"eBay US","salesCount":None,
            "conditions":"eBay publishes this category placement. The sales measurement window, units sold and transaction prices are undisclosed."}


def numbered(root,url,expected,rank=1):
    headline=one(root.elements("h1"),"One publisher category heading is required.").text()
    match=re.fullmatch(r"Best selling products\s*:\s*Best\s+(.+)",headline,re.I)
    if not match or words(match[1])!=words(expected):
        raise SourceError("The heading did not match the requested eBay bestseller category.")
    pivot=[a for a in root.elements("a") if a.text().casefold()=="bestselling" and
           urljoin(ORIGIN,a.attrs.get("href","")).rstrip("/")==url.rstrip("/")]
    if not pivot:raise SourceError("The page did not identify the selected Bestselling chart.")
    grid=one(root.elements(css="x-prp-top-products_grid"),"A single numbered eBay product grid is required.")
    winners=[]
    for position,card in enumerate(grid.elements(css="x-card"),1):
        labels=[n.text() for r in card.elements(css="x-card_label") for n in r.elements(css="clipped")]
        if f"Rank {rank}" not in labels:continue
        if labels!=[f"Rank {rank}"]:raise SourceError("The product displayed conflicting ranks.")
        numeric=[node.text() for label in card.elements(css="x-card_label") for node in label.elements() if node.attrs.get("aria-hidden")=="true" and node.text().isdigit()]
        if numeric and set(numeric)!={str(rank)}:raise SourceError("The visible and accessible ranks disagree.")
        anchor=one((a for a in card.elements("a") if list(a.elements(css="x-card_details-title"))),"The rank needs one linked product title.")
        title=one(anchor.elements(css="x-card_details-title"),"The ranked card did not identify a single title.").text()
        winners.append((title,product_link(anchor.attrs.get("href")),position))
    title,link,position=one(winners,f"The category did not publish one unambiguous Rank {rank} catalog product.")
    return product_record(match[1],title,link,url,f"h1 {headline} > .x-prp-top-products_grid .x-card with .x-card_label .clipped = Rank {rank} > linked .x-card_details-title","publisher-rank",rank,position)


def module_first(root,url,expected,rank=1):
    name=one(root.elements("h1"),"The category page did not provide exactly one heading.").text()
    if words(name)!=words(expected):raise SourceError("The published category differed from the requested category.")
    sections=[region for region in root.elements("section") if any(h.text().casefold()=="best selling" for h in region.elements("h2"))]
    region=one(sections,"The category did not expose an isolated Best selling module.")
    seen=set()
    for anchor in region.elements("a"):
        href=product_link(anchor.attrs.get("href"))
        if not href or href in seen:continue
        seen.add(href)
        if len(seen)!=rank:continue
        titles=[h.text() for h in anchor.elements("h3") if h.text()]
        if not titles:titles=[image.attrs.get("alt") for image in anchor.elements("img") if image.attrs.get("alt")]
        if not titles:raise SourceError("The first linked module product did not identify its exact name.")
        title=one(set(titles),"Conflicting names were attached to the first module product.")
        return product_record(name,title,href,url,f"h1 {name} > section headed Best selling > linked eBay catalog product at display position {rank}","module-order",None,rank)
    raise SourceError("The Best selling module contained no verifiable product records.")


def lookup_category(term,deadline):
    if not re.fullmatch(r"[\w -]{3,60}",term) or len(term.split())>7:return [],[]
    try:
        root=fetch_document(DIRECTORY,deadline)
        choices={}
        for a in root.elements("a"):
            link=urljoin(ORIGIN,a.attrs.get("href") or "")
            board=fixed_category(link)
            if not board or words(a.text()) not in {term,term+"s",term.rstrip("s")}:continue
            if words(unquote(board[2].split("/")[0]).replace("-"," "))!=words(a.text()):continue
            choices[board[2]]=a.text()
        if len(choices)==1:
            path,name=next(iter(choices.items()))
            return [(name,path)],[checked(term,DIRECTORY,"opened","Matched one exact native eBay category link.")]
        return [],[checked(term,DIRECTORY,"opened-no-match","The directory did not expose a unique category matching all requested terms.")]
    except (SourceError,ValueError,OSError,http.client.HTTPException) as err:
        return [],[checked(term,DIRECTORY,"unavailable",str(err))]


def read_category(spec,deadline,mode,rank):
    name,path=spec
    chart=ORIGIN+"/"+mode+"/"+path
    attempts=[]
    try:
        root=fetch_document(chart,deadline)
        row=numbered(root,chart,name,rank) if mode=="t" else module_first(root,chart,name,rank)
        attempts.append(checked(name,chart,"confirmed","Verified "+row["metric"]+".",row["checkedAt"]))
        return [row],attempts
    except (SourceError,ValueError,OSError,http.client.HTTPException) as err:
        attempts.append(checked(name,chart,"unavailable",str(err)))
        # Permission failures and challenges are terminal for that requested source.
        if mode=="t" and isinstance(err,SourceHTTPError) and err.status in {404,410} and time.monotonic()<deadline:
            records,more=read_category(spec,deadline,"b",rank)
            return records,attempts+more
    return [],attempts


def category_rank(query,url=None,offline=False):
    scope=category_scope(query,url)
    result={**scope,"records":[],"attempts":[]}
    if offline or os.getenv("AISSISTLY_OFFLINE","").lower() in {"1","true","yes"} or scope.get("reason"):
        return result
    deadline=time.monotonic()+8
    specs=[(name,scope.get("path") or BY_CATEGORY[name][0]) for name in scope["categories"]]
    if not specs:
        specs,attempts=lookup_category(scope["term"],deadline)
        result["attempts"].extend(attempts)
        if specs:result.update(scopeKind="category",categories=[name for name,_ in specs])
    if specs:
        with ThreadPoolExecutor(max_workers=3) as pool:
            for rows,attempts in pool.map(lambda spec:read_category(spec,deadline,scope.get("linkedMode","t"),scope["requestedRank"]),specs):
                result["records"].extend(rows)
                result["attempts"].extend(attempts)
    return result

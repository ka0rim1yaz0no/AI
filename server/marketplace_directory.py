"""Marketplace research routes and the access boundaries of the supplied directory."""
import json
import os
import re
import threading
import time
from collections import OrderedDict
from hashlib import sha256
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlencode, urlsplit


FILE = Path(__file__).with_name("AISSISTLY_Marketplace_Reference_Directory.json")
MIC = "Made-in-China"
MIC_DISCOVERY = "https://www.made-in-china.com/suppliers-discovery/"
MIC_TERMS = "https://www.made-in-china.com/help/declaration/"
FALLBACK = "Attach a permitted quote or seller export, paste its dated details, or attach an authorized screenshot."
_LEAD_CACHE = OrderedDict()
_LEAD_LOCK = threading.Lock()
_LEAD_SLOTS = threading.BoundedSemaphore(2)
MIC_PRODUCT = re.compile(r"/product/[A-Za-z0-9]+/([\w.%~-]+)\.html", re.I)
WIPE_QUERY = re.compile(r"\bmake[\s-]*up(?:\s+(?:remover|removal|removing|cleansing))?\s+(?:wet\s+)?(?:wipes?|towelettes?)\b", re.I)

# Public store technology and a marketplace's permission to republish data are separate.
# These domains have specific reference or authorized routes in the directory.
RECORD_HOSTS = {
    "amazon.com": "Amazon", "amazon.cn": "Amazon", "bestbuy.com": "Best Buy",
    "etsy.com": "Etsy", "aliexpress.com": "AliExpress", "aliexpress.us": "AliExpress", "temu.com": "Temu",
    "facebook.com": "Facebook Marketplace", "tiktokshop.com": "TikTok Shop",
    "made-in-china.com": MIC, "1688.com": "1688 (阿里巴巴)", "alibaba.com": "Alibaba.com",
    "jd.com": "JD.com (京东)", "tmall.com": "Tmall", "taobao.com": "Taobao",
    "pinduoduo.com": "Pinduoduo (拼多多)", "yangkeduo.com": "Pinduoduo (拼多多)",
    "douyin.com": "Douyin (抖音电商)", "jinritemai.com": "Douyin (抖音电商)",
    "xiaohongshu.com": "Xiaohongshu (小红书/RED)", "kuaishou.com": "Kuaishou (快手)",
    "kwaishop.com": "Kuaishou (快手)", "suning.com": "Suning (苏宁)", "vip.com": "Vipshop (唯品会)",
    "walmart.com": "Walmart", "target.com": "Target", "homedepot.com": "Home Depot",
    "lowes.com": "Lowe's", "costco.com": "Costco", "newegg.com": "Newegg", "shein.com": "SHEIN Marketplace",
    "mercari.com": "Mercari", "poshmark.com": "Poshmark", "wayfair.com": "Wayfair",
    "globalsources.com": "Global Sources", "dhgate.com": "DHgate", "faire.com": "Faire",
    "cjdropshipping.com": "CJdropshipping", "dsers.com": "DSers", "printful.com": "Printful",
    "thomasnet.com": "Thomasnet", "wholesalecentral.com": "Wholesale Central",
}
TOPIC = re.compile(r"\b(?:suppliers?|wholesale|manufacturers?|source|sourcing|factory|factories|RFQ)\b|供应商|批发|工厂|货源|采购", re.I)
DROPSHIP = re.compile(r"drop[ -]?ship|print[ -]on[ -]demand|一件代发|按需印刷", re.I)
CATEGORY_MARKETS = (
    (r"camera|laptop|keyboard|display|computer|electronics|电脑|相机|显示器", ["Best Buy", "Newegg"]),
    (r"tool|drill|hardware|building|lumber|工具|电钻|建材", ["Home Depot", "Lowe's"]),
    (r"furniture|sofa|table|desk|家居|桌|沙发", ["Wayfair", "Target"]),
    (r"\b(?:snapbacks?|baseball (?:caps?|hats?)|headwear)\b|棒球帽|鸭舌帽", ["Shopify", "Poshmark", "Mercari"]),
    (r"shoe|dress|clothing|jeans|handbag|apparel|衣|鞋|服装", ["Poshmark", "SHEIN Marketplace"]),
    (r"grocery|beer|vodka|food|rice|snack|饮料|食品|零食", ["Walmart", "Costco"]),
)


@lru_cache(maxsize=1)
def directory():
    return json.loads(FILE.read_text(encoding="utf-8-sig"))


@lru_cache(maxsize=1)
def adapters():
    result = {}
    for row in directory()["sources"]:
        result.setdefault(row["platform"], []).append(row)
    return result


def access_mode(platform):
    if platform == "eBay":
        from ebay_auto import configured
        return "Authorized Browse and public charts" if configured() else "Public charts and authorized captures"
    if platform in ("JD.com (京东)", "Taobao", "Tmall"):
        return "Dated third-party chart samples and authorized captures"
    if platform == "WooCommerce":
        from woo_products import stores
        return "Configured public Store API" if stores() else "Store API available with a configured merchant"
    if platform in (MIC, "Alibaba.com"):
        return "Supplier link discovery and authorized quotes"
    if platform == "Shopify":
        return "Eligible independent storefronts and authorized exports"
    return "Reference and authorized records"


def catalog():
    doc = directory()
    return {"reviewedOn":doc["reviewed_on"], "scope":doc["scope"], "accessPolicy":doc["access_policy"],
            "offerFields":doc["normalized_offer_fields"],
            "platforms":[{"platform":name, "market":rows[0]["market"], "segment":rows[0]["segment"],
                          "status":access_mode(name), "operations":operating_scope(name,rows),
                          "references":rows} for name, rows in adapters().items()]}


def operating_scope(platform, rows):
    modes = list(dict.fromkeys(row["access"] for row in rows))
    operations = {"accessModes":modes,
                  "fields":[row["can_support"] for row in rows],
                  "authentication":[directory()["access_policy"][mode] for mode in modes],
                  "currencies":"Read the currency on each exact listing, export or quote.",
                  "pagination":"Manual selection or authorized export.",
                  "limits":"Account and program limits depend on the publisher. Reference routes incur no API requests.",
                  "freshness":"Use the record's observation date, offer validity and market.",
                  "errors":FALLBACK,
                  "retention":"Directory links are reusable references. Store only authorized evidence in the owner's chat or report and follow the publisher's retention terms."}
    if platform == "WooCommerce":
        operations.update(pagination="First three search results per configured store. Open one matching product detail.",
                          limits="Up to two stores per destination per lookup, two public GETs per store, six seconds per store.",
                          freshness="Exact product price observed at retrieval. Eligibility and stock checked on the detail record.")
    elif platform == "Alibaba.com":
        operations.update(pagination="Up to five public product or supplier links from the search index.",
                          limits="Three bounded index searches. No automated requests for quotes.",
                          freshness="Index check time only. Price, MOQ and shipping need a dated supplier record.")
    elif platform == MIC:
        operations.update(pagination="First page of public search results. Keep up to three candidate product links.",
                          limits="One discovery search. The official keyword and supplier directory links are always available.",
                          retention="Store URLs only. Supplier details and figures require a permitted independent written record.")
    elif platform == "eBay":
        operations.update(pagination="Bounded Browse sample. See server/ebay_auto.py for per-category limits.",
                          limits="Use the operator's approved free program allowance; access depends on the available keyset.")
    return operations


@lru_cache(maxsize=1)
def reference_urls():
    return {r["url"].rstrip("/") for rows in adapters().values() for r in rows if r["access"] == "public_reference"}


def platform_for_url(url):
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    return next((name for domain, name in RECORD_HOSTS.items() if host == domain or host.endswith("."+domain)), None)


def record_restriction(url):
    platform = platform_for_url(url)
    if not platform or url.rstrip("/") in reference_urls() or url.rstrip("/") == MIC_TERMS.rstrip("/"):
        return None
    return f"{platform} product data uses an authorized source-specific route. {FALLBACK}"


def mentions(query):
    found = []
    for name in adapters():
        simple = name.split(" (")[0]
        alternatives = [simple, *re.findall(r"[\u3400-\u9fff]+", name)]
        if name == MIC:
            alternatives += ["made in china.com", "中国制造网"]
        if name.startswith("JD.com"):
            alternatives.append("JD")
        alternatives += {"Taobao":["淘宝"],"Tmall":["天猫"],"Amazon":["亚马逊"],"Alibaba.com":["阿里巴巴国际站"],
                         "TikTok Shop":["TikTok商店"],"GS1":["GTIN"]}.get(name,[])
        if any(re.search(r"(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9])", query, re.I) for term in alternatives):
            found.append(name)
    return found


def select(product, direction, query="", budget=None):
    explicit = mentions(query)
    wholesale = bool(TOPIC.search(query))
    dropship = bool(DROPSHIP.search(query))
    china_source = direction == "CN_US"
    sourcing = ["Alibaba.com", MIC, "1688 (阿里巴巴)"] if china_source else ["Thomasnet", "Faire", "Wholesale Central"]
    market = ["eBay", "Amazon"] if china_source else ["JD.com (京东)", "Taobao", "Tmall"]
    specific = next((names for rule,names in CATEGORY_MARKETS if re.search(rule, product,re.I)), []) if china_source else []
    if dropship:
        candidates = ["CJdropshipping", "Printful", "DSers"]
    elif wholesale:
        candidates = sourcing
    else:
        candidates = [*specific, *market, *sourcing[:2 if china_source else 1], "WooCommerce"]
    topic = "supplier" if wholesale or dropship else "selling-price"
    selected = []
    for name in dict.fromkeys([*explicit, *candidates]):
        refs = adapters()[name]
        if budget is not None and name in sourcing:
            reason = "Check the quoted MOQ, price tier and cash requirement against the stated budget."
        elif name in explicit:
            reason = "Named in the research request."
        elif name in sourcing or dropship:
            reason = "Sourcing route for this origin or fulfillment model."
        else:
            reason = "Destination retail or category comparison."
        selected.append({"platform":name, "market":refs[0]["market"], "segment":refs[0]["segment"],
                         "reason":reason, "status":access_mode(name), "referenceIds":[r["id"] for r in refs]})
    return {"product":product, "direction":direction, "businessModel":"dropshipping" if dropship else "wholesale" if wholesale else "retail",
            "topic":topic, "platforms":selected, "directoryReviewedOn":directory()["reviewed_on"]}


def supplier_keyword(value):
    return WIPE_QUERY.sub("makeup remover wipes", str(value or "").replace('"', '')).strip()


def supplier_listing(value):
    from site_crawl import normalize

    safe = normalize(value)
    parts = urlsplit(safe)
    if (parts.scheme != "https" or not parts.hostname or not parts.hostname.endswith(".made-in-china.com")
            or not MIC_PRODUCT.fullmatch(parts.path) or parts.query):
        return ""
    return safe


def supplier_links(term, discover, *, refresh=False, until=None, finished_goods=False):
    """Retain only addresses returned by public search. Never retrieve seller data from MIC."""
    from sources import SourceError, now
    term = supplier_keyword(term)
    language = "zh-CN" if re.search(r"[\u3400-\u9fff]", term) else "en-US"
    cache_key = (discover, term.casefold(), language, finished_goods)
    with _LEAD_LOCK:
        hit = _LEAD_CACHE.get(cache_key)
        if hit and not refresh and time.monotonic() < hit[0]:
            return [dict(row) for row in hit[1]]
    if not _LEAD_SLOTS.acquire(blocking=False):
        raise SourceError("Supplier link discovery is busy. The official supplier search remains available.")
    try:
        timing = {"until":until} if until is not None else {}
        urls = discover("site:made-in-china.com/product/ " + term, language, limit=12, accept=supplier_listing, **timing)
    finally:
        _LEAD_SLOTS.release()
    from manufacturer_search import matches_finished_product
    accepted = {}
    for raw in urls:
        if safe := supplier_listing(raw):
            title = unquote(MIC_PRODUCT.fullmatch(urlsplit(safe).path)[1]).replace("-", " ")
            if not finished_goods or matches_finished_product(term, title):
                accepted[safe] = title[:250]
    checked = now()
    rows = [{"url":url, "status":"discovery-only", "platform":MIC, "discoveredAt":checked,
             "title":title} for url,title in list(accepted.items())[:5]]
    with _LEAD_LOCK:
        _LEAD_CACHE[cache_key] = (time.monotonic()+(600 if rows else 60), rows)
        _LEAD_CACHE.move_to_end(cache_key)
        if len(_LEAD_CACHE)>128:
            _LEAD_CACHE.popitem(last=False)
    return [dict(row) for row in rows]


def supplier_search_url(name):
    from evidence_prices import catalog_phrase
    name = supplier_keyword(name)
    if not catalog_phrase(name):
        return MIC_DISCOVERY
    # The publisher documents this link format at /aboutus/linktous/.
    return "https://www.made-in-china.com/companysearch.do?"+urlencode({"word":name,"subaction":"hunt","style":"b",
            "mode":"and","code":"0","comProvince":"nolimit","order":"0","isOpenCorrection":"1"})


def attach_plan(report, product, query, *, links=(), budget=None):
    plan = select(product, report["direction"], query, budget)
    plan["supplierLinks"] = list(links)
    if report["direction"] == "CN_US":
        plan["supplierSearchUrl"] = supplier_search_url(product)
    report["marketplaceResearch"] = plan
    checks = report.setdefault("referenceChecks", [])
    used = {c.get("id") for c in checks}
    def check(key, platform, url, reason, topic, status="Directory reference"):
        if key not in used:
            checks.append({"id":key,"url":url,"sourceName":platform,"status":status,"reason":reason,
                           "topicKey":topic,"topic":"Marketplace sourcing" if topic=="supplier" else "Destination marketplaces"})
            used.add(key)

    for route in plan["platforms"]:
        platform = route["platform"]
        records = adapters()[platform]
        topic = "supplier" if platform == MIC or plan["topic"] == "supplier" else "selling-price"
        # A report shows the most relevant entry. Every reference stays available in the directory.
        record = next((r for r in records if r["access"] in ("manual_reference","public_or_authorized","public_reference")), records[0])
        check(record["id"], platform+" · "+record["title"], record["url"],
              route["status"]+". "+record["can_support"]+" "+record["limitations"], topic)
        if platform == MIC:
            check("mic_supplier_discovery", "Made-in-China · supplier discovery", supplier_search_url(product),
                  "Find a supplier by category. Use the legal name and dated audit report to check the scope of its audit.", "supplier")
            for r in records[1:]:
                check(r["id"], platform+" · "+r["title"], r["url"], r["can_support"]+" "+r["limitations"], "supplier")
    for idx, lead in enumerate(links, 1):
        key = sha256(lead["url"].encode()).hexdigest()[:16]
        description = "The user supplied this product URL." if lead["status"]=="user-provided-link" else "Public search returned this product URL."
        check("mic_lead_"+key,"Made-in-China · candidate listing "+str(idx),lead["url"],
              description+" The supplier, exact variant, MOQ and price require an authorized record.",
              "supplier","Discovery link")
    return report


def platform_reference_request(payload, previous=None):
    """Answer access and comparison requests for reference-only channels from their own records."""
    from evidence_prices import catalog_phrase
    from sources import now

    query = payload.get("query","").strip()
    if payload.get("image") or len(query)>320 or "\n" in query or "://" in query:
        return None
    platforms = mentions(query)
    if not platforms:
        return None
    directory_question = bool(re.search(r"(?:which|what|show|list|check|available|supported).{0,38}(?:references|sources|integrations|data access)|(?:sources|references|access) (?:for|on)|数据来源|研究来源",query,re.I))
    managed = {"eBay","JD.com (京东)","Taobao","Tmall",MIC}
    if not directory_question and (not set(platforms)-managed or not re.search(
            r"\b(?:compare|find|source|cheapest|bestsell\w*|best[- ]selling|trending|best products|low competition)\b|对比|寻找|畅销|货源",query,re.I)):
        return None
    if not directory_question and managed.intersection(platforms) and not re.search(r"\bcompare\b|对比",query,re.I):
        return None
    # A priced private scenario, supplied transaction or specialized live chart has its own handler.
    if not directory_question and (re.search(r"\b(?:my quote|invoice|freight|tax|profit)\b|运费|报价单",query,re.I) or "@" in query):
        return None
    concrete = re.match(r"^(?:please\s+)?(?:compare|find|source)\s+(?:prices?\s+for\s+)?(.{2,90}?)\s+(?:across|on|from|between)\s+",query,re.I)
    if concrete and not directory_question:
        name = concrete[1].strip()
        if catalog_phrase(name) and not re.search(r"\b(?:products?|items?|suppliers?|affordable|cheap|best|trending|options|this|that)\b",name,re.I):
            from conversation import product_look
            return product_look(payload,previous,{"name":name,"kind":"user-named"})
    entries = [{"platform":platform, "status":access_mode(platform), "references":adapters()[platform]} for platform in platforms]
    stamp = now()
    answer = "Available sources for "+", ".join(platforms)+"."
    if not directory_question:
        answer += " The directory identifies where to check this request. A current product, rank or price needs an underlying listing, dated chart or authorized seller export."
    return {"kind":"trade","intent":"product","direction":payload["direction"],"query":query,"title":"Marketplace source coverage",
            "answer":answer,"checkedAt":stamp,"sections":[],"sources":[],"economicInputs":{},"inputSources":{},
            "platformCoverage":entries,"warnings":[],"clarifications":[],
            "decision":{"verdict":"Pending verification","reason":"These references describe source access and measurement scope.",
                        "risk":"No individual offer or sale is established by a directory entry.","next":"Open the corresponding record or import an authorized quote."}}


def sourcing_request(payload, previous=None):
    """An explicit platform question opens its own research route in the chat."""
    from evidence_prices import catalog_phrase
    from site_crawl import normalize
    from sources import SourceError, discover, now

    q = payload.get("query","").strip()
    if payload.get("image") or len(q)>450 or "\n" in q and re.search(r"[:,]\s*(?:USD|CNY)|\b(?:SKU|MOQ)\s*[:=]",q,re.I):
        return None
    urls = re.findall(r"https?://[^\s<>]+",q,re.I)
    direct = next((u for raw in urls if (u:=normalize(raw.rstrip(".,)"))) and platform_for_url(u) == MIC),None)
    explicit = mentions(q)
    earlier = (previous or {}).get("marketplaceResearch") or {}
    same_source = (earlier.get("route") == "made-in-china" and previous.get("direction") == payload.get("direction") and
                   not explicit and not urls and TOPIC.search(q))
    if not direct and MIC not in explicit and not same_source:
        return None
    name = ""
    text = re.sub(r"https?://[^\s<>]+|(?:www\.)?made[ -]in[ -]china(?:\.com)?|中国制造网"," ",q,flags=re.I)
    text = " ".join(text.split()).strip(" .?!,")
    text = re.sub(r"\b(?:on|from|at)\s+(?=for\b|of\b)","",text,flags=re.I)
    patterns = (r"(?:suppliers?|manufacturers?|quotes?|prices?|wholesalers?)\s+(?:of|for)\s+(.+?)",
                r"(?:search(?:\s+for)?|find|compare|source|check|look up)\s+(?:affordable\s+)?(.+?)",
                r"(?:寻找|查找|采购|搜索)(.+?)")
    for pattern in patterns:
        match = re.search(pattern+r"(?:\s+(?:on|from|at|in|suppliers?|manufacturers?)\s*$|[?!.]*$)",text,re.I)
        if match:
            candidate = re.sub(r"^(?:(?:china|chinese|a|an|the)\s+)+","", match[1],flags=re.I)
            candidate = re.sub(r"\s+(?:suppliers?|manufacturers?|wholesale)(?:\s+(?:on|from))?$|的?供应商$", "", candidate,flags=re.I).strip()
            if catalog_phrase(candidate) and not re.search(r"\b(?:products?|this|that|them|it|options|website|where|anything|suppliers?)\b",candidate,re.I):
                name = candidate
            break
    if not name and re.search(r"\b(?:this|that|it|same)\b|这款|该商品",text,re.I):
        prior = (previous or {}).get("investmentContext") or {}
        choices = prior.get("candidates") or []
        index = prior.get("selected")
        if type(index) is int and 0<= index<len(choices) and catalog_phrase(str(choices[index].get("name",""))):
            name = choices[index]["name"]
    if not name and (same_source or re.search(r"\b(?:this|that|it|same)\b|这款|该商品",text,re.I)):
        if earlier.get("route")=="made-in-china" and catalog_phrase(str(earlier.get("product") or "")):
            name = earlier["product"]
    links = []
    attempts = []
    stamp = now()
    if direct and re.fullmatch(r"/product/[A-Za-z0-9]+/[\w.%~-]+\.html", urlsplit(direct).path, re.I):
        links = [{"url":direct,"status":"user-provided-link","platform":MIC}]
    elif name and os.getenv("AISSISTLY_OFFLINE","").lower() not in ("1","yes","true"):
        try:
            links = supplier_links(name, discover, refresh=bool(payload.get("_freshSources")))
            reason = f"Public search returned {len(links)} candidate product links."
        except (SourceError,OSError,ValueError) as exc:
            reason = f"The public search was unavailable. {str(exc)[:160]}"
        attempts.append({"sourceName":"Made-in-China link discovery","url":MIC_DISCOVERY,"reason":reason})
    zh = bool(re.search(r"[\u3400-\u9fff]",q))
    subject = name or ("所选商品" if zh else "the product")
    answer = (f"{subject} 的中国制造网采购渠道。可通过供应商目录查找工厂，并核对供应商全称、审厂报告范围和有效日期。"
              "取得获准使用的书面报价后，可比较单价、起订量、价格区间和运费条款。" if zh else
              f"Made-in-China sourcing for {subject}. Use Supplier Discovery to find factories and the Audited Suppliers guide to check the scope and date of an audit. "
              "A permitted written quote or seller export can establish the unit price, MOQ, quantity tier and delivery terms.")
    if links:
        answer += (f" 找到了 {len(links)} 个待核对的商品链接。" if zh else f" There {'is' if len(links)==1 else 'are'} {len(links)} candidate listing link{'s' if len(links)!=1 else ''} to review.")
    report = {"kind":"trade","intent":"product","query":q,"title":"Made-in-China · "+subject,"direction":payload["direction"],
              "checkedAt":stamp,"answer":answer,"description":subject,"warnings":[],"clarifications":[],"sections":[],
              "economicInputs":{},"inputSources":{},"referenceTopics":["supplier"],"sources":[],"costSourceChecks":attempts,
              "decision":{"verdict":"Pending verification","reason":"A product link identifies a lead. The order price and supplier identity require a matching record.",
                          "next":"Match the dated supplier quotation to the legal entity, exact item and order terms."}}
    attach_plan(report,name,"Made-in-China supplier "+q,links=links)
    report["marketplaceResearch"]["route"]="made-in-china"
    # Guidance and discovery links are clickable in chat and never enter the financial inputs.
    records = [(supplier_search_url(name),"Search suppliers for "+name if name else "Supplier Discovery"),(adapters()[MIC][0]["url"],"Audited Suppliers guide"),
               (adapters()[MIC][1]["url"],"Easy Sourcing"),(MIC_TERMS,"Publisher permissions")]
    report["sources"] = [{"url":url,"title":title,"evidenceRole":"guidance"} for url,title in records]
    report["sources"].extend({"url":lead["url"],"title":"Candidate supplier listing","evidenceRole":"guidance"} for lead in links)
    if name:
        report["productCandidates"] = [{"name":name,"kind":"user-named"}]
    return report

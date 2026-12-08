"""Select trade authorities by intent and distinguish a source directory from evidence."""
import re
from datetime import datetime
from html import unescape
from urllib.parse import urljoin, urlsplit

from directory import CARRIER_QUOTES, carrier_quote_entries, directory_entries
from sources import SourceError, SourceHTTPError, clipped, discover, now, open_source, public


LABELS = {
    "us-duty": "U.S. duty", "cn-duty": "China duty and VAT", "selling-price": "Selling prices",
    "demand": "Demand and trends", "supplier": "Suppliers", "shipping-fees": "Freight and selling fees",
    "compliance": "Compliance", "ip": "Intellectual property",
}

SIGNS = {
    "duty": r"\b(?:dut(?:y|ies)|tariffs?|anti[- ]?dumping|countervailing|AD[/ -]?CVD|exclusions?|HTS(?:US)?|HS codes?|chapter 99|VAT|value.added tax|consumption tax|tax(?:able)? base|customs value)\b|关税|增值税|反倾销|计税",
    "selling-price": r"\b(?:selling prices?|retail prices?|comparable (?:price|sale)s?|asking prices?|completed sales?|sold (?:price|listing|comparable)s?|accepted offers?|coupons?|eBay Product Research|JD(?:\.com)?|best offers?)\b|成交价|售价|京东|券后价",
    "demand": r"\b(?:demand|trends?|trending|seasonality|competition|search interest|sales rank|BSR|Baidu Index|Google Trends|NBS|Census|bilateral trade|market size)\b|需求|趋势|百度指数|零售额",
    "supplier": r"\b(?:suppliers?|manufacturers?|sourcing|RFQs?|factories|factory|registry|registered name|legal identity|bank beneficiary|payee|Thomasnet|NASS|Alibaba|business registration)\b|供应商|工厂|海关注册|信用代码|收款人",
    "shipping-fees": r"\b(?:freight|shipping|fulfill?ment|fulfilment|marketplace fees?|referral fees?|selling fees?|DHL|myDHLi|sea freight|air freight|door.to.door|delivery quote|dimensional weight|FBA|couriers?|postage)\b|运费|海运|空运|佣金|履约|承运商|物流公司|快递公司",
    "compliance": r"\b(?:compliance|certificat(?:e|es|ion|ions)|restrictions?|safety standards?|CPSC|FDA|CNCA|CCC|BIS|EAR|ECCN|CSL|screen(?:ing|ed)? (?:the |our )?(?:supplier|parties)|restricted parties|end.use|export controls?)\b|认证|强制性|出口管制|标准|合规",
    "ip": r"\b(?:intellectual property|IP (?:rights|risks?|clearance)|trademarks?|patents?|USPTO|CNIPA|WIPO|PATENTSCOPE|brand (?:rights|registration)|design rights?)\b|商标|专利|知识产权",
}

NATURAL = {
    "duty": r"\b(?:import taxes?|customs charges?|tax(?:es)? (?:will I|at (?:the )?border)|HS (?:line|heading|classification)|classif(?:y|ication) (?:this|the) (?:item|product))\b",
    "selling-price": r"\b(?:buyers?|customers?|people)\s+(?:will\s+)?(?:actually\s+|really\s+|usually\s+)?pay\b|\b(?:sell (?:it|this|them) for|realistic (?:sale )?price|sales price|how much (?:will|would|do).{0,32}\bpay)\b",
    "demand": r"\b(?:is (?:there|anyone) (?:a market|buying)|actually selling|people (?:buying|searching)|buying interest|buyers want|growing (?:market|interest)|trade flows?)\b",
    "supplier": r"\b(?:who (?:makes|manufactures|supplies)|legitimate (?:company|business)|find a (?:maker|vendor)|verify (?:this|the) (?:seller|vendor))\b",
    "shipping-fees": r"\b(?:ship(?:ment|ping)? costs?|cost to ship|marketplace (?:take|charge)|channel fees?|exchange rates?|FX|USD (?:to|per) CNY|CNY (?:to|per) USD)\b",
    "compliance": r"\b(?:legally (?:ship|sell|export|import)|(?:legal|allowed|permitted) to (?:import|ship|sell|export)|is (?:this|it) legal|can (?:I|we) (?:legally )?export|licenses? (?:needed|required)|regulated products?)\b",
    "ip": r"\b(?:IP (?:issues?|concerns?|problems?|checks?|infringement)|infring(?:e(?:ment)?|ing)|protected (?:brand|design))\b",
}

NEXT = {
    "us-duty": "Match the product to a dated HTS tariff line, then check additional measures, exclusion scope and any Commerce AD/CVD order for the named producer and exporter.",
    "cn-duty": "Match the China Customs line to the governing MOF notice on the entry date. Check the VAT law and any applicable consumption tax before applying a rate.",
    "selling-price": "Match the exact variant, pack, condition, sales channel, observation date and delivery terms before using a selling price.",
    "demand": "Choose the exact keyword or comparable product, geography and time window. Record the metric measured by each source.",
    "supplier": "Match the legal name and registration identifier to the quote and bank payee. Ask for manufacturing evidence for the quoted model.",
    "shipping-fees": "Obtain a dated route-specific quote with cartons, dimensions, chargeable weight and coverage. Check selling-channel category and fulfillment fees separately.",
    "compliance": "Check the model, materials, intended use, manufacturing origin, destination, end use and named parties against the relevant regulations.",
    "ip": "Search the brand, owner, product design and technical claims in the destination. Save each registration or publication, territory and current legal status.",
}

ACCESS_HELP = "Supply an authorized export, pasted record or screenshot with its date and conditions."
QUOTE_HELP = "Paste or upload the dated quote with carrier, service, route, carton or container details, chargeable weight, currency, validity and included charges."
SHIPPING_REQUEST = re.compile(r"\b(?:freight|shipping|parcels?|shipping lines?|couriers?|postage|carrier quotes?|delivery quotes?|ship(?:ment)? costs?|cost to ship|LCL|FCL)\b|运费|海运|空运|物流|快递|承运商",re.I)
CARRIER_ALIASES = {key: aliases for key, name, aliases, *_ in CARRIER_QUOTES}
CARRIER_ALIASES.update(freight_express=r"\bDHL(?: Express)?\b(?! Global Forwarding)|敦豪(?!货运)",
                       freight_air_sea=r"\b(?:myDHLi|DHL Global Forwarding)\b|敦豪货运")
CARRIER_MENTION = re.compile("|".join(aliases for key, aliases in CARRIER_ALIASES.items() if key not in {"freight_ups","freight_ems"}),re.I)
PARCEL = re.compile(r"\b(?:express parcel|express shipping|express delivery|parcels?|small packages?|postal|postage)\b|小包|邮寄|快递",re.I)
AIR = re.compile(r"\b(?:air (?:freight|cargo)|airlift)\b|空运",re.I)
OCEAN = re.compile(r"\b(?:sea (?:freight|cargo)|ocean|LCL|FCL|shipping lines?|(?:shipping|freight) containers?)\b|海运|集装箱|拼箱|整柜",re.I)
ORIGINAL_CARRIER_MODES = {"freight_express":("parcel",),"freight_air_sea":("air","ocean")}
MANUAL = {"us_trade_orders","cn_customs","us_safety","cn_cert","cn_enterprise","cn_customs_firm","us_entity",
          "supply_cn","supply_us","us_sold","cn_asking","us_bsr","us_google","cn_baidu","freight_express",
          "freight_air_sea","fee_amazon","ip_us_mark","ip_us_patent","ip_cn","ip_wipo_tm","ip_wipo_pat"}


CROSS_BORDER_TERMS = {
    "duty": r"完税价格|进口税|消费税|税则号列|商品归类|海关税号",
    "selling-price": r"挂牌价|实付价|成交均价|可比售价",
    "demand": r"环比增长|季节性需求|搜索热度|品类增速",
    "supplier": r"供货商|生产厂商|营业执照|收款主体|阶梯报价",
    "shipping-fees": r"计费重量|体积重|拼箱运价|包裹邮费|销售佣金|平台手续费",
    "compliance": r"产品安全标准|出口许可|准入要求|强制认证",
    "ip": r"侵权风险|注册商标|外观设计权",
}


def topics_for(text, direction):
    query = str(text or "").strip()
    result = []
    for key, pattern in SIGNS.items():
        if re.search(pattern+"|"+NATURAL[key]+"|"+CROSS_BORDER_TERMS[key], query, re.I):
            result.append(("us-duty" if direction == "CN_US" else "cn-duty") if key == "duty" else key)
        elif key=="shipping-fees" and CARRIER_MENTION.search(query):
            result.append(key)
    if "ip" in result and "supplier" in result:
        supplier_asked=re.search(NATURAL["supplier"]+r"|\b(?:supplier|vendor|factory).{0,18}(?:registry|legitimate|legal (?:name|entity)|registration|registered|verified|verification|real\b)|供应商.{0,8}(?:注册|核实|是否真实)",query,re.I)
        if not supplier_asked and re.search(r"\b(?:supplier|vendor|manufacturer)(?:['’]s|s['’])\s+(?:[a-z-]{1,20}\s+){0,2}(?:logo|brand|mark|design|label|name)\b|供应商的(?:标志|标识|商标|品牌|设计)",query,re.I):
            result.remove("supplier")
        result.remove("ip")
        result.insert(0,"ip")
    return result


def question_part(query):
    """Quote fields do not change which question the user asked."""
    lines = [s.strip() for s in (query or "").splitlines() if s.strip()]
    for s in reversed(lines):
        if re.match(r"^question\s*[:：=]",s,re.I):
            return re.split(r"[:：=]",s,1)[1].strip()
        if not re.match(r"^[\w /()-]{1,48}\s*[:：=]",s):
            return s
    return ""


def authority_host(url):
    host = (urlsplit(url).hostname or "").lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def belongs(url, entry):
    try:
        host = authority_host(url)
        official = authority_host(entry["url"])
        return bool(official and (host == official or host.endswith("."+official)))
    except (ValueError, KeyError):
        return False


def source_matches(entry, query):
    """A named source takes priority within the chosen topic, including fee schedules."""
    if (aliases:=CARRIER_ALIASES.get(entry.get("id"))):
        return bool(re.search(aliases,query,re.I))
    name = entry["name"].lower()
    tokens = [s for s in re.findall(r"[a-z][a-z0-9]+",name) if len(s)>2 and s not in {
        "china","united","states","national","office","product","research","with","international","trade",
        "public","data","commission","and","the","state","administration","guide","search","register",
        "tariff","tariffs","import","exports","imports","rates","fees","additional","service","portal",
    }]
    return any(re.search(r"\b"+re.escape(token)+r"\b",query,re.I) for token in tokens)


def manual_reason(entry):
    if entry.get("modes"):
        return QUOTE_HELP
    access = str(entry.get("access","")).lower()
    if entry["id"] in MANUAL or re.search(r"manual|login|sign.in|account|quote|captcha|export required|javascript|interactive|credential|request", access):
        return QUOTE_HELP if re.search(r"quote|rfq",access+" "+entry["name"].lower()) else ACCESS_HELP
    return ""


def shipping_modes(query):
    return {mode for mode,pattern in (("parcel",PARCEL),("air",AIR),("ocean",OCEAN)) if pattern.search(query)}


def reference_plan(direction, topics, query, focus=""):
    demand_route = direction
    if focus=="buyers" and re.search(r"in China|Chinese buyers|中国",query,re.I):
        demand_route="US_CN"
    if focus=="buyers" and re.search(r"in (?:the )?(?:USA|United States)|American buyers",query,re.I):
        demand_route="CN_US"
    catalog=directory_entries()
    if "shipping-fees" in topics and (SHIPPING_REQUEST.search(query) or CARRIER_MENTION.search(query)):
        modes=shipping_modes(query)
        catalog=[e for e in [*catalog,*carrier_quote_entries()]
                 if not modes or not (services:=e.get("modes") or ORIGINAL_CARRIER_MODES.get(e["id"])) or
                 modes.intersection(services) or source_matches(e,query)]
    entries = [e for e in catalog if e.get("route","both") in
               (demand_route if e["topic"]=="demand" else direction,"both") and (not topics or e["topic"] in topics)]
    active = [dict(id=e["id"], topic=LABELS.get(e["topic"],e["topic"]), topicKey=e["topic"], sourceName=e["name"],
                   url=e["url"], recordUrl=e.get("recordUrl"), checks=list(e["checks"]), access=e.get("access",""), status="Manual check" if manual_reason(e) else "Not checked",
                   reason=manual_reason(e) or "Starting point for the check. A matching dated record is still needed.",
                   **({"shippingModes":list(modes)} if (modes:=e.get("modes") or ORIGINAL_CARRIER_MODES.get(e["id"])) else {}))
              for e in entries]
    active.sort(key=lambda e: (topics.index(e["topicKey"]) if topics else (list(LABELS)+[e["topicKey"]]).index(e["topicKey"]),
                              not source_matches({"id":e["id"],"name":e["sourceName"]},query)))
    return active


def access_barrier(error):
    return ((isinstance(error,SourceHTTPError) and error.status in (401,403,407,429,451))
            or bool(re.search(r"captcha|access denied|sign.in required|login required|requested verification|rate.limit",
                              str(error),re.I)))


def guidance_search(check, subject, query, fresh=False):
    entry = {"name":check["sourceName"],"url":check["url"]}
    disclosure = " ".join(check["checks"])
    subject = clipped(subject,85) if subject and "@" not in subject and not re.search(r"https?://",subject) else ""
    # Only product terms and research keywords leave the host. Quote documents and messages stay local.
    host = authority_host(check["url"])
    language = "zh-CN" if host.endswith(".cn") or host.endswith(".gov.cn") else "en-US"
    keywords = clipped(disclosure,105)
    candidates = []
    if subject and host:
        search = f"site:{host} {subject} {keywords}"
        try:
            candidates = [s for s in discover(search,language) if belongs(s,entry)]
        except SourceError:
            pass
    urls=dict.fromkeys([*candidates[:3 if fresh else 1],check["url"]])
    attempts=[]
    for url in urls:
        try:
            page = open_source(url, subject or keywords)
        except SourceError as exc:
            attempts.append({"url":url,"status":"unavailable","reason":clipped(exc,180)})
            # An explicit access restriction stops this authority's lookup.
            if access_barrier(exc):
                raise
            continue
        if belongs(page["url"],entry):
            return {**page,"attempts":[*attempts,{"url":page["url"],"status":"opened"}]}
        attempts.append({"url":url,"status":"unavailable","reason":"Redirect did not preserve the authority."})
    last=attempts[-1]["reason"] if attempts else "No eligible document URL."
    raise SourceError(f"No document from this authority could be opened ({len(attempts)} attempted). {last}")


def census_observation(url, direction):
    final, html = public(url)
    if urlsplit(final).scheme!="https" or not belongs(final,{"url":url}) or urlsplit(final).hostname not in ("census.gov","www.census.gov"):
        raise SourceError("The trade table did not resolve to the Census Bureau.")
    stamp=now()
    text = unescape(re.sub(r"<[^>]*>"," ",html))
    if not re.search(r"millions of U\.S\. dollars",text,re.I) or not re.search(r"trade in goods with China",text,re.I):
        raise SourceError("The Census table's country or units could not be confirmed.")
    dates, exports, imports = {}, 1, 2
    headings_ok = False
    for raw in re.findall(r"<tr\b[^>]*>(.*?)</tr>",html,re.I|re.S):
        cells = [clipped(unescape(re.sub("<[^>]*>"," ",c)),100) for c in re.findall(r"<t[hd]\b[^>]*>(.*?)</t[hd]>",raw,re.I|re.S)]
        if [c.lower() for c in cells[:3]] == ["month","exports","imports"]:
            headings_ok=True
            continue
        if not headings_ok or len(cells)<3:
            continue
        try:
            period=datetime.strptime(cells[0], "%B %Y")
            amount=cells[imports if direction=="CN_US" else exports]
            if period.strftime("%Y-%m")<stamp[:7] and re.fullmatch(r"[\d,]+(?:\.\d+)?",amount):
                dates.setdefault(period,set()).add(amount)
        except ValueError:
            continue
    if not dates:
        raise SourceError("No dated bilateral import/export row was readable in the Census table.")
    month=max(dates)
    if len(dates[month])!=1:
        raise SourceError("The latest completed month contains conflicting Census figures for this direction.")
    observation=next(iter(dates[month]))
    label="U.S. goods imports from China" if direction=="CN_US" else "U.S. goods exports to China"
    row = {"label":label,"value":f"USD {observation} million","currency":"USD","unit":"million USD per month","country":"USA and China",
           "recordLocator":f"Census trade in goods with China, {month:%B %Y}, {'Imports' if direction=='CN_US' else 'Exports'} column",
           "status":"sourced","source":final,"checkedAt":stamp,"effectiveDate":month.strftime("%Y-%m"),
           "variant":"All merchandise categories","quantity":"All reported goods on this route",
           "conditions":"Nominal monthly trade in goods, not seasonally adjusted. Category-wide trade context cannot establish retail demand for an individual SKU."}
    return {"title":"U.S. Census Bureau · Trade in goods with China", "url":final,"checkedAt":stamp,
            "text":f"{label} in {month:%B %Y}: USD {observation} million.","items":[row],
            "scope":"This monthly total covers all bilateral merchandise. A commodity-specific query or authorized export is needed for the target category."}


def reference_calls(checks, topics, term, query, direction, fresh=False):
    if fresh and not topics:
        topics=list(dict.fromkeys(c["topicKey"] for c in checks))
    if not topics:
        return []
    calls = []
    for topic in topics:
        candidates=[c for c in checks if c["topicKey"]==topic]
        # Exact data series takes a separate path from the generic reference opener.
        census=next((c for c in candidates if c["id"]=="trade_us" and c.get("recordUrl")),None)
        if census:
            calls.append(("reference:"+census["id"],census_observation,(census["recordUrl"],direction)))
        nbs=next((c for c in candidates if c["id"]=="cn_nbs"),None)
        if nbs:
            calls.append(("reference:cn_nbs",nbs_observation,(nbs["url"],)))
        vat=next((c for c in candidates if c["id"]=="cn_vat"),None)
        if vat:
            calls.append(("reference:cn_vat",vat_provision,(vat["url"],)))
        candidates=[c for c in candidates if c["status"]!="Manual check" and c["id"] not in ("trade_us","trade_un","cn_nbs","fx_usd","cn_vat")]
        for check in candidates if fresh else candidates[:2]:
            calls.append(("reference:"+check["id"],guidance_search,(check,term,query,fresh)))
    return calls if fresh else calls[:5]


def attach_reference(report, key, result, error):
    check=next((c for c in report["referenceChecks"] if c["id"]==key),None)
    if not check:
        return
    if error:
        check.update(status="Unavailable",reason=f"{error} {ACCESS_HELP}",checkedAt=now())
        return
    rows=result.pop("items",[])
    if result.get("attempts"):
        check["attempts"]=result.pop("attempts")
    status="Record found" if rows else "Reference opened"
    explanation=result.get("scope") or ("A dated data-series observation was read. The scope is shown with the figure." if rows else
                 "An official reference page was opened. Product applicability, rates, clearance and transaction terms still need exact records.")
    check.update(status=status,checkedAt=result["checkedAt"],evidenceUrl=result["url"],evidenceText=result.get("text",""),reason=explanation)
    page={**result,"purpose":check["topic"],"referenceId":key,"evidenceRole":"specific record" if rows else "guidance"}
    if all(s.get("url")!=page["url"] for s in report["sources"]):
        report["sources"].append(page)
    if rows:
        report["sections"].append({"title":check["topic"]+" observations","items":rows})


def align_existing_records(report):
    for check in report["referenceChecks"]:
        if check["status"] in ("Record found","User-provided"):
            continue
        for page in report["sources"]:
            url=page.get("url","")
            if not page.get("checkedAt"):
                continue
            if "hts.usitc.gov/reststop/exportList?" in url and check["id"]=="us_hts":
                check.update(status="Record found",checkedAt=page["checkedAt"],evidenceUrl=url,evidenceText=page["text"],
                             reason="The exact published heading was opened. Product classification, edition, exclusions, Chapter 99 and AD/CVD still require separate confirmation.")
                break
            if check["id"]=="trade_un" and authority_host(url)=="comtradeapi.un.org" and "/preview/" in url:
                check.update(status="Record found",checkedAt=page["checkedAt"],evidenceUrl=url,evidenceText=page["text"],
                             reason="A dated observation matched the submitted HS category, importer, trade partner and flow. It measures aggregate import value.")
                break
            if check["id"]=="fx_usd" and authority_host(url)=="federalreserve.gov" and page.get("rate"):
                check.update(status="Record found",checkedAt=page["checkedAt"],evidenceUrl=url,evidenceText=page["text"],
                             reason="A dated weekly H.10 release supplied the CNY per USD observation. Settlement and customs rates need separate confirmation.")
                break
            if page.get("offers") and check["id"]=="cn_asking" and (authority_host(url)=="jd.com" or authority_host(url).endswith(".jd.com")):
                check.update(status="Record found",checkedAt=page["checkedAt"],evidenceUrl=url,evidenceText=page["text"],
                             reason="The underlying listing exposed a currency-qualified asking price. Completed sale and coupon eligibility require separate evidence.")
                break


def attach_user_reference(report, fields):
    ref_id=fields.get("source id") or fields.get("directory id")
    citation=fields.get("evidence reference") or fields.get("record id") or fields.get("evidence url")
    observation=fields.get("observation date") or fields.get("quote date") or fields.get("effective date")
    claim=fields.get("evidence finding") or fields.get("evidence claim")
    if not all((ref_id,citation,observation,claim)) or not re.search(r"\b(?:19|20)\d{2}\b",observation):
        return
    check=next((v for v in report["referenceChecks"] if v["id"]==ref_id),None)
    if not check:
        return
    try:
        starting_point=citation.startswith(("https://","http://")) and (not urlsplit(citation).path.strip("/") or citation.rstrip("/")==check["url"].rstrip("/"))
    except ValueError:
        return
    if starting_point:
        locator=fields.get("record id") or fields.get("record number")
        if not locator or locator==citation:
            check["reason"]="The supplied URL is a starting point. Provide an exact record, dated authorized export, screenshot or quotation."
            return
        citation=locator+" · "+citation
    previous={k:check[k] for k in ("status","reason","checkedAt","evidenceText","evidenceUrl") if k in check}
    check.update(status="User-provided",reason="The user supplied a dated record and finding. Scope and authenticity need confirmation.",
                 checkedAt=report["checkedAt"],effectiveDate=observation,evidenceText=claim,reference=citation,original=previous)
    if citation.startswith(("https://","http://")):
        check["evidenceUrl"]=citation
    report["sections"].append({"title":"Submitted source record","items":[
        {"label":check["sourceName"],"value":claim,"source":citation,"status":"user-provided","checkedAt":report["checkedAt"],
         "observationDate":observation,"recordLocator":citation,"effectiveDate":fields.get("effective date") or fields.get("quote date"),
         "country":fields.get("country"),"currency":fields.get("currency"),
         "unit":fields.get("unit") or "Not supplied","quantity":fields.get("quantity") or "Not supplied",
         "variant":fields.get("variant") or "Not supplied","conditions":fields.get("conditions") or "Applicability requires confirmation."}]})



def article_text(html):
    return clipped(unescape(re.sub(r"<[^>]*>"," ",html)),1500)

def vat_provision(url, include_rates=False):
    final,html=public(url)
    plain=re.sub(r"\s+","",unescape(re.sub(r"<[^>]*>"," ",html)))
    article=re.search("第十四条(.{1,1200}?)第十五条",plain)
    effect=re.search(r"自(20\d{2})年(\d{1,2})月(\d{1,2})日起施行",plain)
    if not belongs(final,{"url":url}) or not effect or not article or not all(term in article[1] for term in
        ("进口货物","关税计税价格加上关税和消费税","国务院另有规定")):
        raise SourceError("The published text and effective date of the import provision could not be confirmed.")
    day=datetime(*map(int,effect.groups())).date().isoformat()
    fact=("Under Article 14 of the PRC VAT Law, the import VAT base generally includes the customs dutiable value, "
          "customs duty and applicable consumption tax, subject to separate State Council provisions.")
    row={"label":"Import VAT valuation provision","value":fact,"source":final,"status":"sourced","checkedAt":now(),
         "effectiveDate":day,"country":"China","recordLocator":"PRC VAT Law, Article 14 import paragraph and Article 38 commencement",
         "conditions":"The valuation provision establishes no product-specific VAT rate, consumption tax, exemption or customs duty."}
    items=[row]
    rate_article=re.search("第十条增值税税率[：:]?(.{1,1400}?)第十一条",plain) if include_rates else None
    if rate_article and re.search(r"（一）[^。]+进口货物，除本条第二项、第四项、第五项规定外，税率为百分之十三。",rate_article[1]):
        items.append({**row,"label":"China standard goods VAT rate","value":"13%",
                      "recordLocator":"PRC VAT Law, Article 10(1) · standard rate and exceptions",
                      "conditions":"Statutory standard rate for imported goods outside the exceptions in Article 10. This reference does not establish the product’s tax rate or the amount payable."})
    return {"title":"PRC VAT Law · Article 14","url":final,"checkedAt":row["checkedAt"],"text":fact,"items":items,
            "scope":"The law's effective date is "+day+". The applicable product line and tax rates still require an entry-date check."}


def nbs_observation(index):
    final, html=public(index)
    candidates=[]
    for href,title in re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',html,re.I|re.S):
        name=article_text(title)
        if re.search(r"Total Retail Sales of Consumer Goods|社会消费品零售总额",name,re.I):
            url=urljoin(final,href)
            if belongs(url,{"url":index}):
                candidates.append((url,name))
    if not candidates:
        raise SourceError("No dated retail sales release was linked from the NBS release index.")
    url,title=candidates[0]
    final, html=public(url)
    if not belongs(final,{"url":index}):
        raise SourceError("The release redirected away from NBS.")
    paragraphs=[article_text(p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>",html,re.I|re.S)]
    passage=next((p for p in paragraphs if re.search(r"retail sales of consumer goods|社会消费品零售总额",p,re.I)
                  and re.search(r"\d[\d,.]*\s*(?:billion|trillion|亿元|万亿元)",p,re.I)),None)
    if not passage or not re.search(r"\b20\d{2}\b",title+" "+passage):
        raise SourceError("A dated numerical retail-sales passage in the matched NBS release could not be confirmed.")
    stamp=now()
    month=r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    pattern=rf"(?:From |In )?((?:{month}\s+to\s+)?{month}\s+20\d{{2}}),?\s+(?:the )?total retail sales of consumer goods (?:reached|were|amounted to|totaled|totalled)\s+([\d,.]+)\s+(billion|trillion) yuan"
    match=re.search(pattern,passage,re.I)
    if not match:
        raise SourceError("The period, amount and unit could not be tied to a single published NBS observation.")
    period,amount,magnitude=match.groups()
    unit=magnitude.lower()+" yuan"
    excerpt=f"China reported {amount} {unit} in total retail sales of consumer goods for {period}."
    row={"label":"NBS published retail sales measure","value":excerpt,"status":"sourced","source":final,"checkedAt":stamp,
         "recordLocator":title+" · National retail sales of consumer goods passage",
         "effectiveDate":period,"currency":"CNY","country":"China","unit":unit,"variant":"National retail series",
         "quantity":"Aggregate retail sales of consumer goods","conditions":"Reported scope, period and comparison basis are in the NBS release. Individual product demand is unverified."}
    return {"url":final,"title":title,"checkedAt":stamp,"text":excerpt,"items":[row],
            "scope":"This is a national retail value. An individual SKU's unit sales require separate evidence."}


def federal_exchange():
    catalog=next((e for e in directory_entries() if e["id"]=="fx_usd"),None)
    if not catalog:
        raise SourceError("The supplied directory has no Federal Reserve H.10 reference.")
    current=urljoin(catalog["url"],"current/")
    final,html=public(current)
    if not belongs(final,catalog) or urlsplit(final).scheme!="https":
        raise SourceError("The exchange-rate release did not come from the Federal Reserve.")
    plain=unescape(re.sub(r"<[^>]*>"," ",html))
    stamp=re.search(r"Release Date:\s*([A-Za-z]+\s+\d{1,2},\s+20\d{2})",plain,re.I)
    if not stamp or not re.search(r"currency units per U\.S\. dollar",plain,re.I):
        raise SourceError("The H.10 release date or quote direction could not be established.")
    published=datetime.strptime(stamp[1],"%B %d, %Y")
    if published.date().isoformat()>now()[:10]:
        raise SourceError("The displayed Federal Reserve release date is in the future.")
    rolling=parse_federal_table(final,html,published)
    archive=urljoin(catalog["url"],published.strftime("%Y%m%d")+"/")
    try:
        archived_url,archived_html=public(archive)
        dated=unescape(re.sub(r"<[^>]*>"," ",archived_html))
        archive_date=re.search(r"Release Date:\s*([A-Za-z]+\s+\d{1,2},\s+20\d{2})",dated,re.I)
        if (archived_url.rstrip("/")==archive.rstrip("/") and archive_date and archive_date[1]==stamp[1]
                and re.search(r"currency units per U\.S\. dollar",dated,re.I)):
            archived=parse_federal_table(archived_url,archived_html,published)
            if archived["effectiveDate"]==rolling["effectiveDate"] and archived["rate"]==rolling["rate"]:
                return archived
    except SourceError:
        pass
    return rolling


def parse_federal_table(final,html,published):
    heading=[]
    for tr in re.findall(r"<tr\b[^>]*>(.*?)</tr>",html,re.S|re.I):
        cells=[article_text(c) for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>",tr,re.S|re.I)]
        if len(cells)>=3 and cells[0].upper()=="COUNTRY" and cells[1].upper()=="CURRENCY":
            heading=cells[2:]
        if len(cells)<3 or "CHINA" not in cells[0].upper() or "YUAN" not in cells[1].upper():
            continue
        for col,val in reversed(list(zip(heading,cells[2:]))):
            if not re.fullmatch(r"\d+(?:\.\d+)?",val) or float(val)<=0:
                continue
            day=None
            for fmt in ("%b %d %Y","%B %d %Y"):
                try:
                    day=datetime.strptime(col.replace(".","")+" "+str(published.year),fmt)
                    break
                except ValueError:
                    continue
            if not day:
                continue
            if day>published:
                day=day.replace(year=day.year-1)
            return {"title":f"Federal Reserve H.10 release, {published:%Y-%m-%d}","url":final,"checkedAt":now(),
                    "effectiveDate":day.date().isoformat(),"publishedDate":published.date().isoformat(),"rate":1/float(val),
                    "text":f"On {day:%Y-%m-%d}, 1 USD = {val} CNY. H.10 weekly release dated {published:%Y-%m-%d}.",
                    "formula":"1 ÷ "+val,"provider":"Federal Reserve H.10"}
    raise SourceError("No dated numeric CNY observation was confirmed in the H.10 release.")


def customs_fx_report(payload):
    q=payload["query"]
    if payload.get("image") or not re.search(r"\bcustoms\b|海关|计征汇率",q,re.I) or not re.search(
            r"\b(?:exchange|conversion)\s+rates?\b|\b(?:CNY|USD)\s*(?:per|/)\s*(?:USD|CNY)\b|汇率",q,re.I):
        return None
    if not re.search(r"\b(?:what|which|official|certified|used by customs|customs uses?)\b|海关|适用|官方",q,re.I):
        return None
    from product_grounding import result
    china=payload["direction"]=="US_CN"
    zh=bool(re.search(r"[\u3400-\u9fff]",q))
    if china:
        url="https://www.mofcom.gov.cn/zcfb/zgdwjjmywg/art/2025/art_68923263bddd4e95b6b5d98a93987be2.html"
        locator="GACC Order No. 272, Article 13"
        answer=("计征汇率仍待核实。请提供报关日期和发票币种，并核对中国海关适用月份的计征汇率。" if zh else
                "Pending verification. China Customs uses the customs conversion rate for the declaration date. Confirm the filing date and invoice currency, then match the applicable monthly rate under GACC Order 272, Article 13.")
    else:
        url="https://www.ecfr.gov/current/title-19/chapter-I/part-159/subpart-C"
        locator="19 CFR 159.32, 159.34 and 159.35"
        answer=("计征汇率仍待核实。请提供实际出口日期及发票币种，核对该日适用的 CBP 认证汇率。" if zh else
                "The shipment’s certified rate is unverified. For US customs, match the CBP rate to the actual exportation date and invoice currency. A Federal Reserve H.10 market observation can help with budgeting.")
    title="Customs exchange rate"
    row={"label":"Applicable customs rate","value":"Pending verification","status":"unverified","source":url,
         "guidanceUrl":url,"recordLocator":locator,"country":"China" if china else "USA",
         "conditions":"Regulatory guidance. An applicable dated rate record is still needed."}
    report=result(payload,title,answer,[{"title":"Customs currency conversion","items":[row]}],now(),answer)
    report["sources"]=[{"url":url,"title":locator,"evidenceRole":"guidance","recordLocator":locator}]
    return report


def topic_answer(report):
    topics=report.get("referenceTopics") or []
    if not topics:
        return ""
    answers=[]
    us=report["direction"]=="CN_US"
    prompts={
        "us-duty":"Use the HTS base line, Chapter 99 measures and exclusions effective on the entry date. For AD/CVD, check the Commerce order's written scope, producer, exporter and applicable deposit rate.",
        "cn-duty":"China Customs gives an indicative commodity line. Match it to the governing MOF schedule, U.S.-origin measures and notices effective on the entry date. Confirm the VAT base, rate and applicable consumption tax separately.",
        "selling-price":("In eBay Product Research, match completed sales for the exact model, pack and condition. Include actual accepted Best Offers and the shipping charged."
                         if us else "A JD listing or eligible checkout offer shows an asking price. Record the exact SKU, seller, region, pack, coupon eligibility and shipping. A completed sale needs a separate transaction record."),
        "supplier":("Match the Alibaba RFQ and quote to the Chinese legal name and Unified Social Credit Code in GSXT and the China Customs enterprise record."
                    if us else "Use Thomasnet to identify the supplier, then follow NASS to the relevant state registry and match its legal name and registration number.")+
                    " Check who actually manufactures the quoted model and whether the bank payee matches.",
        "demand":("Google Trends measures relative search interest. Amazon BSR ranks comparable items within a category."
                  if us else "Baidu Index measures search interest. NBS publishes category and national retail values.")+
                  " Compare the same geography and period. Census bilateral trade and HS-category flows cover broader markets than a single SKU.",
        "shipping-fees":("Check the Amazon or eBay category, fee base, seller plan and fulfillment method." if us else
                         "Obtain the destination channel's fee schedule, category and fulfillment method for China."),
        "compliance":("Match the exact model, materials and intended use to CPSC requirements and confirm FDA jurisdiction where relevant."
                      if us else "Check the Chinese standard's mandatory status, scope and effective date. Match any CNCA certificate to the model and manufacturer, and screen U.S. export classification, end use and named parties through BIS and the CSL."),
        "ip":("Send the exact mark text or logo image, and the owner if known. Cross-check WIPO Global Brand and PATENTSCOPE records against "+("USPTO" if us else "CNIPA")+
              " by term, class, territory, owner and record number. For patents review claims and national legal status. An empty search cannot establish clearance."),
    }
    for topic in topics[:2]:
        checks=[c for c in report["referenceChecks"] if c["topicKey"]==topic]
        if not checks:
            continue
        user=next((c for c in checks if c["status"]=="User-provided"),None)
        record=next((c for c in checks if c["status"]=="Record found" and
                     not (c["id"]=="fx_usd" and not re.search(r"currency|exchange|\bFX\b",report.get("query",""),re.I))),None)
        if user:
            answers.append(f"Your supplied record {user['reference']}, dated {user['effectiveDate']}, reports “{clipped(user['evidenceText'],230)}”. Its origin and applicability still need independent confirmation against {user['sourceName']}.")
        elif record:
            fact=clipped(record["evidenceText"],240)
            answers.append(f"{record['sourceName']}: {fact} {record['reason']}")
        else:
            answers.append(f"{LABELS[topic]} is pending verification.")
        if topic=="shipping-fees" and SHIPPING_REQUEST.search(report.get("query","")):
            modes={mode for check in checks for mode in check.get("shippingModes",[])}
            requested=shipping_modes(report.get("query",""))
            if requested:
                modes.intersection_update(requested)
            if "parcel" in modes:
                answers.append("For parcels, check DHL Express, UPS and FedEx. " +
                               ("SF Express and China Post EMS also have China-origin rate tools." if us else
                                "USPS has a U.S.-origin retail postage calculator."))
            if "air" in modes:
                answers.append("For air freight or consolidated cargo, compare myDHLi, DSV and Kuehne+Nagel.")
            if "ocean" in modes:
                answers.append("For ocean freight, compare full-container or consolidated quotes in the carrier references, including Maersk, MSC, CMA CGM and COSCO.")
            answers.append("Compare the same shipping date, origin, destination, cargo and door or port coverage. Confirm fuel, local handling, duty and taxes separately.")
        if topic!="shipping-fees" or re.search(r"\b(?:marketplace|fees?|FBA|fulfill?ment|Amazon|eBay)\b|佣金|履约",report.get("query",""),re.I):
            answers.append(prompts[topic])
        if any(c["status"] in ("Manual check","Unavailable") for c in checks):
            answers.append(QUOTE_HELP if topic=="shipping-fees" else ACCESS_HELP)
    return " ".join(answers)

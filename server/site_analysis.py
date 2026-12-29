"""Build product research from the exact public pages opened in a private chat."""
import hashlib
import os
import re
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit

import marketplace
from site_products import MONEY_FIELDS, QUALIFIERS, START_FIELDS, END_FIELDS, amount_key, boundary, offer_quality
from sources import SourceError, now


DOMAIN = re.compile(r"(?<![\w@./-])(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s<>\"，。]*)?", re.I)
CONTINUE = re.compile(r"^(?:please\s+)?(?:continue (?:the |this )?(?:website |site |store )?scan(?:ning)?|scan (?:the )?(?:remaining|next|more) (?:site |product )?(?:pages|listings)|继续扫描|扫描更多页面)[.!?。！]?$", re.I)
SUBJECT = re.compile(r"pric[ei]|discount|tier|quantity break|cheapest|expensive|available|in stock|availability|variant|brand|sku|model|specif|material|made of|size|weight|shipping|delivery|return|warranty|best.sell|top.sell|most.bought|units sold|trend|latest|newest|价格|阶梯|折扣|库存|规格|型号|品牌|材质|运费|退货|销量|热销|最新", re.I)
POLICY = re.compile(r"shipping|freight|delivery|returns?|refund|warrant|specification|material|dimension|capacity|size chart|model|in stock|sold out|availability|asking price|运费|配送|退货|保修|规格|尺寸|材质|型号|库存|售价", re.I)
FIELDS_LIMIT = 1300
PAGE_LIMIT = 64


def seed_for(query):
    first = query.strip().split("\n\n", 1)[0]
    if re.search(r"^(?:Product|Source|Supplier unit price|Quote date|SKU|Evidence)\s*[:：]", first, re.I | re.M):
        return ""
    link = marketplace.URL.search(first)
    if not link:
        link = DOMAIN.search(first)
        if not link or (link[0] != first.strip(" .?!。") and not re.search(r"scan|website|store|shop|product|page|analy[sz]e|check|review|browse|look|网站|网店|页面|商品|分析|扫描", first, re.I)):
            return ""
    return marketplace.canonical_link(link[0].strip("<>\"'"))


def public_row(label, value, page, locator, **fields):
    stamp = page["checkedAt"]
    return {"label":label, "value":str(value), "source":page["url"], "recordUrl":page["url"],
            "recordLocator":locator, "checkedAt":stamp, "observationDate":stamp[:10],
            "status":"sourced", "siteField":True, **fields}


def normalize_row(row, page, variant):
    if not isinstance(row, dict) or row.get("value") in (None, "") or not row.get("recordLocator"):
        return None
    # Preserve the published conditions and the exact source path, including for offers with a separate checkout URL.
    return {**row, "source":page["url"], "recordUrl":page["url"], "checkedAt":page["checkedAt"],
            "observationDate":row.get("observationDate") or page["checkedAt"][:10],
            "variant":row.get("variant") or variant, "siteField":True}


def consolidate_page_records(records, url):
    """Join a rating-only record to its one unambiguous product on the same page."""
    structured=[p for p in records if p.get("evidenceKind")=="structured-product"]
    primary=[p for p in structured if p.get("sku") or p.get("offers") or p.get("variants")]
    if len(primary)!=1 or primary[0].get("variants"):
        return records
    anchor=primary[0]
    def address(p):
        # Some rating widgets use the document's #product anchor as their @id.
        # Other fragments and query strings can identify distinct variants.
        return (p.get("url") or p.get("canonicalUrl") or url).removesuffix("#product")
    def supplemental(p):
        return (p is not anchor and not p.get("sku") and not p.get("offers") and not p.get("variants")
                and p.get("name") and p["name"].strip().casefold()==(anchor.get("name") or "").strip().casefold()
                and address(p)==address(anchor)
                and all(not p.get(key) or p[key]==anchor.get(key) for key in ("brand","mpn","gtin")))
    extras=[p for p in structured if supplemental(p)]
    if not extras:
        return records
    fields=[row for p in (anchor,*extras) for row in p.get("fields",[])]
    return [{**anchor,"fields":fields} if p is anchor else p for p in records if p not in extras]


def product_key(product):
    identifier = (str(product.get("sku") or "") + "|" + str(product.get("brand") or "")).casefold()
    if not product.get("sku"):
        identifier = str(product.get("url") or product.get("pageUrl") or "") + "|" + str(product.get("name") or "").casefold()
    return hashlib.sha256(identifier.encode()).hexdigest()[:20]


def store_product(product, page, products, sections, counter, limits):
    label = str(product.get("name") or product.get("sku") or page.get("title") or "Product")
    key = product_key(product)
    group = sections.setdefault(key, {"productId":key, "title":label, "items":[]})
    item = products.setdefault(key, {"id":key, "name":label, "sku":product.get("sku"), "brand":product.get("brand"),
                                     "productUrl":product.get("url"),
                                     "pageUrls":[], "offers":[]})
    if page["url"] not in item["pageUrls"]:
        item["pageUrls"].append(page["url"])
    seen = {(row.get("source"), row.get("recordLocator"), row.get("value")) for row in group["items"]}
    def add(row):
        normalized = normalize_row(row, page, label)
        if normalized is None:
            return None
        signature = (normalized["source"], normalized["recordLocator"], str(normalized["value"]))
        if signature not in seen:
            if counter[0] >= FIELDS_LIMIT:
                limits.add("The saved report reached its field limit. Open individual product pages for additional records.")
                return None
            seen.add(signature)
            group["items"].append(normalized)
            counter[0] += 1
        return normalized
    for row in product.get("fields", []):
        add({**row,"actionablePrice":False,"availabilityStatus":"unknown","validityStatus":"unknown"} if row.get("field") in MONEY_FIELDS else row)
    for offer in product.get("offers", []):
        quality=offer_quality(offer,page["checkedAt"],offer.get("scopeRecords",[]))
        evidence = [r for raw in offer.get("fields", []) if (r := add({**raw,**quality} if raw.get("field") in MONEY_FIELDS or raw.get("field")=="availability" else raw))]
        price = next((r for r in evidence if r.get("field") in MONEY_FIELDS), None)
        if not evidence:
            continue
        observed = {k:offer[k] for k in ("price","lowPrice","highPrice","currency","availability","seller","sku","quantity","type",*START_FIELDS,*END_FIELDS,*QUALIFIERS) if offer.get(k) not in (None,"")}
        for qualifier in ("seller",*QUALIFIERS,*START_FIELDS,*END_FIELDS):
            values=list(dict.fromkeys(str(r["value"]) for r in evidence if r.get("field")==qualifier))
            if values:
                observed[qualifier]=" / ".join(values)
        observed.update(quality,recordUrl=page["url"], recordLocator=(price or evidence[0])["recordLocator"])
        if observed not in item["offers"]:
            item["offers"].append(observed)
    for variant in product.get("variants", []):
        if isinstance(variant,dict):
            store_product(variant,page,products,sections,counter,limits)


def published_text(page, language):
    zh = language == "zh"
    rows = []
    for table_index, table in enumerate(page.get("tables", [])[:5], 1):
        caption = str(table.get("caption") or ("表格" if zh else "Table"))
        for index, cells in enumerate(table.get("rows", [])[:25], 1):
            if isinstance(cells, list) and 1 < len(cells) <= 12 and all(isinstance(c, str) for c in cells):
                text = " · ".join(c.strip() for c in cells if c.strip())
                if text:
                    rows.append(public_row(caption,text[:650],page,f"Table {table_index}, row {index}",actionablePrice=False,
                                           conditions="Transcribed table row. Read with the column headers on the linked page. Stock and offer validity require separate evidence."))
    for index, passage in enumerate(page.get("passages", []), 1):
        if isinstance(passage, str) and 8 <= len(passage) and POLICY.search(passage):
            rows.append(public_row("页面原文" if zh else "Published page text",passage[:650],page,f"Visible passage {index}",
                                   conditions="Published wording on this page. Confirm which products, quantities and destinations it covers."))
            if sum(r["recordLocator"].startswith("Visible") for r in rows) >= 4:
                break
    return rows


def diff_prices(products):
    conflicts = []
    for product in products:
        by_currency = defaultdict(list)
        for offer in product["offers"]:
            if (offer.get("price") not in (None,"") and offer.get("currency") and offer.get("validityStatus") not in ("expired","future","conflicting-or-invalid")
                    and offer.get("availabilityStatus")!="reported-unavailable" and not offer.get("conditionalPrice")):
                by_currency[offer["currency"]].append(offer)
        for currency, offers in by_currency.items():
            try:
                amounts = {Decimal(str(item["price"])) for item in offers}
            except (InvalidOperation, ValueError):
                continue
            if len(amounts)>1:
                differences=[field for field in ("seller","condition","eligibleQuantity","eligibleRegion","validFrom","validThrough","priceValidUntil","validForMemberTier","priceType","referenceQuantity")
                             if len({str(o[field]) for o in offers if o.get(field)})>1]
                conflicts.append({"productId":product["id"], "product":product["name"], "currency":currency, "offers":offers,
                                  "differentConditions":differences,
                                  "finding":("The published conditions differ by "+", ".join(differences)+". Verify the offer applicable to your order." if differences else
                                             "Different displayed prices. Check the seller, variant, dates, quantity, discounts, tax and delivery terms before choosing a figure.")})
    return conflicts


def stock_conflicts(products):
    found=[]
    for item in products:
        # A metadata stock badge can accompany a structured price on the same page.
        # Distinct sellers, amounts and order conditions may legitimately have different stock.
        live=[o for o in item["offers"] if o.get("validityStatus") not in {"expired","future","conflicting-or-invalid"} and not o.get("conditionalPrice")]
        disputed=[]
        for owned in (o for o in live if o.get("availabilityStatus")=="reported-available"):
            for other in (o for o in live if o.get("availabilityStatus")=="reported-unavailable"):
                if owned["recordUrl"]!=other["recordUrl"]:continue
                if any(owned.get(k) and other.get(k) and owned[k]!=other[k] for k in ("sku","seller","currency")):continue
                if owned.get("price") and other.get("price") and amount_key(owned["price"])!=amount_key(other["price"]):continue
                for row in (owned,other):
                    if row not in disputed:disputed.append(row)
        if disputed:
            found.append({"productId":item["id"],"product":item["name"],"currency":None,"offers":disputed,"differentConditions":["availability"],
                          "finding":"The same product page declares conflicting stock for a potentially matching offer. Verify the seller’s stock for the exact variant."})
    return found


def price_text(offer):
    if not offer.get("currency"):
        return ""
    def number_text(raw):
        try:
            parsed=Decimal(str(raw))
            if not parsed.is_finite():
                return str(raw)
            cents=parsed.quantize(Decimal(".01"))
            return format(cents if parsed==cents else parsed.normalize(),"f")
        except (InvalidOperation,ValueError):
            return str(raw)
    for key, prefix in (("price",""),("lowPrice","from "),("highPrice","up to ")):
        if offer.get(key) not in (None,""):
            if key=="lowPrice" and offer.get("highPrice") not in (None,""):
                return f"{offer['currency']} {number_text(offer[key])}–{number_text(offer['highPrice'])}"
            return f"{prefix}{offer['currency']} {number_text(offer[key])}"
    return ""


def stock_label(raw):
    return re.sub(r"(?<=[a-z])(?=[A-Z])"," ",str(raw or "").rstrip("/").rsplit("/",1)[-1]).strip()


def display_terms(offer, zh):
    stock=offer.get("availabilityStatus")
    status=offer.get("validityStatus")
    terms=[]
    if status=="expired":
        terms.append(("历史报价，已到期 " if zh else "historical, expired ")+str(offer.get("expiresAt") or ""))
    elif status=="future":
        terms.append(("未来报价，开始于 " if zh else "future offer, starts ")+str(offer.get("effectiveDate") or ""))
    elif status=="conflicting-or-invalid":
        terms.append("有效期有误或冲突" if zh else "invalid or conflicting validity dates")
    elif status=="within-window":
        terms.append(("标示有效至 " if zh else "stated valid through ")+str(offer.get("expiresAt") or ""))
    else:
        terms.append("未公布可核实的有效期" if zh else "validity period unconfirmed")
    if stock=="reported-unavailable":
        terms.append(("商家标示 " if zh else "merchant reported ")+(stock_label(offer.get("availability")) or ("无法现购" if zh else "unavailable for immediate purchase")))
    elif stock=="reported-available":
        terms.append(("商家标示 " if zh else "merchant reported ")+stock_label(offer.get("availability")))
    else:
        terms.append("库存未经确认" if zh else "stock unconfirmed")
    if offer.get("conditionalPrice"):
        terms.append("附条件或区间" if zh else "conditional or range")
    captured=offer.get("observedAt") or offer.get("checkedAt")
    if captured:
        terms.append(("读取于 " if zh else "seen ")+str(captured)[:10])
    return ", ".join(terms)


def priced_offers(product):
    return [o for o in product.get("offers",[]) if any(o.get(f) not in (None,"") for f in ("price","lowPrice","highPrice"))]


def summary_offers(product):
    """Skip redundant price-only page tags in prose. Keep both locators in evidence."""
    offers = priced_offers(product)
    def scope(o):
        return (o.get("recordUrl"), o.get("observedAt"), price_text(o))
    explicit = {scope(o) for o in offers if o.get("type") == "Offer" and o.get("recordUrl") and o.get("currency")
                and o.get("price") is not None and o.get("availability") and not o.get("conditionalPrice")
                and o.get("validityStatus") == "unknown"}
    return [o for o in offers if not (
        o.get("type") == "Page metadata" and not o.get("availability") and not o.get("conditionalPrice")
        and o.get("validityStatus") == "unknown" and scope(o) in explicit)]


def current_view(record, as_of):
    """Reading a saved chat again never renews the merchant's observation or the offer."""
    result=dict(record)
    seen=boundary(record.get("observedAt") or record.get("checkedAt"))
    end=boundary(record.get("expiresAt"),True)
    if as_of and end and as_of>end and result.get("validityStatus")!="conflicting-or-invalid":
        result.update(validityStatus="expired",actionablePrice=False)
    if not seen or not as_of or not (0<=(as_of-seen).total_seconds()<=86400):
        result["actionablePrice"]=False
    return result


def describe(report, question, as_of=None):
    scan = report["websiteScan"]
    zh = scan["language"]=="zh"
    moment=boundary(as_of or scan.get("checkedAt"))
    products=[{**p,"offers":[current_view(o,moment) for o in p["offers"]]} for p in scan["products"]]
    n = len(scan["pages"])
    if not n:
        if denied:=next((row for row in scan["skipped"] if row.get("httpStatus")==403),None):
            if denied.get("purpose")=="robots":
                return ("网站的抓取规则请求返回 HTTP 403，因此未读取商品页面。" if zh else
                        "The website’s crawl policy returned HTTP 403, so this scan could not open its product pages.")
            return ("该网站拒绝了公开页面访问（HTTP 403）。" if zh else
                    "The website refused the public page request (HTTP 403).")
        return ("未能读取该网站的公开页面。请提供获授权的商品导出、相关页面文字、带日期的截图或书面报价。" if zh else
                "I couldn’t read a public page from this website. Share an authorized product export, pasted page text, a dated screenshot or a written quote so I can analyze it.") + (
                "\n\n" + str(scan["skipped"][0]["reason"]) if scan["skipped"] else "")
    title = urlsplit(scan["seedUrl"]).hostname
    start = (f"我读取了 {title} 的 {n} 个页面，整理出 {len(products)} 个商品或规格记录。" if zh else
             f"I read {n} public {'page' if n==1 else 'pages'} on {title} and identified {len(products)} product or variant {'record' if len(products)==1 else 'records'}.")
    if scan.get("nextUrls"):
        start += (" 还有页面可继续扫描。" if zh else " More linked pages are available to scan.")
    if as_of and scan.get("checkedAt"):
        start+=(" 最近一次读取时间为 " if zh else " The last page check was ")+scan["checkedAt"]+"."
    parts = [start]
    denied = any(row.get("httpStatus")==403 for row in scan["skipped"])
    denied_note = ("部分网页返回 HTTP 403。结果来自已成功读取的公开记录。" if zh else
                   "Some requests returned HTTP 403. The results cover the public records the scan opened.")
    if denied:
        parts.append(denied_note)
    rank_only=bool(re.search(r"#\s*1|\bno\.?\s*1|\bnumber\s*(?:1|one)|\btop\s+(?:\d+|selling|trending|product)|best[ -]?sell|most[ -]?(?:bought|popular)|what.{0,8}trending|榜首|第[一1]名|最热销|最热门",question,re.I)
                   and not marketplace.HISTORICAL.search(question))
    scan["rankOnly"]=rank_only
    if rank_only:
        scan["highlights"]=[]
        return (f"我读取了 {title} 的 {n} 个页面。未能核实今天的排名。需要标明市场、型号、排名指标和今天观测日期或统计截止日的榜单。" if zh else
                f"I read {n} public {'page' if n==1 else 'pages'} on {title}. Today’s ranking remains unverified. The pages did not establish a product ranking with a named metric and an observation date or measurement window ending today in this market.")+("\n\n"+denied_note if denied else "")
    # Put exact product-name or SKU matches first in a follow-up.
    seed=scan["seedUrl"].split("?",1)[0].rstrip("/")
    def priority_key(item):
        return (not any(str(v).casefold() in question.casefold() for v in (item.get("name"),item.get("sku")) if v),
                seed not in [str(u or "").split("?",1)[0].rstrip("/") for u in [item.get("productUrl"),*item["pageUrls"]]],
                not bool(item.get("sku")))
    priority = sorted(products, key=priority_key)
    focus=priority[:3]
    if priority and (not priority_key(priority[0])[0] or (not priority_key(priority[0])[1] and re.search(r"/(?:product|item|p|dp|itm)s?/",seed,re.I))):
        focus=[p for p in priority if priority_key(p)[:2]==priority_key(priority[0])[:2]][:3]
    if re.search(r"cheapest|lowest (?:price|asking)|least expensive|最低价|最便宜",question,re.I):
        lowest = {}
        disputed = {(o.get("recordUrl"),o.get("recordLocator")) for c in scan["conflicts"] for o in c["offers"]}
        for item in products:
            for offer in item["offers"]:
                if not offer.get("actionablePrice") or (offer.get("recordUrl"),offer.get("recordLocator")) in disputed or not offer.get("currency") or offer.get("price") in (None,""):
                    continue
                try:
                    value = Decimal(str(offer["price"]))
                except InvalidOperation:
                    continue
                if not value.is_finite() or value<0:
                    continue
                ccy=offer["currency"]
                if ccy not in lowest or value<lowest[ccy][0]:
                    lowest[ccy]=(value, item)
        for ccy,(value,item) in lowest.items():
            parts.append((f"在读取时处于标明有效期内且商家标示有货的无条件、无争议报价中，{ccy} 最低为 {value}，商品为 {item['name']}。请核对包装和配送费用。" if zh else
                          f"Among the unconditional, undisputed {ccy} offers within their stated validity window and marked available when checked, the lowest observed was {ccy} {value} for {item['name']}. Confirm pack size and delivery charges."))
        if not lowest:
            parts.append("缺少能确认当前最低价的有货、在有效期内且无条件的可比报价。" if zh else "A current lowest price is unverified. None of the scanned offers establishes an undisputed, unconditional amount with a currency, a valid purchase window and reported stock.")
    for product in focus:
        # Group repeated numbers without erasing contradictory offer terms or source locators.
        quotes={}
        for offer in sorted(summary_offers(product),key=lambda o:not o.get("actionablePrice")):
            quote=price_text(offer)
            if not quote:
                quote=("币种未注明 " if zh else "unspecified currency ")+str(next(offer[k] for k in ("price","lowPrice","highPrice") if offer.get(k) not in (None,"")))
            terms=display_terms(offer,zh)
            quotes.setdefault(quote,[])
            if terms not in quotes[quote]:quotes[quote].append(terms)
        desc = product["name"] + (f" ({product['sku']})" if product.get("sku") else "")
        if quotes:
            line=("页面标价 · " if zh else "Published asking price: ") + desc + " · " + " / ".join(f"{q} ({' | '.join(t[:3])})" for q,t in list(quotes.items())[:4])
            parts.append(line)
        else:
            parts.append(desc + (" · 需核实当前标价和币种。" if zh else " · Current asking price and currency need verification."))
    if scan["conflicts"]:
        parts.append("同一商品记录中存在不同的标价或库存声明。请核对原始记录及适用条件。" if zh else
                     "The site displayed conflicting prices or stock for a product record. Check the offer conditions in View evidence.")
    primary_pages=set(focus[0]["pageUrls"]) if focus else set()
    selected_sections=[s for s in report["sections"] if s.get("productId") in {p["id"] for p in focus} or s.get("pageUrl") in primary_pages]
    facts=[r for s in selected_sections for r in s["items"]]
    disputed_pages={(o["recordUrl"],o["recordLocator"]) for c in scan["conflicts"] for o in c["offers"]}
    highlights=[]
    seen_quotes=set()
    for row in facts:
        if row.get("field")!="price" or not current_view(row,moment).get("actionablePrice") or (row["recordUrl"],row["recordLocator"]) in disputed_pages:
            continue
        signature=(row.get("variant"),row.get("currency"),amount_key(row.get("value")),row.get("effectiveDate"),row.get("expiresAt"))
        if signature not in seen_quotes:
            highlights.append(row)
            seen_quotes.add(signature)
        if len(highlights)==3:break
    if re.search(r"tier|volume|quantity (?:break|price|discount)|bulk|discount|阶梯|批量|折扣",question,re.I):
        tiers=[]
        for row in facts:
            if (row.get("recordLocator","").startswith("Table ") and re.search(r"^\s*\d+\s*(?:[-–]\s*\d+|\+)\s*·.*(?:[$¥€£]|\bUSD\b|\bCNY\b)",str(row["value"]),re.I)
                    and row["value"] not in [t["value"] for t in tiers]):
                tiers.append(row)
        if tiers:
            parts.append(("页面记录的数量阶梯价为 " if zh else "Published quantity tiers (quantity · price) are ")+"; ".join(str(t["value"]) for t in tiers[:6])+("。有效期、库存和订量适用性仍待核实。" if zh else ". These table entries need confirmation of validity, stock and applicable quantity."))
    lookup = re.search(r"(?:shipping|delivery|return|refund|warranty|material|dimension|weight|size|stock|availability|brand|manufacturer|运费|退货|保修|材质|尺寸|库存|品牌)", question, re.I)
    if lookup:
        wanted=lookup[0].casefold()
        options=[r for r in facts if r.get("field") not in MONEY_FIELDS and wanted in (str(r.get("label",""))+" "+str(r["value"])).casefold()]
        if not options and wanted in ("shipping","delivery","return","refund","warranty"):
            options=[r for s in report["sections"] if s.get("pageUrl") and wanted in s["title"].casefold() for r in s["items"] if wanted in str(r["value"]).casefold()]
        if options:
            first=options[0]
            if first.get("field")=="availability":
                parts.append(("商家页面记录的库存状态 " if zh else "The merchant displayed ")+stock_label(first["value"])+
                             ("，读取时间为 " if zh else " when checked on ")+first["checkedAt"]+".")
            else:
                parts.append(str(first["value"])[:450])
            highlights=options[:2]+highlights
        else:
            parts.append(("已读页面没有足够证据回答该项，请提供对应条款。" if zh else f"The pages read did not establish {wanted}. An applicable product or policy record would settle it."))
    if re.search(r"trend|best.?sell|most.?bought|popular|销量|热销|趋势",question,re.I):
        parts.append("成交量和趋势仍待核实。请提供注明型号、市场和日期的分期成交记录。" if zh else
                     "Sales rank and trend are pending verification. A dated transaction export with quantities by SKU and comparable periods would settle them.")
    if re.search(r"newest|latest|recent launch|最新|新品",question,re.I):
        parts.append("新品发布需要生产商公布的具体型号和日期。" if zh else
                     "A newest-launch claim needs a dated manufacturer announcement for the exact model. Listing order alone cannot establish launch date.")
    if not products and not report["sections"]:
        parts.append("请提供一个具体商品详情页或导出的商品目录。" if zh else "Send a direct product page or an authorized catalog export to identify the exact model and offer.")
    else:
        parts.append("进口决策仍待核实。请补充匹配规格和订量的供应商报价、实际销售记录、运费及适用税费。" if zh else
                     "The import decision is pending verification. A matching supplier quote, completed sales, freight and destination charges would establish your margin.")
    scan["highlights"]=highlights[:6]
    return "\n\n".join(parts)


def assemble(payload, batch, prior=None):
    zh = marketplace.chinese(payload["query"]) or bool(prior and prior["websiteScan"]["language"]=="zh")
    old = prior.get("websiteScan", {}) if prior else {}
    prior_sections = prior.get("sections", []) if prior else []
    products = {p["id"]:{**p,"pageUrls":list(p["pageUrls"]),"offers":list(p["offers"])} for p in old.get("products", [])}
    sections = {s.get("productId") or s["title"]:{**s,"items":list(s["items"])} for s in prior_sections}
    sources = {p["url"]:p for p in (prior.get("sources", []) if prior else []) if p.get("websiteRecord")}
    pages = {p["url"]:p for p in old.get("pages", [])}
    skipped = {p["url"]:p for p in old.get("skipped", []) if p.get("url")}
    limits = set(old.get("limitsReached", []))
    counter = [sum(len(s["items"]) for s in sections.values())]
    for page in batch.get("pages", []):
        url = page["url"]
        if url in pages:
            continue
        records = consolidate_page_records(page.get("products") or [],url)
        structured=[p for p in records if p.get("evidenceKind")=="structured-product"]
        if len(structured)==1 and not structured[0].get("variants"):
            primary=structured[0]
            def metadata_of_primary(p):
                if p.get("evidenceKind")!="product-metadata" or (p.get("sku") and primary.get("sku") and p["sku"]!=primary["sku"]):
                    return False
                same_url=(p.get("url") or p.get("canonicalUrl") or url)==(primary.get("url") or primary.get("canonicalUrl") or url)
                return same_url and (not p.get("sku") or not primary.get("sku") or p["sku"]==primary["sku"])
            extras=[p for p in records if metadata_of_primary(p)]
            if extras:
                merged={**primary,"fields":list(primary.get("fields",[])),"offers":list(primary.get("offers",[]))}
                for meta in extras:
                    merged["fields"].extend(meta.get("fields",[]))
                    merged["offers"].extend(meta.get("offers",[]))
                records=[merged,*[p for p in records if p is not primary and p not in extras]]
        title = page.get("title") or urlsplit(url).hostname
        page_dates={k:page[k] for k in ("publicationDate","pageModifiedDate","dateDisagreements") if page.get(k)}
        price_gate = {"publicOfferPriceGated":True} if page.get("publicOfferPriceGated") else {}
        pages[url] = {"url":url,"title":title,"kind":page.get("kind") or "page","checkedAt":page["checkedAt"],**price_gate,**page_dates}
        legacy_offers = []
        for product in records:
            store_product(product,page,products,sections,counter,limits)
        for item in products.values():
            for offer in item["offers"]:
                if offer["recordUrl"]==url:
                    legacy_offers.append({**offer,"name":item["name"],"sku":offer.get("sku") or item.get("sku")})
        description = str(page.get("description") or "")
        sources[url] = {"url":url,"title":title,"checkedAt":page["checkedAt"],"text":description[:500],
                        "websiteRecord":True,"evidenceRole":"opened page","offers":legacy_offers,**page_dates}
        excerpts = published_text(page,"zh" if zh else "en")
        room = max(0,FIELDS_LIMIT-counter[0])
        if len(excerpts)>room:
            limits.add("The saved report reached its field limit. Open individual product pages for additional records.")
        if excerpts[:room]:
            name=("页面原文 · " if zh else "Page details · ")+str(title)
            sections["page:"+url]={"title":name,"pageUrl":url,"items":excerpts[:room]}
            counter[0]+=min(room,len(excerpts))
    for record in batch.get("skipped", []):
        if record.get("url") and record["url"] not in pages:
            entry={k:str(record.get(k) or "")[:1800] for k in ("url","kind","reason")}
            if isinstance(record.get("httpStatus"),int) and 400<=record["httpStatus"]<=599:
                entry["httpStatus"]=record["httpStatus"]
                if record.get("purpose") in ("robots","sitemap","page"):
                    entry["purpose"]=record["purpose"]
            skipped[record["url"]]=entry
    for url in pages:
        skipped.pop(url,None)
    next_urls=list(dict.fromkeys(u for u in batch.get("nextUrls", []) if u not in pages))[:180]
    if len(pages)>=PAGE_LIMIT and next_urls:
        limits.add("This saved scan reached its page limit. Start a new analysis with a specific remaining category or product URL.")
        next_urls=[]
    coverage={**(batch.get("coverage") or {})}
    coverage["pagesRead"]=len(pages)
    coverage["pagesAttempted"]=(old.get("coverage",{}).get("pagesAttempted",0) + (batch.get("coverage") or {}).get("pagesAttempted",len(batch.get("pages",[]))))
    coverage["batches"]=old.get("coverage",{}).get("batches",0)+1
    coverage["reportPageLimit"]=PAGE_LIMIT
    seed=old.get("seedUrl") or batch["seedUrl"]
    # The crawler stamps the batch on entry and stamps each page after it opens.
    # Only server-observed timestamps belong in the snapshot clock.
    page_checks=[(moment,p["checkedAt"]) for p in pages.values() if (moment:=boundary(p.get("checkedAt")))]
    last_page_check=max(page_checks)[1] if page_checks else batch["checkedAt"]
    clocks=[(moment,stamp) for stamp in (last_page_check,batch["checkedAt"]) if (moment:=boundary(stamp))]
    report_check=max(clocks)[1] if clocks else batch["checkedAt"]
    gaps = [("实际需求和销量","Demand and unit sales"),("适用的供应报价和订量","Supplier quote for the exact order quantity"),
            ("进口税费与落地成本","Import charges and landed cost")]
    scan={"seedUrl":seed,"origin":batch.get("origin") or old.get("origin"),"checkedAt":last_page_check,"language":"zh" if zh else "en",
          "status":"blocked" if not pages else "partial" if skipped or next_urls or limits or batch.get("status")=="partial" else "complete",
          "coverage":coverage,"pages":list(pages.values()),"skipped":list(skipped.values())[:90],"nextUrls":next_urls,
          "limitsReached":sorted(limits),"products":list(products.values()),"conflicts":diff_prices(products.values())+stock_conflicts(products.values()),
          "openQuestions":[g[0 if zh else 1] for g in gaps]}
    conflict_locations={(o["recordUrl"],o["recordLocator"]) for conflict in scan["conflicts"] for o in conflict["offers"]}
    if conflict_locations:
        for section in sections.values():
            section["items"]=[{**r,"actionablePrice":False,"priceConflict":True} if r.get("field") in MONEY_FIELDS and
                              (r.get("recordUrl"),r.get("recordLocator")) in conflict_locations else r for r in section["items"]]
        for collection in [*products.values(),*sources.values()]:
            collection["offers"]=[{**o,"actionablePrice":False,"priceConflict":True} if
                                  (o.get("recordUrl"),o.get("recordLocator")) in conflict_locations else o for o in collection.get("offers",[])]
    product_list=scan["products"]
    title=product_list[0]["name"] if len(product_list)==1 else (urlsplit(seed).hostname or seed)
    recovery=("请粘贴商品页面原文、上传带日期的截图或提供已获授权的目录导出。" if zh else
              "Paste the relevant page text, upload a dated screenshot or share an authorized catalog export.")
    report={"kind":"trade","intent":"product","direction":payload["direction"],"description":"网站商品分析" if zh else "Website product analysis",
            "query":(prior.get("query") if prior else None) or payload["query"], "title":title,"checkedAt":report_check,"websiteScan":scan,
            "sections":list(sections.values()),"sources":list(sources.values()),"economicInputs":{},"inputSources":{},
            "warnings":[*sorted(limits)],"clarifications":[recovery] if not pages else [],"blockedUrl":not pages,
            "referenceTopics":[],"referenceChecks":[],
            "decision":{"verdict":"Pending verification","reason":"The website records establish only their stated product and offer conditions.",
                        "next": recovery if not pages else "Match the supplier quote, completed sales and landed charges to the same variant and quantity."}}
    report["answer"]=describe(report,payload["query"],report_check if report_check!=last_page_check else None)
    if scan.get("rankOnly"): report["title"]=urlsplit(seed).hostname or seed
    return report


def analyze(payload, previous=None, *, product_page_only=False):
    if payload.get("image"):
        return None
    question=(payload.get("question") or payload.get("query") or "").strip()
    seed=seed_for(question)
    old=previous if isinstance(previous,dict) and previous.get("direction")==payload.get("direction") and previous.get("websiteScan") else None
    more=bool(old and CONTINUE.fullmatch(question))
    if more:
        seed=old["websiteScan"]["seedUrl"]
    if not seed:
        if old and len(question)<260 and SUBJECT.search(question) and not re.search(r"https?://|(?:another|new|different) (?:product|site)|换个|另一款|\n",question,re.I):
            reply={**old,"websiteScan":{**old["websiteScan"]}}
            reply["answer"]=describe(reply,question,now())
            if reply["websiteScan"].get("rankOnly"): reply["title"]=urlsplit(reply["websiteScan"]["seedUrl"]).hostname
            return reply
        return None
    # Uploaded transaction tables and platform-wide eBay rankings have specialized evidence adapters.
    if marketplace.split_export(question)[1]:
        return None
    parsed=urlsplit(seed)
    is_ebay=parsed.hostname=="ebay.com" or (parsed.hostname or "").endswith(".ebay.com")
    if is_ebay and marketplace.NEW.search(question) and not more:
        return None
    if is_ebay and not more and not re.search(r"scan|crawl|storefront|扫描",question,re.I) and not re.match(r"/(?:itm|p|str|shop)/",parsed.path,re.I):
        return None
    if more and not old["websiteScan"]["nextUrls"]:
        reply={**old,"websiteScan":{**old["websiteScan"]}}
        reply["answer"]=describe(reply,question,now())
        return reply
    from site_crawl import path_kind, scan_site
    stamp=now()
    try:
        if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","yes","true"):
            raise SourceError("Live website access is offline.")
        if more:
            state=old["websiteScan"]
            visited=[p["url"] for p in state["pages"]]
            visited.extend(p["url"] for p in state["skipped"] if p.get("httpStatus") in (401,403) and p.get("purpose")=="page")
            batch=scan_site(seed, question, frontier=state["nextUrls"],visited=visited,
                            max_pages=min(8,PAGE_LIMIT-len(state["pages"])))
        elif product_page_only and path_kind(seed)=="product":
            batch=scan_site(seed,question,max_pages=1,max_seconds=10)
        else:
            batch=scan_site(seed, question)
    except (SourceError,OSError,ValueError,UnicodeError) as exc:
        batch={"seedUrl":seed,"checkedAt":stamp,"status":"blocked","coverage":{"stopReason":"The page could not be opened."},
               "pages":[],"skipped":[{"url":seed,"reason":str(exc),"kind":"unavailable"}],
               "nextUrls":old["websiteScan"]["nextUrls"] if more else []}
    return assemble(payload,batch,old if more else None)

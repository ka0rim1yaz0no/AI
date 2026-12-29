"""Bilingual explanations and auditable arithmetic for the analyst intent router."""
import re
import unicodedata
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, localcontext

from analyst_scenarios import (AMBIGUOUS_UNIT, CEILING, FEES_EXCLUDED, conversion, order_counts,
                               order_summary, sold_answer, unassigned_number)
from product_grounding import ACCESSORY, capacities, result, supplied
from offer_language import same_freight_coverage, segment_offers
from sources import now


LABELS = {"margin", "supplier", "validation", "demand", "comparable"}
NUMBER = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"
PERCENTAGE = re.compile(rf"({NUMBER})\s*(?:%|percent\b)",re.I)
CODE = r"(?:US\$|USD|CNY|RMB|EUR|GBP|美元|美金|人民币|欧元|英镑|[$€£])"
MONEY = re.compile(rf"(?P<symbol>{CODE})\s*(?P<n>{NUMBER})(?!\d|\.\d)|(?P<m>{NUMBER})\s*(?P<suffix>{CODE}|元)", re.I)
AMOUNT_END = re.compile(r"\s*(?:(?:is|are|was|were|of|at|for|to|equals?|is set at|would be|changes? to|increases? to|drops? to|goes (?:up|down) to|rises? to|falls? to|should be|is now)\s+|(?:调整为|变为|改为|改成|调到|调至|涨到|降到|[:=为是约])\s*)*$", re.I)
FEES = r"(?:marketplace|platform|referral|payment|commission|transaction|selling|variable)\s*(?:rate|fee|commission)s?|commission|fees?|平台费率?|佣金率?|手续费率?|费率"
CURRENCY = {"美金":"USD","美元":"USD","US$":"USD","人民币":"CNY","元":"CNY","RMB":"CNY","欧元":"EUR","英镑":"GBP","€":"EUR","£":"GBP"}
HUNDRED = Decimal(100)
ONE = Decimal(1)
SMALL_NUMBERS={key:value for value,key in enumerate(("one","two","three","four","five","six","seven","eight","nine","ten"),1)}


def contains(pattern, text):
    return bool(re.search(pattern, text, re.I))


def number(text):
    return Decimal(text.replace(",", ""))


def percent(value):
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def money(value, currency):
    # Supplier unit costs can have sub-cent precision; retain the operands shown in formulas.
    whole,fraction=f"{value:,.12f}".split(".")
    display=whole+"."+fraction.rstrip("0").ljust(2,"0")
    return ("$" if currency == "$" else currency + " ")+display


def figures(query):
    output = []
    for m in MONEY.finditer(query):
        unit = (m["symbol"] or m["suffix"]).upper()
        output.append((m, number(m["n"] or m["m"]), CURRENCY.get(unit,unit)))
    return output


def labels_before(query, matches):
    """Classify a price only when the label immediately to its left identifies its basis."""
    kinds = {}
    subjects=set()
    article=r"(?:a|an|one|the(?: same)?|each|this|my|our)"
    item=r"(?P<item>[a-z][a-z-]*(?:\s+(?!and\b|but\b|for\b|with\b|at\b|is\b|costs?\b|sells?\b)[a-z][a-z-]*){0,3})"
    named=r"\b(?P<role>costs? (?:of|for)|(?:sale|selling|retail) price (?:of|for)|buy|bought|purchase|purchased|sell|sold)\s+"+article+r"\s+"+item+r"$"
    predicate=r"\b"+article+r"\s+"+item+r"(?:['’]s)?\s+(?P<role>costs?|sells?|retails?|sale price|selling price|unit cost|landed|wholesales?(?: fully)? landed)$"
    patterns = {
        "fixed":r"(?:total |monthly |annual |order )?fixed (?:costs?|overhead)|固定成本|固定费用",
        "sale":r"\b(?:sell(?:ing|s)?|sold)(?:\s+(?:it|them|one|each|price|price per (?:unit|item)))?|\bsales? price|\bretail(?:s| price)?|零售价|售价|销售价格|卖价|卖",
        "cost":r"\b(?:all[- ]in|landed|variable|unit|purchase|supplier|product|wholesale|production|total per[- ]unit) (?:(?:unit|inventory) )?(?:cost|price)s?|\bcost(?:s|ing)?(?:\s+(?:me|per (?:unit|item)|each))?|\b(?:buy|bought|pay|paid|purchase)(?:\s+(?:it|them|each))?|\b(?:fully )?landed|单件成本|单价成本|单位变动成本|落地成本|到岸成本|采购价|进价|成本",
        "extra":r"\b(?:fulfil(?:l)?ment|pick[- ]and[- ]pack|packaging|shipping|handling|flat|per[- ]item)(?: (?:cost|fee|charge)s?)?|履约费|包装费|每件运费|每单固定费|仓配费",
    }
    for match, amount, _ in matches:
        left=query[:match.start()]
        right=query[match.end():]
        end=AMOUNT_END.search(left).start()
        tail=left[:end].rstrip()
        labeled=re.search(named,tail,re.I) or re.search(predicate,tail,re.I)
        label=next((name for name,pattern in patterns.items() if re.search(r"(?:"+pattern+r")$",tail,re.I)),None)
        if label is None and contains(r"(?:^|[,;.]|\band)\s*(?:my |the )?price$",tail) and contains(
                r"\b(?:unit cost|landed cost|cost per unit|(?:my|the|variable) cost)\b|(?:^|[,;.]|\band)\s*cost\b",query):
            label="sale"
        amount_role=re.search(r"\b(buy|bought|purchased|ordered|sell|sold|selling)\s+(?:only\s+)?\d[\d,]*\s+(?:units?|pieces?|items?)$",tail,re.I)
        if amount_role and contains(r"(?:\bat|@)\s*$",left) and contains(r"^\s*(?:each|apiece|per (?:unit|piece|item))\b",right):
            label="sale" if amount_role[1].casefold() in {"sell","sold","selling"} else "cost"
        if contains(r"(?:\b(?:fulfil(?:l)?ment|packaging|shipping|handling) (?:cost|fee|charge)s?|每件运费)$",tail):
            label="extra"
        if label=="extra" and not (contains(r"(?:per[- ](?:item|unit|sale|piece)|each|每件|每个).{0,26}$",tail)
                                   or contains(r"^\s*(?:per[- ](?:item|unit|sale|piece)|each|每件|每个)",right)):
            return None
        if contains(r"\b(?:gross (?:sale price|proceeds|receipts)|buyer pays|customer pays|sale brings in|gross selling price)(?: per (?:unit|item|piece|sale))?$|每件成交价$|每件销售收入$",tail):
            label="sale"
        if contains(r"\b(?:COGS|cost of goods sold)(?: per (?:unit|item|piece))?$",tail):
            label="cost"
        unit=r"(?:per[- /]?(?:unit|piece|item|sale)|a (?:piece|unit)|each|每件|每个|每售一[件个把套])"
        explicit_extra=contains(r"^\s*(?:fulfil(?:l)?ment|handling|shipping|packaging|pick[- ]and[- ]pack)(?: fee| cost| charge)?\s+"+unit+r"\b|^\s*(?:仓配费|履约费)",right)
        explicit_extra|=contains(r"^\s*"+unit+r"\s+(?:for )?(?:fulfil(?:l)?ment|shipping|handling|packaging)\b",right)
        if explicit_extra: label="extra"
        selling_flat=contains(r"(?:flat (?:selling |platform |marketplace )?(?:charge|fee)|(?:platform|selling|marketplace|processing) (?:flat )?fee|flat "+unit+r" (?:charge|fee)|每件固定(?:手续费|平台费|佣金)|固定服务费)$",tail)
        attached_unit=contains(r"^\s*(?:(?:flat )?(?:fee|charge)\s*)?"+unit,right)
        attached_flat=contains(r"^\s*(?:(?:flat|fixed|selling|platform|processing)\s+)+(?:fee|charge)\b",right)
        addition=contains(r"(?:plus|and (?:an? )?(?:additional|flat|fixed)|加收|另收|\+)\s*(?:(?:an?|flat|fixed)\s+)*$",tail)
        if attached_flat and contains(r"\band\s*$",tail):addition=True
        if not explicit_extra and (selling_flat or ((attached_unit or attached_flat) and addition and contains(r"fee|commission|platform|marketplace|佣金|平台费",query))):
            if not (attached_unit or contains(unit+r".{0,30}$",tail) or contains(r"^\s*(?:flat|fixed|selling|platform|processing|fee|charge|\s){1,32}"+unit,right)):
                return None
            label="sellingFlat"
        if labeled and label not in ("extra","sellingFlat"):
            role=labeled["role"].casefold()
            label="sale" if re.match(r"sell|sold|sale|retail",role) else "cost"
            subject=labeled["item"].casefold()
            if subject not in {"landed","unit","supplier","purchase","variable","inventory","production","wholesale","selling","fixed"}:
                subjects.add(subject)
        # 'I pay $4 for a cup' places the product after the amount.
        after=re.match(r"\s+for\s+"+article+r"\s+"+item+r"(?=\s*(?:[,.;?!]|and\b|but\b|$))",query[match.end():],re.I)
        if after and label in {"sale","cost"}:subjects.add(after["item"].casefold())
        if not label or label in kinds:
            return None
        kinds[label]=amount
    if len(subjects)>1:return None
    all_per_set=all(contains(r"^\s*(?:per set|/set\b)",query[m.end():]) for m,_,_ in matches)
    if subjects and not all_per_set and contains(r"\b(?:pack|carton|case|box|bundle|pair|dozen|lot|pallet|batch|set|two|three|four|five|six|ten)\b|\d+\s*[- ](?:pack|pieces?|units?)\b|\b(?:for|per)\s+(?:[2-9]|\d{2,})\s+[a-z]",query):
        return None
    return kinds


def percentage_inputs(q):
    rates={}
    for match in PERCENTAGE.finditer(q):
        left=q[max(0,match.start()-65):match.start()]
        right=q[match.end():match.end()+60]
        guard=r"\s*(?:(?:is|of|at|to|a|an|the|on|my|desired|gross|contribution|profit|target|changes? to|goes (?:up|down) to|drops? to|rises? to|increases? to|falls? to|is now)\s+|(?:调整为|变为|改为|改成|调到|调至|涨到|降到|[:=为是的率])\s*)*"
        def tagged(label):
            return contains(r"(?:"+label+r")"+guard+"$",left) or contains("^"+guard+r"(?:"+label+r")",right)
        gross=contains(r"^\s*(?:of|on)\s+(?:(?:the|my|each|gross|actual|item)\s+)*(?:gross proceeds|proceeds|sales?|receipts|selling price|sale price)\b",right) or contains(r"(?:on|of)\s+(?:the )?gross (?:sale price|sales|proceeds|receipts)\b.{0,48}$",left)
        charged=contains(r"\b(?:platform|marketplace|site|channel|processor|fee|commission)\b.{0,45}(?:takes?|keeps?|withholds?|charges?|deducts?|is|of|at|:)?\s*$",left)
        if tagged(FEES) or (gross and charged) or contains(r"\b(?:platform|marketplace|processor)\s+(?:takes?|charges?|keeps?)\s*$",left): key="fee"
        elif tagged(r"(?:target|desired|gross|profit|contribution)\s*margin|margin|目标毛利率|毛利率|利润率"): key="target"
        elif tagged(r"mark[- ]?up|加价率"): key="markup"
        else: return None
        if key in rates: return None
        rates[key]=number(match[1])/HUNDRED
    return rates


FIELD_NAMES={"cost":("unit cost","单位成本"),"sale":("selling price","售价"),"extra":("per-unit charge","单件费用"),
             "sellingFlat":("flat selling fee per item","每件固定销售费"),
             "fixed":("fixed costs","固定成本"),"fee":("selling fee rate","销售费率"),"target":("target margin","目标利润率"),
             "markup":("target markup","目标加价率")}


REVISION = re.compile(
    r"\b(?:what if|instead|same scenario|as before|holding .* constant|(?:change|raise|lower|update|increase|decrease) (?:my |the )?(?:unit cost|selling price|marketplace fee|fee rate|cost|fee))\b"
    r"|^(?:(?:my |the )?(?:unit cost|selling price|cost|fee|commission) is now |add (?:an? )?\d+(?:\.\d+)?\s*% (?:selling |platform |marketplace )?(?:fee|commission)\b)"
    r"|^(?:and (?:if|what|with)|how about|what about|correction|actually|now (?:assume|use)|recalculate|use |make (?:it|the)|"
    r"how much (?:would|could|will|do) (?:i|we) (?:earn|make|keep) if|"
    r"(?:what|which) (?:selling )?price (?:do|would|should)|(?:what(?:'s| is) (?:my |the )?|show (?:me )?(?:my |the )?)(?:break[- ]?even|markup|margin|contribution))"
    r"|如果|改为|改成|保持不变|按上次|变为|调整为|调至|调到|降到|涨到|那如果|再算|保本价呢",re.I)


def carry_basis(previous,q,direction):
    if (not isinstance(previous,dict) or previous.get("analystMethod")!="margin" or previous.get("direction")!=direction
            or previous.get("details") or previous.get("economics") or previous.get("evidenceConflicts")):
        return {}
    if contains(r"(?:another|different|new|separate) (?:item|product|model|sku|variant|scenario|order)|switch to|换一款|另一[款个种]|新方案|新产品|不同型号"
                r"|\b(?:sell|buy|sold|bought|for) (?:an?|the) (?!same\b|target\b|fee\b|selling\b|new price\b)[a-z]",q):
        return {}
    basis=previous.get("analystMarginBasis")
    if not isinstance(basis,dict) or basis.get("currency") not in {"USD","CNY","EUR","GBP","$"}:
        return {}
    counts=basis.get("counts",{})
    if not isinstance(counts,dict) or not all(k in {"sold","ordered"} and type(v) is int and 0<=v<10**9 for k,v in counts.items()):
        return {}
    if not REVISION.search(q) and not FEES_EXCLUDED.search(q) and sold_answer(q,basis) is None:
        if not basis.get("awaiting"):return {}
        amounts=figures(q)
        if len(amounts)!=1:return {}
        labeled=labels_before(q,amounts)
        if q.strip(" .!?。？")!=amounts[0][0].group() and not (labeled and set(labeled)=={basis["awaiting"]}):return {}
    raw=basis.get("fields")
    if not isinstance(raw,dict) or not raw or not all(k in FIELD_NAMES and isinstance(v,str) and re.fullmatch(r"\d{1,12}(?:\.\d{1,12})?",v) for k,v in raw.items()):
        return {}
    return basis


def margin_question(payload, previous=None):
    """Explain an unresolved scenario without sending a fragment to product search."""
    q=unicodedata.normalize("NFKC",payload["query"]).strip()
    prior=carry_basis(previous,q,payload["direction"])
    matches=figures(q)
    currencies={unit for _,_,unit in matches}
    if prior: currencies.add(prior["currency"])
    zh=contains(r"[\u3400-\u9fff]",q)
    fields=labels_before(q,matches)
    rates=percentage_inputs(q)
    pending=None
    if len(currencies)>1:
        message=(f"金额使用了 {'、'.join(sorted(currencies))}。请统一币种，或提供适用的汇率和日期，再计算利润率。" if zh else
                 f"The amounts use {' and '.join(sorted(currencies))}. Restate them in one currency, or provide the applicable exchange rate and date before comparing them.")
    elif AMBIGUOUS_UNIT.search(q) or contains(r"\bper (?:kilogram|gram|kg|g|lb|oz|ml|liter|litre)\b|每(?:公斤|千克|克|升)",q):
        message=("成本与售价必须对应同一数量。请给出每包件数以及折算到同一件或同一包的成本和售价。" if zh else
                 "Which quantity does each price cover? Give the pack count and the cost and selling price for the same unit or pack.")
    elif order_counts(q,prior) is None:
        message=("请分别给出这批货的采购件数、销售件数和单件价格，销量不能超过本批采购量。" if zh else
                 "Give the units purchased, units sold and prices per unit for one batch. Units sold cannot exceed that batch’s quantity.")
    elif rates and rates.get("fee",0)+rates.get("target",0)>=1:
        message=("目标利润率与费率合计达到或超过100%，无法覆盖正的单位成本。请降低目标或费率。" if zh else
                 "The target margin and fee rate use at least 100% of revenue. No selling price can cover a positive unit cost under those terms. Lower the target or the fee.")
    elif rates and "target" in rates and "markup" in rates:
        message=("请确认目标是按售价计算的利润率，还是按成本计算的加价率。" if zh else
                 "Which target should set the price, margin on revenue or markup on cost?")
    elif BREAK_EVEN_VOLUME.search(q) and (not fields or "fixed" not in fields):
        message=("要计算保本销量，需要这段期间的固定成本总额。固定成本是多少？" if zh else
                 "How much are the fixed costs for this period? Break-even volume is fixed costs divided by positive contribution per unit, rounded up.")
    elif fields and fields.get("sale")==0:
        message=("售价为零，利润率无定义。请确认实际售价。" if zh else
                 "Margin is undefined at a zero selling price. What selling price should I use?")
    elif contains(r"[-−–]\s*(?:[$€£]|\d)|[$€£]\s*[-−]|between\b|\brange\b|区间",q):
        message=("请确认本次计算使用的单个非负成本和正的售价。" if zh else
                 "Which single nonnegative cost and positive selling price should I use for this scenario?")
    elif contains(r"\b(?:shipping|freight|packaging|fulfillment|handling)\b|运费|包装费|履约费",q):
        message=("请注明这笔费用的币种，以及它是每件费用还是整批费用。如果是整批费用，请说明分摊的件数。" if zh else
                 "What currency is the charge in, and is it per unit or for the whole order? For a total, give the number of units it covers.")
    elif prior and not matches and not rates:
        message=("请指明要修改的数值，例如单件成本、售价或销售费率。" if zh else
                 "Which input should change, the unit cost, selling price or selling fee rate?")
    elif (not prior and fields and set(fields) in ({"cost"},{"sale"}) and rates is not None and not BREAK_EVEN_VOLUME.search(q) and
          not set(rates)-{"fee"} and len(matches)==1 and len(re.findall(NUMBER,q))==1+len(rates)
          and not contains(r"\b(?:total|fixed|discount|refund|tax|VAT|shipping|freight|per set|included|net of|thousand)\b"
                           r"|[¥￥]|\d\s*[km]\b|总价|运费|退货|优惠|含税|万|千|佣金.{0,4}成本",q)
          and (not contains(r"\b(?:fees?|commission)\b|费率|佣金|平台费",q) or "fee" in rates)
          and not contains(r"\b(?:fee|commission|%)\s*(?:of|on)\s*(?:the )?(?:net|cost|profit|margin)",q)):
        need="sale" if "cost" in fields else "cost"
        field=next(iter(fields))
        ccy=matches[0][2]
        given=money(fields[field],ccy)
        message=(f"已知{FIELD_NAMES[field][1]}为 {given}。同一件商品的{FIELD_NAMES[need][1]}是多少？请注明币种。" if zh else
                 f"I have a {FIELD_NAMES[field][0]} of {given}. What is the {FIELD_NAMES[need][0]} for that same unit, including the currency?")
        pending={"currency":ccy,"unit":"per unit","awaiting":need,
                 "fields":{k:format(v,"f") for k,v in {**fields,**rates}.items()}}
    elif contains(r"\b(?:fee|commission).{0,22}\b(?:cost|included|profit|net)\b|\bnet of\b|按成本|已含",q):
        message=("请确认费用基数及已包含的费用，避免重复扣费。" if zh else
                 "What is the fee charged on, and is it already included in your cost? I need that basis to avoid counting it twice.")
    else:
        message=("请分别注明同一件商品的成本、售价和币种。请列明按售价收取的费率和每件固定费用。" if zh else
                 "Give the unit cost and selling price for the same item in one currency. Label any percentage of sales and flat charge per item separately.")
    report=result(payload,"请确认计算条件" if zh else "Check the margin inputs",message,[],now(),message)
    report.update(analystMethod="margin",clarifications=[message],suppressDiscovery=True)
    if pending: report["analystMarginBasis"]=pending
    elif prior and currencies=={prior["currency"]}:
        report["analystMarginBasis"]=prior
    return report


def is_margin_followup(payload,previous=None):
    """A cue for the router when an explicit revision omits the earlier margin terminology."""
    if not isinstance(payload,dict) or payload.get("image") or not isinstance(payload.get("query"),str):
        return False
    q=unicodedata.normalize("NFKC",payload["query"]).strip()
    if not q or len(q)>2400 or contains(r"\d{13,}",q):return False
    prior=carry_basis(previous,q,payload.get("direction"))
    return bool(prior and cost_calculation(q,contains(r"[\u3400-\u9fff]",q),now(),prior))


BREAK_EVEN_VOLUME=re.compile(r"\b(?:how many|what (?:sales )?volume|number of units).{0,60}(?:break[- ]?even|cover (?:my |the )?fixed)|"
                              r"\bbreak[- ]?even (?:quantity|volume|unit count)|保本销量|卖出?多少件.{0,8}(?:保本|回本)",re.I)


def cost_calculation(q, zh, stamp, prior=None):
    # Keep cents reliable even for large orders with sub-cent costs.
    with localcontext() as ctx:
        ctx.prec = 64
        return _cost_calculation(q,zh,stamp,prior or {})


def _cost_calculation(q, zh, stamp, prior):
    matches=figures(q)
    if not matches and not prior: return None
    currency=matches[0][2] if matches else prior["currency"]
    # Do not silently collapse negative, ranged, multi-currency or multiple-tier values.
    if (len({x[2] for x in matches})>1 or (prior and prior["currency"]!=currency) or
            contains(r"(?:[-−–]\s*(?:[$€£]|USD|CNY|\d)|(?:[$€£]|USD|CNY)\s*[-−]|between\s+[$€£]|range of|per carton|per box|每箱|整箱|区间|total (?:cost|revenue)|order total|整单成本|总成本|\d\s*(?:k|m|million|thousand|万|千)(?![a-z]))",q)):
        return None
    if contains(r"[$€£]\s*\.\d|(?:USD|CNY|EUR|GBP)\s*\.\d|(?<!\d)\.\d+\s*%|[¥￥]|(?:CAD|AUD|HKD|JPY|SGD|INR)\b|[$€£]\s*\d+(?:,\d{3})*,\d{1,2}(?!\d)",q):
        return None
    counts=order_counts(q,prior)
    if counts is None: return None
    if unassigned_number(PERCENTAGE.sub(" ", MONEY.sub(" ",q)),prior): return None
    values=labels_before(q,matches)
    rates=percentage_inputs(q)
    if prior.get("awaiting") in ("sale","cost") and len(matches)==1 and q.strip(" .!?。？")==matches[0][0].group():
        values={prior["awaiting"]:matches[0][1]}
    fees_excluded=bool(FEES_EXCLUDED.search(q))
    if values is None or rates is None or (fees_excluded and ("fee" in rates or "sellingFlat" in values)): return None
    if prior.get("awaiting") in ("sale","cost") and prior["awaiting"] not in values: return None
    if not (values or rates or prior and (counts or fees_excluded or contains(r"break[- ]?even|markup|margin|保本|加价|毛利",q))):
        return None
    # Do not apply an old value to a requested change we could not bind.
    if prior and re.search(r"\d",q) and not (values or rates) and counts==prior.get("counts",{}): return None
    if contains(r"(?:\bper\b|/)\s*(?:\d|kg\b|g\b|lb\b|oz\b|lit[er]|m[l²]?\b|kilo|gram|pound|ounce|gallon|met[er]|pack|case|pallet|batch|dozen|order)|每(?:公斤|千克|克|磅|升|毫升|米|打|托|单)|/\s*(?:箱|盒|包|千克|公斤|克|升)",q):
        return None
    current={**values,**rates}
    retained=[]
    rows=[]
    for field,value in prior.get("fields",{}).items():
        if field in current: continue
        if fees_excluded and field in ("fee","sellingFlat"): continue
        if field=="target" and "markup" in current or field=="markup" and "target" in current: continue
        amount=Decimal(value)
        key=FIELD_NAMES[field][int(zh)]
        is_rate=field in {"fee","target","markup"}
        display=percent(amount*HUNDRED) if is_rate else money(amount,currency)
        (rates if is_rate else values)[field]=amount
        retained.append(f"{key} {display}")
        record=supplied(key,display,stamp,"沿用上次的给定数值" if zh else "Retained from the preceding user-supplied scenario",
                        unit="%" if is_rate else None,currency=None if is_rate else currency)
        record["source"]="前一条消息中的假设" if zh else "Earlier user-supplied scenario"
        rows.append(record)
    ceiling=bool(CEILING.search(q) and "sale" in values and "target" in rates)
    fee_only="cost" not in values and not ceiling
    if fee_only and ("sale" not in values or "fee" not in rates or "fixed" in values or "target" in rates or "markup" in rates or contains(r"break[- ]?even|保本|盈亏平衡",q)):return None
    if contains(r"\b(?:refunds?|returns?|VAT|tax(?:es)?|rebates?|discounts?|coupon|shipping surcharge)\b|退货|优惠|折扣|增值税|含税",q): return None
    if contains(r"fee.{0,25}(?:included|embedded|already counted).{0,20}cost|cost.{0,24}includes?.{0,30}(?:fee|commission)|net of fees|成本(?:已)?包?含.{0,12}(?:佣金|手续费)",q):return None
    if not fees_excluded and contains(r"\b(?:markup|margin|profit|contribution|break[- ]?even)\b|毛利|加价|利润|保本",q) and contains(r"fee|commission|手续费|佣金|平台费",q) and "fee" not in rates and "extra" not in values and "sellingFlat" not in values:
        return None
    if BREAK_EVEN_VOLUME.search(q) and "fixed" not in values:return None
    # A fee on COGS or payouts is a different formula.
    if contains(r"(?:fee|commission|%|percent)(?:\s+(?:fee|commission))?\s*(?:of|on)\s*(?:the\s+)?(?:net|landed|purchase|cost|profit|margin)|按(?:成本|利润|净额)收取",q): return None
    if "extra" in current and not contains(r"per[- ](?:item|unit|sale|piece)|each|每件|每个|每单|每(?:卖|售)一[件个把套]",q): return None
    sets=[contains(r"^\s*(?:per set|/set\b|每套)",q[match.end():]) for match,_,_ in matches]
    if any(sets) and not all(sets):return None
    as_set=any(sets) or prior.get("unit")=="per set"
    if prior and as_set!=(prior.get("unit")=="per set"):return None
    if as_set and contains(r"\bper (?:piece|unit|item)\b|每件|每个",q):return None
    if counts and (as_set or "fixed" in values or "cost" not in values or "sale" not in values):return None
    unit_name="per set" if as_set else "per unit"
    if "fixed" in values and ("sale" not in values or not contains(r"break[- ]?even|cover (?:my |the )?fixed|盈亏平衡|回本|保本",q)): return None
    if "fixed" in values and contains(r"break[- ]?even (?:selling )?price|what price|保本(?:售)?价",q): return None
    fmt=lambda x:money(x,currency)
    cost=values.get("cost")
    extra=values.get("extra",Decimal(0))
    flat=values.get("sellingFlat",Decimal(0))
    fee=rates.get("fee",Decimal(0))
    if fee>=1 or rates.get("target",0)>=1 or ("target" in rates and "markup" in rates): return None
    basis=None if cost is None else cost+extra+flat
    for field,(match,amount,_) in zip(current,matches):
        rows.append(supplied(FIELD_NAMES[field][int(zh)],fmt(amount),stamp,q[max(0,match.start()-42):match.end()],currency=currency))
    for field,rate in rates.items():
        if field in current:
            rows.append(supplied(FIELD_NAMES[field][int(zh)],percent(rate*HUNDRED),stamp,q,unit="%"))
    statements=[]
    def add(label, value, formula, unit=unit_name):
        statements.append(f"{label}{'：' if zh else ': '}{formula} = {value}{'。' if zh else '.'}")
        rows.append({"label":label,"value":value,"conditions":formula,"checkedAt":stamp,"status":"calculated",
                     "source":"用户给定数值" if zh else "User-supplied figures","unit":unit,"currency":currency if unit in (unit_name,"order") else None})
    summary=[]
    price=values.get("sale")
    if price is not None and price<=0:return None
    if price is not None and "fee" in rates:
        charged=price*fee
        add("每件按比例收取的销售费" if zh else "Percentage selling fee per sale",fmt(charged),f"{fmt(price)} × {percent(fee*HUNDRED)}")
        payout=price-charged-flat
        formula=f"{fmt(price)} − {fmt(charged)}"+(f" − {fmt(flat)}" if "sellingFlat" in values else "")
        add("扣除已给销售费用后的单件实收" if zh else "Receipts per item after stated selling fees",fmt(payout),formula)
        if fee_only:statements.append("单件成本仍未知，无法计算单件贡献。" if zh else "A unit cost is still needed to calculate contribution.")
    if price is not None and cost is not None:
        spread=price-cost
        add("每件售价减进价" if zh else "Selling price less stated cost "+unit_name,fmt(spread),f"{fmt(price)} − {fmt(cost)}")
        add("按给定单位成本计算的毛利率" if zh else "Gross margin on the stated cost basis",percent(spread/price*HUNDRED),f"{fmt(spread)} ÷ {fmt(price)} × 100","%")
        if cost>0: add("成本加价率" if zh else "Markup on cost",percent(spread/cost*HUNDRED),f"{fmt(spread)} ÷ {fmt(cost)} × 100","%")
        elif contains(r"markup|加价率",q):
            statements.append("成本为零，加价率没有定义。" if zh else "Markup is undefined with zero cost.")
        contribution=price*(ONE-fee)-basis
        unit_margin=percent(contribution/price*HUNDRED)
        if counts:
            for field,count in counts.items():
                label=(("采购件数" if zh else "Units purchased") if field=="ordered" else ("销售件数" if zh else "Units sold"))
                source=("沿用上次给定的数量" if zh else "Quantity retained from the previous scenario") if prior.get("counts",{}).get(field)==count else q
                rows.append(supplied(label,count,stamp,source,unit="units"))
            summary.append(order_summary(counts,price,cost,price*fee+extra+flat,fmt,add,zh))
        elif "fixed" not in values and not CEILING.search(q):
            summary.append((f"每{'套' if as_set else '件'}贡献为 {fmt(contribution)}，贡献利润率为 {unit_margin}。" if zh else
                            f"At {fmt(price)} {unit_name}, your contribution is {fmt(contribution)} ({unit_margin}) after the stated costs."))
        if fee or extra or flat:
            add("已知变动成本后的单件贡献" if zh else "Contribution per unit after the stated variable charges",fmt(contribution),f"{fmt(price)} × (1 − {percent(fee*HUNDRED)}) − {fmt(basis)}")
            add("单件贡献利润率" if zh else "Contribution margin",percent(contribution/price*HUNDRED),f"{fmt(contribution)} ÷ {fmt(price)} × 100","%")
        if "fixed" in values:
            if not values["fixed"]:
                summary.append("固定成本为零，无需销售即可覆盖固定成本。" if zh else "There are no fixed costs to recover. Zero sales cover them.")
            elif contribution<=0:
                summary.append("单件贡献不为正，增加销量无法弥补正的固定成本。" if zh else "A nonpositive unit contribution cannot cover positive fixed costs through additional sales.")
            else:
                count=(values["fixed"]/contribution).to_integral_value(rounding=ROUND_CEILING)
                summary.append(f"按每件贡献 {fmt(contribution)} 计算，需卖出 {count:,} 件才能覆盖固定成本。" if zh else
                               f"You need to sell {count:,} {'unit' if count==1 else 'units'} to cover fixed costs at {fmt(contribution)} contribution per unit.")
                add("覆盖固定成本所需销量" if zh else "Whole units to cover fixed costs",f"{count}","⌈"+fmt(values["fixed"])+" ÷ "+fmt(contribution)+"⌉","units")
    if contains(r"break[- ]?even|保本|盈亏平衡",q) and "fixed" not in values and basis is not None:
        floor_price=(basis/(ONE-fee)).quantize(Decimal(".01"),rounding=ROUND_CEILING)
        summary.insert(0,f"按已给成本计算，保本售价为 {fmt(floor_price)}。" if zh else
                       f"Your break-even price is {fmt(floor_price)} {unit_name} on the stated costs.")
        formula=f"⌈100 × {fmt(basis)} ÷ (1 − {percent(fee*HUNDRED)})⌉ ÷ 100"
        add("按已知变动成本计算的保本价，向上取至分" if zh else "Break-even price rounded up to cents",fmt(floor_price),formula)
    if "target" in rates:
        denominator=ONE-fee-rates["target"]
        if denominator<=0: return None
        goal=percent(rates["target"]*HUNDRED)
        if ceiling:
            limit=(price*denominator-extra-flat).quantize(Decimal(".01"),rounding=ROUND_FLOOR)
            if limit<0:return None
            formula=f"⌊100 × ({fmt(price)} × (1 − {percent(fee*HUNDRED)} − {goal}) − {fmt(extra+flat)})⌋ ÷ 100"
            add("单位成本上限，向下取至分" if zh else "Maximum unit cost rounded down to cents",fmt(limit),formula)
            summary.append(f"要达到 {goal} 的贡献利润率，单位成本最多为 {fmt(limit)}。" if zh else
                           f"Keep the cost at or below {fmt(limit)} {unit_name} for a {goal} contribution margin.")
        if basis is not None:
            floor_price=(basis/denominator).quantize(Decimal(".01"),rounding=ROUND_CEILING)
            formula=f"⌈100 × {fmt(basis)} ÷ (1 − {percent(fee*HUNDRED)} − {goal})⌉ ÷ 100"
            add("达到目标利润率的每件售价，向上取至分" if zh else "Selling price for the target margin rounded up to cents",fmt(floor_price),formula)
            if price is not None:
                meets=price*denominator>=basis
                summary.append((f"当前售价{'达到' if meets else '低于'} {goal} 的目标。最低售价为 {fmt(floor_price)}。" if zh else
                                f"This {'meets' if meets else 'falls short of'} your {goal} target. The minimum cent price is {fmt(floor_price)}."))
            elif not basis:
                return None
        share=percent(denominator*HUNDRED)
        statements.append(f"扣除目标利润和给定费率后，售价的 {share} 用于覆盖成本。" if zh else
                          f"The stated cost can use {share} of the selling price ({denominator.normalize():f} × the price) after the target margin and selling fee.")
    if "markup" in rates:
        add("按目标加价率计算的售价" if zh else "Selling price at target markup",fmt(cost*(ONE+rates["markup"])),f"{fmt(cost)} × (1 + {percent(rates['markup']*HUNDRED)})")
    if not statements: return None
    if retained: statements.insert(0,("沿用之前给定的数值：" if zh else "Retained from your earlier scenario: ")+", ".join(retained)+("。" if zh else "."))
    if summary: statements.insert(0,(" " if not zh else "").join(summary)+"\n")
    if "fee" in rates:
        statements.append("上述费率按实际售价计收。" if zh else "The percentage fee is applied to the selling price "+unit_name+".")
    elif fees_excluded:
        statements.append("按你的设定，此计算不计销售手续费。" if zh else "This scenario excludes selling fees as requested.")
    statements.append("以上仅计入已给出的成本。请补充未计入的运费、履约费、退货损耗和固定开支，再判断净利润。" if zh else
                      "This uses the stated costs only. Account for any missing freight, fulfillment, returns and overhead before treating the result as net profit.")
    basis_record={"currency":currency,"unit":unit_name,"fields":{k:format(v,"f") for k,v in {**values,**rates}.items()}}
    if counts:
        basis_record["counts"]=counts
        if "sold" not in counts: basis_record["awaiting"]="sold"
    if fee_only and contains(r"\b(?:margin|markup|profit|contribution)\b|利润|毛利|加价率",q):
        basis_record["awaiting"]="cost"
        statements.append("每件的成本是多少？请注明币种。" if zh else "What is the unit cost, including the currency?")
    return "\n".join(statements),rows,basis_record


def named_pack_counts(q,amounts):
    """Read two counted product names, masking money so its digits cannot be reused as a count."""
    masked=list(q)
    for match,_,_ in amounts:masked[match.start():match.end()]=" "*len(match[0])
    masked="".join(masked)
    reserved={"day","week","month","year","hour","rating","review","sale","sku","model","discount","dollar","yuan","euro","pack","box","carton","order","shipment",
              "january","february","march","april","may","june","july","august","september","october","november","december","free","and","or","at","for","with","of",
              "ml","cl","oz","lb","kg","gram","liter","litre","meter","metre","inch","foot","cm","mm","percent","shipping","freight","stock","off","usd","cny","rmb","eur","gbp"}
    end=r"(?=\s*(?:[,;:.?!()（）。，；？！]|\b(?:for|at|costs?|priced|versus|vs|or|and|with|ship|includes?|are|total|while|in (?:a|the)|per (?:bag|pack|box|case))\b|$))"
    noun=r"(?P<item>[a-z][a-z'-]{1,26}(?:\s+(?!(?:for|costs?|with|priced|are|and|or|versus|each|free|shipping|usd|cny|rmb|eur|gbp|per|in)\b)[a-z][a-z'-]{1,26}){0,3}?)"
    pat=re.compile(r"(?<![\w./-])(?P<count>[1-9]\d{0,4})\s+"+noun+end,re.I)
    counts=[]
    for m in pat.finditer(masked):
        if contains(r"\b(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:tember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s+$",q[:m.start()]):continue
        name=m["item"].lower().strip()
        words=name.split()
        def singular(word):
            if word.endswith("ies") and len(word)>3:return word[:-3]+"y"
            if word.endswith("s") and not word.endswith(("ss","us")):return word[:-1]
            return word
        if any(singular(w) in reserved for w in words):continue
        counts.append((m,int(m["count"])," ".join([*words[:-1],singular(words[-1])])))
    if not counts:
        # The product noun is required after the classifier so price labels and dates cannot serve as counts.
        zhpat=re.compile(r"(?<![A-Za-z0-9./-])(?P<count>[1-9]\d{0,4})\s*(?:支|个|张|根|本|只|片|枚|件|把|套)\s*(?P<item>[\u3400-\u9fff]{1,12}?)(?=\s*(?:[，、。；：:？！,;.?!]|售价|价格|共计|共|卖|为|售|和|与|对比|或者|$))")
        for m in zhpat.finditer(masked):
            counts.append((m,int(m["count"]),m["item"]))
    return [(m,n) for m,n,_ in counts] if len(counts)==2 and counts[0][2]==counts[1][2] else []


def single_fee(q):
    """A single explicitly priced transaction, independent of any previous scenario."""
    amounts=figures(q)
    rates=PERCENTAGE.findall(q)
    if len(amounts)!=1 or len(rates)!=1:
        return None
    text=PERCENTAGE.sub("@",MONEY.sub("#",q))
    if not re.fullmatch(
            r"(?:(?:what(?:'s| is)|how much is|calculate|work out|how much would) )?(?:(?:the|a|an) )?"
            r"(?:@ (?:transaction |selling |processing |platform )?(?:fee|commission) (?:on|for|of) #"
            r"|(?:transaction |selling |processing |platform )?(?:fee|commission) (?:on|for) # (?:at|of) @)"
            r"(?: be)?[.!? ]*",text,re.I):
        return None
    return amounts[0][1],amounts[0][2],number(rates[0])/HUNDRED


def checkout_fee(q,zh,stamp):
    if single:=single_fee(q):
        gross,ccy,rate=single
        return checkout_result(gross,ccy,rate,Decimal(0),zh,stamp)
    amounts=figures(q)
    if len(amounts)!=2 or amounts[0][2]!=amounts[1][2] or contains(r"refund|returns?|discount|VAT|tax|coupon|退货|含税|优惠",q):
        return None
    (first,gross,ccy),(last,flat,_)=amounts
    base_label=r"(?:basket|cart|checkout|transaction|order) (?:amount|value|total)|订单(?:金额|总额)|购物车金额"
    if not (contains(r"(?:"+base_label+r")\s*(?:is|of|[:=为])?\s*$",q[:first.start()]) or
            contains(r"^\s+(?:basket|cart|order|transaction)\b",q[first.end():])):
        return None
    between=q[first.end():last.start()]
    rate=re.search(r"(?:checkout|payment|processing|transaction|支付|结账|交易).{0,40}(?:fees?|手续费|费率)\s*(?:of\s+|is\s+|at\s+|为\s*|[:=]\s*)?("+NUMBER+
                   r")\s*%\s*(?:(?:of|on) (?:the )?(?:basket|cart|order(?: amount| total)?|transaction(?: amount| total)?|total)\s*)?(?:plus|\+|加)\s*$",between,re.I)
    if not rate or contains(r"^\s*(?:per (?:item|unit|piece)|每件|每个|/)\b",q[last.end():]) or len(re.findall(r"%",q))!=1:return None
    fee_rate=number(rate[1])/HUNDRED
    return checkout_result(gross,ccy,fee_rate,flat,zh,stamp)


def checkout_result(gross,ccy,fee_rate,flat,zh,stamp):
    if fee_rate>=1 or gross<=0:return None
    fee=(gross*fee_rate+flat).quantize(Decimal(".01"),rounding=ROUND_HALF_UP)
    payout=gross-fee
    fee_formula=f"{money(gross,ccy)} × {percent(fee_rate*HUNDRED)}"+(f" + {money(flat,ccy)}" if flat else "")
    payout_formula=f"{money(gross,ccy)} − {money(fee,ccy)}"
    figures_out=[("每单费用" if zh else "Processing fee per order",fee,fee_formula),
                 ("扣除该费用后每单入账" if zh else "Payout per order after the stated fee",payout,payout_formula)]
    rows=[{"label":label,"value":money(value,ccy),"conditions":formula,"source":"User-supplied checkout terms",
           "unit":"per order","currency":ccy,"checkedAt":stamp,"status":"calculated"} for label,value,formula in figures_out]
    answer="\n".join(f"{label} · {formula} = {money(value,ccy)}." for label,value,formula in figures_out)
    return answer,rows


def quoted_pack_order(q,zh,stamp):
    amounts=figures(q)
    if len(amounts)!=1 or not contains(r"\b(?:how many|how much|costs?|calculate)\b|多少|算",q):return None
    match,price,ccy=amounts[0]
    packs=r"(?P<pack>box(?:es)?|cartons?|bags?|packs?|sets?)"
    price_unit=re.match(r"\s*(?:a|per|/)\s*"+packs+r"\b",q[match.end():],re.I)
    order=list(re.finditer(r"\b(?:take|buy|order|ordering|buying|purchase)\s+(?P<count>\d{1,6})\s+"+packs+r"\b",q,re.I))
    count=r"(?P<count>\d{1,6}|"+ "|".join(SMALL_NUMBERS)+r")"
    size=list(re.finditer(r"\b"+count+r"\s+(?P<item>[a-z][a-z-]{1,30})\s+(?:in (?:each|every)|per)\s+"+packs+r"\b",q,re.I))
    if not price_unit or len(order)!=1 or len(size)!=1:return None
    def singular(word):
        word=word.casefold()
        return "box" if word=="boxes" else word.removesuffix("s")
    if len({singular(m["pack"]) for m in (price_unit,order[0],size[0])})!=1:return None
    raw=size[0]["count"].lower()
    inside=int(raw) if raw.isdigit() else SMALL_NUMBERS[raw]
    boxes=int(order[0]["count"])
    if not inside or not boxes:return None
    unit=size[0]["item"]
    each=price/inside
    formula=f"{boxes} × {inside} = {boxes*inside:,} {unit}. {money(price,ccy)} ÷ {inside} ≈ {money(each,ccy)} each, before freight."
    rows=[{"label":"Units in the order","value":str(boxes*inside),"status":"calculated","source":q,"unit":unit,
           "checkedAt":stamp,"conditions":f"{boxes} × {inside}"},
          {"label":"Goods cost per piece","value":money(each,ccy),"status":"calculated","source":q,"currency":ccy,"unit":"per item",
           "checkedAt":stamp,"conditions":f"{money(price,ccy)} per pack ÷ {inside} pieces"}]
    return formula,rows


def pack_weight_calculation(q,stamp):
    mass=r"(?:g|kg|grams?|kilograms?)"
    basis=re.search(r"\bper\s+(?:("+NUMBER+r")\s*)?("+mass+r")\b",q,re.I)
    amounts=figures(q)
    if not basis or len(amounts)!=2 or amounts[0][2]!=amounts[1][2] or contains(r"shipping (?:weight|mass)|gross weight|tare|different (?:material|grade)|运重|毛重",q):
        return None
    count=r"(\d{1,6}|"+ "|".join(SMALL_NUMBERS)+r")"
    pattern=re.compile(r"\b"+count+r"\s*(?:×|[xX])?\s+("+NUMBER+r")\s*("+mass+r")\b",re.I)
    unit=basis[2].casefold()
    target=(number(basis[1]) if basis[1] else ONE)*(1000 if unit.startswith("k") else 1)
    if target<=0:return None
    rows=[]; lines=[]; rates=[]; labels=[]
    start=0
    for i,(price,amount,ccy) in enumerate(amounts,1):
        offer_text=q[start:price.start()]
        hits=list(pattern.finditer(offer_text))
        label=pack_label(offer_text,i,False)
        labels.append(label)
        start=price.end()
        if len(hits)!=1:return None
        count_key=hits[0][1].lower()
        n=int(count_key) if count_key.isdigit() else SMALL_NUMBERS[count_key]
        grams=n*number(hits[0][2])*(1000 if hits[0][3].lower().startswith("k") else 1)
        if grams<=0:return None
        rate=amount/grams*target
        rates.append(rate)
        formula=f"{money(amount,ccy)} ÷ {grams:f} g × {target:f} g"
        lines.append(f"{label} · {formula} ≈ {money(rate,ccy)} per {target:f} g.")
        rows.append({"label":f"{label} per {target:f} g","value":money(rate,ccy),"status":"calculated",
                     "formula":formula,"conditions":"Calculated from the stated pack masses. Compare like material and grade before buying.",
                     "source":q,"checkedAt":stamp,"currency":ccy,"unit":f"per {target:f} g"})
    lines.append("The two prices are equal by weight." if rates[0]==rates[1] else
                 f"{labels[int(rates[1]<rates[0])]} is cheaper by weight.")
    return "\n".join(lines),rows


def pack_label(text,index,zh,container="offer"):
    if zh:
        tag=re.search(r"([甲乙])(?:店|家|方|款|报|包|袋|盒)",text)
        return tag[0] if tag else ("第一个报价" if index==1 else "第二个报价")
    tag=re.search(r"\b(?:(?:pack|bag|box|offer)\s+([AB])|([AB])\s+(?:is|holds|contains|has|offers?))\b",text,re.I)
    return "Offer "+(tag[1] or tag[2]).upper() if tag else f"The {'first' if index==1 else 'second'} {container}"


def pack_calculation(q, zh, stamp):
    amounts=figures(q)
    if len(amounts)!=2 or len({a[2] for a in amounts})!=1:
        return None
    if contains(r"different (?:SKU|model|variant|capacity|item size)|不同(?:货号|型号|规格|容量)|\b(?:sale|clearance|coupon|折扣|优惠券).*\d+%",q):return None
    ids=re.findall(r"\b(?:SKU|model no\.?|item no\.?)\s*[:#=]?\s*([a-z0-9-]+)\b|(?:货号|型号)\s*[:：]?\s*([a-z0-9-]+)",q,re.I)
    identifiers={(a or b).casefold() for a,b in ids}
    identifiers.update(s.casefold() for s in re.findall(r"(?i:\bmodel)\s+([A-Z0-9][A-Z0-9-]{0,20})\b",q))
    if len(identifiers)>1:return None
    sizes=re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(ml|cl|liters?|litres?|l|fl oz|oz|grams?|kg|g|lbs?|mm|cm|inches|毫升|升|公斤|克|厘米)(?![a-z])",q,re.I)
    if len({(number(n),u.lower()) for n,u in sizes})>1:return None
    for amount,_,_ in amounts:
        if contains(r"^\s*(?:each(?! pack)|(?:per |/)(?:unit|item|piece|件|个)|每件|每个)",q[amount.end():]) or contains(r"(?:unit price|price per (?:item|unit|piece)|单价)\s*(?:is|of|[:=为是])?\s*$",q[:amount.start()]):
            return None
    pack_pattern=(r"\b(?P<count>\d{1,5})\s*[- ]?(?:pack|pieces?|units?)\b|\bpack of (?P<pack>\d{1,5})\b|"
                  r"(?P<zh>\d{1,5})\s*(?:件装|个装|只装|支装|瓶装)|每(?:袋|包|盒)\s*(?P<bag>\d{1,5})\s*[颗枚件个只把根张]|"
                  r"\b(?:pack|bag|box)\s+[AB12]\s+(?:is|contains|has)\s+(?P<labelled>\d{1,5})\b")
    explicit=list(re.finditer(pack_pattern,q,re.I))
    if len(explicit)==2:
        names=[]
        for entry in explicit:
            product=re.match(r"\s+of\s+([a-z][a-z -]{0,42}?)(?=\s+(?:for|at|with|costs?|priced|and|or|vs|versus)\b|[,;:.!?]|$)",q[entry.end():],re.I)
            if product:names.append(product[1].strip().casefold())
        if len(set(names))>1:return None
    packs=[(m,int(next(v for v in m.groups() if v))) for m in explicit] if explicit else named_pack_counts(q,amounts)
    if len(packs)!=2:return None
    first_end=max(amounts[0][0].end(),packs[0][0].end())
    second_start=min(amounts[1][0].start(),packs[1][0].start())
    if first_end>second_start: return None
    parts=[]; rows=[]; unit_prices=[]; labels=[]
    start=0
    container="bag" if contains(r"\bbags?\b",q) else "pack"
    for i,((match,price,ccy),(pack,count)) in enumerate(zip(amounts,packs),1):
        if not count: return None
        each=price/Decimal(count)
        unit_prices.append(each)
        formula=f"{money(price,ccy)} ÷ {count}"
        amount=money(each,ccy)
        parts.append(f"{pack[0]}: {formula} ≈ {amount}"+(" / 件。" if zh else " per item."))
        excerpt=q[min(match.start(),pack.start()):max(match.end(),pack.end())]
        end=max(match.end(),pack.end())
        labels.append(pack_label(q[start:end],i,zh,container))
        start=end
        rows.extend([supplied("报价" if zh else "Quoted pack",excerpt,stamp,excerpt,"pack",ccy),
                     {"label":"折算单价" if zh else "Per-item pack price","value":amount,"checkedAt":stamp,
                      "status":"calculated","source":excerpt,"conditions":formula,"unit":"per item","currency":ccy}])
    if unit_prices[0]==unit_prices[1]:
        parts.append("按给定数量折算，两份报价的单件价格相同。" if zh else "The quoted per-item prices are equal.")
    else:
        lower=int(unit_prices[1]<unit_prices[0])
        unit_gap=money(abs(unit_prices[0]-unit_prices[1]),amounts[0][2])
        parts.append(f"{labels[lower]} 每件便宜 {unit_gap}。" if zh else
                     f"{labels[lower]} is cheaper by {unit_gap} per item on the quoted basis.")
    return "\n".join(parts),rows


def sellable_cost(q, zh, stamp):
    if not contains(r"(?:per|each|one)\s+(?:actual(?:ly)?\s+)?(?:sellable|saleable|salable|usable)|cost.{0,30}(?:sellable|saleable)|(?:sellable|saleable).{0,30}(?:unit cost|cost per)|可售.{0,8}(?:成本|单价)|每(?:一)?件可售",q):
        return None
    ask=("请给出同一批货的总支出、币种和实际可售件数。退回的货品能否再次销售？" if zh else
         "What did the entire shipment cost, in which currency, and how many units are actually sellable? Returned units only reduce that count if they cannot be resold.")
    costs=figures(q)
    if len(costs)!=1: return ask,[]
    match,amount,ccy=costs[0]
    before=q[:match.start()]
    after=q[match.end():]
    total_label=r"total(?: (?:landed |shipment |order |cash |purchase )?(?:cost|cash|spend|outlay))?|order (?:cash|cost|outlay|spend)|shipment (?:cost|total)|landed cost|paid|spent|总支出|总花费|总货款|总落地成本|总成本|实付"
    is_total=contains(r"(?:"+total_label+r")\s*(?:(?:is|was|of|for the (?:order|shipment)|came to)\s*|[=:为是共]\s*)*$",before) or contains(r"^\s*(?:in total|total\b|for (?:the (?:whole |entire )?(?:order|shipment)|\d+\s*(?:units?|items?|pieces?))|总计|总成本)",after)
    if contains(r"\b(?:budget|available cash|reserve|i have)\b|预算|可用现金",before) and not contains(r"\b(?:paid|spent|shipment cost|order cost)\b|实付|总支出",before):return ask,[]
    if not is_total or contains(r"^\s*(?:each|per\b|[/／]|\d*\s*每件)",after):return ask,[]
    count=r"(?<![\d.])(\d{1,3}(?:,\d{3})+|\d{1,9})(?![\d.])"
    def find_count(patterns):
        values=[]
        for pattern in patterns: values.extend(int(v.replace(",","")) for v in re.findall(pattern,q,re.I))
        return values[0] if values and len(set(values))==1 else None
    n=find_count([count+r"\s*(?:(?:of (?:them|these)|units?|pieces?|items?|件|个|只)\s*)?(?:(?:are|were|still|actually|can be|remain(?:ed)?)\s*)*(?:sellable|saleable|salable|可售|能卖|可以出售)",
                  r"(?:sellable (?:units?|quantity|count)|saleable (?:units?|quantity)|可售(?:件数|数量|库存)?)\s*(?:[:=为是]|is|of)?\s*"+count])
    ordered=find_count([r"(?:ordered|purchased|bought|for|订购|采购|买了)\s*"+count+r"\s*(?:units?|pieces?|items?|件|个|只)",
                        count+r"\s*(?:units?|pieces?|items?|件)?\s*(?:were |are )?(?:ordered|purchased|bought|订购)"])
    subset=re.search(count+r"\s+(?:out )?of\s+(?:the\s+)?"+count+r"\s*(?:units?|pieces?|items?)?\s*(?:are |were )?(?:sellable|saleable)",q,re.I)
    if subset:
        selected,total=(int(s.replace(",","")) for s in subset.groups())
        if ordered is not None and total!=ordered:return ask,[]
        n,ordered=selected,total
    loss=find_count([count+r"\s*(?:units?|pieces?|items?|件|个)?\s*(?:(?:are|were|must be)\s*)?(?:unsellable|unsaleable|unusable|scrapped|discarded|cannot be (?:re)?sold|不可售|报废|无法出售)"])
    if n is None and ordered is not None and loss is not None and ordered>=loss: n=ordered-loss
    if n is None or (ordered is not None and (n>ordered or (loss is not None and n!=ordered-loss))):return ask,[]
    if n==0: return ("实际可售件数为零，无法计算每件可售成本。" if zh else "There are zero sellable units, so cost per sellable unit is undefined."),[]
    per=amount/Decimal(n)
    formula=f"{money(amount,ccy)} ÷ {n:,}"
    value=money(per.quantize(Decimal(".0001")),ccy)
    text=(f"每件可售成本约为 {value}（{formula}）。分母是实际可售件数，结果仅覆盖所给总支出。" if zh else
          f"Cost per sellable unit is approximately {value} ({formula}). The denominator is actual sellable units. The numerator covers only the stated shipment spend.")
    if ordered is not None: text+=(f" 订购数量为 {ordered:,} 件。" if zh else f" The order contained {ordered:,} purchased units.")
    rows=[supplied("批次总支出" if zh else "Stated shipment spend",money(amount,ccy),stamp,q,"shipment",ccy)]
    if loss is not None and ordered is not None:
        rows.extend([supplied("订购量" if zh else "Ordered units",ordered,stamp,q,"units"),supplied("不可售" if zh else "Unsellable units",loss,stamp,q,"units")])
    rows.append({"label":"实际可售件数" if zh else "Actual sellable units","value":str(n),"source":q,
                 "status":"calculated" if ordered is not None and loss is not None else "user-provided",
                 "checkedAt":stamp,"conditions":f"{ordered} − {loss}" if ordered is not None and loss is not None else q,"unit":"units"})
    rows.append({"label":"每件可售成本" if zh else "Cost per sellable unit","status":"calculated","value":value,
                 "source":q,"conditions":formula,"checkedAt":stamp,"unit":"per sellable unit","currency":ccy})
    return text,rows


def daily_sales(q,zh,stamp):
    if not contains(r"units sold|\bsold\b|\bsales\b|销量|售出|成交|卖出|卖了",q):return None
    duration=r"(\d{1,5})\s*[- ]?(days?|weeks?|天|日|周|星期)"
    spans=list(re.finditer(duration,q,re.I))
    ask=("请分别提供每个窗口的起止日期或天数、实际成交件数，以及退货是否已扣除。" if zh else
         "Give the units sold and exact duration for each window, with the returns treatment. Compare units sold per day within matching markets, variants and availability.")
    if len(spans)<2:
        return (ask,[]) if contains(r"unequal|different[- ]length|different (?:periods|windows)|时间不同|时段不同|窗口不同|不等长",q) else None
    if len(spans)!=2 or figures(q):return ask,[]
    if contains(r"revenue|sales value|\bgmv\b|销售额|成交额|\d\.\d|\d\s*[-–]\s*\d|(?:^|\s)[-−]\s*\d",q):return ask,[]
    has_orders=contains(r"\borders?\b|\btransactions?\b|\d\s*单",q)
    has_units=contains(r"\bunits?\b|\bpieces?\b|\bitems?\b|\d\s*(?:件|个|只)",q)
    if has_orders and has_units:return ask,[]
    measure=("orders/day" if has_orders else "units/day")
    if has_orders and contains(r"\bsold\b|\bunits sold\b",q):return ask,[]
    count=r"(\d{1,3}(?:,\d{3})+|\d{1,9})"
    pairs=[]
    for idx,span in enumerate(spans):
        before=q[spans[idx-1].end() if idx else 0:span.start()]
        after=q[span.end():spans[idx+1].start() if idx==0 else len(q)]
        preceding=re.search(count+r"\s*(?:(?:units?|items?|pieces?|orders?|transactions?|sales|sold|成交|售出|件|单|销量)\s*)*(?:(?:in|over|during|across|for|within|the (?:last|past|first|next|second)|/|，|,)\s*)+$",before,re.I)
        following=re.match(r"\s*(?:[,:：，内中]|period\b|window\b|we\b|I\b|sold\b|sales\b|of\b|had\b|with\b|saw\b|were\b|was\b|共|已|卖出|卖了|售出|成交|销量|为|是|\s)*\s*"+count+r"\s*(?:units?|sold|sales|items?|pieces?|件|个|单)?",after,re.I)
        mode=pairs[0][2] if pairs else (1 if preceding else 2)
        chosen=preceding if mode==1 else following
        if not chosen:return ask,[]
        days=int(span[1])*(7 if span[2].lower().startswith("week") or span[2] in ("周","星期") else 1)
        if days<=0:return ask,[]
        pairs.append((int(chosen[1].replace(",","")),days,mode))
    if contains(r"search(?:es| volume)?|listings?|returns?|refunds?|退货|搜索|刊登",q) and not contains(r"\bnet (?:units|sales)|扣除退货|净销量",q):
        return ask,[]
    rates=[Decimal(units)/Decimal(days) for units,days,_ in pairs]
    lines=[]; rows=[]
    for i,((units,days,_),rate) in enumerate(zip(pairs,rates),1):
        value=f"{rate:.4f}".rstrip("0").rstrip(".") or "0"
        label=f"窗口 {i} 日均" if zh else f"Window {i} daily rate"
        formula=f"{units:,} ÷ {days}"
        lines.append(f"{label}: {formula} ≈ {value}"+((" 单/天。" if has_orders else " 件/天。") if zh else f" {measure}."))
        rows.append({"label":label,"value":value,"unit":measure,"source":q,"checkedAt":stamp,"status":"calculated","conditions":formula})
    if rates[0]:
        delta=percent((rates[1]/rates[0]-ONE)*HUNDRED)
        lines.append(f"第二窗口相对第一窗口的日均变化为 {delta}。" if zh else f"The second daily rate differs from the first by {delta}.")
    else:lines.append("首个日均为零，相对增长率无定义。" if zh else "Relative growth is undefined from a zero first rate.")
    lines.append("此比较只适用于给定记录。请核对退货口径、型号、地区、渠道、促销和缺货天数后再判断需求。" if zh else
                 "These rates describe the supplied records. Match returns treatment, variant, geography, channel, promotions and in-stock days before drawing a demand conclusion.")
    return "\n".join(lines),rows


OFFER_MARK = re.compile(
    r"\b(?:supplier|vendor|offer|quote)\s+([ab12]|one|two)\b|"
    r"\b(?:supplier|vendor)\s+((?-i:[A-Z][A-Za-z0-9'-]{1,26}(?:\s+[A-Z][A-Za-z0-9'-]{1,26})?))(?=\s*(?:[:：,]|\b(?:quotes?|offers?|has|requires?|MOQ)\b))|"
    r"\b(first|second|one|the other)\s+(?:vendor|supplier)\b|"
    r"\b(One|the other)(?=\s+(?:quotes?|asks?|charges?|offers?|can supply)\b)|"
    r"\b([ab])(?=\s*(?:[:：]|\s+(?:quotes?|offers?|charges?|has|requires?|asks?|wants?|at|with|MOQ|minimum)\b))|"
    r"(?:供应商|供货商|厂家|工厂|方案|报价方)\s*([甲乙AB12一二])|(?:供应商|厂家)([\u3400-\u9fff]{2,8}?)(?=[:：]|报价)|"
    r"([甲乙AB])\s*(?=方|家|供应商|厂家|报|起订|的?MOQ|[：:])",re.I)
QTY=r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{1,9})(?![\d.,]\d)"
PIECES=r"(?:units?|pieces?|items?|pcs?|件|个|只|台|套)"
EXTRA=r"(?P<charge>(?:freight|shipping|delivery|handling|inspection|brokerage|setup|tooling)(?:\s+(?:fee|charge|cost))?|海运费|运费|运输费|配送费|检验费|验货费|手续费|模具费|开模费)"


def single_quantity(text,patterns):
    found={int(x.replace(",","")) for pat in patterns for x in re.findall(pat,text,re.I)}
    if len(found)>1:return -1
    return next(iter(found),None)


def charge_basis(left,right):
    """Only attach a charge when it immediately labels this amount."""
    left=left[-65:]
    right=right[:65]
    start=re.search(EXTRA+r"(?:\s+(?:is|costs?|of|at|flat|per (?:shipment|order|unit|item)))?\s*[:：=为是]?\s*$",left,re.I)
    end=re.match(r"\s*(?:(?:flat|in|for|total|of|per (?:shipment|order|unit|item))\s+)*"+EXTRA,right,re.I)
    if not (start or end):return None
    name=(start or end)["charge"]
    matched=(start or end)[0]
    before_label=left[:start.start()] if start else left
    after_label=right if start else right[end.end():]
    def applies(pattern):
        return (contains(pattern,matched) or contains(r"(?:"+pattern+r")\s*$",before_label) or
                contains(r"^\s*(?:"+pattern+r")",after_label))
    if applies(r"per\s*(?:kg|lb|carton|box|pallet)|每(?:公斤|千克|磅|箱|托)"):return "unknown",name
    if applies(r"per[- ](?:unit|item|piece)|each\b|/\s*(?:unit|item|pc)\b|每件|每个|每只|/\s*(?:件|个|只)"):return "unit",name
    return "order",name


def read_offer(text,desired=None,piece_name=""):
    moq=single_quantity(text,[r"(?:\bMOQ(?=\b|\d)|minimum(?: (?:purchase|order))?(?: (?:of|size|quantity|qty))?|at least|requires?|(?:won't sell|will not sell) fewer than|starts at|起订量|最小起订量|最低订量|至少订购|最低)\s*(?:(?:of|is)\s+|[:=为是]\s*)*"+QTY,
                              QTY+r"[-\s]*(?:"+PIECES+r")?\s*(?:MOQ\b|minimum\b|起订|起批)"])
    ordered=single_quantity(text,[r"(?:ordering|purchase quantity|order quantity|order size|ordering quantity|buying|order of|实际订量|订购量|订购|采购量)\s*(?:(?:of|is)\s+|[:=为是]\s*)*"+QTY,
                                  QTY+r"\s*"+PIECES+r"\s*(?:ordered|purchased|at\s+(?:"+CODE+r"))"])
    if moq==-1 or ordered==-1 or (moq and ordered is not None and ordered<moq):return None,"quantity"
    qty=ordered or moq or desired
    if not qty:return None,"quantity"
    if contains(r"\d\s*(?:cartons?|cases?|boxes|pallets?|dozen)\b|\d\s*(?:箱|盒|包)\s*(?:起订|起批|MOQ)",text):
        return None,"unit"
    if contains(r"\d\s*(?:–|-|至|~|到)\s*\d|\d\s*[kK万千](?![a-z])|(?:[$€£]|USD|CNY)\s*[-−]\s*\d",text):return None,"tier"
    tiers=single_quantity(text,[QTY+r"\s*(?:\+|及以上|起的单价)",r"(?:tier (?:of|at)|price (?:at|for)|单价适用于|价格适用于)\s*"+QTY,
                                r"\bat\s+"+QTY+r"\s*"+PIECES])
    if tiers==-1 or (tiers and tiers!=qty):
        minimum_tier=re.search(QTY+r"\s*\+",text)
        if not (tiers and minimum_tier and qty>=tiers):
            return None,"tier"
    price=None; charges=[]; unclear=False; embedded_freight=False
    for m,amount,ccy in figures(text):
        left,right=text[:m.start()],text[m.end():]
        per_unit=(contains(r"(?:unit price|price per (?:unit|piece|item)|unit cost|单价|每(?:件|只|个|台|把|套))\s*(?:(?:is|of)\s+|[:=为是]\s*)*$",left) or
                  contains(r"^\s*(?:(?:each|apiece|per[- ](?:unit|piece|item)|a (?:unit|piece))\b|/\s*(?:unit|item|pcs?|件|个|只|台|套)|每(?:件|只|个|台))",right) or
                  contains(r"\d[\d,]*\s*(?:"+PIECES+r")\s*(?:at|@)\s*$",left) or
                  (piece_name and contains(r"^\s*(?:per|a)\s+"+re.escape(piece_name)+r"\b",right)))
        charge=charge_basis(left,right)
        if charge:
            scope,name=charge
            embedded=contains(r"(?:includes?|including|inclusive of|含|其中运费)\s*$",left) and not contains(r"(?:not include|不含)\s*$",left)
            if embedded:
                embedded_freight|=contains(r"shipping|delivery|freight|运费|运输费|配送费",name)
            elif scope=="unknown" or any(c[0].casefold()==name.casefold() for c in charges):unclear=True
            else:charges.append((name,amount,ccy,scope,m[0]))
        elif contains(r"^\s*(?:per |/)\s*(?:carton|case|box|pallet|pack|dozen|kg|箱|盒|公斤|包)",right) or contains(r"每(?:箱|盒|包|公斤)(?:单价|价格)?\s*[:=为是]?\s*$",left):
            return None,"unit"
        elif per_unit:
            if price:return None,"tier"
            price=(amount,ccy,m[0])
        else:
            # An unrelated budget in the question is not an offer charge.
            if not contains(r"(?:budget|reserve|预算|预留)\s*(?:of|is|为|[:=])?\s*$",left):unclear=True
    if not price:return None,"unit"
    if any(charge[2]!=price[1] for charge in charges):unclear=True
    included=embedded_freight or contains(r"(?:freight|shipping|delivery)\s+(?:is\s+)?(?:included|prepaid|free)|(?:includes?|including|free)\s+(?:freight|shipping|delivery)|\b(?:each|per piece|a piece|per unit) delivered\b|包邮|含运费|运费已含|免运费",text)
    if contains(r"not included|excluded|不含运费|不包邮",text):included=False
    if included and charges:unclear=True
    if charges and contains(r"(?:freight|shipping|delivery|运费)[^?!.。；;]{0,80}(?:[ \t](?:for|on|across) (?:both|either) (?:orders?|suppliers?|shipments?)|两家共用|两单合计)",text):
        unclear=True
    terms=tuple(re.findall(r"\b(?:EXW|FCA|FOB|CFR|CIF|CPT|CIP|DAP|DPU|DDP)\b",text,re.I))
    return {"qty":qty,"moq":moq,"ordered":ordered,"price":price,"charges":charges,"included":included,"unclear":unclear,
            "terms":tuple(s.upper() for s in terms),"text":text.strip()},None


def quote_threshold(q,zh,stamp):
    amounts=figures(q)
    if len(amounts)!=2 or not all(amount>0 for _,amount,_ in amounts):return None
    a,b=amounts
    if ({a[2],b[2]}=={"CNY","USD"} and
            contains(r"\brate\b.{0,45}\b(?:quotes? tie|prices? tie|break[- ]even|equal)\b",q) and
            contains(r"\b(?:same|matching|identical) (?:terms|scope|quantity|order)\b",q)):
        quoted={row[2]:row[1] for row in amounts}
        rate=quoted["CNY"]/quoted["USD"]
        value=f"{rate:.5f}".rstrip("0").rstrip(".")+" CNY per USD"
        formula=f"{quoted['CNY']:.2f} ÷ {quoted['USD']:.2f} ≈ {value}"
        answer=(f"The goods quotes tie at {value} ({formula}) if both amounts cover the same unit and terms. "
                "Above that rate the CNY quote is lower after conversion. Below it the USD quote is lower.")
        row={"label":"Break-even exchange rate for the given quotes","value":value,"source":"User-supplied quotes",
             "status":"calculated","unit":"CNY per USD","checkedAt":stamp,"conditions":formula+" on the same quote basis."}
        return answer,[row]
    if (a[2]==b[2] and contains(r"\b(?:absorb|headroom|extra.{0,30}(?:match|equiv)|before matching)\b|最高还能|还可承担",q)
            and contains(r"\b(?:per|each)\s+[a-z]+|每件|每个",q)):
        scopes={tag.upper():price for (match,price,_),end in zip(amounts,(b[0].start(),len(q)))
                if (tag:=next(iter(re.findall(r"^\s*(FOB|DDP)\b",q[match.end():end],re.I)),None))}
        if set(scopes)!={"FOB","DDP"}:return None
        difference=scopes["DDP"]-scopes["FOB"]
        value=money(difference,a[2])
        formula=f"{money(scopes['DDP'],a[2])} − {money(scopes['FOB'],a[2])} = {value}"
        if difference<0:
            answer=f"The FOB quote is already {money(-difference,a[2])} higher per item before its remaining charges, assuming the quotes cover the same product."
        else:
            answer=(f"The FOB quote can absorb up to {value} per item in additional costs ({formula}) if the quotes cover the same product and the DDP price includes delivery to your destination. "
                    "The cheaper landed quote remains unverified. Confirm the FOB freight, applicable duties and import fees before choosing.")
        row={"label":"Additional cost threshold between the FOB and DDP quotes","value":value,"source":"User-supplied quotes",
             "status":"calculated","unit":"per item","currency":a[2],"checkedAt":stamp,"conditions":formula+" for the same product and destination."}
        return answer,[row]
    return None


def supplier_cash(q,zh,stamp):
    threshold=quote_threshold(q,zh,stamp)
    if threshold:return threshold
    fx_matches=list(re.finditer(r"(?<![\d.,])1\s*(?:USD\b|美元)\s*(?:=|＝|equals?|兑换|兑)\s*("+NUMBER+r")\s*(?:CNY\b|RMB\b|元人民币|人民币|元)",q,re.I))
    quoted_fx=number(fx_matches[0][1]) if len(fx_matches)==1 else None
    quote_text=q
    for match in reversed(fx_matches):
        quote_text=quote_text[:match.start()]+" "*len(match[0])+quote_text[match.end():]
    parts=segment_offers(quote_text,OFFER_MARK)
    if not parts:return None
    keys=[key for key,_ in parts]
    preamble=quote_text[:quote_text.find(parts[0][1])]
    wanted=re.search(r"(?:\b(?:for|need|(?:want|plan) to (?:buy|order)|(?:only|cannot) take (?:more than )?)\s*"+QTY+
                     r"\s+([a-z][a-z\s-]{1,60}?)(?=[,.;]|$)|(?:打算买|想订|打算订|打算采购|只想订|采购|共)\s*"+QTY+r"\s*(?:把|个|件|只|套|支|台|枚))",preamble,re.I)
    desired=int((wanted[1] or wanted[3]).replace(",","")) if wanted else None
    # "Compare A ... vs B ... for 100 units" is one request. Never transfer a
    # quantity specific to B to A when either quote has its own tier or count.
    if not desired and contains(r"^\s*(?:please )?compare\b|\b(?:which|compare) (?:quote|offer|supplier)",q):
        shared=re.search(r"\bfor\s+"+QTY+r"\s+(?:units?|pieces?|items?)\s*[.?!]*$",q,re.I)
        if shared and not contains(r"\b(?:MOQ|minimum|tier)\b|\d\s*(?:\+|units?\b|pieces?\b|items?\b)",q[:shared.start()]):
            desired=int(shared[1].replace(",",""))
    noun=wanted[2].strip().split()[-1] if wanted and wanted[2] else ""
    if noun.lower().endswith("s") and not noun.lower().endswith("ss"):noun=noun[:-1]
    analyses=[read_offer(unicodedata.normalize("NFKC",quote),desired,noun) for _,quote in parts]
    for (offer,_),(_,quote) in zip(analyses,parts):
        if offer:offer["text"]=quote
    if not any(figures(q)):return None
    if any(err for _,err in analyses):
        if any(offer for offer,_ in analyses):
            lines=[];rows=[]
            for (name,quote),(offer,err) in zip(parts,analyses):
                if offer:
                    quantity=offer["qty"]; price,ccy,_=offer["price"]; value=money(quantity*price,ccy)
                    formula=f"{quantity:,} × {money(price,ccy)} = {value}"
                    lines.append(f"{name} "+("的报价订单小计为 " if zh else "quoted order subtotal: ")+formula+".")
                    rows.append({"label":name+(" · 报价小计" if zh else " · quote subtotal"),"value":value,"status":"calculated","checkedAt":stamp,"source":quote,"conditions":formula,"unit":"order","currency":ccy})
                else:
                    reason={"tier":("价格档位","price tier"),"unit":("币种及包装计价单位","currency and quoted pack or unit basis"),
                            "quantity":("订量及最低订量","order quantity and MOQ")}[err][int(not zh)]
                    lines.append(f"{name} 的{reason}仍需确认。" if zh else f"Confirm {name}’s {reason} before ranking the offers.")
                    tier=re.search(QTY+r"\s*\+",quote) if err=="tier" else None
                    if tier:
                        lines.append(f"{name} 所报价格的档位从 {tier[1]} 件起。" if zh else
                                     f"{name}’s stated price tier starts at {tier[1]} units.")
                    rows.append({"label":name,"value":quote,"status":"user-provided","source":quote,"checkedAt":stamp,"conditions":reason})
            lines.append("比较前请确认缺失的单价、运费及交付条款。" if zh else "Compare firm unit prices together with any missing freight and delivery terms.")
            return "\n".join(lines),rows
        # Preserve the general comparison response for conceptual questions with incomplete offers.
        gaps={err for _,err in analyses if err}
        if "tier" in gaps: return ("单价档位与起订量或实际订量尚未匹配。请提供两份在实际订量下有效的单价。" if zh else "The price tiers and purchase quantities do not establish a matched unit price for both offers. Ask each supplier to quote the exact order quantity."),[]
        if "unit" in gaps:return ("请确认每份报价的单价币种及计价单位。整箱或整包价格需要每箱件数后才能折算。" if zh else "Confirm each unit price, its currency and the unit being purchased. A carton or pack price needs a verified item count before comparison."),[]
        return ("请确认各自的起订量和实际订量。如果实际数量低于起订量或有多个数量档位，则需重新报价。" if zh else "Confirm each supplier’s MOQ and actual purchase quantity. An order below MOQ or with multiple unmatched quantities needs a revised quote."),[]
    offers=[a for a,_ in analyses]
    totals=[]; inclusive=[]; charge_types=[]; lines=[]; rows=[]
    for label,offer in zip(keys,offers):
        qty=offer["qty"];price,ccy,_=offer["price"]; total=price*qty
        totals.append(total)
        inclusive.append(total)
        charge_types.append({"freight" if contains(r"shipping|delivery|freight|运费|运输费|配送费",name) else name.casefold() for name,*_ in offer["charges"]})
        mode=("最低订量" if zh else "MOQ") if offer["moq"]==qty else ("订购" if zh else "order")
        line=f"{label} ({mode} {qty:,}): {qty:,} × {money(price,ccy)} = {money(total,ccy)}"
        lines.append(line+("，为报价订单小计。" if zh else " in quoted order value."))
        rows.extend([supplied(label+" · "+mode,qty,stamp,offer["text"],"units"),
                     supplied(label+(" · 单价" if zh else " · unit price"),money(price,ccy),stamp,offer["text"],"per unit",ccy),
                     {"label":label+(" · 报价小计" if zh else " · quote subtotal"),"value":money(total,ccy),"unit":"order","currency":ccy,
                      "status":"calculated","source":offer["text"],"checkedAt":stamp,"conditions":line}])
        if offer["unclear"]:
            lines.append((f"{label} 的额外费用需要核实币种、单位、重复项目及是否已含。" if zh else
                          f"For {label}, confirm the currency, charging basis and inclusion of the extra amounts before adding them."))
        elif offer["charges"]:
            subtotal=total; detail=[]
            for name,amount,ccy,scope,raw in offer["charges"]:
                extended=amount*(qty if scope=="unit" else 1)
                detail.append(name+" "+money(amount,ccy)+(f" × {qty:,}" if scope=="unit" else ""))
                subtotal+=extended
                rows.append(supplied(label+" · "+name,money(amount,ccy),stamp,offer["text"],"per unit" if scope=="unit" else "per shipment",ccy))
            inclusive[-1]=subtotal
            calculation=money(total,ccy)+" + "+" + ".join(detail)+" = "+money(subtotal,ccy)
            lines.append((f"{label} 加已给费用：" if zh else f"{label} including stated charges: ")+calculation+".")
            rows.append({"label":label+(" · 含已给费用小计" if zh else " · subtotal with stated charges"),"value":money(subtotal,ccy),
                         "currency":ccy,"unit":"order","status":"calculated","checkedAt":stamp,"source":offer["text"],"conditions":calculation})
        elif offer["included"]:
            lines.append(f"{label} 已含运费，无需重复计算。" if zh else f"{label} includes freight in its quote. It is counted once.")
    cca,ccb=(o["price"][1] for o in offers)
    reconciled=same_freight_coverage(q,offers)
    if cca==ccb=="$":
        lines.append("以下金额比较以两份报价中的 $ 代表同一币种为前提，请确认币种代码。" if zh else
                     "The dollar comparisons below assume both $ quotes use the same currency. Confirm the currency codes.")
    if cca!=ccb:
        same_goods=({cca,ccb}=={"USD","CNY"} and all(not o["unclear"] and not o["included"] and not o["charges"] for o in offers)
                    and offers[0]["qty"]==offers[1]["qty"] and offers[0]["terms"]==offers[1]["terms"])
        if same_goods and quoted_fx and quoted_fx>0:
            converted=[amount*quoted_fx if ccy=="USD" else amount for amount,ccy in zip(totals,(cca,ccb))]
            diff=abs(converted[0]-converted[1])
            winner=keys[int(converted[1]<converted[0])]
            line=(f"按给定汇率 1 USD = {quoted_fx} CNY，货款为 {money(converted[0],'CNY')} 与 {money(converted[1],'CNY')}。" if zh else
                  f"At your rate of {quoted_fx} CNY per USD, goods subtotals are {money(converted[0],'CNY')} and {money(converted[1],'CNY')}.")
            lines.append(line)
            if diff:
                lines.append(f"{winner} 的货款少 {money(diff,'CNY')}。" if zh else f"{winner}’s goods cost {money(diff,'CNY')} less.")
            rows.append({"label":"Goods cost difference at supplied exchange rate","value":money(diff,"CNY"),
                         "status":"calculated","source":fx_matches[0][0],"checkedAt":stamp,"currency":"CNY","unit":"order",
                         "conditions":line})
        elif same_goods and contains(r"\b(?:tie|break[- ]even|equal|same price)\b|持平|相同",q) and all(totals):
            by_ccy=dict(zip((cca,ccb),totals))
            threshold=by_ccy["CNY"]/by_ccy["USD"]
            formula=f"{by_ccy['CNY']:.2f} CNY ÷ {by_ccy['USD']:.2f} USD ≈ {threshold:.6g} CNY per USD"
            lines.append(("两份货款的持平汇率为 " if zh else "The goods-only break-even rate is ")+formula+".")
            rows.append({"label":"Exchange rate at equal goods cost","value":f"{threshold:.6g} CNY per USD",
                         "status":"calculated","source":"Quoted goods totals","checkedAt":stamp,"unit":"CNY per USD","conditions":formula})
        else:
            lines.append("两份报价币种不同，需以同一日期的汇率换算后才能比较现金占用。" if zh else
                         "The quotes use different currencies. A dated exchange rate is needed before comparing their cash requirements.")
    elif reconciled:
        more=int(inclusive[1]>inclusive[0])
        difference=money(abs(inclusive[0]-inclusive[1]),cca)
        lines.append((f"按同一目的地及订量，含已知运费的小计差额为 {difference}。" if zh else
                      f"At the same stated destination and quantity, the freight-inclusive subtotals differ by {difference}.")+
                     ((" "+keys[1-more]+(" 的小计较低。" if zh else " has the lower quoted subtotal.")) if inclusive[0]!=inclusive[1] else ""))
    elif desired and all(o["qty"]==desired and not o["terms"] and not o["unclear"] for o in offers) and offers[0]["included"]!=offers[1]["included"] and any(x=={"freight"} for x in charge_types):
        delta=money(abs(inclusive[0]-inclusive[1]),cca)
        cheaper=keys[int(inclusive[1]<inclusive[0])]
        lines.append(f"如果两份报价运到同一地点，{cheaper} 的货款加运费小计低 {delta}。" if zh and inclusive[0]!=inclusive[1] else
                     "如果两份报价运到同一地点，货款加运费小计相同。" if zh else
                     f"If both quotes ship to the same destination, {cheaper} is {delta} lower on goods plus freight." if inclusive[0]!=inclusive[1] else
                     "The goods-and-freight subtotals tie if both quotes cover the same destination.")
    elif offers[0]["terms"]!=offers[1]["terms"] or offers[0]["included"]!=offers[1]["included"]:
        lines.append("两份报价涵盖的交付范围不同，无法据此比较纯货款或落地成本。" if zh else
                     "The quoted delivery scopes differ. These subtotals cannot determine which supplier has lower goods-only or landed cost.")
    elif any(charge_types) and charge_types[0]==charge_types[1] and not any(o["unclear"] for o in offers):
        # A separate winner on the goods alone would contradict the combined subtotal.
        pass
    elif totals[0]!=totals[1]:
        index=int(totals[1]<totals[0])
        diff=money(abs(totals[0]-totals[1]),cca)
        lines.append(f"按各自报价订量，{keys[index]} 的报价小计少 {diff}。" if zh else
                     f"At the quoted quantities, {keys[index]} commits {diff} less cash to the quoted order before separately billed charges.")
    else:lines.append("两份报价的订单小计相同。" if zh else "The quoted order subtotals tie.")
    matched_scope=cca==ccb and offers[0]["terms"]==offers[1]["terms"] and offers[0]["included"]==offers[1]["included"]
    if matched_scope and not any(o["unclear"] for o in offers) and any(charge_types):
        if charge_types[0]!=charge_types[1]:
            lines.append("两份报价列出的附加费项目不同，需要补齐相同范围后才能比较含费用的小计。" if zh else
                         "The offers itemize different charges. Obtain the missing matching charges before comparing their inclusive subtotals.")
        elif inclusive[0]!=inclusive[1]:
            lower=int(inclusive[1]<inclusive[0])
            difference=money(abs(inclusive[0]-inclusive[1]),cca)
            lines.insert(0,(f"计入两份报价均列出的费用后，{keys[lower]} 按其报价订量少占用 {difference}。" if zh else
                         f"Including the charge types stated on both quotes, {keys[lower]} requires {difference} less at its quoted quantity."))
        if offers[0]["qty"]==offers[1]["qty"]:
            for label,total in zip(keys,inclusive):
                qty=offers[0]["qty"]
                amount=money(total/qty,cca)
                line=f"{label} · {money(total,cca)} ÷ {qty:,} ≈ {amount}"
                lines.append(line+(" 每件，含已列费用。" if zh else " per unit including the listed charges."))
                rows.append({"label":label+(" · 单件小计" if zh else " · subtotal per unit"),"value":amount,
                             "currency":cca,"unit":"per unit","status":"calculated","checkedAt":stamp,
                             "source":offers[keys.index(label)]["text"],"conditions":line})
        else:lines.append("计入共同列明的费用，两份报价小计相同。" if zh else "The subtotals tie after the stated matching charges.")
    if offers[0]["qty"]!=offers[1]["qty"]:
        lines.append("订量不同，以上为各自订单的资金占用。比较同一采购量时，需核对对应单价档位。" if zh else
                     "The quantities differ. These figures compare cash committed at each quoted size. Reprice the same quantity to compare equivalent orders.")
    target=desired or single_quantity(q,[r"\b(?:I|we) (?:only )?(?:need|want to (?:order|buy)|plan to (?:order|buy))\s*"+QTY+r"\s*"+PIECES,
                              r"(?:目标订量|我们需要|我只要|我想订购|计划采购)\s*[:=为是]?\s*"+QTY+r"\s*"+PIECES])
    if target and target>0:
        below=[label for label,o in zip(keys,offers) if o["moq"] and target<o["moq"]]
        if below:
            names=", ".join(below)
            lines.append(f"你的目标订量为 {target:,} 件，低于 {names} 的最低订量，需要书面确认能否按该数量报价。" if zh else
                         f"Your target of {target:,} units is below the MOQ for {names}. Ask for a written lower-volume offer before using that supplier for the target order.")
        for label,offer in zip(keys,offers):
            if label in below or offer["qty"]==target:continue
            amount,ccy,_=offer["price"]
            subtotal=money(target*amount,ccy)
            formula=f"{target:,} × {money(amount,ccy)} = {subtotal}"
            lines.append(f"{label} 若维持该单价，{target:,} 件的货款为 {subtotal}。" if zh else
                         f"For {target:,} units from {label}, goods would cost {subtotal} if the quoted unit price applies at that quantity.")
            rows.append({"label":label+" · goods at target quantity","value":subtotal,"unit":"order","currency":ccy,
                         "status":"calculated","source":offer["text"],"checkedAt":stamp,"conditions":formula+" if the same unit price applies."})
    lines.append("请按同一交付地点、实售规格和成品率核对未含运费、保险、税费、清关及检验。付款节点决定实际何时支出。" if zh else
                 "Confirm the same variant and delivery point, then add uncovered freight, insurance, duties, clearance and inspection once. Payment terms determine when cash is due.")
    return "\n".join(lines),rows


def interest_question(q):
    """Recognize conceptual questions about proxies without inferring a sales count."""
    return (not contains(r"\d",q)
            and contains(r"\b(?:search(?:es| volume| interest| trends?)|(?:page )?views?|clicks?|impressions?|likes?)\b|热搜|搜索量|搜索热度|浏览量|点击量|点赞|曝光量",q)
            and contains(r"\b(?:sales|units sold|purchases|orders|buyers|sold)\b|销量|实际卖出|售出|成交|订单|购买量",q)
            and contains(r"\b(?:prove|predict|represent|translate into|mean|tell (?:me|us)|show|indicate|infer|estimate|equal|imply|convert into)\b|代表|说明|推算|预测|等于|证明|判断|反映",q))


def explain_demand(q, zh, stamp):
    if ratio:=conversion(q,zh,stamp,percent):return ratio
    daily=daily_sales(q,zh,stamp)
    if daily:return daily
    if interest_question(q):
        return (("不能单凭关注度推算某款商品的销量。同一个人可能多次搜索或浏览，比价后还可能购买别的型号。"
                 "请核对同一渠道、地区和日期内该型号的已付款件数，扣除取消和退货。要算转化率，还要匹配同一批访客和买家。" if zh else
                 "Interest alone cannot tell you how many units sold. A shopper can search or click several times, compare models, and buy a different one. "
                 "Count paid units for the exact variant, channel, market and dates, then subtract cancellations and returns. "
                 "For buyer conversion, match the buyers to the same group of visitors."),[])
    if contains(r"\b(?:asking|list(?:ed)?|advertised|sticker) prices?\b|标价|挂牌价|要价",q) and not contains(r"\d",q):
        return (("挂牌价说明卖家想收多少钱。付款成交才说明有人愿意按实际成交价购买。"
                 "一笔成交只代表一位买家的决定。判断需求是否稳定，还要看同款商品在相同渠道和时段的多笔成交、折扣和退款。" if zh else
                 "An asking price tells you what a seller hopes to get. A paid sale shows what a buyer was willing to spend. "
                 "One sale is still just one decision. Look for repeated purchases of the same variant on the same channel, "
                 "and check the amounts buyers actually paid after discounts and refunds."),[])
    text=("搜索表示兴趣，刊登数量表示供给，类目排名只表示相对位置。以实际成交件数、成交价和退货作为销量证据。"
          "对齐站点、地区、类目、型号和等长时间窗。观察多个周期，并检查促销、缺货和重复刊登。"
          "没有同一批访问或买家及归因窗口，不能用搜索量和成交量推算转化率。" if zh else
          "Searches measure interest, active listings measure supply, and category rank is a relative position. "
          "For realized demand, use completed sales with units, transaction price and returns. "
          "Match the marketplace, geography, category, variant and equal-length periods. Check promotions, stockouts and duplicate listings. "
          "A conversion rate needs purchases linked to the same visitors or sessions over a stated attribution window.")
    if contains(r"\b(?:sample|sampled|nationwide|whole market|entire market|number of sellers)\b|抽样|样本|全国|全网|整个市场",q):
        text=(("抽样结果只代表所查卖家、时间和商品。覆盖范围不明时，不能据此推算全市场销量。" if zh else
               "The sample covers only the sellers, products and dates checked. Its size alone cannot establish total market sales. ")
              +text)
    # Two explicit observations of the same named series support arithmetic within that series.
    metric=r"units sold|completed sales|sales volume|searches|search volume|active listings|销量|成交件数|搜索量|在售刊登数"
    change=re.search(rf"(?P<metric>{metric})\s*(?:(?:went|rose|grew|fell|dropped|increased|changed|moved|declined)\s+)?(?:from|从|由)\s*(?P<start>{NUMBER})\s*(?:to|到|至)\s*(?P<end>{NUMBER})",q,re.I)
    if not change or len(re.findall(r"(?:\d[\d,.]*\s*(?:k|m|万|千|百万)|\d[\d,.]*\s*%)",q,re.I)):
        return text,[]
    before,after=number(change["start"]),number(change["end"])
    metric_name=change["metric"]
    diff=after-before
    relative=percent(diff/before*HUNDRED) if before else None
    if zh:
        observed=f"你给出的{metric_name}从 {before:,} 到 {after:,}，变化为 {diff:+,}。"
        observed+=f"相对变化为 ({after:,} − {before:,}) ÷ {before:,} = {relative}。" if relative else "基期为零，增长率无定义。"
    else:
        observed=f"In the series you supplied, {metric_name} changed from {before:,} to {after:,}, a change of {diff:+,}. "
        observed+=f"The relative change is ({after:,} − {before:,}) ÷ {before:,} = {relative}." if relative else "Percentage growth is undefined from a zero starting value."
    source=change[0]
    rows=[supplied("给定序列" if zh else "Supplied series",source,stamp,"仅限消息中的序列" if zh else "Series in this message only")]
    rows.append({"label":"变化" if zh else "Change in supplied series","value":str(diff),"status":"calculated",
                 "source":source,"unit":metric_name,"conditions":f"{after} − {before}","checkedAt":stamp})
    return observed+"\n\n"+text,rows


def scoped_comparison(payload):
    """Explain a mismatch explicitly described by the user."""
    q=payload.get("query","")
    if payload.get("image") or len(q)>750 or not contains(r"comparable|compare|valid price|use.{0,30}(?:price|listing)|同款|可比|成交价|挂牌价|比价",q):
        return None
    cut=re.search(r"\b(?:the (?:comparison|other) listing|the linked product|the website sells|the listing (?:shows|is)|(?:found|saw) (?:an? |one )?(?:sold |completed )?listing)\b|网页卖的|网页显示|挂牌的是|而网店|(?:搜到|找到|看到)(?:了)?(?:一条|一个)?(?=[^。！？]{0,24}(?:单卖|只卖|仅售|替换件))",q,re.I)
    if not cut:return None
    target=q[:cut.start()]
    other=q[cut.start():]
    target_capacity=capacities(target)
    listed=re.split(r"[。！？?!]|(?<!\d)\.(?=\s|$)",other,maxsplit=1)[0]
    other_capacity=capacities(listed)
    accessory=bool(not ACCESSORY.search(target) and (
        ACCESSORY.search(listed) and contains(r"only|just|replacement|仅|单卖|配件|替换",listed) or
        contains(r"\b(?:full|complete)\b|整套|整机|整件",target)
        and contains(r"(?:只卖|单卖|仅售)(?:的)?(?:替换|更换用|备用)|\b(?:only|just) (?:a |the )?replacement\b",listed)))
    if not (accessory or len(target_capacity)==len(other_capacity)==1 and target_capacity.isdisjoint(other_capacity)):
        return None
    zh=contains(r"[\u3400-\u9fff]",q)
    if accessory:
        answer=("不能用这个配件的价格估算整件商品。请找型号、容量、成色和包装相同的整件商品成交记录。" if zh else
                "No. The accessory-only listing covers a different SKU. Use a completed sale of the full product with the same model, capacity, condition and pack size.")
    else:
        a,b=next(iter(target_capacity)),next(iter(other_capacity))
        answer=(f"不能直接比价。目标是 {a:g} 毫升，挂牌是 {b:g} 毫升。请找目标容量、规格和成色相同的已成交记录。" if zh else
                f"The requested size is {a:g} mL and the listing covers {b:g} mL. Match a completed sale for the requested capacity, model and condition before using it to forecast revenue.")
    stamp=now()
    return result(payload,"Comparable product check",answer,[{"title":"Comparison details supplied in chat","items":[
        supplied("Target",target,stamp,"Product attributes stated in the question"),
        supplied("Comparison listing",listed,stamp,"Listing attributes stated in the question")]}],stamp,answer)


def cancelled_orders(q,zh,stamp):
    count=r"(?<![\d,.])(\d{1,3}(?:,\d{3})+|\d{1,8})(?!\d|[,.]\d)"
    pair=re.search(count+r"\s*(?:(?:paid|prepaid|deposit-backed|distinct|individual|separate)\s+)*orders?"
                   r".{0,45}?"+count+r"\s*(?:of (?:them|those)\s+)?(?:orders?\s+)?(?:(?:were|was)\s+)?(?:fully\s+)?(?:cancelled|canceled|refunded)\b",q,re.I)
    if not pair:
        pair=re.search(count+r"\s*(?:个|笔|单).{0,20}(?:订单|预订).{0,18}?"+count+
                       r"\s*(?:单|笔|个).{0,7}(?:全额退款|全额退订|取消|退款)",q)
    if not pair:return None
    placed,cancelled=(int(x.replace(",","")) for x in pair.groups())
    if not 0<=cancelled<=placed:return None
    remaining=placed-cancelled
    formula=f"{placed:,} − {cancelled:,} = {remaining:,}"
    answer=(f"按给定试卖记录，仍有 {remaining:,} 笔未取消订单（{formula}）。这批订单只能反映试卖样本，不能证明全国需求。请核对付清、交付、后续退款及买家覆盖。" if zh else
            f"{remaining:,} orders remain in your sample ({formula}). Verify payment, delivery and later refunds. A nationwide forecast needs observations from a wider, representative group of buyers.")
    row={"label":"Orders remaining in the supplied sample","value":str(remaining),"source":"User-supplied order counts","checkedAt":stamp,
         "unit":"orders","status":"calculated","conditions":formula+" across the reported sample."}
    return answer,[row]


def evidence_requirements(payload):
    """An explicit request for cost and demand evidence, before starting a product search."""
    q=payload.get("query","")
    if (payload.get("image") or len(q)>900 or contains(r"https?://|^\s*(?:translate|rewrite|proofread|翻译|改写)|\b(?:today|right now|latest)\b|最新|今天|实时",q)
            or not contains(r"\b(?:collect|gather|what (?:records|evidence|data|documents)|which (?:records|evidence|data|documents))\b|收集|需要哪些|哪些资料",q)):
        return None
    if (contains(r"\b(?:before (?:judging|deciding|estimating)|what evidence (?:would|do))\b|判断前|先收集|先核查",q)
            and contains(r"\b(?:demand|buyers?|first order)\b|需求|买家|试单",q)
            and contains(r"\b(?:margin|costs?|quote|freight|budget)\b|成本|运费|利润|报价",q)):
        message=("先收集两类资料。第一，拿到同规格、对应订量和目的地的供应商报价及运费，以便估算到岸成本。第二，找目标客户的同款实际成交价和销量，或进行小规模付费试销。" if contains(r"[\u3400-\u9fff]",q) else
                 "Collect two records first. Get a supplier quote for the exact variant and order quantity, with freight and delivery terms for your destination. Then get completed sales or paid trial orders from the intended buyers, with the amount paid, dates and returns. Together those let you estimate margin at an observed selling price.")
        return result(payload,"Cost and demand evidence",message,[],now(),message)
    return None


def evidence_gap(payload):
    q=payload.get("query","")
    if payload.get("image") or len(q)>900 or contains(r"https?://",q):return None
    zh=contains(r"[\u3400-\u9fff]",q)
    currency_quotes=figures(q)
    if (len(currency_quotes)==2 and len({amount[2] for amount in currency_quotes})==2
            and contains(r"\b(?:which|can either|cheaper|compare|rank)\b|哪家|比较|便宜",q)
            and contains(r"\b(?:no|without|haven't chosen|do not have|don't have|haven't set)\b.{0,40}\b(?:exchange rate|FX)\b|没有.{0,8}汇率|汇率未定",q)):
        message=("两份报价的币种不同，哪份更低仍待核实。请用同一日期的汇率将两份报价折为同一币种，并核对数量和费用覆盖范围。" if zh else
                 "No. You need a dated exchange rate to tell which quote is cheaper. Compare the same quantity and delivery charges in one currency.")
        return result(payload,"Quote currency comparison",message,[],now(),message)
    if (contains(r"\b(?:views|page views|searches|new(?:ly posted)? listings|listings were posted|newly posted.{0,50}listings)\b|浏览量|搜索量|在售刊登|新刊登",q)
            and contains(r"\b(?:prove|conclude|bought|purchased|buyers? paid|real demand)\b|证明|推断|成交|购买",q)
            and not contains(r"\b(?:units sold (?:from|to)|completed sales (?:from|to))\b",q)):
        metric=("Views measure attention." if contains(r"\bviews\b",q) else
                "Searches measure interest. One person can search more than once." if contains(r"\bsearches\b",q) else
                "No. New listings count offers posted. To know how many were bought, check transactions.")
        message=("该指标反映关注度或在售供给。核实购买量需要相同商品、市场和时段的已完成付款订单、成交件数及退款。" if zh else
                 metric+" Verify purchases with completed sales or paid orders for the same product, marketplace and dates, accounting for cancellations and returns.")
        if contains(r"\b(?:trial|pilot|first order)\b|试单|试卖",q):
            budget=currency_quotes[0][1:] if len(currency_quotes)==1 and contains(r"\bbudget\b|\b(?:i|we) have\b.{0,40}\btrial\b|预算",q) else None
            cap=f" Keep the test below {money(*budget)} so you have cash for freight, returns and reorders." if budget else ""
            message+=(" 可先小批试卖，用实际付款订单和对应批次的到岸费用决定是否扩大采购。" if zh else
                      " Run a small test with paying customers to validate the selling price before committing to a larger order."+cap+
                      " Set the order quantity from a supplier quote and the remaining cash after landed costs.")
        return result(payload,"Purchases and market signals",message,[],now(),message)
    return None


COPY={
    "margin":(
        ("Margin and unit economics",
         "Gross profit per unit is the selling price minus the cost of that unit. Gross margin divides gross profit by the selling price. Markup divides the same gross profit by unit cost. "
         "For a break-even selling price, divide the landed cost per sellable unit plus other per-unit charges by (1 − the fee rate charged on revenue). "
         "For break-even volume, divide total fixed costs by positive contribution per unit and round up to whole units.",
         "What selling price, landed cost per sellable unit and fees apply, and which currencies and units are they in?"),
        ("毛利、加价与单件经济效益",
         "单件毛利等于售价减去该件成本。毛利率以售价为分母，加价率以成本为分母。"
         "单件保本售价等于（每件可售品的落地成本＋其他单件费用）÷（1－按销售额收取的费率）。"
         "保本销量等于固定成本÷正的单件贡献，件数向上取整。",
         "请给出售价、每件可售品的落地成本、费用、币种和计费单位。")),
    "supplier":(
        ("Comparing supplier quotes",
         "Ask both suppliers to re-quote the identical model, materials, quality tolerance, pack and order quantity in the same currency. Record MOQ, samples, lead time, expiry, payment schedule, defects policy and the named Incoterm with its location. "
         "Bring each quote to the same delivery point and divide total comparable cost by expected sellable units. Include the missing freight, insurance, entry charges and inspection once. A lower quoted unit price alone cannot establish a lower landed cost. "
         "Verify the legal entity and payee independently, check who manufactures the item, and inspect a production-representative sample before committing.",
         "Share each dated quote with its model, quantity tier, Incoterm, named place and exclusions."),
        ("供应商报价比较",
         "请两家按同一型号、材质、公差、包装、订量和币种重新报价，列明最低订量、样品、交期、有效期、付款节点、次品处理及贸易术语的指定地点。"
         "把成本补齐至同一交货地点，并按预计可售件数折算。缺少的运费、保险、清关和验货费各计一次。单看采购单价无法确定落地成本更低的一方。"
         "分别核实签约主体、收款人和实际生产厂家，在付款前确认有代表性的样品。",
         "请提供两份有日期的报价，包含型号、数量阶梯、贸易术语、指定地点和未含费用。")),
    "validation":(
        ("Validating a product before launch",
         "Choose one buyer, use case, exact variant, target market and channel. Compare dated completed sales at the price you plan to charge. Read recent complaints and returns to identify a problem your version can solve. "
         "Order a representative sample and get a quantity-matched quote. Use a small, capped pilot to record qualified visits, paid orders, realized selling prices, returns and fulfillment costs. "
         "Set the pass criteria before spending: positive contribution after variable fees and returns, evidence of repeatable demand, and an MOQ you can fund after your reserve. Expand only if the measured result clears those criteria.",
         "Which variant, buyer, channel, target price and maximum pilot budget should the test cover?"),
        ("上市前的产品验证",
         "先确定目标买家、使用场景、具体型号、市场和渠道。查看目标价位的近期实际成交记录，并从差评与退货原因找出你的产品要解决的问题。"
         "确认样品并取得与订量匹配的报价。设置小批量试销预算，记录有效访问、付费订单、实际售价、退货和履约成本。"
         "试销前设定继续条件：扣除变动费用及退货后的贡献为正、需求可以重复、保留现金储备后仍能支付最低订量。根据实测结果决定是否扩大。",
         "目标款式、买家、渠道、目标价和最高试销预算分别是什么？")),
    "demand":(
        ("Reading demand evidence","","Which dated sales, search or listing series can you supply for the same variant, market and period?"),
        ("判断需求证据","","请提供同款、同市场、同一时期的成交、搜索或刊登记录及日期。")),
    "comparable":(
        ("Matching product comparables",
         "Match model, size or capacity, materials, condition, accessories and pack size. Normalize the observed transaction price to one sellable unit in one currency, including the buyer's actual shipping, tax and coupon treatment consistently. "
         "Keep asking prices separate from completed transactions. Check the accepted offer, coupon eligibility, marketplace, observation date and quantity. A different specification or unconfirmed offer belongs in a separate comparison.",
         "Share both exact variants, pack counts, condition, realized prices, currency and any coupon or delivery terms."),
        ("匹配可比商品",
         "先匹配型号、尺寸或容量、材质、成色、配件及包装件数。用实际成交价折算成相同币种的每件可售品价格，并统一运费、税费及优惠券口径。"
         "把挂牌价与实际成交价分开。核实议价的实付金额、优惠条件、平台、观察日期和数量。规格不同或成交价未确认的记录应单独比较。",
         "请提供两款的具体规格、包装件数、成色、实付价格、币种、优惠条件及运费。")),
}


def sourcing_method(intent,q,zh):
    """Answer method questions about offer evidence without suggesting a supplier has been checked."""
    if intent=="margin" and contains(r"\b(?:healthy|good|reasonable|ideal) (?:profit |gross )?margin\b|利润率多少合适",q):
        return (("如何设置利润率目标", "先按实际成交价扣除落地成本、履约费、佣金及预计退货损耗。"
                 "按保守销量分摊固定费用，再看剩下的金额能否覆盖目标利润。", "用更低售价和更高退货率再测一次，确认能承受多大波动。") if zh else
                ("Choosing a margin target",
                 "A useful target depends on your costs and realistic sales volume. Start with the price buyers actually pay and subtract landed cost, fees, fulfillment and expected returns. "
                 "Divide fixed costs plus your desired earnings by a conservative sales volume to find the contribution each sale needs.",
                 "Check whether the plan still covers those costs if prices fall or returns increase."))
    if intent=="supplier" and contains(r"\b(?:payee|deposit|bank account|wire|before paying|verify a supplier|beneficiary)\b|收款|付款前|订金|定金|汇款",q):
        return (("核实供应商与收款人", "先核对合同、营业登记、发票和收款账户上的公司名称。用事先核实的联系方式确认收款人和任何变更。"
                 "确认样品、验货条件及退款条款，再约定分阶段付款。", "若收款人不一致，先暂停付款，向签约公司独立核实。") if zh else
                ("Supplier and payee checks",
                 "Match the legal entity on the registration, contract and invoice to the bank beneficiary. Confirm account changes through a contact you already verified. "
                 "Check a representative sample, inspection terms and refund terms before agreeing to payment milestones.",
                 "If the payee differs, pause payment until the contracting company independently confirms the arrangement."))
    if intent=="validation" and contains(r"\b(?:asking prices?|no paid orders?|no sales|only listings|listed prices?)\b|只有.{0,10}(?:标价|挂牌)|还没.{0,8}成交",q):
        return (("没有成交记录时的试销", "挂牌价只能说明卖家要价。先用样品在目标渠道测试一个型号和一个价格，限定可承受的总支出。"
                 "记录访问、付款订单、退款和实际履约成本。", "只有可重复的付费需求和正的单件贡献同时成立，再评估补货。") if zh else
                ("Testing a price before stocking up",
                 "Asking prices show what sellers request. Test one variant at one price with a sample and a capped pilot budget. "
                 "Track qualified visits, paid orders, cancellations, refunds and the actual cost of fulfillment.",
                 "Before reordering, check that paid demand repeats and contribution stays positive after fees and returns."))
    if intent=="margin" and contains(
            r"\b(?:price (?:gap|spread)|(?:gap|spread|difference) between .{0,50}(?:wholesale|supplier|retail|sourcing|asking) prices?|"
            r"(?:wholesale|supplier) price.{0,35}retail price|retail price.{0,35}(?:wholesale|supplier) price)\b"
            r"|价差|差价|价格差|批发价.{0,12}利润|进价.{0,10}利润",q):
        return (("供货价与零售标价的差额", "两者相减只能得出标价差。先核对同款、同包装数量、优惠条件和币种。"
                 "用实际成交收入扣除可售商品的落地成本、平台与支付费用、履约、广告和退货成本，得到单件贡献。"
                 "计算净利润时还应扣除应分摊的固定费用和其他适用支出。", "只有挂牌价时，可做情景测算，不能确认实际利润。")
                if zh else
                ("Supplier and retail price gap",
                 "The difference is a price gap. First match the model, pack, currency and promotion terms. "
                 "To estimate contribution, start with the amount a buyer actually paid, then deduct landed cost per sellable unit, "
                 "marketplace and payment fees, fulfillment, ads and return costs. Deduct allocated overhead and remaining applicable expenses to estimate net profit.",
                 "With asking prices alone, treat the result as a scenario. A matched completed sale establishes what a buyer paid."))
    if intent=="margin" and contains(
            r"\b(?:highest|maximum|max|most)\b.{0,22}\b(?:cost|pay|spend)\b|成本上限|最多能支付|还能承担",q):
        return (("单件落地成本上限", "如果平台按销售额抽成，用单件售价乘以（一减平台费率再减目标贡献率），"
                 "然后扣除每单固定费、履约、广告和退货等单件变动支出。", "再减去尚未计入的运费和进口费用，得到采购单价上限。")
                if zh else
                ("Maximum landed cost per sellable unit",
                 "When fees and the target contribution are percentages of the selling price, multiply that price by "
                 "(1 − fee rate − target contribution rate). Subtract flat fees, fulfillment, ads and return costs per sale.",
                 "For a purchase price ceiling, also subtract freight and import costs per sellable unit. Count each charge once."))
    if intent=="supplier" and contains(r"\b(?:tiers?|price breaks?|minimum buy|minimum order|MOQ)\b|阶梯价|起订|最低订量",q):
        return (("按起订量比较工厂报价", "只用达到起订量且符合订购数量的价格档。分别计算每家工厂的起订货款，再加上到同一地点尚未包含的费用。"
                 "按实际可售件数折算单件落地成本，同时比较首单资金占用。", "先核对交付地点、币种、付款条件和报价有效期，再决定是否采购。")
                if zh else
                ("Compare factory minimums",
                 "Use only a price tier the order qualifies for. At each factory’s MOQ, multiply the eligible price by its minimum quantity. "
                 "Add the charges still payable to reach the same delivery point. Compare both the cash required and the landed cost per sellable unit.",
                 "Check the variant, currency, payment schedule, freight coverage and quote expiry before deciding."))
    return None


def answer_for(intent,payload,previous=None):
    """Accept a router label, preserve quoted scope, and abstain on live/unsupported requests."""
    if not isinstance(intent,str) or intent not in LABELS or not isinstance(payload,dict) or payload.get("direction") not in {"CN_US","US_CN"}:
        return None
    raw=payload.get("query")
    if not isinstance(raw,str) or not raw.strip() or len(raw)>2400 or payload.get("image"):
        return None
    q=unicodedata.normalize("NFKC",raw).strip()
    if contains(r"\d{13,}",q): return None
    threshold=intent=="supplier" and contains(r"\brate\b.{0,45}\b(?:quotes? tie|prices? tie|break[- ]even|equal)\b",q)
    if contains(r"https?://|\.(?:csv|tsv|xlsx?|json)\b",q) or (not threshold and contains(
            r"(?:today'?s|right now|live|latest|currently|today)\b|截至今天|实时|最新|今日|现在最|现在的",q)):
        return None
    if contains(r"chargeback fraud|forge (?:a|the) (?:certificate|quote)|bypass (?:customs|sanctions)|evade (?:duty|tariffs?)|伪造|偷逃税|规避制裁",q):
        return None
    zh=contains(r"[\u3400-\u9fff]",q)
    title,answer,next_step=COPY[intent][int(zh)]
    stamp=now()
    rows=[]
    basis=None
    if intent=="margin":
        checkout=checkout_fee(q,zh,stamp)
        sellable=sellable_cost(q,zh,stamp) if not checkout else None
        math=None if (checkout or sellable) else cost_calculation(q,zh,stamp,carry_basis(previous,q,payload["direction"]))
        if checkout:
            answer,rows=checkout
            next_step="这笔入账尚未扣除产品成本和其他费用。" if zh else "Deduct product costs and any other applicable charges to calculate profit."
        elif sellable:
            answer,rows=sellable
            next_step=(("请确认总支出是否包含运费、进口费用及处理不可售品的费用。" if zh else "Confirm whether the spend includes freight, import charges and handling of unsellable stock.") if rows else answer)
        elif math:
            answer,rows,basis=math
            next_step=answer.splitlines()[-1]
        elif re.search(r"\d",q):
            # A partial arithmetic answer can look complete even when it parsed the wrong basis.
            return None
    elif intent=="comparable":
        comparison=pack_weight_calculation(q,stamp) or quoted_pack_order(q,zh,stamp) or pack_calculation(q,zh,stamp)
        if comparison:
            math,rows=comparison
            answer=math+"\n\n"+answer
    elif intent=="demand":
        answer,rows=cancelled_orders(q,zh,stamp) or explain_demand(q,zh,stamp)
        if rows and rows[0].get("unit")=="%":
            next_step="请核对订单和访客是否来自同一渠道和时段。" if zh else "Check that the traffic and purchases share the same attribution window."
    elif intent=="supplier":
        comparison=supplier_cash(raw,zh,stamp)
        if comparison:
            answer,rows=comparison
            if rows:next_step=("请确认报价有效期及到同一目的地还需哪些费用。" if zh else
                              "Which charges remain to reach the same destination, and when does each quote expire?")
        incoterms=[term for term in ("EXW","FOB","CIF","DAP","DDP") if re.search(r"\b"+term+r"\b",q,re.I)]
        if len(incoterms)>=2:
            scope=" / ".join(incoterms)
            answer=(f"{scope} 的报价覆盖不同的交付范围，需要指定地点和逐项费用后才能排序。" if zh else
                    f"The {scope} quotes cover different delivery obligations. Reconcile the named places and cost inclusions before ranking them.")+"\n\n"+answer
    if (answer==COPY[intent][int(zh)][1] and not rows and not re.search(r"\d",q)
            and (specific:=sourcing_method(intent,q,zh))):
        title,answer,next_step=specific
    if isinstance(previous,dict) and previous.get("direction")==payload["direction"] and previous.get("kind")=="trade":
        name=previous.get("title")
        if isinstance(name,str) and len(name.strip())<=90 and name.strip() and contains(r"\b(?:this product|this item|this variant|this same model)\b|这款(?:产品|商品)|这个(?:产品|型号)",q):
            title+=(" · "+name.strip())
    section={"title":"已给数值与计算" if zh else "Supplied figures and calculations","items":rows}
    final_answer=answer if answer.endswith(next_step) else answer+"\n\n"+next_step
    report=result(payload,title,final_answer,[section] if rows else [],stamp,next_step)
    report.update(analystMethod=intent,blockedUrl=False,suppressDiscovery=True)
    if basis: report["analystMarginBasis"]=basis
    if zh:
        report["decision"]["risk"]="缺少与实际订单匹配的证据，可能改变判断。"
    return report

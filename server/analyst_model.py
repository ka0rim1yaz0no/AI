"""CPU inference for the locally trained bilingual product-analysis method selector."""
import json
import math
import os
import re
import unicodedata
from collections import Counter
from functools import lru_cache
from pathlib import Path

MODEL_PATH=Path(os.environ.get("AISSISTLY_ANALYST_MODEL") or Path(__file__).with_name("AISSISTLY_Analyst_Model.json"))
STOP=set("a an the is are was be i my in at and or for it me to do of is this that what how can if with from on should does would have you as which they want need there our we much using use".split())
LIVE=re.compile(r"https?://|\b(?:e[ -]?bay|amazon best sellers|today|right now|currently trending|latest|look (?:it|them|this|that) up|look up|search (?:the web|online)|fetch|real.time|official tariff|entry date|commodity code)\b|今天|目前热销|实时|最新|请查询|帮我查|上网查|海关编码|关税税率",re.I)
NON_ANALYSIS=re.compile(r"^\s*(?:(?:can|could|would) you (?:please )?)?(?:translat\w*|rephrase|rewrite|proofread|write a (?:poem|story|song)|spell|summari[sz]e (?:this|the) (?:letter|document|article))\b|请?翻译|(?:帮我)?写(?:诗|歌)|\b(?:css|html|xml|markup language|margin of error|email address|form validation|page margin|unit vector|demand valve|pilot light|electrical (?:resistance|current))\b",re.I)
FIELD_INPUT=re.compile(r"^\s*(?:product(?: name| variant)?|quantity|order quantity|unit price|supplier|moq|quote date|budget|freight|country of manufacture|品名|产品名称|数量|货号|单价|起订量|预算)\s*[:：=]",re.I)
REQUEST_CUE=re.compile(
    r"[?？%％$¥€£]|\b(?:what|when|how|why|should|do|does|can|could|would|which|is|are|versus|vs|my|our|"
    r"calculate|compare|normaliz\w*|normalis\w*|contrast|evaluate|assess|explain|check|test|interpret|help|identify|"
    r"show|tell|find|give|outline|plan|design|classify|work out|weigh|choose|decide|rank|pick|review|i need|i want|price floor|break.even)\b"
    r"|怎么|怎样|如何|为什么|是否|哪个|能否|应该|比较|算|核对|列出|判断|帮我|分析|验证|检查|多少钱|区别|多少|吗|请|改成|改为|制定|写出",re.I)
# An unfamiliar general question can share statistical features with a commercial one.
# Require an actual commercial concept before returning a domain-specific answer.
COMMERCIAL=re.compile(
    r"\b(?:costs?|prices?|pric(?:ing|ed)|sell(?:s|ers?|ing)?|sellable|resal[e]|sales?|sold|buyers?|buying|purchases?|"
    r"orders?|suppl(?:y|iers?)|vendors?|factor(?:y|ies)|deposits?|beneficiar(?:y|ies)|payees?|wire|payment|incoterms?|"
    r"rfq|exw|fob|cif|ddp|dap|moq|wholesale|units?|per.item|per.pack|margin|markup|profit|break.even|revenue|"
    r"commission|freight|quotation|quot(?:e|es|ed)|bids?|inventory|stockouts?|demand|market(?:place)?|listings?|"
    r"comparable|conversion|willingness to pay|product.market fit|pilot|product launch|prototype|minimum buy|"
    r"transactions?|basket|cash|working capital|throughput|coupon|retail|customers?|turnover|gross|sell.through|"
    r"manufacturer|reseller|trading company|bank account|product idea|go[ /-]+no[ /-]+go|go or no go|trial batch|"
    r"reorder|test launch|trial launch|product trial|(?:re)?stocking|first (?:production )?run|funding production|seasonal product|bestseller|sku|"
    r"shopper[s]?|same model|comp set|budget)\b"
    r"|成本|售价|价格|单价|毛利|加价|利润|销售|销量|成交|可售|保本|回本|盈亏|支出|费用|平台费|运费|佣金|供应|工厂|报价|起订|供货|货款|收款|付款|汇款|受益人|采购|交货|库存|市场|需求|试销|试卖|试单|试产|测款|补货|卖家|买家|顾客|买单|新品|购买|转化|比价|同款|款式|配件|优惠券|标价|每件|零售|出厂价|订金|厂家|登记|进货|小单|新产品|进口金额|订单|相似商品|整机|营业收入|这款商品|类目排名|热搜",re.I)
OFFER_TAG=re.compile(r"\b(?:supplier|vendor|quote|offer)\s+[A-B]\b|(?:供应商|工厂|报价)[甲乙AB]",re.I)
OPERATIONS=re.compile(r"^\s*(?:what if (?:i |we )?(?:only )?(?:ordered?|buy)|recalculate|use the saved|save the report|open my|redo (?:my|the)|换成\d|改成\d|再算一次)",re.I)
RECORD_REQUIRED=re.compile(
    r"\b(?:dut(?:y|ies)|tariffs?|VAT|trademark|patents?|AD/CVD|IP issue|legally (?:ship|sell)|restricted parties)\b"
    r"|(?:^|\b(?:can|could|would) you (?:please )?)(?:verify|screen|investigate|check) (?:this|that|the|my|our|a) (?:supplier|factory|company|payee|manufacturer)"
    r"|^(?:is there (?:any |real |enough )?demand for|what (?:will|do) (?:buyers|people) (?:actually )?pay|who (?:buys|supplies)|find (?:me )?(?:an? |the |some )?(?:supplier|manufacturer|wholesaler))\b"
    r"|^(?:what (?:will|would|does|is|are)|how much (?:will|would|does|is|are))\b.{0,55}\b(?:freight|shipping|marketplace fees?|selling fees?)\b.{0,35}\b(?:charge|cost|rates?)\b"
    r"|关税|进口税|商标注册|专利查询|(?:帮我|请|你能)(?:核实|查询|查查)(?:这|那|该)?(?:家|个)?(?:工厂|供应商|公司)|有(?:真实)?市场需求吗",re.I)


def features(prompt):
    value=unicodedata.normalize("NFKC",prompt).casefold().replace("’","'")
    value=re.sub(r"(?<=\d)\s*%"," percent ",value)
    parts=re.findall(r"[a-z]+|[\u3400-\u9fff]+|\d+(?:\.\d+)?|[$¥€£]",value)
    counts=Counter()
    words=[]
    for term in parts:
        # A Chinese phrase can begin with 一 or 两. Only skip standalone decimal tokens.
        if term[0].isdecimal():
            continue
        if '\u3400'<=term[0]<='\u9fff':
            words=[]
            for width,weight in ((1,.25),(2,1.25),(3,1.0)):
                for pos in range(len(term)-width+1):
                    counts["z:"+term[pos:pos+width]]+=weight
        elif term not in STOP:
            counts["w:"+term]+=1.9
            if words:
                counts["p:"+words[-1]+" "+term]+=1.1
            words.append(term)
            if len(term)>3:
                bounded="^"+term+"$"
                for pos in range(len(bounded)-3):
                    counts["c:"+bounded[pos:pos+4]]+=.50
    return {key:math.sqrt(count) for key,count in counts.items()}


@lru_cache(maxsize=1)
def fitted():
    with MODEL_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def scores(prompt,model):
    vocab=model["features"]
    used=[(vocab[key],n) for key,n in features(prompt).items() if key in vocab]
    norm=math.sqrt(sum((row[0]*n)**2 for row,n in used))
    logits=list(model["bias"])
    if norm:
        for row,n in used:
            scale=n*row[0]/norm
            for j,w in enumerate(row[1:]):
                logits[j]+=scale*w
    exps=[math.exp(v-max(logits)) for v in logits]
    total=sum(exps)
    return sorted(((v/total,cls) for v,cls in zip(exps,model["labels"])),reverse=True)


def eligible(prompt):
    if re.search(r"[\r\n]",prompt):
        if len(OFFER_TAG.findall(prompt))!=2 or any(FIELD_INPUT.search(line) for line in prompt.splitlines()):
            return False
    return (3<=len(prompt)<=1200 and not FIELD_INPUT.search(prompt)
            and bool(COMMERCIAL.search(prompt)) and bool(REQUEST_CUE.search(prompt)) and not LIVE.search(prompt)
            and not NON_ANALYSIS.search(prompt) and not OPERATIONS.search(prompt) and not RECORD_REQUIRED.search(prompt))


def classify(prompt,model=None):
    if not eligible(prompt):
        return None
    model=model or fitted()
    ranked=scores(prompt,model)
    best,label=ranked[0]
    if label=="other" or best<model["threshold"] or best-ranked[1][0]<model["minLead"]:
        return None
    return label


def supplied_calculation(payload,previous=None):
    """Run supported arithmetic on stated inputs before looking for external claims."""
    from analyst_advice import answer_for
    q=unicodedata.normalize("NFKC",payload.get("query","")).strip()
    if (payload.get("image") or payload.get("marketFocus") or not 3<=len(q)<=2400 or FIELD_INPUT.search(q)
            or NON_ANALYSIS.search(q) or OPERATIONS.search(q) or not re.search(r"\d",q)):
        return None
    asks_math=re.search(r"\b(?:calculate|compute|work out|compare|normalize|normalise|how (?:much|many|large)|"
                        r"which.{0,25}(?:costs?|cheaper|offer|price|bill|better)|(?:what|which).{0,32}(?:price|profit|margin|markup|fee|payout|keep|left|subtotal|difference|percent)|"
                        r"show.{0,30}(?:gross|margin|markup|total)|break[- ]even|(?:quotes?|prices?) tie)\b|算|多少|比较|省钱|更低|利润率|加价率|盈亏|哪家",q,re.I)
    if not asks_math:return None
    for method in ("margin","supplier","comparable","demand"):
        reply=answer_for(method,payload,previous)
        if reply and any(row.get("status")=="calculated" for group in reply["sections"] for row in group["items"]):
            reply["analysisMethod"]={"name":method,"inputBasis":"stated figures"}
            return reply
    return None


# The model selects methods, never operands. A narrow deterministic route also
# handles short revisions whose language alone has no meaningful class label.
MARGIN_TASK = re.compile(
    r"\b(?:margins?|mark[- ]?up|break[- ]?even|profit(?:s|ability)?|contribution|"
    r"maximum (?:unit |landed )?cost|(?:what|how much) (?:do|will|would) (?:i|we) (?:keep|make|earn))\b"
    r"|利润|毛利|加价率|保本|盈亏|成本上限|赚多少",re.I)
METHOD_QUESTION = re.compile(
    r"\b(?:how (?:to|do|would|can|should|could)|what (?:does|would|evidence|checks|is the difference)|"
    r"pilot|validate|trial batch|quantity tiers?|volume discounts?|price breaks?|before (?:paying|wiring)|"
    r"margin (?:vs\.?|versus|and) markup|prove|willingness to pay|same (?:model|variant|product))\b"
    r"|如何|怎么|区别|试销|试卖|测款|阶梯价|付款前|判断|证明",re.I)
LOOKUP = re.compile(
    r"^(?:(?:please|can you|could you) )?(?:find|research|look up|search for|source|recommend)\b|"
    r"\b(?:find (?:me |a |an |the )?|look up |show me |search |get (?:me )?|source (?:a |an )?)"
    r"(?:.{0,32}\b(?:suppliers?|factories|sellers?|offers?|listings?|deals?|prices?|products?)\b)"
    r"|\b(?:current|cheapest|lowest priced|best[- ]selling|trending|in stock|competitor analysis|"
    r"ali[ -]?express|alibaba|taobao|temu|amazon|walmart|etsy|jd\.com|table for)\b"
    r"|最低价|查询|找(?:几家|供应商|厂家)|现货|淘宝|京东|亚马逊",re.I)
ASK_WHY = re.compile(
    r"(?:why|why is that|how (?:did you (?:get|calculate|work out) (?:that|this|it)|does that work)|"
    r"(?:show|explain) (?:me )?(?:your |the )?(?:math|calculation|formula|numbers|breakdown)|怎么算的|为什么|解释一下)[ .?!。？！]*",re.I)


def direct_analysis(payload, previous=None):
    """Shared first pass before inferring a product name or requesting external research."""
    if payload.get("image") or payload.get("marketFocus") or payload.get("_routed"):
        return None
    raw=payload.get("query","")
    if not isinstance(raw,str) or not 2<=len(raw)<=2400:
        return None
    q=unicodedata.normalize("NFKC",raw).strip()
    if (NON_ANALYSIS.search(q) or LIVE.search(q) or RECORD_REQUIRED.search(q) or LOOKUP.search(q)
            or re.search(r"\d{13,}|(?:^|[\n.!?]\s*)(?:please\s+)?(?:write|draft|translate|rewrite|proofread|summari[sz]e|翻译|改写|写一|润色)\b"
                         r"|(?:^|\n)\s*(?:product|name|quantity|budget|sku|品名|产品名称)\s*[:=]|\.(?:csv|tsv|xlsx?|json)\b",q,re.I)):
        return None
    from analyst_advice import answer_for, carry_basis, interest_question, margin_question, figures, single_fee, FEES_EXCLUDED
    from analyst_scenarios import sold_answer
    from sources import now
    direction=payload.get("direction")
    if payload.get("previousDirection") not in (None,"",direction) and not payload.get("contextTurnId"):
        previous=None
    # A compact explanation uses exactly the rows from this calculation, never
    # numbers extracted from a previous assistant's prose.
    if (previous and previous.get("analystMethod")=="margin" and ASK_WHY.fullmatch(q)
            and carry_basis(previous,"same scenario",direction) and not previous.get("clarifications")):
        rows=[row for section in previous.get("sections",[]) for row in section.get("items",[])
              if row.get("status")=="calculated" and row.get("conditions") and row.get("value")]
        if rows:
            zh=bool(re.search(r"[\u3400-\u9fff]",q))
            intro=("以下是上次计算使用的数值和公式。毛利率的分母是售价，加价率的分母是成本。" if zh else
                   "These are the figures from your last calculation. Margin uses the selling price as its denominator. Markup uses cost.")
            lines=[f"{row['label']} · {row['conditions']} = {row['value']}" for row in rows]
            return {**previous,"query":raw,"checkedAt":now(),"answer":intro+"\n\n"+"\n".join(lines)}
    prior=carry_basis(previous,q,direction)
    if re.fullmatch(r"(?:(?:please )?(?:what (?:is|does)|explain|define) (?:an? )?(?:MOQ|minimum order quantity)"
                    r"(?: mean| stand for| and why does it matter)?|(?:什么是|解释一下)?(?:起订量|MOQ)(?:是什么意思|是什么)?)[.!?。？！ ]*",q,re.I):
        zh=bool(re.search(r"[\u3400-\u9fff]",q))
        answer=("起订量（MOQ）是供应商接受的最小订单数量。请确认按型号、颜色还是整单计算。起订量乘以该档单价是最低货款，另计未含的费用。" if zh else
                "MOQ means minimum order quantity, the smallest order a supplier will accept. Check whether it applies per model, color or whole order. "
                "Multiply the minimum by the eligible unit price to see how much cash the goods require, then add uncovered charges.")
        return {"kind":"general","query":raw,"direction":direction,"title":"MOQ","answer":answer,
                "analystMethod":"supplier","suppressDiscovery":True,"checkedAt":now(),"warnings":[],"clarifications":[],"sources":[]}
    numeric=bool(re.search(r"\d",q))
    if numeric and single_fee(q):
        return answer_for("margin",payload)
    if numeric and MARGIN_TASK.search(q):
        from shopping_intent import parse_plan
        if parse_plan(q): return None
    count_reply=sold_answer(q,prior) is not None
    revision=(FEES_EXCLUDED.search(q) or MARGIN_TASK.search(q) or count_reply or
              numeric and (figures(q) or re.search(r"\b(?:buy|bought|ordered|sell|sold|fee|commission|price|cost)\b|%|售价|成本|卖出|买了",q,re.I)))
    if prior and revision:
        if reply:=answer_for("margin",payload,previous):
            if reply.get("analystMarginBasis"):
                reply["analysisMethod"]={"name":"margin","inputBasis":"revised scenario"}
                return reply
        if count_reply or not prior.get("awaiting") or MARGIN_TASK.search(q) or figures(q):
            return margin_question(payload,previous)
    if numeric:
        # Keep structured orders, files, and the existing product/order revision
        # workflow intact. A price target alone is not a standalone scenario.
        if (previous and (previous.get("investmentContext") or previous.get("economicInputs"))
                and not re.search(r"\b(?:unit cost|landed cost|cost per unit|supplier [AB])\b|单件成本|单位成本",q,re.I)):
            return None
        if ("\n" in q and len(OFFER_TAG.findall(q))!=2):
            return None
        if (MARGIN_TASK.search(q) and (figures(q) or re.search(r"[$€£¥]|\b(?:unit cost|selling price)\b|售价|成本",q,re.I))
                and not re.search(r"\b(?:MOQ|supplier [AB]|compare|versus|vs|quote|budget|sellable units?|orders? at)\b|报价|预算|可售|比较",q,re.I)):
            if reply:=answer_for("margin",payload):
                reply["analysisMethod"]={"name":"margin","inputBasis":"stated figures"}
                return reply
            if re.search(r"\b(?:costs?|selling price|sale price|sell (?:it )?(?:at|for)|buy (?:at|for)|COGS|(?:buy|bought|sell|sold) \d+ units?)\b|成本|售价|进价",q,re.I):
                return margin_question(payload)
        if re.search(r"conversion(?: rate)?|转化率|\b(?:sold|sales|orders?)\b.{0,80}\b(?:days?|weeks?|refunded|cancelled)\b|销量|退款",q,re.I):
            reply=answer_for("demand",payload)
            if reply and (reply["sections"] or re.search(r"\b(?:visitors?|sessions?|visits?)\b|访客|访问",q,re.I)):
                reply["analysisMethod"]={"name":"demand","inputBasis":"stated figures"}
                return reply
        if (len(OFFER_TAG.findall(q))==2 or re.search(r"\b(?:supplier|vendor|quote|offer)s?\b",q,re.I) and
                re.search(r"\b(?:compare|cheaper|MOQ|which)\b",q,re.I)):
            reply=answer_for("supplier",payload)
            if reply and reply["sections"]:
                reply["analysisMethod"]={"name":"supplier","inputBasis":"stated figures"}
                return reply
        return None
    if interest_question(q) and not (previous or {}).get("marketplace"):
        return answer_for("demand",payload)
    if re.fullmatch(r"(?:how (?:can|do|should) (?:i|we) (?:calculate|work out|estimate) (?:my |the )?(?:profit|margin|markup)(?: (?:on|for) a product)?|"
                    r"what(?:'s| is) (?:a |the )?(?:good|healthy|reasonable) (?:profit )?margin)[?.! ]*",q,re.I):
        return answer_for("margin",payload)
    if (METHOD_QUESTION.search(q) and not re.search(r"\b(?:this|that|it|them|those|these)\b|这个|这款|那件",q,re.I)
            and not re.search(r"\b(?:shipping|freight|how much|what (?:records|evidence)|product table)\b|哪些证据|运费",q,re.I)):
        return trained_response(payload,previous)
    return None


def trained_response(payload,previous=None):
    if payload.get("image") or payload.get("marketFocus") or payload.get("previousDirection") and payload["previousDirection"]!=payload["direction"]:
        return None
    prompt=payload.get("question") or payload.get("query","")
    if previous and previous.get("marketplace"):
        # Marketplace follow-ups use the dated evidence retained in that conversation.
        return None
    if not eligible(prompt):
        return None
    from reference_checks import SHIPPING_REQUEST, shipping_modes
    if (SHIPPING_REQUEST.search(prompt) and (shipping_modes(prompt) or re.search(
            r"\b(?:shipping|freight|carriers?)\s+(?:quotes?|companies|rates?)\b|运费报价|承运商",prompt,re.I))
            and not re.search(r"\b(?:suppliers?|vendors?|MOQ|unit price|margin|profit|sellable|exw|fob|cif|ddp|dap)\b|供应商|工厂|单价|毛利|利润",prompt,re.I)):
        return None
    from analyst_advice import answer_for, is_margin_followup
    intent="margin" if is_margin_followup(payload,previous) else classify(prompt)
    if not intent:
        return None
    result=answer_for(intent,payload,previous)
    if result:
        result["analysisMethod"]={"name":intent,"selectorVersion":fitted()["version"]}
    return result

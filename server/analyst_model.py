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
    r"transaction|basket|cash|working capital|throughput|coupon|retail|customer|turnover|gross|sell.through|"
    r"manufacturer|reseller|trading company|bank account|product idea|go[ /-]+no[ /-]+go|go or no go|trial batch|"
    r"reorder|test launch|trial launch|stocking|first run|funding production|seasonal product|bestseller|sku|"
    r"shopper[s]?|same model|comp set|budget)\b"
    r"|成本|售价|价格|单价|毛利|加价|利润|销售|销量|成交|可售|保本|回本|盈亏|支出|费用|运费|佣金|供应|工厂|报价|起订|供货|货款|收款|付款|汇款|受益人|采购|交货|库存|市场|需求|试销|试卖|试单|试产|测款|补货|卖家|买家|顾客|买单|新品|购买|转化|比价|同款|款式|配件|优惠券|标价|每件|零售|出厂价|订金|厂家|登记|进货|小单|新产品|进口金额|订单|相似商品|整机|营业收入|这款商品|热搜",re.I)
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
        if term[0].isnumeric():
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

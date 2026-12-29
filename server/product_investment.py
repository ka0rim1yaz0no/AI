"""Turn an identified product and explicitly scoped quotes into an import estimate."""
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext

from delivery_scope import portland_applies, portland_only, requested_delivery
from product_grounding import result
from product_query_scope import CURRENT, completed_sale_window, market_day
from sources import SourceError, clipped, now


PROFIT=re.compile(r"\b(?:profits?|profitable|invest(?:ment|ing)?|import cost|landed cost|break[- ]even)\b|利润|投资|进口成本|到岸成本",re.I)
DELIVERY_SCOPE = re.compile(
    r"\b(?:alaska|hawaii|puerto rico|guam|u\.?s\.? virgin islands|apo|fpo|dpo|zip(?: code)?|post(?:al)? code|p\.?o\.? box)\b", re.I)
COMMERCIAL_CHECK = re.compile(r"\b(?:prices?|prices? out|freight|shipping|tax(?:es)?|dut(?:y|ies)|stock|available|availability|sales|sold|fees|costs?)\b|运费|税费|关税|售价|价格|库存|销量", re.I)
DOSSIER_WINDOW = timedelta(minutes=15)
REFER=re.compile(r"\b(?:that|this|these|those|the same|the selected|the first|the second) (?:one|product|item|model|sku)|"
                 r"\bthe (?:one|item|product) (?:in|from) (?:this|that|the) (?:photo|image|picture)|\bfrom the shortlist|\bfor it\b|"
                 r"这款|那款|该产品|这个产品|这件商品",re.I)
COST_QUESTION=re.compile(r"\b(?:cost(?:s)?(?: me| us)? (?:to|of|for) (?:import(?:ing)?|bring(?:ing)? in)|cost(?:s)? if (?:I|we) import|(?:I|we) import.{1,100}(?:what|how much).{0,25}cost|how much (?:to|would it be to) import|landed cost (?:of|for)|cost to (?:ship|bring) (?:this|that)|how much (?:would|does|will).{1,75} cost to import)\b|进口.{1,45}(?:多少钱|成本多少|需要多少)|(?:到岸成本|进口成本).{0,30}(?:这款|该产品)",re.I)
INVEST_VERB=re.compile(r"\b(?:invest(?:ing)?(?:\s+(?:in|into|on|to))?|import(?:ing)?|resell(?:ing)?|selling|bring(?:ing)?\s+in)\s+|(?:投资|进口|倒卖)\s*",re.I)
SELECTION_VERB=re.compile(r"\b(?:choose|pick|select|go with|buy|purchase)\s+|(?:选择|选中|选用)\s*",re.I)
COST_INTENT=re.compile(r"\b(?:profit(?:able|ability|s)?|invest(?:ment|ing)?|make money|margin|earn(?:ings)?)\b|投资|利润",re.I)
CHANNELS={"ebay":"eBay","mercari":"Mercari","amazon":"Amazon","etsy":"Etsy","walmart":"Walmart","shopify":"Shopify",
          "mana pool":"Mana Pool", "pangobooks":"PangoBooks", "京东":"JD","淘宝":"Taobao","天猫":"Tmall"}
CHANNEL=re.compile(r"\b(?:on|via|through|using)\s+(?:the\s+)?(eBay|Mercari|Amazon|Etsy|Walmart|Shopify|Mana Pool|PangoBooks)\b|(?:通过|在)(京东|淘宝|天猫)(?:上)?",re.I)
TRAILING_SCOPE=re.compile(r"\s+(?:(?:from|to|into|in|for)\s+(?:(?:the|mainland)\s+)?(?:China|Chinese market|U\.?S(?:\.?A)?\.?|United States|America)\b|(?:on|via|through|using|based on)\s+(?:eBay|Amazon|Etsy|Walmart|Shopify)\b|(?:for |and |to )?(?:re)?sell\b|(?:with|at)\s+(?:a budget|a price|USD|CNY|\$)|(?:what|how much|would it|does it|is the|will it|if (?:I|we))\b)|(?:到|至|从)(?:美国|中国)|[?？!！,，;；\n]",re.I)
INDEX=r"\d{1,3}|first|second|third|fourth|fifth|一|二|三|四|五"
SHORT=re.compile(rf"^(?:use |choose |pick |select |go with |the |option |number |item |product |model |#\s*|第\s*)*({INDEX})(?:st|nd|rd|th| one| item| model| product|个|款|项)?[.!?。！ ]*$",re.I)
SELECTION_INDEX=re.compile(
    rf"(?:\b(?:item|option|number|model|product)\s+|#\s*|第\s*)#?({INDEX})(?:st|nd|rd|th|个|款|项)?"
    r"(?=$|\s*(?:[.,:;!?。！？：；，]|\b(?:on|via|using|in|to|from|for|and|be|would|will|is|could)\b))"
    rf"|\b({INDEX})(?:st|nd|rd|th)?\s+(?:one|item|option|product|model)\b",re.I)
SUGGESTION_SCOPE=re.compile(r"\b(?:products?|items?|goods|merchandise|resell(?:ing)?|resale|import(?:s|ing)?|sourcing|alcohol|whisk(?:e)?y)\b|商品|产品|进口|酒类",re.I)
SUGGESTION_INTENT=re.compile(r"\b(?:suggest\w*|recommend\w*|list|shortlist|ideas|popular|trending|best[- ]sell\w*|import\w*|resell\w*|(?:what|which) are (?:some|the top))\b|推荐|畅销|热销|进口|清单",re.I)
SUGGESTION_HEADING=re.compile(r"^\s*(?:#|\*)*(?:suggested|recommended|top|potential|possible|here are (?:some|a few|several))\b(?:\s+[\w-]+){0,4}\s+(?:products?|items?|goods|whisk(?:e)?ys?)\b",re.I|re.M)
SUGGESTION_LINE=re.compile(r"^\s*(?:#{1,4}\s*)?(?:\*\*)?(?:(?:product|item|option)\s+)?(?:(\d{1,2})[.):：、]\s*|[-*•]\s+)(.+?)\s*$",re.I)
FIG=r"(?<![\d.,])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?!\d|[.,]\d)"
MONEY=re.compile(r"(?P<currency>US\$|\$|USD|RMB|CNY|CN¥|人民币|美元)\s*(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)(?!\d|[.,]\d)",re.I)
MONEY_AFTER=re.compile(r"(?<![\w.,])(?P<amount>\d+(?:,\d{3})*(?:\.\d+)?)(?![\d.,])\s*(?P<currency>USD|CNY|RMB|美元|人民币)",re.I)
SHIPPING=r"(?:international )?(?:freight|shipping)|国际运费|运费"
LABELS={
    "unitPrice":"Supplier cost per purchased unit","sellingPrice":"Expected US-dollar selling price per sale",
    "quantity":"Purchased units","sellable":"Expected units sold","freight":"International freight per order",
    "insurance":"Shipment insurance","fees":"Other entry fees per order","duty":"Base duty per order",
    "extraDuty":"Additional tariffs per order","tax":"Import tax per order","allEntry":"Combined duties, taxes and entry fees per order",
    "dutyRate":"Base duty rate","extraRate":"Additional tariff rate","taxRate":"Import tax rate",
    "customs":"Order customs value","taxBase":"Order import tax base","sellingFee":"Selling fee on gross sales",
    "fulfillment":"Fulfillment cost per sale","flatFee":"Flat selling fee per sale","budget":"Investment budget","fx":"USD per CNY","target":"Target contribution margin",
}
AMOUNTS=(
    ("allEntry",r"(?:all|total) (?:import|entry|customs) charges|combined (?:duties|tariffs|taxes)[\w ,/+&-]{0,45}(?:fees|taxes)|全部进口税费"),
    ("extraDuty",r"additional (?:tariffs?|dut(?:y|ies))|extra tariffs?|附加关税"),
    ("duty",r"(?:base |import )?(?:duty|duties)|基础关税|关税"),
    ("taxBase",r"(?:import |vat )?tax base|vat base|计税基础"),
    ("tax",r"import tax|import vat|进口增值税|进口税"),
    ("customs",r"(?:declared )?customs value|完税价格"),
    ("insurance",r"(?:shipment )?insurance|保险费|保险"),
    ("freight",SHIPPING),("fees",r"(?:other |all )?(?:import |entry |customs |brokerage )fees?|brokerage|报关费|清关费"),
    ("flatFee",r"(?:flat |fixed )?(?:selling|seller|platform|marketplace|ebay) fees?|每件销售费|每件平台费"),
    ("fulfillment",r"(?:fixed |per[- ]unit |domestic )?(?:fulfillment|fulfilment|selling cost|outbound shipping|domestic delivery)(?: cost| fee)?|履约费|每件销售成本"),
    ("sellingPrice",r"resale price|retail price|sale price|selling price|(?:we |i )?(?:resell|sell)(?: it| them| each)?(?: at| for)?|售价|销售价"),
    ("unitPrice",r"(?:supplier|factory|wholesale|purchase|buying|unit) (?:unit )?(?:price|cost|quotes?)|cost(?:s)? me|(?:i |we )?(?:buy|pay)(?: at| for)?|采购单价|采购价|单价"),
    ("budget",r"(?:cash |investment )?budget(?:\s+(?:is now|now|under|up to|at most))?|invest(?:ing)?|投资预算|预算"),
)
CALCULATOR={"quantity","sellable","unitPrice","sellingPrice","freight","insurance","fees","dutyRate","taxRate","sellingFee","fulfillment","budget","fx","target"}
ORDER_CHARGES={"freight","insurance","fees","duty","extraDuty","tax","allEntry","customs","taxBase"}
BUYER_SHIPPING=re.compile(r"\b(?:buyer(?:'s)?(?: pays| paid)?|listing|domestic|outbound)\s+(?:[\w-]+\s+)?(?:shipping|freight)\b|"
                          r"\b(?:shipping|delivery)\s+(?:to|for|charged to|paid by)\s+(?:the )?buyer\b|买家运费|境内运费",re.I)
MARKET_SALES=re.compile(r"\b(?:listing|ebay|amazon|seller|marketplace)\b.{0,30}\b(?:sold|sales count|purchases?|units sold)\b|平台销量|商品销量",re.I)
ONE_ORDER_PARCEL=re.compile(r"\b(?:entire|whole|full|this) order (?:in|fits in|ships in|is packed in) (?:one|1) parcel\b|\b(?:one|1) parcel for (?:the |this )?(?:entire |whole |full )?order\b",re.I)
EARLIER_POSTAGE=re.compile(r"\b(?:published|earlier|previous|same|listed) USPS (?:base )?(?:postage|rate)\b",re.I)
ORDER_COST_FOLLOWUP=re.compile(r"^(?:(?:and|please)\s+)?(?:what about|how much (?:is|for)|show me|give me|check|estimate|what (?:are|is))\s+(?:the |its )?"
                               r"(?:import tax|tax(?:es)?|dut(?:y|ies)|customs (?:charges|fees)|(?:import )?shipping|freight|landed cost)\b",re.I)
FOLLOWUP_CHOICE=re.compile(r"^(?:please\s+)?(?:do|run|use)\s+(?:the\s+)?same\b",re.I)
SHOW_RECOMMENDATION_TABLE=re.compile(r"^(?:(?:please|now)\s+)?(?:show|give|open|display)(?: me)?\s+(?:the\s+)?(?:cost\s+|data\s+)?table[.?! ]*$",re.I)
SHOW_CHOSEN_TABLE=re.compile(r"^(?:(?:please|now)\s+)?(?:show|give|open|display)(?: me)?\s+(?:the\s+)?(?:cost\s+|data\s+)?table\s+(?:for|of)\s+",re.I)
RECOMMENDED_ITEM=re.compile(r"\b(?:(?:your|the) recommendation|(?:your|the) recommended (?:product|item|one)|the product you recommended)\b",re.I)
RECOMMENDATION_ACTION=re.compile(r"\b(?:analy[sz]e|check|choose|use|pick|estimate|calculate|cost|profit|go with)\b",re.I)
ORDINAL_WORDS={s:i for i,row in enumerate((("first","一"),("second","二"),("third","三"),("fourth","四"),("fifth","五")),1) for s in row}
START_COST=re.compile(r"\b(?:costs?|profits?|profitable|landed|import(?:ing)?|margins?|how much (?:i|we) could make)\b|成本|利润|进口|盈利",re.I)
ASK_TO_START=re.compile(
    r"^(?:(?:hi|hey)[,! ]+)?(?:please\s+)?(?:"
    r"(?:(?:are|r)\s+(?:you|u)\s+(?:ready|able)|(?:can|could|will|would)\s+(?:you|u|we)|"
    r"(?:i|we) (?:want|need|would like)|help me|calculate|estimate)\b|"
    r"(?:你|您)?(?:能|可以|准备好).{0,18}(?:帮我|算)|能否|可以帮我|我想|请帮我)",re.I)
ITEM_PLACEHOLDER=re.compile(r"\b(?:(?:a|my|our|the|that|this|one) (?:product|item|model)|a listing|a photo|something)\b|一款(?:产品|商品)|一个(?:产品|商品)|(?:这|那)(?:个|款)(?:产品|商品)",re.I)
CATEGORY_LABEL=re.compile(r"\bcategory\s*$|(?:品类|类目)$",re.I)
FUTURE_SHARE=re.compile(r"\b(?:(?:i|we) (?:will|am (?:going|about) to|are (?:going|about) to)|(?:i'll|we'll|i'm (?:going|about) to|we're (?:going|about) to))\s+(?:send|share|show|describe|discuss|give|provide|tell you|paste|upload)\b|(?:稍后|待会儿?|接下来|马上|等下).{0,10}(?:发|给|上传|分享|讨论)",re.I)
REQUEST_LESSON=re.compile(r"\b(?:explain|define|meaning of|difference between|formula for|how (?:does|do).{0,35}work)\b|公式|是什么意思|有什么区别",re.I)
SCENARIO_PROFIT=re.compile(
    r"^(?:(?:and|so)[, ]+)?(?:what(?:'s| is| would be) (?:my|our|the|total|projected) (?:profit|margin|break-even)"
    r"|what about (?:the |my )?(?:profit|margin)|how much (?:could|would|will) (?:i|we) (?:make|earn)"
    r"|how (?:much|many) (?:profits?|money) (?:(?:can|could|would|will|do) (?:i|we)|(?:i|we) (?:can|could|would|will)) (?:get|make|earn|expect)"
    r"|(?:what(?:'s| is)|how much is) (?:the )?profit (?:then|now)|(?:那|这单|这笔订单).{0,15}(?:赚多少|利润多少))",re.I)
DECISION_FOLLOWUP = re.compile(
    r"^(?:(?:so|and|then)[, ]+)?(?:"
    r"is (?:it|this|that|(?:this|that) (?:product|item|order)) worth (?:it|buying|ordering|importing|reselling|investing in)"
    r"|is (?:it|this|that|(?:this|that|the) (?:product|item|order|one)) (?:profitable|a good investment)"
    r"|worth (?:buying|ordering|importing|reselling|investing in)"
    r"|should (?:i|we) (?:buy|order|import|resell|invest in) (?:it|(?:this|that) (?:product|item))"
    r"|(?:can|could|would) (?:i|we) make money (?:on|from|with) (?:it|(?:this|that) (?:product|item))"
    r"|what (?:resale |selling )?price (?:would|do|should) (?:i|we) need to break[ -]even"
    r"|what(?:'s| is) the (?:most|maximum) (?:i|we) can (?:spend|pay) (?:on|for) (?:freight|shipping|it|this order))\b"
    r"|^这(?:个|款)(?:商品|产品)?值得(?:进口|投资|买)吗[？?。]?$", re.I)
PRODUCT_FIELD=re.compile(r"^\s*(?:product(?: name)?|item(?: name)?|model|sku|商品(?:名称)?|产品(?:名称)?|型号)\s*[:：=]\s*([^\r\n;；]+)",re.I|re.M)
PRODUCT_LEAD=re.compile(r"^(?:(?:the|my|this) (?:product|item)(?: name)? (?:is|will be)|(?:it|this) (?:is|will be)|it's|here(?:'s| is)(?:(?: the| my) (?:name|product|item))?[: ,]*|i(?:'m| am) (?:thinking of|considering)|(?:let's|lets) (?:do|try|start with)|(?:the )?label (?:says|shows)|(?:我想做|产品是|商品是|就是|这款是))\s*",re.I)
NO_PRODUCT=re.compile(
    r"^(?:yes|yeah|yep|no|okay|ok|sure|thanks|thank you|got it|great|cool|sounds good|go ahead|hi|hello|"
    r"wait|one moment|ready|still deciding|i do not know|i don't know|this|that|it|this one|that one|here it is|"
    r"eBay|amazon|etsy|shopify|walmart|china|usa|us|jd|好的?|谢谢|没问题|等等|这个|这个产品|"
    r"(?:(?:a|my|the|this|that)\s+)?(?:(?:product|item) (?:photo|link)|product|item|model|name|sku|listing|photo|image|quote|sample|goods))$",re.I)
NON_PRODUCT_OBJECT=re.compile(r"^(?:and|or|but|(?:(?:and|or|but)\s+)?(?:profitable|profitability|worth(?: it| the investment)?|best|viable|safe|a good investment))$",re.I)
ECONOMIC_TAIL=re.compile(r"\s+(?:(?:and|be|is|look|would be|could be)\s+)?(?:worth (?:it|buying|importing|reselling)|profitable|a good investment)\s*[.?! ]*$",re.I)
PHOTO_REQUEST=re.compile(
    r"^(?:please\s+)?(?:what(?:'s| is) (?:(?:this|that)(?=\s*(?:[.?!,]|$|(?:product|item|photo|image|picture)\b))|in (?:this|the) (?:photo|image))|identify (?:this|the) (?:photo|image|it|product|item)|"
    r"(?:can you )?recognize (?:this|it)|(?:here(?:'s| is) )?(?:the |my |this )?product (?:photo|image|picture)|"
    r"(?:here(?:'s| is) )?(?:the |my |this )?(?:photo|image|picture)|这是什么|识别(?:这个|这款|图片|照片)|这(?:张)?(?:图片|照片))\b",re.I)
PHOTO_LOOKUP = re.compile(
    r"^(?:(?:please|can (?:you|u)|could you)\s+)*(?:analy[sz]e|identify|check|research|look up|find)\s+"
    r"(?:(?:the\s+)?(?:prices?|availability|shipping|sellers?|stock)\s+(?:for|of|on)\s+)?"
    r"(?:(?:the|this|that|my)\s+)?(?:product|item)(?:\s+(?:photo|image|picture)|\s+(?:in|from)\s+(?:this|that|the|my)\s+(?:photo|image|picture))\b"
    r"|^(?:请)?(?:分析|查询|研究)(?:一下)?(?:这张(?:照片|图片)(?:里|中)?|图中|照片里|图片中)(?:的)?(?:商品|产品|物品)", re.I)
PHOTO_PRICE = re.compile(r"^(?:please\s+)?(?:how much|prices?|find this|price check|how much to import|多少钱|"
                         r"(?:how much (?:is|does|would)|what(?:'s| is) (?:the )?(?:price|cost) (?:of|for))\s+"
                         r"(?:this|that|it)(?:\s+(?:cost|to import))?)[.?! ]*$", re.I)
PHOTO_MARKET_SEARCH = re.compile(r"\b(?:ali[ -]?express|cheapest|lowest price|competitor(?:s| analysis)|compare (?:sellers|prices|suppliers|sources)|"
                                 r"(?:similar|matching|same) (?:products?|items?|offers?|listings?))\b", re.I)
PHOTO_UNCLEAR_TYPE = re.compile(
    r"^(?:(?:an?|the|possibly|maybe)\s+)*(?:(?:unknown|unidentified|unclear|unrecognizable|ambiguous|something|not sure|can(?:not|'t) tell)\b.*|"
    r"(?:(?:small|large|dark|light|black|white|colorful|rectangular|round|blurry)\s+)*(?:object|item|thing|shape|logo|mark)(?:\s.*)?|"
    r"(?:a (?:photo|picture|image) of )?(?:person|people|man|woman|child|dog|cat|landscape|scene|portrait|selfie|document|receipt|invoice|quotation)(?:\s+(?!toy\b|bed\b|bowl\b|food\b|treat\b|collar\b|harness\b).*)?|"
    r"(?:不明|无法识别|模糊)(?:物体|物品|商品)?|人物|风景|人像)$", re.I)
PHOTO_CHOICE = re.compile(r"^(?:(?:please|now)\s+)?(?:(?:confirm|use|choose|pick|select|analy[sz]e|check)\s+)?"
                          r"(?:(?:the|your)\s+)?(?:photo\s+)?(?:possible\s+)?(?:match|candidate)\s*#?\s*"
                          rf"(?P<index>{INDEX})[.?! ]*$", re.I)


def product_photo_request(query):
    q=query.strip().replace("’", "'")
    if not q:
        return True
    # Resolve "find sources for this" against the new photo before any
    # earlier product or supplier in the conversation.
    from conversation import sourcing_plan
    if sourcing_plan(q) == {"query":""}:
        return True
    return bool(PHOTO_REQUEST.search(q) or PHOTO_LOOKUP.search(q) or PHOTO_PRICE.fullmatch(q) or photo_research_request(q)
                or PHOTO_MARKET_SEARCH.search(q) and not REQUEST_LESSON.search(q))


def photo_research_request(query):
    return not REQUEST_LESSON.search(query) and bool(
        refers_to_estimate(query) or START_COST.search(query) or ORDER_COST_FOLLOWUP.search(query)
        or REFER.search(query) and COMMERCIAL_CHECK.search(query))

INTEREST_REQUEST = re.compile(
    r"^(?:(?:yes|now|so|and|then)[, ]+)?(?:(?:i(?: am|'m)|we(?: are|'re))\s+)?"
    r"(?:really\s+)?interested(?:\s+in\s+(?P<english>[^\n]+?))?[.?! ]*$"
    r"|^(?:我|我们)?对(?P<chinese>[^\n]+?)感兴趣[。？！ ]*$", re.I)


def interest_subject(query):
    match = INTEREST_REQUEST.fullmatch(query.strip().replace("’", "'"))
    if match:
        return (match["english"] or match["chinese"] or "it").strip()
    return ""


def identity(value):
    return " ".join(str(value or "").casefold().split())


def requested_names(query):
    """Read the object of the commercial verb, preserving product and variant spelling."""
    if not (COST_INTENT.search(query) or COST_QUESTION.search(query)):return []
    selections=list(SELECTION_VERB.finditer(query))
    verbs=[*selections,*INVEST_VERB.finditer(query)]
    if re.search(r"\b(?:resell|profit from selling|resale)\b",query,re.I):
        verbs=sorted([*verbs,*re.finditer(r"\b(?:buy|purchase|source)\s+",query,re.I)],key=lambda hit:hit.start())
    if not verbs:
        verbs=list(re.finditer(r"\b(?:landed costs?|import costs?|import profit|resale profit|costs? and (?:potential )?profits?) (?:of|for|on)\s+",query,re.I))
    for verb in verbs:
        tail=query[verb.end():]
        if SELECTION_VERB.fullmatch(verb[0]):
            if SHORT.fullmatch(TRAILING_SCOPE.split(tail,maxsplit=1)[0].strip()):continue
            tail=re.sub(r"^(?:(?:the\s+)?(?:product|item|option|model|sku)\b|商品|产品|型号)\s*[:：#-]?\s*", "",tail,flags=re.I)
        if verb[0].strip().lower() in ("import","importing") and re.match(r"(?:cost|charges|tax|duty|fees|and|to)\b",tail,re.I):continue
        if re.match(r"(?:price|prices|fees?|expenses?|cost|at|for|each|them|it|USD|CNY|\$)\b",tail,re.I) and not verb[0].strip().lower().startswith("invest"):continue
        tail=re.sub(r"^(?:(?:USD|US\$|\$|CNY|RMB)\s*\d[\d,.]*\s+(?:in|into|on)\s+)", "",tail,flags=re.I)
        name=TRAILING_SCOPE.split(tail,maxsplit=1)[0].strip(" .:'\"“”")
        name=ECONOMIC_TAIL.sub("",name).strip()
        name=re.sub(r"\s+and\s*$","",name,flags=re.I).strip()
        if NO_PRODUCT.fullmatch(name) or NON_PRODUCT_OBJECT.fullmatch(name):continue
        name=re.sub(r"^(?:(?:a|an|the)\s+|(?:\d[\d,]*\s+(?:units?|pieces?|pcs)\s+of)\s+)", "",name,flags=re.I).strip()
        name=re.sub(r"\s+(?:product|item)\s*$","",name,flags=re.I).strip()
        if CATEGORY_LABEL.search(name):continue
        if not name or len(name)>100 or re.search(r"[$€@=\n]|https?://|\b(?:what|would|what's|budget|money|costs?|profit|margins?|capital|shares?|stocks?|bonds?|funds?|crypto|bitcoin|ETF|invest|selling|in general)\b",name,re.I):continue
        if re.match(r"^(?:that|this|those|these|same|it|them|another|something|a product|for|in|into|to|from|item\s+\d+|product\s+\d+)\b|^(?:这款|那款|该产品|这个产品)",name,re.I):continue
        if name.casefold() in ("a","the","us","usa","china","goods","products","product","items","item","it","stock","inventory","them","ecommerce","my","our"):continue
        if FUTURE_SHARE.search(name) and ITEM_PLACEHOLDER.search("the "+name):continue
        if not re.search(r"[^\W\d_]",name) or not re.fullmatch(r"[\w\s’'&+./()×®™–-]+",name):continue
        return [n.strip() for n in re.split(r"\s+(?:or|versus|vs\.?)\s+|或者",name,flags=re.I) if n.strip()]
    return []


def refers_to_estimate(query):
    return bool(DECISION_FOLLOWUP.search(query.replace("’", "'")) or (COST_INTENT.search(query) or COST_QUESTION.search(query)) and
                (selection_index(query) is not None or REFER.search(query) or re.search(r"\b(?:import|export|sell|resell) (?:it|them)\b|"
                                                 r"\b(?:price|cost|profit|margin) (?:of|on|for) (?:it|them)\b",query,re.I)))


def keeps_product_context(query):
    return bool(interest_subject(query) or refers_to_estimate(query) or selection_index(query) or re.search(r"\b(?:gross profit|net profit|mark[ -]?up|profit margin|break[- ]even|show (?:me )?(?:the )?(?:formula|evidence)|how (?:is|do you) (?:that )?calculat|check it|are you sure|verify again)\b|利润率|毛利|加价率",query,re.I) or
                REFER.search(query) and re.search(r"\b(?:quote|supplier|price|cost|freight|duty)\b|报价|供应商|运费",query,re.I))


def selection_index(query):
    """Read a displayed choice number without turning it into a product label."""
    lead=str(query or "").partition("\n")[0].strip()
    match=SHORT.fullmatch(lead) or SELECTION_INDEX.search(lead)
    if not match:return None
    value=next(group for group in match.groups() if group).casefold()
    return int(value) if value.isdigit() else ORDINAL_WORDS.get(value)


def marketplace_channel(query):
    m=CHANNEL.search(query)
    return CHANNELS[(m[1] or m[2]).lower()] if m else None


def destination_for(query,default):
    countries=r"(?:u\.?s\.?(?:a\.?)?|united states|america|(?:mainland )?china)"
    for purpose in (r"(?:to|into|bound for|destination[:=]?)",r"(?:sell(?:ing)?|resell(?:ing)?) (?:them |it )?in"):
        m=re.search(r"\b"+purpose+r"\s+(?:the\s+)?("+countries+r")\b",query,re.I)
        if m:return "China" if "china" in m[1].lower() else "USA"
    m=re.search(r"(?:到|进口到|销往|运往)(美国|中国)",query)
    return ("USA" if m[1]=="美国" else "China") if m else default


def named_candidates(names,rows):
    result=[]
    for name in names:
        exact=[row for row in rows if identity(name) in (identity(row.get("name")),identity(row.get("sku")))]
        if not exact:
            # A shared model family can have several previously identified storage, size or color variants.
            variants=[r for r in rows if re.match(re.escape(identity(name))+r"[\s(,/-]+(?:\d+\s*(?:gb|tb|ml|oz|mm|cm)\b|(?:size|color|sku|variant)\b)",identity(r["name"]))]
            if len(variants)>1:exact=variants
        result.extend(exact or [{"name":name,"kind":"user-named"}])
    return result


def handset_checks(name,destination):
    if destination!="USA" or re.search(r"\b(?:cases?|covers?|screen protectors?|chargers?|repair|replacement)\b|保护套|手机壳",name,re.I):return []
    handset=re.search(r"\b(?:smartphone|mobile phone|cell phone|iPhone\s*\d+|(?:Huawei\s+)?Mate\s*\d+|Samsung\s+Galaxy\s+[SAZ]\d+|Pixel\s+\d+)\b|智能手机|华为\s*Mate\s*\d",name,re.I)
    if not handset:return []
    rule="https://docs.fcc.gov/public/attachments/FCC-22-84A1.pdf"
    records=[
        ("US equipment authorization",rule,"FCC 22-84, paragraphs 144–146 and 189",
         "Confirm the exact variant’s FCC ID, grant and US import/marketing eligibility for the proposed transaction."),
        ("Lithium battery freight","https://www.ecfr.gov/current/title-49/section-173.185","49 CFR 173.185(a)(3) and (b)",
         "Obtain the battery’s model-matched UN 38.3 test summary and carrier acceptance for the carton, route and quantity.")]
    if re.search(r"\bHuawei\b|华为",name,re.I):
        records.insert(1,("Existing equipment grants","https://docs.fcc.gov/public/attachments/FCC-25-71A1.pdf","FCC 25-71, paragraph 32",
                          "Check covered-equipment restrictions and any current limitation on an earlier grant before relying on it."))
    return [{"label":label,"value":next_step,"status":"unverified","source":url,"recordLocator":locator,"variant":name,
             "country":"USA","conditions":"Regulatory reference only. Eligibility for this precise SKU and shipment has not been verified."} for label,url,locator,next_step in records]


def decimal(raw):
    try:
        n=Decimal(str(raw).replace(",",""))
        return n if n.is_finite() and 0<=n<=Decimal("1e12") else None
    except (InvalidOperation,ValueError):return None


def asking_price_answer(name, observations):
    """Summarize one-unit retail asks without mixing in freight, ads or historical sales."""
    amounts = [(amount, str(row.get("seller") or row.get("sourceName") or "")) for row in observations
               if row.get("priceRole") == "merchant-retail-ask"
               and row.get("status") == "sourced" and row.get("currency") == "USD"
               and row.get("quantity") == 1 and not row.get("priceConflict")
               and not row.get("comparisonOnly") and not row.get("disputed")
               and (not row.get("displayOnly") or row.get("evidenceMode") == "live-merchant-cart-quote"
                    and row.get("country") == "US" and row.get("recordLocator") and row.get("recordUrl"))
               and not row.get("conditionalPrice") and not row.get("crossBorderOffer")
               and not row.get("appliedDiscount") and not row.get("couponConditions")
               and row.get("availabilityStatus") in ("reported-available", "reported-orderable")
               and (amount := decimal(row.get("amount"))) and amount > 0]
    if not amounts:
        return None
    low, seller = min(amounts)
    high = max(amounts)[0]
    merchant = f" from {seller}" if seller else ""
    if low == high:
        return f"The lowest retail asking price I found for {name} was USD {low:,.2f}{merchant}. Check shipping and tax for your destination."
    return (f"Retail asking prices for {name} ranged from USD {low:,.2f} to USD {high:,.2f} "
            "across the listed options." + (f" The lowest was from {seller}." if seller else "")
            + " Shipping and tax depend on the seller and destination.")


def candidate_rows(previous):
    previous=previous or {}
    context=previous.get("investmentContext") or {}
    def valid(rows):
        return [row for row in rows if isinstance(row,dict) and isinstance(row.get("name"),str) and row["name"].strip()
                and not CATEGORY_LABEL.search(row["name"]) and not NON_PRODUCT_OBJECT.fullmatch(row["name"].strip())]

    if context.get("candidates"):return valid(context["candidates"])
    rows=[]
    for product in previous.get("trendRoundup",{}).get("records",[]):
        rows.append({"name":product.get("product"),"recordUrl":product.get("chartUrl"),"recordLocator":product.get("recordLocator"),"kind":"chart identity","checkedAt":product.get("checkedAt")})
    if not rows:rows=list(previous.get("productCandidates") or [])
    if not rows:
        for product in previous.get("websiteScan",{}).get("products",[]):
            rows.append({"name":product.get("name"),"sku":product.get("sku"),"recordUrl":next(iter(product.get("pageUrls") or []),None),"kind":"catalog identity"})
    if not rows and previous.get("launchResearch"):
        rows=[{"name":r.get("value"),"recordUrl":r.get("recordUrl"),"recordLocator":r.get("recordLocator"),"kind":"manufacturer identity"} for s in previous.get("sections",[]) for r in s.get("items",[]) if r.get("releaseDate")]
    if not rows and previous.get("kind")=="trade" and not previous.get("marketplace") and (previous.get("productCategory") or previous.get("economicInputs")):
        title=previous.get("title") or ""
        if title and intake_label(title)==title:
            rows=[{"name":title,"kind":"product from prior analysis"}]
    if not rows and previous.get("kind")=="general":
        rows=suggested_products(previous.get("query",""),previous.get("answer",""))
    return valid(rows)


def suggested_products(query,answer):
    """Recover names from an already displayed list without trusting its claims."""
    if not isinstance(answer,str) or not (isinstance(query,str) and SUGGESTION_SCOPE.search(query) and SUGGESTION_INTENT.search(query)
                                         or SUGGESTION_HEADING.search(answer)):return []
    numbered=[]
    bullets=[]
    for line in answer.splitlines()[:35]:
        if not (match:=SUGGESTION_LINE.match(line)):continue
        number,label=match.groups()
        label=label.strip().removeprefix("**").removeprefix("__")
        label=re.split(r"\*\*|__|\s+[—–-]\s+|[:：]|\s+\((?:e\.g\.|such as)\b",label,maxsplit=1,flags=re.I)[0].strip(" `")
        if not label or intake_label(label)!=label or SHORT.fullmatch(label) or re.search(r"\b(?:selling price|profit margin|cost estimate|import duty|shipping fees?)\b",label,re.I):
            if number:return []
            continue
        product={"name":label,"kind":"product from prior analysis"}
        if number:
            if int(number)!=len(numbered)+1:return []
            numbered.append(product)
        else:bullets.append(product)
    return (numbered or (bullets if len({identity(row['name']) for row in bullets})>=2 else []))[:12]


def field_matches(q):
    """Each accepted value keeps the exact user clause and its currency or unit."""
    from shopping_intent import is_pack_size

    values={}
    ambiguous=set()
    def put(key,value,currency,clause):
        amount=decimal(value)
        if amount is None or (key in ("quantity","sellable") and (amount!=amount.to_integral_value() or (not amount and key=="quantity"))):
            if key=="quantity":ambiguous.add(key)
            return
        if key in ("sellingFee","taxRate","dutyRate","extraRate","target") and amount>100:
            ambiguous.add(key)
            return
        saved={"amount":str(amount),"currency":currency,"text":clipped(clause,240)}
        if key in values and (decimal(values[key]["amount"])!=amount or values[key]["currency"]!=currency):ambiguous.add(key)
        values[key]=saved
    fragments=re.split(r"[;；\n，]|,(?!\d)|\s+(?:and|plus)\s+(?=(?:\$|USD|(?:my|the|our|with)\s+)?(?:sell|resell|buy|expect|freight|duty|shipping|insurance|fees|tax|fulfillment|quantity|budget|\d))",q,flags=re.I)
    for clause in fragments:
        clause=clause.strip()
        if not clause:continue
        if re.match(r"^(?:(?:supplier )?quote (?:date|valid until|expiry)|quoted on|valid until|expires|price tier|tier|moq|minimum order quantity)\s*[:：=]",clause,re.I):
            continue
        target_words=r"(?:target(?:ed)? (?:profit |contribution )?margin|(?:profit |contribution )?margin target|目标(?:利润率|毛利率))"
        target=re.search(target_words+r"\s*(?:is|of|at|=|[:：])?\s*"+FIG+r"\s*%",clause,re.I) or re.search(FIG+r"\s*%\s*"+target_words,clause,re.I)
        if target:put("target",target[1],"%",clause)
        market_sales=bool(MARKET_SALES.search(clause))
        qtys=() if market_sales else re.finditer(FIG+r"\s*(?:(sellable|sold|saleable)\s+)?(?:units?|pieces?|pairs?|pcs|phones?|items?|件|台|个)(?![a-z])",clause,re.I)
        for m in qtys:
            if is_pack_size(clause, m.start()):continue
            if re.search(r"(?:per|/|pack of|box of|carton of|卖出|预计销售)\s*$",clause[:m.start()],re.I):continue
            sold=m[2] or re.search(r"(?:sell(?:able)?|sold|expect to sell)\s*$",clause[:m.start()],re.I) or re.match(r"\s*(?:sold|sellable|sell)\b",clause[m.end():],re.I)
            if not re.match(r"\s*(?:per|/)\s*(?:box|pack|carton)",clause[m.end():],re.I):
                put("sellable" if sold else "quantity",m[1],"units",clause)
        if not market_sales and (count := re.search(r"\bif (?:i|we) (?:buy|order|import)\s+" + FIG +
                                                   r"(?=\s*(?:from\b|at\b|instead\b|[?.!]|$))", clause, re.I)):
            put("quantity", count[1], "units", clause)
        for key,pattern in (("sellable",r"(?:sellable(?: units)?|units sold|expected (?:sales|units sold)|预计售出数量)"),("quantity",r"(?:order (?:size|quantity)|\b(?:quantity|qty)\b|订量|数量)")):
            if market_sales:continue
            if m:=re.search(pattern+r"\s*(?:is|of|=|[:：])?\s*([+−-]?)\s*"+FIG,clause,re.I):
                if key=="quantity" and re.match(r"\s*(?:[-−–~]|to\b)\s*\d",clause[m.end():],re.I):ambiguous.add(key)
                else:put(key,m[1].replace("−","-")+m[2],"units",clause)
        if not market_sales and re.search(r"(?:sell|sold|sellable)\s+all(?:\s+(?:of )?(?:them|the units))?|all (?:are |units (?:are )?)?sellable|\ball \d[\d,]* (?:units?|pieces?|items?) (?:sell\b|(?:are |were )?(?:sellable|sold)\b)|全部售出",clause,re.I):values["allSold"]={"amount":"1","text":clipped(clause,240),"currency":"assumption"}
        if (m:=re.search(r"\ball (?:other|remaining) (?:costs|charges|expenses) (?:are |will be |= )?(?:zero|0)\b|其[他余]费用(?:均|都)?为零",clause,re.I)) and not re.search(r"\b(?:if|whether|assume that only if|unless|not|are)\s*$",clause[:m.start()],re.I) and not re.match(r"\s*\?",clause[m.end():]):
            values["otherZero"]={"amount":"0","text":m[0],"currency":"assumption"}
        if m:=re.search(FIG+r"\s*USD\s*(?:/|per)\s*CNY|(?:USD\s+per\s+CNY|汇率\s*USD/CNY)\s*[:=]?\s*"+FIG,clause,re.I):
            if decimal(m[1] or m[2]) not in (None,0):put("fx",m[1] or m[2],"USD/CNY",clause)
        for k,words in (("sellingFee",r"(?:seller|selling|marketplace|platform|ebay) fees?|commission|佣金|平台费"),("extraRate",r"additional (?:duty|tariff)|附加关税"),("dutyRate",r"(?<!additional )\b(?:base )?duty\b|基础关税"),("taxRate",r"import tax|import vat|进口增值税")):
            after_label=re.finditer(r"(?:"+words+r")\s*(?:rate\s*)?(?:is|of|at|=|[:：])?\s*"+FIG+r"\s*%",clause,re.I)
            before_label=re.finditer(FIG+r"\s*%\s*(?:"+words+r")",clause,re.I)
            for rate in (*after_label,*before_label):put(k,rate[1],"%",clause)
        for m in sorted([*MONEY.finditer(clause),*MONEY_AFTER.finditer(clause)],key=lambda x:x.start()):
            before=clause[:m.start()];after=clause[m.end():]
            currency="CNY" if m["currency"].upper() in ("RMB","CNY","CN¥","人民币") else "USD"
            options=[]
            for key,pattern in AMOUNTS:
                left=re.search(r"(?:^|\b|(?=[\u3400-\u9fff]))(?:"+pattern+r")\s*(?:(?:per (?:unit|order|shipment|sale)|each|total|costs?|is|of|at|for|quote|quoted|will be|=|[:：])\s*)*$",before,re.I)
                right=re.match(r"\s*(?:(?:in|for|total)\s+)?(?:"+pattern+r")(?![a-z])",after,re.I)
                if left or right:options.append((len((left or right)[0]),key))
            if options:key=max(options,key=lambda pair:pair[0])[1]
            elif re.search(r"(?:seller|selling|marketplace|platform|ebay) fees?.{0,25}%\s*(?:plus|and|\+)\s*$",before,re.I):key="flatFee"
            elif re.search(r"(?:\bat|costing)\s*$",before,re.I) and re.match(r"\s*(?:each|per (?:unit|piece)|/unit)",after,re.I):key="unitPrice"
            else:continue
            if key=="freight" and BUYER_SHIPPING.search(clause):continue
            if re.search(r"[-−~]\s*$|\bbetween\s*$",before) or re.match(r"\s*(?:[-−~]|/\s*(?:box|pack|carton)|per\s+(?:box|pack|carton))",after,re.I):
                ambiguous.add(key);continue
            if key=="flatFee" and not re.match(r"\s*(?:each|apiece|/\s*(?:unit|item|sale)|per (?:unit|item|sale|piece))\b",after,re.I) and not re.search(r"(?:flat|fixed|per sale|per unit|每件)",before,re.I):
                ambiguous.add(key);continue
            if key in ("freight","insurance","fees","duty","tax","extraDuty","allEntry") and re.match(r"\s*(?:each|per (?:unit|piece)|/\s*(?:unit|piece))",after,re.I):
                ambiguous.add(key);continue
            if key in ("unitPrice","sellingPrice","fulfillment") and re.match(r"\s*(?:total|for (?:all|the shipment)|per (?:order|shipment))",after,re.I):
                ambiguous.add(key);continue
            put(key,m["amount"],currency,clause)
        for key,words in (("freight",SHIPPING),("insurance","insurance|保险"),("fees","(?:other )?entry fees?|报关费"),("allEntry","all (?:entry|import) charges")):
            if key=="freight" and BUYER_SHIPPING.search(clause):continue
            if re.search(r"(?:"+words+r")\s*(?:is |are )?(?:included|free|waived)|\bno\s+(?:"+words+r")\b",clause,re.I):
                put(key,0,"USD",clause)
    for key in ambiguous:values[key]={"amount":None,"currency":"","text":"Conflicting amounts or an incompatible per-unit/order basis. Confirm this field."}
    if values.get("unitPrice",{}).get("amount") is not None:
        from research import split_fields, value
        extra=split_fields(q)
        quote=values["unitPrice"]
        expiry=value(extra,"quote valid until","valid until","quote expiry","expires","supplier quote valid until")
        quoted_on=value(extra,"quote date","quoted on","supplier quote date")
        if not expiry and (found:=re.search(r"\b(?:supplier|factory|wholesale) quote (?:is )?(?:valid (?:through|until)|expires(?: on)?)\s+(20\d{2}-\d{2}-\d{2})\b",q,re.I)):
            expiry=found[1]
        if expiry:quote["validUntil"]=expiry
        if quoted_on:quote["quoteDate"]=quoted_on
        if tier:=value(extra,"price tier","tier"):quote["priceTier"]=tier
        if minimum:=value(extra,"moq","minimum order quantity"):quote["moq"]=minimum
    return values


def wants_intake(query, has_subject=False):
    """Recognize a request to start costing an item the user has yet to share."""
    q=str(query or "").strip().replace("’","'")
    if len(q)>450 or not START_COST.search(q) or REQUEST_LESSON.search(q) or not ASK_TO_START.search(q):
        return False
    if PRODUCT_FIELD.search(q) or requested_names(q) or re.search(r"https?://",q,re.I):
        return False
    if FUTURE_SHARE.search(q):
        return True
    return not has_subject and bool(ITEM_PLACEHOLDER.search(q) or re.search(r"\b(?:my|the) (?:import costs?|landed costs?)\b",q,re.I)) and not field_matches(q)


def intake_label(query):
    # Sentence wrappers are optional. Only an item label can be passed to the price readers.
    q=query.strip().replace("’","'")
    supplied=PRODUCT_FIELD.search(q)
    if supplied:
        label=supplied[1]
    else:
        names=requested_names(q)
        if names:
            return names[0] if len(names)==1 else ""
        first=re.split(r"[\n;；]|,(?=\s|[^0-9])|[.!?](?=\s+(?:i|we|supplier|quantity|freight|shipping|selling|all|\d+ units?)\b)",q,maxsplit=1,flags=re.I)[0]
        label=PRODUCT_LEAD.sub("",first)
        if label!=first:label=re.sub(r"^(?:a|an)\s+","",label,flags=re.I)
        label=TRAILING_SCOPE.split(label,maxsplit=1)[0]
    label=label.strip(" .:'\"“”!?！？。")
    if not 2<=len(label)<=100 or len(label.split())>12 or NO_PRODUCT.fullmatch(label) or NON_PRODUCT_OBJECT.fullmatch(label):
        return ""
    if not re.search(r"[^\W\d_]",label) or not re.fullmatch(r"[\w\s’'&+./#()×®™–-]+",label):
        return ""
    if not supplied and re.match(r"^(?:is|are|r u|can|could|would|should|do|does|will|how|what|when|which|where|who|why|please|compare|write|explain|summari[sz]e|tell|thanks|i|we|my|send|give|here|show|look|find|research|analy[sz]e|check|recheck|quantit(?:y|ies)|budget|freight|shipping|fees?|duty|tax|margin)\b|^(?:请问|怎么办|怎么|如何|需要|请|报价|订购)",label,re.I):
        return ""
    if re.fullmatch(r"[\d,]+\s*(?:units?|pieces?|pcs|items?|件|台|个)",label,re.I):
        return ""
    return label


def intake_reply(payload,state,answer,warnings=()):
    return {"kind":"general","title":"Import estimate","query":payload.get("query",""),"direction":payload["direction"],
            "checkedAt":now(),"answer":answer,"sources":[],"warnings":list(warnings),"clarifications":[],
            "investmentContext":state}


def listing_candidates(report):
    """Use the opened page's identity evidence and retain distinct variants."""
    from site_crawl import normalize
    scan=report["websiteScan"]
    sections={s.get("productId"):s for s in report["sections"]}
    seed=normalize(scan.get("seedUrl",""))
    exact=[]
    choices=[]
    for item in scan.get("products",[])[:12]:
        address=item.get("productUrl") or ""
        rows=sections.get(item["id"],{}).get("items",[])
        name=next((r for r in rows if r.get("field") in ("name","productName") and r.get("recordUrl") and r.get("recordLocator")),None)
        if not name or not item.get("name"):continue
        candidate={"name":item["name"],"sku":item.get("sku"),"kind":"record","productUrl":address or name["recordUrl"],
                   "recordUrl":name["recordUrl"],"recordLocator":name["recordLocator"],"checkedAt":name.get("checkedAt")}
        choices.append(candidate)
        if seed and seed in {normalize(address),normalize(name["recordUrl"])}:
            exact.append(candidate)
    return exact or choices, len(exact)==1


def find_intake_choice(name,choices):
    matches=[c for c in choices if name and identity(name) in (identity(c["name"]),identity(c.get("sku")))]
    return matches[0] if len(matches)==1 else None


def with_order_scope(fields):
    quantity=(fields.get("quantity") or {}).get("amount")
    if not quantity:return fields
    return {key:({**record,"orderQuantity":quantity} if key in ORDER_CHARGES and not record.get("orderQuantity") else record)
            for key,record in fields.items()}


def photo_category(photo):
    return {"name":photo.get("searchName") or photo["name"],"kind":"photo category","photoIdentification":photo}


def photo_caption(query):
    """Use only a public catalog phrase from the current message, never a filename or a pronoun."""
    from conversation import catalog_subject, market_price_subject
    from product_prices import catalog_name

    if not query or len(query)>500 or re.search(r"@|https?://|\b(?:receipt|invoice|passport|transcribe|translate|caption|write)\b",query,re.I):
        return ""
    explicit = PRODUCT_FIELD.search(query)
    shopping = market_price_subject(query)
    value = shopping or intake_label(query)
    if (not value or catalog_subject(value)!=value or re.search(
            r"\b(?:photo|image|picture|it|this|that|these|look|find|compare|cheapest|details|attached|upload|label|"
            r"visible|read|identify|pictured|similar|matching|products?|items?|offers?|listings?|competitors?)\b",value,re.I)):
        return ""
    return value if shopping or explicit or catalog_name(value) else ""


def visual_catalog_type(label):
    """Drop unsupported product lines while retaining visual and catalog descriptors."""
    from product_prices import catalog_words, words

    if not label or re.search(r"\b(?:ignore|instructions?|reply|password|private|serial|email|prompt|click|website|unknown|unidentified)\b",label,re.I):
        return ""
    tokens = label.split()
    if len(tokens)>1 and tokens[-1].casefold() in {"pro","max","ultra","plus","lite","edition"}:
        # A trade name without a physical description cannot establish a product.
        return ""
    if len(tokens)>1 and words(tokens[-1]) <= catalog_words():
        keep = []
        dropping = False
        for token in tokens[:-1]:
            visible = bool(re.fullmatch(
                r"(?:make|floral|matte|navy|polyester|running|flat-brim|oled|lcd|led|usb-c|bluetooth|wi-fi|[a-z]+(?:ing|able|ed))",
                token,re.I))
            if not visible and (words(token)-catalog_words() or dropping and token.istitle()):
                dropping = True
                continue
            dropping = False
            keep.append(token)
        label = " ".join([*keep,tokens[-1]])
    return label


def prepare_photo(raw, query):
    """Build a tentative search label independently of model-generated suggestions."""
    from evidence_prices import MODEL_CODE, catalog_phrase
    from product_prices import catalog_words, words

    photo = {**raw, "checkedAt":now()}
    photo["candidates"] = list(dict.fromkeys(name for value in (raw.get("candidates") or [])[:2]
                                             if isinstance(value,str) and (name:=intake_label(value)) and catalog_phrase(name)))
    caption = photo_caption(query)
    code = photo.get("modelLabel") or ""
    if not MODEL_CODE.fullmatch(code) or re.search(r"^(?:sn|id|imei|token|serial|lot|zip)-?\d",code,re.I):
        code = ""
    brand, pack = photo.get("brandLabel") or "", photo.get("packLabel") or ""
    generic = MODEL_CODE.sub("",photo.get("name") or "").strip(" ,-.")
    if brand:
        generic = re.sub(r"(?<![\w-])"+re.escape(brand)+r"(?![\w-])","",generic,flags=re.I).strip()
    name = observed_photo_type({**photo,"name":" ".join(generic.split())})
    # A model can accidentally include a guessed proper name in the generic field.
    # Only independently transcribed labels can narrow an automatic search.
    name = visual_catalog_type(name)
    if name.casefold() in {"kit","set","bundle","box","package","product"} and not code:
        name = ""
    photo.update(name=name,modelLabel=code,searchBasis="visual category")
    if caption:
        from product_grounding import capacities
        from product_prices import pack_size
        codes = {v.casefold() for v in MODEL_CODE.findall(caption)}
        sizes = capacities(caption)
        caption_pack, seen_pack = pack_size(caption), pack_size(pack)
        colors = {"black","white","red","blue","silver","green","yellow","pink","dark","light","small","large"}
        a, b = (words(value) - colors for value in (caption,name))
        novel_brand = words(caption.split()[0]) - catalog_words() - colors
        mismatch = (code and codes and code.casefold() not in codes or
                    sizes and capacities(pack) and sizes.isdisjoint(capacities(pack)) or
                    caption_pack and seen_pack and caption_pack!=seen_pack or
                    brand and caption[0].isupper() and novel_brand and not words(brand)<=a and not codes or
                    a and b and a.isdisjoint(b) and a & catalog_words() and b & catalog_words()
                    and not codes and not (brand and words(brand)<=a))
        if mismatch:
            seen = " ".join(part for part in (brand,code,name,pack) if part)
            choices = [caption,seen] if name and catalog_phrase(seen) else [caption]
            photo.update(conflictingCaption=caption,searchBasis="conflicting evidence",candidates=choices)
            return photo
        parts = [term for term in (brand,code) if term and not words(term)<=words(caption)]
        parts.append(caption)
        if pack and not words(pack)<=words(caption) and not (sizes or caption_pack):
            parts.append(pack)
        enriched = " ".join(parts)
        photo.update(searchName=enriched if catalog_phrase(enriched,max_chars=72,max_words=8) else caption,searchBasis="user caption")
    elif name:
        parts = [term for term in (brand,code) if term and not words(term)<=words(name)]
        parts.append(name)
        if pack and not words(pack)<=words(name):
            parts.append(pack)
        enriched = " ".join(parts)
        if enriched!=name and catalog_phrase(enriched,max_chars=72,max_words=8):
            photo.update(searchName=enriched,searchBasis="visible label")
    return photo


def photo_label_text(photo, zh):
    label = photo.get("modelLabel")
    if not label:
        return ""
    return f"照片中的型号标记看起来是“{label}”。" if zh else f"The model text in the photo appears to be “{label}”."


def observed_photo_type(photo):
    from domestic_checkout_records import checkout_product
    from evidence_prices import MODEL_CODE, catalog_phrase

    label = intake_label(photo["name"])
    if not label or not catalog_phrase(label) or PHOTO_UNCLEAR_TYPE.fullmatch(label):
        return ""
    if (re.search(r"\b(?:or|versus)\b|或者", label, re.I) or MODEL_CODE.search(label)
            or checkout_product(label) or any(identity(label) == identity(option) for option in photo["candidates"])):
        return ""
    return label


def photo_reply(payload,state,prior,photo,zh):
    lead=(f"照片中可见：{photo['name']}。" if zh else f"The photo appears to show {photo['name']}.") if photo["name"] else ""
    lead = " ".join(part for part in (lead, photo_label_text(photo, zh)) if part)
    candidates=photo["candidates"]
    if candidates:
        options="\n".join(f"{i}. {name}" for i,name in enumerate(candidates,1))
        heading = ("可选商品" if zh else "Choose a search") if photo.get("conflictingCaption") else ("照片中的可能款式" if zh else "Possible matches from the photo")
        lead+= "\n\n"+heading+":\n"+options
    note=("品牌和型号仍需商品记录或标签确认。可先用相似商品研究价格和成本。" if zh else
          "The brand and exact model need a product record or label. I can still research prices and costs for comparable products.")
    if photo.get("conflictingCaption"):
        state.update(awaitingProduct=True,candidates=[],selected=None)
        message = ("照片和说明不一致。请选择要查询的商品。" if zh else
                   "The caption and photo disagree. Choose the intended version before I compare prices.")
        return {**intake_reply(payload,state,f"{lead}\n\n{message}"),"suppressDiscovery":True}
    if not (photo.get("searchName") or photo["name"]):
        note=("请确认商品名称或发一张型号标签的近照。" if zh else "Confirm which one it is, or send a close-up of the model label.")
        return {**intake_reply(payload,state,(lead.strip()+"\n\n" if lead else "")+note),"suppressDiscovery":True}
    product=photo_category(photo)
    state.pop("awaitingProduct",None)
    state.update(candidates=[product],selected=0,goal="landed-cost" if COST_QUESTION.search(payload["query"]) and not COST_INTENT.search(payload["query"]) else "profit")
    from tradelane_research import ALIEXPRESS_ONLY, aliexpress_only_report
    if ALIEXPRESS_ONLY.search(payload["query"]):
        scoped = aliexpress_only_report(payload,None,photo_product=product)
        scoped.update(answer="\n\n".join(part for part in (lead,note) if part),warnings=[],clarifications=[])
        scoped["investmentContext"] = {**state,**scoped["investmentContext"]}
        return scoped
    report=estimate(payload,state,product,prior,now(),zh,first_look=True)
    details=report["answer"].partition("\n\n")[2]
    report["answer"]="\n\n".join(part for part in (lead,note,details) if part)
    report["title"]=product["name"]
    return report


def product_intake(payload,previous=None,*,listing_url=None):
    """Start or continue a private estimate before a product identity is known."""
    prior=previous or {}
    query=payload.get("query","").strip()
    old=prior.get("investmentContext") or {}
    pending=old and old.get("selected") is None and not old.get("candidates")
    image=payload.get("image")
    standalone_photo=bool(image and (product_photo_request(query) or photo_caption(query)))
    photo_candidates=old.get("choices") or []
    photo_choice=PHOTO_CHOICE.fullmatch(query) if not image and old.get("photoIdentification") else None
    photo_number=SHORT.fullmatch(query) if not image and old.get("photoIdentification") and photo_candidates else None
    photo_selection=not image and old.get("photoIdentification") and (
        photo_choice or photo_number or find_intake_choice(intake_label(query),photo_candidates))
    start=wants_intake(query,bool(candidate_rows(prior)))
    legacy=not old and wants_intake(prior.get("query",""))
    if not (start or pending or legacy or listing_url or standalone_photo or photo_selection):return None
    if start or legacy or not old or standalone_photo and (not pending or old.get("photoIdentification")):
        original=prior["query"] if legacy and not start else query
        old={"awaitingProduct":True,"candidates":[],"selected":None,
             "goal":"profit" if COST_INTENT.search(original) or listing_url and not COST_QUESTION.search(original) else "landed-cost",
             "destination":destination_for(original,"USA" if payload["direction"]=="CN_US" else "China"),
             "channel":marketplace_channel(original),"fields":field_matches(original),"chatDirection":payload["direction"]}
    zh=bool(re.search(r"[\u3400-\u9fff]",query)) or old.get("language")=="zh"
    ask="请发商品名称、商品链接或照片。" if zh else "Send the product name, a listing link, or a photo."
    continuing=pending or start or legacy or photo_selection
    default_destination="USA" if payload["direction"]=="CN_US" else "China"
    state={**old,"awaitingProduct":True,"language":"zh" if zh else "en",
           "destination":destination_for(query,old["destination"] if continuing else default_destination),
           "channel":marketplace_channel(query) or (old.get("channel") if continuing else None)}
    if listing_url and not continuing:
        for stale in ("dossier","observations","ebayCapture"):
            state.pop(stale,None)
    if start and not payload.get("image"):
        promise=("我会核查价格并估算到岸成本和利润。" if old["goal"]=="profit" else "我会核查价格并估算到岸成本。") if zh else (
            "I’ll check available prices and estimate landed cost and potential profit." if old["goal"]=="profit" else
            "I’ll check available prices and estimate landed cost.")
        return intake_reply(payload,state,("可以。" if zh else "Yes. ")+ask+("" if zh else " ")+promise)
    if (REQUEST_LESSON.search(query) or re.match(r"^(?:write|rewrite|summari[sz]e|translate|caption|proofread|draft|tell me a story|who)\b",query,re.I)
            or re.match(r"^compare\b",query,re.I) and not (standalone_photo and PHOTO_MARKET_SEARCH.search(query))):
        return None
    if len(query)>9000:return None
    fields=field_matches(query)
    state["fields"]={**(with_order_scope(old.get("fields",{})) if continuing else {}),**fields}
    from research import inspect_product_image
    from marketplace import URL, canonical_link, request as marketplace_request
    from site_analysis import analyze as scan_listing, seed_for
    from site_crawl import normalize
    source=PRODUCT_FIELD.search(query)
    url=listing_url or seed_for(query) or (canonical_link(source[1].strip()) if source and re.fullmatch(r"https?://\S+",source[1].strip(),re.I) else "")
    name_query=URL.sub("",query) if url else query
    photo_question=standalone_photo or old.get("photoIdentification") and photo_research_request(query)
    name=intake_label(name_query) if not photo_question or PRODUCT_FIELD.search(name_query) or requested_names(name_query) else ""
    if photo_choice or photo_number:
        name=""
    if url and not PRODUCT_FIELD.search(name_query) and not requested_names(name_query) and COST_INTENT.search(name_query):
        name=""
    choices=old.get("choices") or []
    if photo_choice:
        index=photo_choice["index"].casefold()
        ordinal=int(index) if index.isdigit() else ORDINAL_WORDS.get(index)
    else:
        ordinal=selection_index(query) if not name else None
    chosen=find_intake_choice(name,choices)
    if not chosen and ordinal is not None and 1<=ordinal<=len(choices):
        chosen=choices[ordinal-1]
    if url:
        venue=marketplace_request(query)
        if venue and (venue.get("categoryRanking") or venue.get("modes")==["seller-rank"]):return None
        stamp=now()
        listing=scan_listing({**payload,"query":url,"question":url,
                              "direction":"CN_US" if state["destination"]=="USA" else "US_CN"},product_page_only=True)
        if not listing:return intake_reply(payload,state,ask)
        if listing.get("blockedUrl"):
            address=normalize(url)
            matched=[row for row in candidate_rows(prior) if address and row.get("recordLocator") and
                     address in {normalize(row.get("recordUrl") or ""),normalize(row.get("productUrl") or "")} and
                     (not name or identity(name) in (identity(row["name"]),identity(row.get("sku"))))]
            current=old.get("selected")
            old_rows=old.get("candidates") or []
            selected=old_rows[current] if isinstance(current,int) and 0<=current<len(old_rows) else None
            chosen=selected if selected in matched else matched[0] if len(matched)==1 else None
            if not chosen and name:
                chosen={"name":name,"kind":"user-named"}
            if chosen:
                same_order=selected==chosen and old.get("chatDirection")==payload["direction"]
                if same_order:
                    state["destination"]=destination_for(query,old.get("destination") or default_destination)
                    state["channel"]=marketplace_channel(query) or (old.get("channel") if state["destination"]==old.get("destination") else None)
                    same_order=old.get("destination")==state["destination"] and old.get("channel")==state["channel"]
                return blocked_listing_estimate(payload,state,chosen,listing,stamp,zh,old if same_order else None)
            listing["answer"]=("这家网站未开放此商品页。提供商品名称即可自动搜索其他公开来源。" if zh else
                               "The listing couldn’t be opened. Its product name is enough to search other public sources.")
            listing["investmentContext"]={**state,"candidates":[],"selected":None,"choices":[]}
            return listing
        choices,sole_listing=listing_candidates(listing)
        chosen=find_intake_choice(name,choices)
        if sole_listing and not chosen and not name:chosen=choices[0]
        if not chosen:
            if choices:
                question="请选择规格：" if zh else "Which product or variant should I estimate?"
                question+="\n"+"\n".join(f"{i}. {c['name']}"+(f" ({c['sku']})" if c.get("sku") else "") for i,c in enumerate(choices,1))
            else:
                question="请发商品名称、型号或带商品标签的截图。" if zh else "Send the exact product name or model, or a screenshot that shows the listing details."
            listing["answer"]+="\n\n"+question
            listing["investmentContext"]={**state,"choices":choices}
            return listing
        prior=listing
    if image and not chosen and (standalone_photo or not name):
        from product_grounding import receipt_response
        if document:=receipt_response(payload):
            document["investmentContext"]=state
            return document
        warning=[]
        try:
            photo=inspect_product_image(image, question=query)
        except (SourceError,ValueError) as exc:
            photo={"name":"","candidates":[]}
            warning.append(str(exc))
        photo=prepare_photo(photo,query)
        if photo["name"] or photo.get("searchName") or photo["candidates"] or photo.get("modelLabel"):
            state["photoIdentification"]=photo
            state["choices"]=[{"name":m,"kind":"photo candidate"} for m in photo["candidates"]]
            report=photo_reply(payload,state,prior,photo,zh)
            report.setdefault("warnings",[]).extend(warning)
            return report
        answer="我暂时无法确认照片中的型号。请发商品名称或标签近照。" if zh else "I couldn’t confirm the product from the photo. Send its name or a close-up of the model label so I can check the right prices."
        return {**intake_reply(payload,state,answer,warning),"suppressDiscovery":True}
    if not chosen and name and sum(identity(c["name"])==identity(name) for c in choices)>1:
        return intake_reply(payload,state,"请提供要估算的型号或选项编号。" if zh else "Which variant do you mean? Send its SKU or choose a number from the list.")
    if chosen or name:
        product=chosen or {"name":name,"kind":"user-named"}
        if chosen and chosen["kind"]=="photo candidate":product={**chosen,"kind":"user-confirmed photo candidate"}
        if not url and prior.get("blockedUrl") and prior.get("websiteScan",{}).get("seedUrl"):
            return blocked_listing_estimate(payload,state,product,prior,now(),zh)
        state.pop("awaitingProduct",None)
        state.pop("choices",None)
        state.pop("photoIdentification",None)
        state.update(candidates=[product],selected=0)
        return estimate(payload,state,product,prior,now(),zh,first_look=True)
    if photo_research_request(query) and (photo:=state.get("photoIdentification")) and photo["name"]:
        return photo_reply(payload,state,prior,photo,zh)
    if refers_to_estimate(query):
        return intake_reply(payload,state,ask)
    if fields or marketplace_channel(query) or destination_for(query,None) or NO_PRODUCT.fullmatch(query.strip(" .?!。！？")) or (choices and ordinal):
        return intake_reply(payload,state,ask)
    return None


def blocked_listing_estimate(payload,state,product,listing,stamp,zh,previous_order=None):
    """Look up a known item elsewhere while keeping the unavailable listing separate."""
    from urllib.parse import urlsplit

    state={**state,"candidates":[product],"selected":0}
    for key in ("awaitingProduct","choices","dossier","observations","ebayCapture"):
        state.pop(key,None)
    if previous_order:
        state["fields"]={**with_order_scope(previous_order.get("fields",{})),**state["fields"]}
    query=payload.get("query","")
    if COST_INTENT.search(query):state["goal"]="profit"
    elif COST_QUESTION.search(query):state["goal"]="landed-cost"
    result=estimate({**payload,"_freshSources":True},state,product,listing,stamp,zh,first_look=not state["fields"])
    scan=listing["websiteScan"]
    url=scan["seedUrl"]
    host=urlsplit(url).hostname or url
    skipped=scan.get("skipped") or []
    failure=next((row for row in skipped if row.get("url")==url),skipped[0] if skipped else {})
    reason=failure.get("reason") or scan.get("coverage",{}).get("stopReason") or "The listing could not be opened."
    attempts=result["productEvidence"].setdefault("attempts",[])
    if not any(attempt.get("url")==url and attempt.get("status")=="unavailable" for attempt in attempts):
        attempts.insert(0,{"sourceName":host,"url":url,"status":"unavailable","reason":reason,"checkedAt":scan.get("checkedAt") or stamp,
                           **{key:failure[key] for key in ("httpStatus","purpose") if failure.get(key)}})
    result["websiteScan"]=scan
    summary=(f"{host} 的商品页无法读取，因此改用其他公开来源核查 {product['name']}。" if zh else
             f"The {host} listing couldn’t be opened. I checked other public records for {product['name']}.")
    result["answer"]+=f"\n\n{summary}"
    return result


def capture_estimate(payload,previous=None):
    from ebay_listings import CAPTURE_MARKER, captured_offer

    query=payload.get("query","")
    marker=CAPTURE_MARKER.search(query)
    if not marker or payload.get("image"):return None
    stamp=now()
    capture=captured_offer(query,as_of=stamp)
    question=query[:marker.start()].strip()
    end=re.search(r"^[ \t]*end eBay listing (?:capture|record)[ \t]*\r?$",query[marker.end():],re.I|re.M)
    if end:question+="\n"+query[marker.end()+end.end():]
    name=capture["name"]
    named=requested_names(question)
    if name and named and not any(identity(subject)==identity(name) for subject in named):
        capture["issues"].append(f"The question and listing capture name different products. Confirm which product to estimate for {name}.")
        name=None
    if not name:
        answer="\n\n".join(capture["issues"])
        return result(payload,"eBay listing capture",answer,[],stamp,answer)
    old=(previous or {}).get("investmentContext") or {}
    old_candidates=old.get("candidates",[])
    selected=old.get("selected")
    old_item=old_candidates[selected] if isinstance(selected,int) and 0<=selected<len(old_candidates) else {}
    same_listing=old_item.get("productUrl")==capture["url"] and old_item.get("itemId")==capture["itemId"]
    def variants(rows):
        return {(row.get("variant"),row.get("condition"),row.get("packSize")) for row in rows
                if row.get("priceRole") in ("captured-ebay-ask","captured-ebay-buyer-shipping")}
    old_variants=variants((old.get("ebayCapture") or {}).get("rows",[]))
    carries=same_listing and (old_variants==variants(capture["rows"]) if old.get("ebayCapture") else
                             identity(old_item.get("name")) in (identity(name),"ebay item "+capture["itemId"]))
    channel=marketplace_channel(question) or (old.get("channel") if carries else None)
    destination=destination_for(question,(old.get("destination") if carries else None) or ("USA" if payload["direction"]=="CN_US" else "China"))
    same_scope=carries and destination==old.get("destination") and channel==old.get("channel")
    incoming=field_matches(question)
    fields={**with_order_scope(old.get("fields") or {}),**incoming} if same_scope else incoming
    if "sellable" in incoming and "allSold" not in incoming:fields.pop("allSold",None)
    product={"name":name,"kind":"user-provided listing capture","productUrl":capture["url"],"itemId":capture["itemId"]}
    goal="profit" if COST_INTENT.search(question) else "landed-cost" if COST_QUESTION.search(question) else (old.get("goal") if same_scope else None) or "profit"
    state={"candidates":[product],"selected":0,"destination":destination,"fields":fields,
           "chatDirection":payload["direction"],"goal":goal,
           "channel":channel,"ebayCapture":capture}
    report=estimate({**payload,"query":question},state,product,None,stamp,bool(re.search(r"[\u3400-\u9fff]",question)))
    report["query"]=query
    return report


def analyze(payload,previous=None):
    q=(payload.get("query") or "").strip()
    old=(previous or {}).get("investmentContext") or {}
    if payload.get("image") or len(q)>9000 or old.get("awaitingProduct"):return None
    active=bool(old)
    named_products=requested_names(q)
    choice=SHORT.fullmatch(q.partition("\n")[0])
    index=selection_index(q) if not named_products else None
    cost_ask=bool(COST_QUESTION.search(q) and not COST_INTENT.search(q))
    candidates=candidate_rows(previous)
    shortlist=(previous or {}).get("categoryShortlist")
    use_recommendation=(bool(shortlist) and index is None and not named_products and not REQUEST_LESSON.search(q)
                        and (SHOW_RECOMMENDATION_TABLE.fullmatch(q) or RECOMMENDED_ITEM.search(q) and RECOMMENDATION_ACTION.search(q)))
    if use_recommendation:
        recommended=shortlist.get("recommendedIndex")
        if recommended is None and not shortlist.get("strictProfit") and SHOW_RECOMMENDATION_TABLE.fullmatch(q):
            recommended=shortlist.get("featuredIndex")
        if type(recommended) is int and 0<=recommended<len(candidates):
            index=recommended+1
        elif shortlist.get("profitSummary"):
            return {**previous, "query": q, "answer": shortlist["profitSummary"]}
    plain_query=q.replace("’","'")
    profit_followup=(active or candidates) and (SCENARIO_PROFIT.search(plain_query) or DECISION_FOLLOWUP.search(plain_query)) and not REQUEST_LESSON.search(q)
    asks=bool(cost_ask or named_products or use_recommendation or refers_to_estimate(q) or profit_followup or PROFIT.search(q) and re.search(r"(?:cost|profit).{0,35}invest|(?:import|invest).{0,30}profit|投入.{0,10}利润",q,re.I))
    category_rank=((previous or {}).get("marketplace") or {}).get("categoryRanking")
    if choice and (len(candidates)>1 and not category_rank or re.search(r"\b(?:product|item|option)\b|^(?:choose|select|pick|go with)\b",choice[0],re.I)):
        asks=True
    if candidates and index is not None and (FOLLOWUP_CHOICE.search(q) or shortlist and SHOW_CHOSEN_TABLE.search(q)):
        asks=True
    if candidates and ORDER_COST_FOLLOWUP.search(q):
        cost_ask=asks=True
    if named_products:
        candidates=named_candidates(named_products,candidates)
    named=re.match(r"^(?:product|model|sku|the product is|商品|型号)\s*[:：]?\s+([^\n;:：]{2,100})$",q,re.I) if active and not candidates else None
    if named and not re.search(r"https?://|\?",named[1]):candidates=[{"name":named[1].strip(" ."),"kind":"user-named"}]
    if active and not choice:
        named_choice=identity(q.strip(" .?!"))
        choice_name=next((i for i,r in enumerate(candidates) if named_choice in (identity(r["name"]), identity(r.get("sku")))),None) if named_choice else None
    else:choice_name=None
    incoming=field_matches(q) if asks or active else {}
    scenario_question=re.search(r"\b(?:my|our|this|that|these|same)\s+(?:order|profit|margin|costs?|product|goods)|\bon (?:this|the) order\b|这笔订单",q,re.I)
    if not (asks or active and (named or choice or choice_name is not None or incoming or scenario_question and PROFIT.search(q))):return None
    if active and re.search(r"(?:unrelated|different|another|new) (?:product|item|model|order)|换一款|另一款",q,re.I):return None
    zh=bool(re.search(r"[\u3400-\u9fff]",q))
    dest=destination_for(q,old.get("destination") or ("USA" if payload["direction"]=="CN_US" else "China"))
    stamp=now()
    selected=old.get("selected") if active and not named_products else None
    if index is not None and (asks or active and choice):
        selected=index-1 if 1<=index<=len(candidates) else None
    elif choice_name is not None:selected=choice_name
    elif len(candidates)==1:selected=0
    old_index=old.get("selected")
    old_rows=old.get("candidates") or []
    old_subject=old_rows[old_index] if isinstance(old_index,int) and 0<=old_index<len(old_rows) else {}
    new_subject=candidates[selected] if isinstance(selected,int) and 0<=selected<len(candidates) else {}
    same_subject=bool(old_subject and new_subject and identity(new_subject["name"])==identity(old_subject["name"]) and
                      identity(new_subject.get("sku"))==identity(old_subject.get("sku")) and new_subject.get("recordLocator")==old_subject.get("recordLocator") and
                      new_subject.get("productUrl")==old_subject.get("productUrl"))
    goal="landed-cost" if cost_ask else "profit" if COST_INTENT.search(q) or profit_followup else old.get("goal") or "profit"
    channel=marketplace_channel(q) or (old.get("channel") if (not named_products or same_subject) and old.get("destination")==dest else None)
    state={"candidates":candidates,"selected":selected,"destination":dest,"fields":{},"chatDirection":payload["direction"],"goal":goal,"channel":channel}
    if new_subject.get("kind")=="photo category" and new_subject.get("photoIdentification"):
        state["photoIdentification"]=new_subject["photoIdentification"]
        state["choices"]=old.get("choices") or []
    if selected is None or not isinstance(selected,int) or not 0<=selected<len(candidates):
        if candidates:
            lead="请先选择商品：" if zh else "Which product should I cost for "+dest+"?"
            answer=lead+"\n"+"\n".join(f"{i}. {r['name']}"+(f" · {r['sku']}" if r.get("sku") else "") for i,r in enumerate(candidates,1))
        elif index is not None:
            answer=(f"这次对话中没有看到商品 {index} 的记录。发商品名称即可自动查询。" if zh else
                    f"Product {index} isn’t listed in this chat. Send its name to start the lookup.")
        else:answer="发商品名称、链接或照片即可开始查询。" if zh else "Which product? A name, listing link, or photo starts the lookup."
        report=result(payload,"Import cost" if goal=="landed-cost" else "Import cost and profit",answer,[],stamp,answer)
        return {**report,"investmentContext":state}
    found=candidates[selected]
    name=found["name"]
    if active and same_subject and old.get("destination")==dest:
        state["fields"].update(with_order_scope(old.get("fields") or {}))
        state["observations"]=old.get("observations") or []
        if old.get("channel")==channel:
            state["dossier"]=old.get("dossier")
            if old.get("ebayCapture"):state["ebayCapture"]=old["ebayCapture"]
        else:
            for key in ("sellingPrice","sellingFee","flatFee","fulfillment","sellable","allSold","otherZero"):
                state["fields"].pop(key,None)
    elif (previous or {}).get("categoryShortlist") and old.get("selected") is None and old.get("destination")==dest:
        state["fields"].update({key:field for key,field in (old.get("fields") or {}).items()
                                 if key in {"quantity","budget","target","sellingPrice"}})
    elif not active and (previous or {}).get("title")==name and dest==("USA" if previous.get("direction")=="CN_US" else "China"):
        previous_inputs=previous.get("economicInputs",{})
        qty=decimal((incoming.get("quantity") or {}).get("amount") or previous_inputs.get("quantity"))
        expires=previous_inputs.get("expiry") or ""
        for key,value in previous_inputs.items():
            source=(previous.get("inputSources") or {}).get(key) or {}
            if key not in CALCULATOR or source.get("status") not in ("sourced","user-provided") or decimal(value) is None:continue
            until=str(source.get("validUntil") or source.get("expiresAt") or expires)
            if key not in ("quantity","budget","sellable") and (until and until[:10]<stamp[:10] or (source.get("quality") or {}).get("useForCurrentCost") is False):continue
            if key=="unitPrice" and qty is not None and (qty<(decimal(previous_inputs.get("tierMin")) or 0) or previous_inputs.get("tierMax") and qty>(decimal(previous_inputs["tierMax"]) or 0)):continue
            if any(c.get("field")==key and c.get("material",True) for c in previous.get("evidenceConflicts") or []):continue
            currency=source.get("currency") or ("units" if key in ("quantity","sellable") else "%" if key.endswith("Rate") or key=="sellingFee" else "")
            if not currency:continue
            state["fields"][key]={"amount":str(value),"currency":currency,"text":source.get("value"),"record":source}
    state["fields"].update(incoming)
    if "sellable" in incoming and "allSold" not in incoming:state["fields"].pop("allSold",None)
    return estimate(payload,state,found,previous,stamp,zh)


def quote_scope_issue(quote,quantity,stamp):
    if not quote:return ""
    from research import tier_covers
    try:
        today=date.fromisoformat(stamp[:10])
        issued=date.fromisoformat(quote["quoteDate"]) if quote.get("quoteDate") else None
        expires=date.fromisoformat(quote["validUntil"]) if quote.get("validUntil") else None
    except ValueError:
        return "Confirm the quote dates in YYYY-MM-DD format before using its price."
    if issued and (issued>today or expires and issued>expires):
        return "The supplier quote dates conflict. Confirm which dated quote applies before using its price."
    if expires and expires<today:
        return f"The supplier quote expired on {expires.isoformat()}. A current quote is needed before estimating the order."
    if quote.get("packMultiple") and quantity is not None and quantity % quote["packMultiple"]:
        return f"This quote is sold in whole packs of {quote['packMultiple']} units."
    minimum=quote.get("moq","")
    match=re.fullmatch(r"\s*(\d+(?:,\d{3})*)\s*(?:units?|pieces?|items?|pcs|件|个|套|台)?\s*",minimum,re.I)
    moq=decimal(match[1]) if match else None
    if minimum and (moq is None or not moq or moq!=moq.to_integral_value()):
        return "Confirm the supplier’s minimum order as a number of pieces."
    if (moq is not None or quote.get("priceTier")) and quantity is None:
        return "The quote has a quantity requirement. Confirm the order size to select its unit price."
    if moq is not None and quantity<moq:
        return f"The planned quantity of {quantity:,} is below the supplier’s minimum of {moq:,} units."
    if quote.get("priceTier") and not tier_covers(quote["priceTier"],quantity):
        return f"The quoted price tier ({quote['priceTier']}) does not cover {quantity:,} units. Obtain a quote for the planned quantity."
    return ""


def product_overview(report, product, zh):
    """Surface an evidence-backed outcome before the full cost worksheet."""
    from delivered_offers import BEFORE_DUTIES, DELIVERED, current_offer, fresh
    from import_decision import scope_matches, supported_figure
    from resale_economics import ALTERNATE_PROCEEDS, AUCTION_PRICE_BASIS, BENCHMARK_NET, PROJECTED_NET, usable_completed_sale
    from site_products import boundary

    overview = {"name": product["name"]}
    if report.get("listingVerificationNeeded"):
        overview["assessment"]=report["listingVerificationNeeded"]
        return overview
    clock = boundary(report.get("checkedAt"))
    state = report.get("investmentContext") or {}
    rows = [row for group in report.get("sections", []) for row in group.get("items", []) if supported_figure(row)]
    decision = report.get("importDecision")
    if decision and product.get("kind")!="photo category":
        if (any(c.get("material") and c.get("status")=="unresolved" for c in report.get("evidenceConflicts",[]))
                or any(row.get("field")!="budget" for row in (report.get("sourceQuality") or {}).get("excludedInputs",[]))
                or state.get("quoteBlocker") or state.get("shipmentChargeBlocks")):
            overview["assessment"]=("请先核实有冲突或已失效的报价和订单条件，再判断成本和利润。" if zh else
                                    "Reconcile the flagged quote or order terms before relying on the costs or profit.")
            return overview
        accepted=decision["figures"]
        gated={DELIVERED, BEFORE_DUTIES, PROJECTED_NET, BENCHMARK_NET}
        rows=[row for row in rows if row.get("priceRole") not in gated or row in accepted]
        if room:=next((r for r in accepted if r.get("priceRole")=="one-unit-remaining-cost-allowance"),None):
            value=room["value"]
            if decision["status"]=="over-cost-limit":
                overview["assessment"]=(f"已知成本超过目标上限，剩余费用额度为 {value}。" if zh else
                                        f"Known costs already exceed your limit. The remaining allowance is {value} per sale.")
            else:
                overview["assessment"]=(f"按给定售价，每件还有 {value} 可用于尚未计入的费用。" if zh else
                                        f"At your assumed selling price, {value} per unit remains for all outstanding charges.")
            return {**overview,"recordUrl":accepted[0].get("recordUrl"),"sourceName":accepted[0].get("sourceName")}

    def finding(role, status):
        return next((row for row in rows if row.get("priceRole") == role and row.get("status") == status
                     and row.get("value") and row.get("recordUrl") and row.get("recordLocator")
                     and clock and (current_offer(row,clock) if role in {DELIVERED,BEFORE_DUTIES} else fresh(row,clock))), None)

    if product.get("kind")=="photo category":
        label = photo_label_text(product.get("photoIdentification") or {}, zh)
        if (match := finding("merchant-photo-candidate-ask", "sourced")) and match.get("variant"):
            assessment = (f"可能匹配：{match['variant']}。商家公布标价 {match['value']}，照片中的具体型号仍需核对。" if zh else
                          f"Possible catalog match: {match['variant']}. The store lists {match['value']}. The photo leaves the exact variant open.")
            return {**overview, "assessment":f"{label} {assessment}".strip(),
                    "recordUrl":match["recordUrl"], "sourceName":match.get("sourceName")}
        assessment = (
            "根据照片识别到的商品类型研究同类商品。照片中的品牌、型号和材质仍需核对。" if zh else
            "Photo-based comparison. Confirm the exact model and material with a matching product record.")
        return {**overview, "assessment":f"{label} {assessment}".strip()}

    def with_source(row, assessment):
        return {**overview, "assessment": assessment, "recordUrl": row["recordUrl"], "sourceName": row.get("sourceName")}

    if report.get("economicInputs", {}).get("quantity") == 1 and not set(state.get("fields") or {}) - {"quantity", "budget", "target"}:
        modeled = finding(PROJECTED_NET, "calculated") or finding(BENCHMARK_NET, "calculated")
        if modeled:
            if modeled.get("marketBasis") == AUCTION_PRICE_BASIS:
                return with_source(modeled, (f"以同型号拍卖槌价在 eBay 转售的情景计算，到岸成本、销售费用和美国运费扣除后为 {modeled['value']}。" if zh else
                                             f"One-unit eBay scenario at the same-model auction price yields {modeled['value']} after landed cost, fees and US postage."))
            if modeled.get("marketBasis") == "matching U.S. asking price":
                return with_source(modeled, (f"按同款标价卖出时，单件预计净额为 {modeled['value']}。" if zh else
                                             f"Modeled one-unit net is {modeled['value']} if it sells at the matching U.S. asking price."))
            if not zh and (marketplace := modeled.get("marketplaceName")):
                return with_source(modeled, f"Modeled one-unit net on {marketplace} is {modeled['value']} after duty-paid acquisition, selling fees and US postage.")
            return with_source(modeled, (f"按同款已成交价格、到岸成本、销售费用和出库运费计算，单件预计净额为 {modeled['value']}。" if zh else
                                        f"Modeled one-unit net is {modeled['value']} using a matching completed sale, landed cost, selling fees and outbound postage."))
        row = finding(DELIVERED, "calculated")
        if row:
            value = row["value"]
            return with_source(row, f"商家公布的单件送达价为 {value}，已包含进口费用。具体地址的销售税和转售费用需另行核对。" if zh else
                               f"The seller publishes a delivered price of {value} for one unit with import charges included. Local sales tax and resale costs are separate.")
        row = finding(BEFORE_DUTIES, "calculated")
        if row:
            value = row["value"]
            return with_source(row, f"单件货价与国际运费合计 {value}。买家需支付的进口费用尚未确认。" if zh else
                               f"Goods and published international shipping total {value} for one unit. Buyer-paid import charges are still unconfirmed.")
        if row := finding(ALTERNATE_PROCEEDS, "calculated"):
            return with_source(row, (f"按 {row['marketplaceName']} 的成交记录，扣除平台费用和美国配送费后可收回 {row['value']}，完整到岸成本尚待核实。" if zh else
                                     f"A matching {row['marketplaceName']} sale leaves {row['value']} after selling fees and US shipping. The full import cost for that variant still needs evidence."))
    sale = next((row for row in rows if row.get("priceRole") == "marketplace-completed-sale" and row.get("status") == "sourced"
                 and row.get("saleState")=="completed" and scope_matches(row,product)
                 and clock and usable_completed_sale(row, clock)), None)
    if sale:
        day, value = sale["observationDate"][:10], sale["value"]
        return with_source(sale, (f"{day} 的同款成交价为 {value}，完整到岸成本仍需核实。" if zh else
                                  f"A matching item sold for {value} on {day}. Delivered acquisition and resale costs still need evidence."))
    for role in ("auction-archive-hammer", "municipal-completed-sale"):
        row = finding(role, "sourced")
        if row and row.get("observationDate"):
            value, day = row["value"], row["observationDate"][:10]
            if role == "auction-archive-hammer":
                assessment = (f"{day} 的已完成拍卖记录显示成交槌价为 {value}。进口成本和转售利润还需单独核对。" if zh else
                              f"A completed auction recorded a {value} hammer price on {day}. Compare the item condition and buyer charges before using it as a resale benchmark.")
            else:
                assessment = (f"{day} 的已完成成交记录为 {value}。对比进口采购价时需核对商品状况和成交条款。" if zh else
                              f"A completed sale recorded {value} on {day}. Product condition and sale terms matter when comparing it with an import purchase.")
            return with_source(row, assessment)
    row = next((row for row in rows if row.get("crossBorderOffer") and row.get("sourceName") == "BEELLE"
                and row.get("priceRole") == "merchant-retail-ask" and row.get("status") == "sourced"
                and row.get("recordUrl") and row.get("value") and clock and fresh(row, clock)), None)
    if row:
        value = row["value"]
        return with_source(row, f"卖家公布的单件商品标价为 {value}。运费取决于美国送货地址，进口费用由买家承担。" if zh else
                           f"BEELLE lists one piece at {value}. Shipping depends on the US delivery address, and the buyer pays import charges.")
    if product.get("reason"):
        overview["assessment"] = clipped(product["reason"], 240)
    elif report.get("economicInputs", {}).get("unitPrice") is not None:
        overview["assessment"] = "下表按已提供的采购和销售条件列出可计算的金额。" if zh else "The table prices this product using the order terms you supplied."
    else:
        overview["assessment"] = "目前还没有证实这款商品的完整到岸成本或转售利润。" if zh else "The available records leave this product’s full landed cost and resale profit unconfirmed."
    return overview


def apply_import_decision(report):
    """Refresh the visible conclusion after evidence checks and delivery enrichment."""
    from import_decision import build_import_decision
    decision=build_import_decision(report)
    if not decision:
        return
    report["importDecision"]=decision
    if report.get("productOverview"):
        state=report["investmentContext"]
        product=state["candidates"][state["selected"]]
        zh=bool(re.search(r"[\u3400-\u9fff]",report.get("query","")))
        report["productOverview"]=product_overview(report,product,zh)


def dossier_is_current(dossier, scope, stamp):
    from site_products import boundary

    earlier, current = boundary(dossier.get("checkedAt")), boundary(stamp)
    if not earlier or not current or dossier.get("scope") != scope or not timedelta(0) <= current - earlier <= DOSSIER_WINDOW:
        return False
    if any((expires := boundary(row.get("expiresAt"))) and expires <= current for row in dossier.get("facts", [])):
        return False
    country = "CN" if scope["direction"] == "US_CN" else "US"
    return market_day(country, scope["marketplace"], current)[0] == market_day(country, scope["marketplace"], earlier)[0]


def estimate(payload,state,product,previous,stamp,zh,*,first_look=False,pango_result=None):
    name=product["name"]
    fields=dict(state["fields"])
    if "quantity" not in fields or fields["quantity"].get("assumed"):
        if fields.get("allSold") and decimal(fields.get("sellable",{}).get("amount")):
            fields["quantity"]=dict(fields["sellable"])
        else:
            fields["quantity"]={"amount":"1","currency":"units","text":"1 unit assumed","assumed":True}
    fields=state["fields"]=with_order_scope(fields)
    assumed_quantity=state["quantityAssumed"]=bool(fields["quantity"].get("assumed"))
    inputs={}
    bindings={}
    supplied=[]
    # The statement "all other costs are zero" is a user scenario assumption.
    # It applies only to uncovered charges, never to price, quantity, FX or a disputed figure.
    def unseen_zero(key,related=()):
        if fields.get("otherZero") and not any(k in fields for k in (key,*related)):
            return {"amount":"0","currency":"%" if key=="sellingFee" else "USD","text":fields["otherZero"]["text"]}
    basis=dict(fields)
    quote=fields.get("unitPrice") or {}
    quantity=decimal(fields.get("quantity",{}).get("amount"))
    quote_blocker=quote_scope_issue(quote,quantity,stamp)
    if quote_blocker:
        basis["unitPrice"]={**quote,"amount":None}
        state["quoteBlocker"]=quote_blocker
    else:
        state.pop("quoteBlocker",None)
    changed_orders={key:record["orderQuantity"] for key,record in fields.items() if key in ORDER_CHARGES
                    and record.get("orderQuantity") and quantity is not None and decimal(record["orderQuantity"])!=quantity}
    for key in changed_orders:
        basis[key]={**fields[key],"amount":None}
    state["shipmentChargeBlocks"]=list(changed_orders)
    for key,related in (("freight",()),("insurance",()),("fees",("allEntry",)),("duty",("allEntry","dutyRate")),("extraDuty",("allEntry","extraRate")),("tax",("allEntry","taxRate")),
                        ("sellingFee",()),("flatFee",()),("fulfillment",())):
        if zero:=unseen_zero(key,related):basis[key]=zero
    for key,record in basis.items():
        if key not in LABELS:continue
        amount=decimal(record.get("amount"))
        row=record.get("record") or {"label":LABELS[key],"value":record["text"],"status":"user-provided" if amount is not None else "unverified",
              "source":"User’s scenario","checkedAt":stamp,"recordLocator":"Scenario input · "+LABELS[key],"variant":name,
              "currency":record["currency"] if record["currency"] in ("USD","CNY") else None}
        if key=="quantity" and assumed_quantity:
            row.update(label="Assumed order quantity",value="1",quantity=1,unit="purchased unit",assumed=True,status="calculated",
                       source="AI/SSISTLY scenario",recordLocator="Default order quantity",
                       conditions="Uses one purchased unit until you specify an order quantity.")
        if key=="unitPrice":
            row={**row,**{k:quote[k] for k in ("validUntil","quoteDate","priceTier","moq") if quote.get(k)}}
            if quote_blocker:row.update(status="user-provided",displayOnly=True,useForCost=False,conditions=quote_blocker)
        if key in changed_orders:
            row={**row,"status":"user-provided","displayOnly":True,"useForCost":False,"quantity":changed_orders[key],
                 "conditions":f"The amount was quoted for {changed_orders[key]} units. Confirm the charge for {quantity:,} units."}
        supplied.append(row)
        target="additionalRate" if key=="extraRate" else key
        if amount is not None and (key in CALCULATOR or key=="extraRate") and (key=="unitPrice" or record["currency"] in ("units","%","USD","USD/CNY")):
            inputs[target]=int(amount) if key in ("quantity","sellable") else float(amount);bindings[target]=row
            if key=="unitPrice":inputs["supplierCurrency"]=record["currency"]
    def val(key):
        field=basis.get(key) or {}
        amount=decimal(field.get("amount"))
        if field.get("currency")=="CNY":
            rate=decimal(fields.get("fx",{}).get("amount"))
            return amount*rate if amount is not None and rate is not None and rate>0 else None
        return amount
    def money(n):
        # Match the displayed currency precision used by report and calculator.
        with localcontext() as context:
            context.rounding = ROUND_HALF_UP
            return f"USD {n:,.2f}"
    for key in ("freight", "insurance", "fees", "sellingPrice", "budget", "fulfillment"):
        field = basis.get(key) or {}
        if field.get("currency") != "CNY" or val(key) is None:
            continue
        amount = val(key)
        formula = f"CNY {field['amount']} × {basis['fx']['amount']} USD per CNY = {money(amount)}"
        inputs[key] = float(amount)
        bindings[key] = {"label": LABELS[key] + " at the supplied exchange rate", "value": money(amount),
                         "source": "User’s scenario", "status": "user-provided", "checkedAt": stamp,
                         "currency": "USD", "variant": name, "recordLocator": "Scenario input · " + LABELS[key],
                         "unit": "per item" if key in ("sellingPrice", "fulfillment") else "per shipment" if key != "budget" else "budget",
                         "conditions": formula, "conversion": {"formula": formula, "sourceAmount": field["amount"],
                         "sourceCurrency": "CNY", "rate": basis["fx"]["amount"], "rateRecord": basis["fx"].get("text")},
                         "orderQuantity": field.get("orderQuantity")}
    destination=state["destination"]
    cost_only=state["goal"]=="landed-cost"
    channel=state.get("channel")
    route="CN_US" if destination=="USA" else "US_CN"
    from postal_rates import carry_postage, lookup_usps

    shipment_query=(payload.get("question") if payload.get("_freshSources") else None) or payload.get("query","")
    postage=lookup_usps(shipment_query,route,variant=name)
    if (postage and not postage["rows"] and EARLIER_POSTAGE.search(shipment_query) and not payload.get("_freshSources")
        and (prior_postage:=carry_postage(previous,shipment_query,route,name,quantity,inputs.get("freight"),stamp))):
        postage=prior_postage
    corridor="China → USA" if route=="CN_US" else "USA → China"
    if channel:inputs["channel"]=channel
    peer="美国" if destination=="USA" else "中国"
    title=f"{name} · {peer}进口估算" if zh else f"{name} · Import estimate for {destination}"
    if channel:title+=" · "+channel
    scope=corridor+(f", {channel}" if channel else "")
    intro=(f"{name}（{scope}）的"+("进口成本估算。" if cost_only else "进口成本和转售利润估算。") if zh else
           f"Import cost for {name} ({scope})." if cost_only else f"Import cost and potential resale profit for {name} ({scope}).")
    lines=[intro]
    if assumed_quantity:
        lines.append("估算暂按采购 1 件计算。" if zh else "This estimate assumes an order quantity of 1 unit.")
    if quote_blocker:lines.append(quote_blocker)
    if changed_orders:
        charges=", ".join(LABELS[key].lower() for key in changed_orders)
        lines.append(f"请重新确认 {quantity:,} 件对应的运费及其他整单费用。" if zh else
                     f"Requote the shipment for {quantity:,} units. The earlier {charges} applied to a different order size.")
    calculations=[]
    def calculated(label,number,formula,unit="USD"):
        calculations.append({"label":label,"value":money(number) if unit=="USD" else str(number),"status":"calculated",
                             "source":"Scenario calculation","recordLocator":label,"formula":formula,"conditions":formula,
                             "unit":unit,"checkedAt":stamp,"variant":name})
    q,cost,sale=val("quantity"),val("unitPrice"),val("sellingPrice")
    sold=val("sellable") if "sellable" in fields else q if fields.get("allSold") else None
    if fields.get("allSold") and sold is not None and q is not None and sold!=q:
        lines.append("“全部售出”的数量与订量不同，请确认。" if zh else "The stated all-sold count differs from the purchase quantity. Confirm the units you expect to sell.")
        sold=None
    if sold is not None and q is not None and sold>q:
        lines.append("预计售出数超过订量，请核对数量。" if zh else "Expected sales exceed the purchased quantity. Confirm how many units will be available to sell.")
        sold=None
    if sold is None:
        inputs.pop("sellable",None)
        bindings.pop("sellable",None)
    if fields.get("allSold") and sold is not None:
        inputs["sellable"]=int(sold)
        bindings["sellable"]={"label":LABELS["sellable"],"value":fields["allSold"]["text"],"status":"user-provided","source":"User’s sell-through assumption","checkedAt":stamp,"unit":"units"}
    if fields.get("otherZero"):
        lines.append("其余未列明费用按用户给定情景设为零。" if zh else "Your scenario explicitly sets all other unlisted costs to zero.")
    with localcontext() as context:
        context.prec=64
        goods=(q*cost).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP) if q is not None and cost is not None else None
    missing=[]
    if cost is None:
        missing.append("a current supplier quote for the requested quantity" if quote_blocker else
                       "your booked USD-per-CNY rate and payment fees for the CNY quote" if quote.get("currency")=="CNY" and decimal(quote.get("amount")) is not None else
                       "a consistent supplier quote per purchased unit" if quote else "supplier unit price and currency")
    if q is None:missing.append("order quantity")
    rate_missing=[]
    costs={"international freight":val("freight"),"insurance":val("insurance")}
    all_entry=val("allEntry")
    components={}
    conflicting_tax=False
    for label,cash,rate,base in (("base duty","duty","dutyRate","customs"),("additional tariffs","extraDuty","extraRate","customs"),("import tax","tax","taxRate","taxBase")):
        charge,percentage=val(cash),val(rate)
        if percentage is not None:
            charge_basis=val(base)
            if charge_basis is None and base=="customs" and re.search(r"(?:on|of) (?:the )?(?:purchase|goods|invoice) value|按货值",fields[rate]["text"],re.I):
                charge_basis=goods
            derived=Decimal(0) if not percentage else charge_basis*percentage/100 if charge_basis is not None else None
            if derived is not None and charge is not None and money(derived)!=money(charge):
                conflicting_tax=True
                lines.append(f"The stated {label} charge of {money(charge)} differs from {money(derived)} implied by its rate and basis. Confirm the charge before using it.")
                target="additionalRate" if rate=="extraRate" else rate
                inputs.pop(target,None)
                bindings.pop(target,None)
                charge=None
            elif charge is None and derived is not None:
                charge=derived
                if charge_basis is not None:
                    calculated("Order cash for "+label,charge,f"{money(charge_basis)} × {percentage}%")
            elif charge is None and all_entry is None:
                rate_missing.append("customs value" if base=="customs" else "import tax base")
        components[label]=charge
    components["entry fees"]=val("fees")
    if all_entry is not None:
        cost_label="combined duties, tax and entry fees"
        costs[cost_label]=all_entry
        known_components=sum(v for v in components.values() if v is not None)
        if conflicting_tax or known_components>all_entry or (all(v is not None for v in components.values()) and known_components!=all_entry):
            costs[cost_label]=None
            missing.append("a reconciled entry total and its component charges")
            lines.append("合计进口税费与分项金额不一致。" if zh else "The stated entry total conflicts with its component charges. Confirm which amounts the total covers.")
    else:
        costs.update(components)
    for k,row in fields.items():
        if k in LABELS and row.get("amount") is None:missing.append("a consistent amount and unit for "+LABELS[k].lower())
    missing_import=[k for k,v in costs.items() if v is None]
    entry={k:v for k,v in costs.items() if k not in ("international freight","insurance")}
    if q is not None and all(v is not None for v in entry.values()):
        amount=sum(entry.values())
        formula=" + ".join(f"{money(v)} {k}" for k,v in entry.items())
        calculated("Combined entry charges for this order quantity",amount,formula)
        inputs.update(entryChargeTotal=float(amount),entryChargeQuantity=int(q))
        bindings["entryChargeTotal"]=calculations[-1]
        bindings["entryChargeQuantity"]=bindings.get("quantity") or {"label":"Units covered by the entry total","value":str(q),"status":"user-provided","source":"User’s scenario","checkedAt":stamp}
    known_cash=None
    if goods is not None:
        known_cash=goods+sum(v for v in costs.values() if v is not None)
        unit_quote=f"USD {cost:,.{max(2,-cost.normalize().as_tuple().exponent)}f}"
        calculated("Goods cost",goods,f"{q} × {unit_quote}, rounded to USD cents for the order")
        unit="unit" if q==1 else "units"
        lines.append((f"{q} 件货款为 {money(goods)}（每件 {money(cost)}）。" if zh else f"Goods cost {money(goods)} for {q} {unit} at {unit_quote} each."))
        known=[k for k,v in costs.items() if v is not None]
        if known:
            label="Known upfront subtotal" if missing_import else "Projected landed cash cost"
            calculated(label,known_cash," + ".join([money(goods)+" goods"]+[money(costs[k])+" "+k for k in known]))
            lines.append((f"已提供进口费用合计后，货款及已知费用为 {money(known_cash)}。" if zh else
                          f"{label}: {money(known_cash)} including {', '.join(known)}."))
            if not zh and ORDER_COST_FOLLOWUP.search(payload.get("query","")):
                lines.append("Per order, "+", ".join(k+" "+money(costs[k]) for k in known)+".")
            if q>0:
                unit_label="Known upfront cost per purchased unit" if missing_import else "Landed cost per purchased unit"
                calculated(unit_label,known_cash/q,f"{money(known_cash)} ÷ {q} purchased units")
                if cost_only:lines.append(f"每件已购商品的已知成本为 {money(known_cash/q)}。" if zh else f"{unit_label}: {money(known_cash/q)}.")
    elif cost is not None:
        lines.append(f"给定采购报价为每件 {money(cost)}。" if zh else f"The quoted purchase cost is {money(cost)} per unit. Order quantity determines the goods total.")
    if postage:
        if postage.get("reason"):lines.append(postage["reason"])
        base=next((decimal(row.get("amount")) for row in postage.get("rows",[]) if row.get("label")=="USPS published base postage"),None)
        if (goods is not None and base is not None and "freight" not in basis and
            (q==1 or ONE_ORDER_PARCEL.search(shipment_query))):
            subtotal=goods+base
            calculated("Goods plus published USPS base postage",subtotal,f"{money(goods)} goods + {money(base)} retail base postage for one parcel")
            lines.append(f"Goods plus published USPS base postage would be {money(subtotal)} for this single-parcel order. Add any additional transport charges, insurance, duty and tax for the landed total.")
    fee,fulfillment,flat=val("sellingFee"),val("fulfillment"),val("flatFee")
    missing_fixed_fee=channel=="eBay" and flat is None
    if flat is not None and fulfillment is not None:
        fixed=flat+fulfillment
        inputs["fulfillment"]=float(fixed)
        texts=[basis[key]["text"] for key in ("flatFee","fulfillment")]
        bindings["fulfillment"]={"label":"User-supplied fixed costs per sale","value":" / ".join(dict.fromkeys(texts)),"status":"user-provided","source":"User’s scenario",
                                 "currency":"USD","unit":"sellable unit","variant":name,"checkedAt":stamp,"conditions":f"{money(flat)} selling fee + {money(fulfillment)} fulfillment = {money(fixed)} per sale."}
        calculated("Fixed selling and fulfillment cost per sale",fixed,bindings["fulfillment"]["conditions"])
    elif "flatFee" in basis or missing_fixed_fee:
        inputs.pop("fulfillment",None)
        bindings.pop("fulfillment",None)
    if sale is None and not cost_only:missing.append((channel+" " if channel else "destination ")+"selling price per unit")
    target_units=sold if sold is not None else q
    if not cost_only and sale is not None and (cost is not None or known_cash is not None):
        after=sale*(1-fee/100) if fee is not None else sale
        per_sale=after-(fulfillment if fulfillment is not None else 0)-(flat if flat is not None else 0)
        if target_units is not None and known_cash is not None:
            room=per_sale*target_units-known_cash
            text=f"{target_units} × {money(per_sale)} − {money(known_cash)}"
            complete=not missing_import and fee is not None and fulfillment is not None and sold is not None and not missing_fixed_fee and not ambiguous_charge(basis)
            if complete:
                revenue=sale*target_units
                charges=(sale-per_sale)*target_units
                calculated("Projected sales revenue",revenue,f"{target_units} × {money(sale)}")
                calculated("Projected selling and fulfillment charges",charges,f"{target_units} × ({money(sale)} − {money(per_sale)})")
                lines.append((f"预计销售收入为 {money(revenue)}，销售及履约费用为 {money(charges)}。" if zh else
                              f"Projected sales revenue is {money(revenue)}. Selling and fulfillment charges total {money(charges)}."))
                calculated("Projected order contribution",room,text)
                lines.append((f"若售出 {target_units} 件，按给定进口和销售费用计算，订单贡献利润为 {money(room)}（{text}），尚未计入企业所得税及公司管理费用。" if zh else
                              f"If {target_units} units sell at {money(sale)} each, projected order contribution is {money(room)} ({text}), before company overhead and income tax."))
            else:
                calculated("Room for remaining costs before break-even",room,text)
                lines.append((f"若售出 {target_units} 件，在达到盈亏平衡前，余下未计费用最多为 {money(room)}（{text}）。" if zh and room>=0 else
                              f"若售出 {target_units} 件，未计其他费用前已亏损 {money(-room)}。" if zh else
                              f"If {target_units} units sell at {money(sale)} each, {money(room)} remains for all uncounted costs before break-even ({text})." if room>=0 else
                              f"Even if {target_units} units sell at {money(sale)} each, the known costs exceed projected receipts by {money(-room)}."))
            if complete and target_units>0:
                calculated("Contribution per sale",room/target_units,f"{money(room)} ÷ {target_units}")
                if sale>0:
                    margin=100*room/(target_units*sale)
                    lines.append(f"贡献利润率 {margin:.1f}%。" if zh else f"Contribution margin is {margin:.1f}% of projected revenue.")
            if complete and fee<100 and sold>0:
                fixed=fulfillment+(flat if flat is not None else 0)
                breakeven=(known_cash/sold+fixed)/(1-fee/100)
                calculated("Break-even selling price per sale",breakeven,f"({money(known_cash)} ÷ {sold} + {money(fixed)}) ÷ (1 − {fee}%)")
                lines.append(f"单件保本售价为 {money(breakeven)}。" if zh else f"Break-even selling price is {money(breakeven)} per sale.")
        elif cost is not None:
            room=per_sale-cost
            calculated("Per-unit room for uncounted costs",room,f"{money(per_sale)} − {money(cost)}")
            lines.append((f"若购入并售出一件，余下费用空间为 {money(room)}。" if zh else
                          f"For one purchased unit that sells, the spread after known per-unit charges is {money(room)}. Freight, the remaining import charges and any unentered selling costs must fit within it."))
    budget=val("budget")
    if budget is not None and known_cash is not None:
        residual=budget-known_cash
        calculated("Cash budget after known costs",residual,f"{money(budget)} − {money(known_cash)}")
        lines.append((f"给定预算支付已知费用后的余额是 {money(residual)}。" if zh else f"Your {money(budget)} budget leaves {money(residual)} after known upfront costs."))
    if known_cash is None or missing_import:missing.extend(["shipment freight and insurance"] if all(x in missing_import for x in ("international freight","insurance")) else [x for x in missing_import if x in ("international freight","insurance")])
    if any(k in missing_import for k in ("base duty","additional tariffs","import tax","entry fees")):
        missing.append("total duties, taxes and entry fees (or rates and their bases)")
    missing.extend(sorted(set(rate_missing)))
    if not cost_only:
        if fee is None or fulfillment is None:missing.append("selling fee percentage and fixed fulfillment cost per sale" if fee is None and fulfillment is None else "selling fee percentage" if fee is None else "fixed fulfillment cost per sale")
        if sold is None:missing.append("expected units sold")
        if missing_fixed_fee or basis.get("flatFee") and flat is None:missing.append("confirmed flat selling fee per sale")
    if missing and not first_look and not (assumed_quantity and len(fields)==1):
        lines.append(("其余未计入的项目：" if zh else "Costs and sales inputs still unresolved — ") + ", ".join(dict.fromkeys(missing)) + ("。" if zh else "."))
    inputs["currency"]="USD"
    sections=([{"title":"Quoted scenario inputs","items":supplied}] if supplied else [])+([{"title":"Scenario calculations","items":calculations}] if calculations else [])
    link=product.get("recordUrl")
    if link and product.get("recordLocator"):
        identity_row={"label":"Selected product identity","value":name,"source":link,"recordUrl":link,"recordLocator":product["recordLocator"],
                  "checkedAt":product.get("checkedAt"),"status":"sourced","conditions":"Identification from the selected record. Supplier and selling prices require separate evidence."}
        sections.insert(0,{"title":"Product identity","items":[identity_row]})
    dossier=state.get("dossier")
    query=payload.get("query","")
    scope={"direction":route,"marketplace":channel,"quantity":str(q),"subject":identity(name)}
    declared_delivery = requested_delivery(query)
    prefer_aliexpress = bool(payload.get("_tradelaneLiveRecords")
                             or payload.get("_preferAliexpress") and route == "CN_US"
                             or re.search(r"\bAliExpress\b", query, re.I))
    if prefer_aliexpress:
        scope["preferredSourcing"]="AliExpress"
    prior_scope = (dossier or {}).get("scope") or {}
    remembered_delivery = prior_scope.get("deliveryDestination") if prior_scope.get("direction") == route else None
    delivery_destination = declared_delivery or state.get("deliveryDestination") or remembered_delivery
    delivery_text = f"{query}\nDestination: {delivery_destination}" if delivery_destination and not declared_delivery else query
    if delivery_destination:
        scope["deliveryDestination"] = delivery_destination
    state["deliveryDestination"] = delivery_destination
    from site_products import boundary

    if sale_window := completed_sale_window(query, route, channel, boundary(stamp)):
        scope["completedSaleWindow"] = [day.isoformat() for day in sale_window]
    refresh=bool(payload.get("_freshSources") or CURRENT.search(query) and COMMERCIAL_CHECK.search(query) or
                 dossier and (not dossier_is_current(dossier,scope,stamp) or DELIVERY_SCOPE.search(query)))
    new_check=not dossier or refresh
    if new_check:
        from evidence_prices import product_evidence
        context={**(previous or {}),"direction":route,"productCandidates":[product]}
        if context.get("websiteScan") and not any(identity(r.get("name"))==identity(name) for r in context["websiteScan"].get("products",[])):
            context.pop("websiteScan")
        options = {"pango_result":pango_result} if pango_result is not None else {}
        if payload.get("_competitorRequested"):
            options["competitor"] = True
        if payload.get("_tradelaneLiveRecords"):
            options["live_transactions_only"] = True
        if prefer_aliexpress:
            options["prefer_aliexpress"] = True
        dossier=product_evidence(context,product,route,quantity=q,as_of=stamp,marketplace=channel,refresh=refresh,
                                 order_text=delivery_text,**options)
        from domestic_checkout_records import checkout_evidence

        verified_checkout = checkout_evidence(product, route, as_of=stamp, quantity=q, order_text=delivery_text)
        for field in ("observations", "facts", "attempts"):
            if verified_checkout[field]:
                dossier.setdefault(field, []).extend(verified_checkout[field])
        dossier["scope"]=scope
    from evidence_prices import scope_destination_retail
    scope_destination_retail(dossier, product, route)
    # Saved reports and checkout evidence can predate the live product check.
    from tradelane_identity import filter_product_matches
    filter_product_matches(dossier, name)
    if delivery_destination and not portland_applies(delivery_destination):
        for field in ("observations", "facts"):
            dossier[field] = [row for row in dossier.get(field, []) if not portland_only(row)]
    state["dossier"]=dossier
    price_rows=dossier.get("observations",[])
    if dossier.get("facts"):sections.append({"title":"Product and market evidence","items":dossier["facts"]})
    if price_rows:sections.append({"title":"Published asking prices · comparison only","items":price_rows})
    if postage and postage.get("rows"):sections.append({"title":"Official USPS parcel rate","items":postage["rows"]})
    if capture:=state.get("ebayCapture"):
        if capture["rows"]:
            sections.append({"title":"Dated eBay listing capture","items":capture["rows"]})
            figures=" · ".join(f"{row['label']} {row['value']}" for row in capture["rows"])
            lines.insert(1,f"Your eBay capture for item {capture['itemId']} on {capture['observationDate']} shows {figures}. These are listing observations.")
        lines.extend(capture["issues"])
    state["observations"]=price_rows
    price_lead = None
    if new_check and not zh and not channel and route == "CN_US" and assumed_quantity:
        from product_prices import price_subject
        price_prompt = payload.get("query", "")
        if (identity(price_subject(price_prompt)) == identity(name) or
                re.search(r"\b(?:lowest price|cheapest)\b", price_prompt, re.I)
                and not re.search(r"\b(?:duty|landed|supplier|shipping|delivered|wholesale|factory|freight)\b",price_prompt,re.I)):
            from evidence_prices import catalog_summary
            price_lead = asking_price_answer(name, price_rows) or catalog_summary(dossier.get("facts") or [])
            if price_lead:
                lines[0] = price_lead
    if new_check or re.search(r"\b(?:base price|asking price|shipping (?:costs?|fees?|rates?)|sold counts?)\b|标价|运费|销量",payload.get("query",""),re.I):
        summaries=[str(line) for line in (dossier.get("summary") or []) if line and line != price_lead]
        if zh:
            gaps={"resale buyer shipping":"买家运费","dated product-level sold count":"注明统计日期的商品销量"}
            for i,line in enumerate(summaries):
                if line.startswith("The sources checked did not establish "):
                    absent=[description for term,description in gaps.items() if term in line]
                    if absent:
                        summaries[i]="现有来源尚无法核实"+"和".join(absent)+"。"
        lines[1:1]=summaries
    guidance=handset_checks(name,destination)
    if guidance:
        sections.append({"title":"Model and shipment checks","items":guidance})
        if new_check:
            lines.append("购买前请核对该版本的 FCC ID 和现行准入状态，并取得电池型号对应的 UN 38.3 测试摘要及承运人确认。" if zh else
                         "Check US import and resale eligibility for the exact handset variant and FCC ID. The shipment also needs the battery’s UN 38.3 test summary and applicable carrier terms.")
    next_step="The total depends on product acquisition and shipment charges for this order." if cost_only else "The result depends on the available price, shipment charges and selling costs for this item."
    report=result({**payload,"direction":route},title,"\n\n".join(lines),sections,stamp,next_step,inputs,bindings)
    report["sources"]=[{"url":r["recordUrl"],"title":r["label"],"evidenceRole":"record","recordLocator":r["recordLocator"],"checkedAt":r.get("checkedAt")} for s in sections for r in s["items"] if r.get("status")=="sourced" and r.get("recordUrl") and r.get("recordLocator")]
    report["sources"].extend({"url":r["source"],"title":r["label"],"evidenceRole":"guidance","recordLocator":r["recordLocator"]} for r in guidance)
    state["chatDirection"]=payload["direction"]
    from investment_checks import add_cost_checks, add_market_break_even
    report.update(investmentContext=state,productEvidence=dossier,productCandidates=[product],description=name)
    from evidence_prices import ebay_host, ebay_references

    ebay_link=product.get("productUrl") or product.get("recordUrl") or ""
    if (route=="CN_US" and channel in (None,"eBay")) or ebay_host(ebay_link):
        report["referenceChecks"]=ebay_references(product)
        report["referenceTopics"]=["selling-price"]
        if not state.get("ebayCapture") and not any(row.get("priceRole")=="ebay-browse-observation" for row in dossier.get("facts",[])):
            if product.get("itemId") and ebay_host(ebay_link):
                item_id=product["itemId"]
                note=(f"已识别 eBay 商品编号 {item_id}，但尚未核实所选规格、当前标价或库存。请提供带日期、币种和选项的商品页面记录。" if zh else
                      f"I identified eBay item {item_id}. Its selected variant, current asking price and availability are unverified. A dated listing capture with the selected option, price and currency would let me check it.")
                report["listingVerificationNeeded"]=note
                report["answer"]=note+"\n\n"+report["answer"]
            else:
                report["answer"]+="\n\n"+("报告内的 eBay 在售和成交搜索链接仅供查找，不能作为已核实的销售记录。" if zh else
                    "The eBay links open searches for active and completed listings. A search link alone cannot confirm a sale.")
    if "international freight" in missing_import:
        from reference_checks import reference_plan

        carrier_checks=reference_plan(route,["shipping-fees"],"freight shipping "+payload.get("query",""))
        report.setdefault("referenceChecks",[]).extend(check for check in carrier_checks if check.get("shippingModes"))
        report.setdefault("referenceTopics",[]).append("shipping-fees")
    from marketplace_directory import attach_plan
    attach_plan(report,name,payload.get("query",""),links=dossier.get("supplierLinks",[]),budget=budget)
    report=add_cost_checks(report,payload)
    has_delivery=any(row.get("priceRole")=="exact-international-freight"
                     and row.get("status")=="sourced" for section in report["sections"] for row in section["items"])
    from county_sales import eligible as beverage_pack

    beverage=beverage_pack(name) or any(row.get("priceRole","").startswith("county-") for row in dossier.get("facts",[]))
    if not postage and not has_delivery and not beverage and q == 1 and "freight" not in fields:
        from postal_rates import lookup_usps_benchmark
        from sf_rates import lookup_sf_benchmark
        from dhl_rates import lookup_dhl_benchmark
        from duty_paid_merchants import lookup_buycn_freight
        from sources import in_parallel

        lookup_benchmark=lookup_usps_benchmark if route=="US_CN" else lookup_sf_benchmark
        checks = [("USPS Postal Explorer" if route=="US_CN" else "SF International", lookup_benchmark, (route, name, query)),
                  ("DHL Express China", lookup_dhl_benchmark, (route, name, query))]
        if route == "CN_US":
            checks.insert(0, ("BuyCN", lambda: lookup_buycn_freight(name, route, dossier["facts"], as_of=stamp,
                                                                   order_text=delivery_text, quantity=1), ()))
        rows, attempts = [], []
        for carrier, carrier_result, error in in_parallel(checks, workers=len(checks)):
            if carrier_result:
                rows.extend(carrier_result.get("rows", []))
                attempts.extend(carrier_result.get("attempts", []))
            elif error:
                attempts.append({"sourceName": carrier, "status":"unavailable", "checkedAt": stamp, "reason":clipped(error, 180)})
        if rows:
            report["sections"].append({"title":"Published international parcel rates","items":rows})
            report["sources"].extend({"url":row["recordUrl"],"title":row["sourceName"],"evidenceRole":"record",
                                      "recordLocator":row["recordLocator"],"checkedAt":row["checkedAt"]}
                                     for row in rows if row.get("recordUrl"))
        if attempts:
            report.setdefault("costSourceChecks",[]).extend(attempts)
    from automatic_economics import add_published_costs, add_freight_screen
    from delivered_offers import add_delivered_spread
    from resale_economics import COMPLETED_SPREAD, add_completed_resale, add_documented_sale_counts, add_public_resale_scenario

    report=add_published_costs(report)
    report=add_completed_resale(report)
    report=add_documented_sale_counts(report)
    if not any(row.get("priceRole") == COMPLETED_SPREAD for section in report["sections"] for row in section["items"]):
        report=add_delivered_spread(report)
    # A domestic wholesale record identifies a purchasable pack. A retail price
    # from another brand or pack cannot give that purchase a break-even point.
    wholesale_scope = any(row.get("priceRole") == "china-wholesale-listing" for row in dossier.get("facts", []))
    if not cost_only and not wholesale_scope:
        report=add_market_break_even(report)
        report=add_freight_screen(report)
        report=add_public_resale_scenario(report)
    if postage and postage.get("attempts"):
        report.setdefault("costSourceChecks",[]).extend(postage["attempts"])
    report["productOverview"] = product_overview(report, product, zh)
    target=val("target")
    if target is None or cost_only:return report
    indicative=next((r for section in report["sections"] if section["title"]=="Indicative quote conversion"
                     for r in section["items"] if r.get("rawRate")),None)
    rate=decimal(indicative["rawRate"]) if indicative else None
    def usd(key):
        field=basis.get(key) or {}
        amount=decimal(field.get("amount"))
        if field.get("currency")=="CNY" and rate and not val("fx") and amount is not None:return amount/rate
        return val(key)
    sale_usd=usd("sellingPrice")
    expected=sold if sold is not None else q if "sellable" not in fields and "allSold" not in fields else None
    if sale_usd is None or expected is None or sale_usd==0 or expected==0:
        needed=[]
        if sale_usd is None or sale_usd==0:needed.append("a positive expected selling price per unit in USD")
        if expected is None or expected==0:needed.append("the number of units you expect to sell")
        report["answer"]+=f"\n\nYour target is {target}% of sales revenue. To calculate its order-cost ceiling, confirm "+" and ".join(needed)+"."
        return report
    revenue=sale_usd*expected
    ceiling=revenue*(1-target/100)
    message=f"If {expected} units sell at {money(sale_usd)} each, a {target}% target margin on {money(revenue)} of sales caps total costs at {money(ceiling)}."
    target_rows=[]
    def target_row(label,value,formula):
        target_rows.append({"label":label,"value":money(value),"status":"calculated","source":"Scenario calculation","recordLocator":label,
                            "formula":formula,"conditions":formula,"variant":name,"currency":"USD","unit":"order","checkedAt":stamp})
    target_row("Total costs allowed at target margin",ceiling,f"{expected} × {money(sale_usd)} × (1 − {target}%)")
    known=dict(costs)
    for desc,key in (("international freight","freight"),("insurance","insurance")):known[desc]=usd(key)
    # For a reference conversion, keep unconverted or disputed charges outside the arithmetic.
    incompatible=any(row.get("currency")=="CNY" and key not in {"unitPrice","freight","insurance","sellingPrice","flatFee","fulfillment","budget"} for key,row in basis.items())
    if q and usd("unitPrice") is not None and not ambiguous_charge(basis) and (not rate or not incompatible):
        goods_usd=q*usd("unitPrice")
        per_sale=sum(v for v in (usd("fulfillment"),usd("flatFee"),sale_usd*fee/100 if fee is not None else None) if v is not None)
        charged=goods_usd+sum(v for v in known.values() if v is not None)+expected*per_sale
        room=ceiling-charged
        label="Indicative remaining cost allowance" if rate else "Remaining cost allowance"
        formula=f"{money(ceiling)} − {money(charged)} in known goods, shipment and selling charges"
        target_row(label,room,formula)
        if room>=0:message+=f" After {money(charged)} in known costs, {money(room)} remains for all uncounted costs."
        else:message+=f" Known costs exceed that ceiling by {money(-room)}."
        if rate:message+=f" This allowance uses the {indicative.get('observationDate')} H.10 reference of {rate} CNY per USD. A booked rate and bank charges can change it."
        if (all(value is not None for key,value in known.items() if key!="international freight") and fee is not None and
                all(usd(key) is not None for key in ("flatFee","fulfillment")) and not re.search(r"included|free|waived",str((fields.get("freight") or {}).get("text","")),re.I)):
            freight_limit=room+(known.get("international freight") or 0)
            if freight_limit>=0:
                target_row("Maximum freight at target margin",freight_limit,formula+" + freight already counted")
                message+=f" Holding the other charges and sales volume fixed, maximum total freight is {money(freight_limit)}."
            else:message+=f" Even zero freight leaves {money(-freight_limit)} above the target-cost ceiling."
    report["sections"].append({"title":"Target margin calculation","items":target_rows})
    report["answer"]+="\n\n"+message
    return report


def ambiguous_charge(basis):
    return any(key in LABELS and decimal(row.get("amount")) is None for key,row in basis.items())

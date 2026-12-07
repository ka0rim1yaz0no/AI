"""Quoted vendor spans and conservative freight scope matching. No external lookups."""
import re


ENGLISH=re.compile(r"\b(?P<name>[A-Z][A-Za-z0-9&'-]*(?:\s+[A-Z][A-Za-z0-9&'-]*){0,3})(?:['’]s)?(?=\s*(?:(?i:quotes?|quoted|offers?|offered|charges?|invoices?|bills?|asks?|requires?|wants?|has a minimum|will sell|can supply|MOQ|minimum order|is(?=\s+(?:USD|CNY|RMB|EUR|GBP|[$€£])))\b|[:,(]?\s*(?:(?i:at)\s+)?(?:[$€£]|\b(?:USD|CNY|EUR|GBP)\s*\d|\d+\s*[- ](?:unit|piece)s?\s+(?:MOQ|minimum))|:\s*(?:\d|MOQ)))")
CHINESE=re.compile(r"(?:^|[，,；;。:：\n]|而|相比之下|另一家|但是|对比|比较)\s*(?P<name>[\u3400-\u9fffA-Za-z]{2,14}?)(?=的?(?:报(?:价|出)|开价|给出|单价|最低订|起订|每件|每个|每只|提供|要求|[:：]\s*(?:[¥￥$]|\d|MOQ|单价|起订)))")
STOP={"moq","price","unit","cost","freight","shipping","quantity","minimum","order","we","who","which","what","how","the","both","each","this","that","i","采购","单价","运费","报价","最低订量","起订量"}


def segment_offers(raw, explicit):
    found=[]
    for m in explicit.finditer(raw):
        name=next(s for s in m.groups() if s)
        found.append((m.start(),m.end(),name))
    for pattern in (ENGLISH,CHINESE):
        for m in pattern.finditer(raw):
            start,end=m.span("name")
            if any(start<b and end>a for a,b,_ in found):continue
            name=m["name"].strip()
            name=re.sub(r"['’]s$","",name,flags=re.I)
            prefix=re.match(r"(?i)^(?:Compare|Between|From|Meanwhile|And|But|While)\s+",name)
            if prefix:start+=prefix.end();name=name[prefix.end():]
            if name.lower() in STOP or name in {"USD","CNY","EUR","GBP","FOB","EXW","DDP"}:continue
            found.append((start,end,name))
    found.sort()
    if len(found)!=2 or found[0][2].casefold()==found[1][2].casefold():return []
    offers=[]
    for i,(start,_,name) in enumerate(found):
        quote=raw[start:found[i+1][0] if i==0 else len(raw)].strip()
        quote=re.split(r"(?<=[.。;；?！!])\s*(?=(?:Which|What|How|Can |Should |哪|怎么|如何))",quote,maxsplit=1)[0]
        quote=re.sub(r"(?:\s+(?:whereas|while|versus|and|but)|[，,；;]\s*(?:而|另|但|同时))\s*$","",quote,flags=re.I).rstrip()
        offers.append((name.upper() if len(name)==1 else name,quote))
    return offers


def same_freight_coverage(query,offers):
    if len(offers)!=2 or any(o["unclear"] for o in offers):return False
    left,right=offers
    if left["qty"]!=right["qty"] or left["terms"]!=right["terms"] or left["price"][1]!=right["price"][1]:return False
    if left["included"]==right["included"]:return False
    extra=right if left["included"] else left
    if len(extra["charges"])!=1 or not re.search(r"shipping|freight|delivery|运费|运输费|配送费",extra["charges"][0][0],re.I):return False
    if re.search(r"\btax(?:es)?\b|\bdut(?:y|ies)\b|\binsurance\b|税费|含税|保险",query,re.I):return False
    stated=re.search(r"(?:both|each).{0,60}(?:to|at) (?:the |our |my )?same (?:warehouse|address|destination|port|delivery point)|(?:both|each) (?:to|delivered to) (?:our|my) warehouse|(?:两家|两份|两单|双方).{0,16}(?:同一|相同)(?:仓库|地址|目的地|港口)",query,re.I)
    if stated:return True
    def destination(offer):
        match=re.search(r"\bto (?:the |our |my )?([a-z0-9-]+(?: [a-z0-9-]+){0,3} (?:warehouse|dock|depot|port))\b|(?:运至|送至|送到|运到)([\u3400-\u9fff0-9]{1,16}(?:仓库|仓|港口))",offer["text"],re.I)
        return next((s.casefold() for s in match.groups() if s),None) if match else None
    first=destination(left)
    return bool(first and first==destination(right))

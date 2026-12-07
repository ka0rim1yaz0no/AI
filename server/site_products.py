"""Extract bounded merchant product observations from one already-opened HTML page."""
import json
import re
from collections import defaultdict
from datetime import date, datetime, time, timezone
from decimal import Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlsplit

from sources import now

MAX_HTML=1_500_000
MAX_NODES=5000
MAX_PRODUCTS=36
MAX_OFFERS=72
MAX_ROWS=640
VOID={"area","base","br","col","embed","hr","img","input","link","meta","param","source","track","wbr"}


def text(value,limit=650):
    if value is None or isinstance(value,(dict,list)):return ""
    return " ".join(str(value).split())[:limit]


def link(base,value):
    if not isinstance(value,str) or len(value)>2048 or any(ord(c)<32 for c in value):return None
    try:
        url=urljoin(base,value.strip())
        parts=urlsplit(url)
        return url if value.strip() and parts.scheme in ("http","https") and parts.hostname and not parts.username and not parts.password else None
    except ValueError:return None


def values(value):
    return value if isinstance(value,list) else [] if value is None else [value]


def types(node):
    return {s.rsplit("/",1)[-1].split(":")[-1] for s in values(node.get("@type")) if isinstance(s,str)}


def human(value,depth=0):
    if depth>5:return ""
    if isinstance(value,list):return ", ".join(filter(None,(human(v,depth+1) for v in value[:6])))[:650]
    if not isinstance(value,dict):return text(value)
    for key in ("name","@value","value"):
        if key in value:
            val=human(value[key],depth+1); unit=text(value.get("unitText") or value.get("unitCode"))
            return (val+(" "+unit if unit and val else ""))[:650]
    if "minValue" in value or "maxValue" in value:
        return " ".join(f"{key} {text(value[key])}" for key in ("minValue","maxValue","unitText","unitCode") if text(value.get(key)))
    return text(value.get("@id"))


def put(node,key,value):
    if not key or value is None or value=="":return
    if key not in node:node[key]=value
    elif isinstance(node[key],list):node[key].append(value)
    else:node[key]=[node[key],value]


class Markup(HTMLParser):
    """Read JSON-LD, scoped microdata, and explicitly labeled social product metadata."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.roots=[];self.meta=defaultdict(list);self.canonical=[];self.base=None;self.stack=[];self.script=None
        self.counts=defaultdict(int);self.micro_locations={};self.field_locations={};self.scripts=0
        self.headings=defaultdict(list);self.specs=[];self.spec_labels={}

    def property(self,parent,key,value,loc):
        if value is None or value=="":return
        idx=len(values(parent.get(key)))
        self.field_locations[id(parent),key,idx]=f"{loc} [itemprop={key}]"
        put(parent,key,value)

    def handle_starttag(self,tag,attrs):
        a=dict(attrs); self.counts[tag]+=1
        loc=f"{tag}[{self.counts[tag]}]"
        if tag=="base" and self.base is None and a.get("href"):self.base=a["href"]
        if tag=="link" and "canonical" in (a.get("rel") or "").lower().split():self.canonical.append((a.get("href"),loc+" @href"))
        if tag=="meta":
            key=(a.get("property") or a.get("name") or "").lower()
            if key.startswith(("og:","product:")) or key=="description":
                self.meta[key].append((a.get("content"),f'{loc} [{key}] @content'))
        if tag=="script" and (a.get("type") or "").split(";")[0].strip().lower()=="application/ld+json":
            self.scripts+=1
            if self.scripts<=40:self.script=(loc+" JSON-LD",[])
        if len(self.stack)>100:return
        parent=self.stack[-1]["scope"] if self.stack else None
        hidden=tag in {"script","style","template","noscript"} or "hidden" in a or a.get("aria-hidden")=="true" or bool(self.stack and self.stack[-1]["hidden"])
        keys=(a.get("itemprop") or "").split()[:5]
        scope=parent
        if "itemscope" in a and not hidden:
            scope={"@type":(a.get("itemtype") or "").split()}
            if a.get("itemid"):scope["@id"]=a["itemid"]
            self.micro_locations[id(scope)]=loc+" [itemscope]"
            if parent is not None and keys:
                for key in keys:self.property(parent,key,scope,loc)
            else:self.roots.append((scope,self.micro_locations[id(scope)]))
            keys=[]
        explicit=a.get("content")
        if explicit is None and tag in {"link","a"}:explicit=a.get("href")
        if explicit is None and tag in {"img","source"}:explicit=a.get("src")
        if explicit is None and tag=="time":explicit=a.get("datetime")
        if parent is not None and keys and not hidden and explicit is not None:
            for key in keys:self.property(parent,key,explicit,loc)
            keys=[]
        if tag not in VOID:self.stack.append({"tag":tag,"scope":scope,"parent":parent,"keys":keys,"data":[],"hidden":hidden,"loc":loc,
                                             "capture":tag in {"h1","title","dt","dd","th","td"}})

    def handle_startendtag(self,tag,attrs):
        self.handle_starttag(tag,attrs)
        if tag not in VOID:self.handle_endtag(tag)

    def handle_data(self,data):
        if self.script is not None:self.script[1].append(data);return
        if not self.stack or self.stack[-1]["hidden"]:return
        for frame in reversed(self.stack):
            if (frame["keys"] or frame["capture"]) and len(frame["data"])<24:frame["data"].append(data[:650])
            if frame["scope"] is not frame["parent"]:break

    def handle_endtag(self,tag):
        if tag=="script" and self.script is not None:
            loc,parts=self.script;self.script=None
            try:self.roots.append((json.loads("".join(parts).strip().lstrip("\ufeff"),parse_float=str),loc+" $"))
            except (ValueError,RecursionError):pass
        index=next((i for i in range(len(self.stack)-1,-1,-1) if self.stack[i]["tag"]==tag),None)
        if index is not None:
            for frame in self.stack[index:]:
                word=text(" ".join(frame["data"]))
                if not frame["hidden"] and frame["capture"] and word:
                    t=frame["tag"]
                    if t in {"h1","title"} and len(self.headings[t])<3:self.headings[t].append((word,frame["loc"]))
                    if t in {"dt","dd","th","td"}:
                        group=next((f["loc"] for f in reversed(self.stack[:index]) if f["tag"]==("dl" if t in ("dt","dd") else "tr")),None)
                        if group:
                            if t in {"dt","th"}:self.spec_labels[group]=(word.lower().rstrip(":： "),frame["loc"])
                            elif group in self.spec_labels and len(self.specs)<75:
                                title,marker=self.spec_labels.pop(group)
                                self.specs.append((title,word,marker+" / "+frame["loc"]))
                if frame["parent"] is not None and frame["keys"] and not frame["hidden"]:
                    for key in frame["keys"]:self.property(frame["parent"],key,word,frame["loc"])
            del self.stack[index:]


PRODUCT={"name":"Product name","sku":"SKU","model":"Model","mpn":"Manufacturer part number","brand":"Brand",
         "manufacturer":"Manufacturer","description":"Product description","category":"Product category","color":"Color",
         "size":"Size","material":"Material","pattern":"Pattern","gtin":"GTIN","gtin8":"GTIN-8","gtin12":"GTIN-12",
         "gtin13":"GTIN-13","gtin14":"GTIN-14","productGroupID":"Product group ID","variesBy":"Variant dimensions",
         "weight":"Weight","width":"Width","height":"Height","depth":"Depth","countryOfOrigin":"Declared country of origin"}
OFFER={"price":"Listed price","lowPrice":"Lowest listed offer","highPrice":"Highest listed offer","priceCurrency":"Price currency",
       "offerCount":"Number of offers","availability":"Listed availability","itemCondition":"Item condition","sku":"Offer SKU",
       "seller":"Seller","businessFunction":"Offer type","priceValidUntil":"Price valid until","validFrom":"Valid from","validThrough":"Valid through",
       "eligibleRegion":"Eligible region","eligibleQuantity":"Eligible quantity","inventoryLevel":"Reported inventory level","availabilityStarts":"Availability starts",
       "availabilityEnds":"Availability ends","priceType":"Price type","validForMemberTier":"Membership requirement","referenceQuantity":"Reference quantity",
       "eligibleTransactionVolume":"Eligible transaction volume","billingDuration":"Billing duration","billingIncrement":"Billing increment",
       "eligibleCustomerType":"Eligible customer","ineligibleRegion":"Excluded region","discountCode":"Required discount code","couponCode":"Coupon code",
       "name":"Offer name","description":"Offer description"}
RATING={"ratingValue":"Published rating","bestRating":"Rating scale maximum","worstRating":"Rating scale minimum","ratingCount":"Ratings count","reviewCount":"Review count"}
RETURNS={"applicableCountry":"Return policy country","returnPolicyCategory":"Return policy category","merchantReturnDays":"Return window",
         "returnMethod":"Return method","returnFees":"Return fees","returnPolicyCountry":"Return destination","merchantReturnLink":"Return policy link",
         "refundType":"Refund type","itemCondition":"Return condition","returnShippingFeesAmount":"Return shipping fee"}
VISIBLE={
    "sku":"sku","item number":"sku","货号":"sku","商品编号":"sku","model":"model","型号":"model","brand":"brand","品牌":"brand",
    "manufacturer":"manufacturer","制造商":"manufacturer","生产厂家":"manufacturer","material":"material","材质":"material",
    "availability":"availability","stock status":"availability","库存状态":"availability","price":"displayPrice","单价":"displayPrice","售价":"displayPrice",
    "shipping":"shippingTerms","shipping terms":"shippingTerms","配送":"shippingTerms","运费":"shippingTerms",
    "returns":"returnTerms","return policy":"returnTerms","退货政策":"returnTerms",
    "review count":"reviewCount","评价数":"reviewCount","rating":"ratingValue","评分":"ratingValue"}


MONEY_FIELDS={"price","lowPrice","highPrice","minPrice","maxPrice","displayPrice"}
START_FIELDS=("validFrom","availabilityStarts")
END_FIELDS=("priceValidUntil","validThrough","availabilityEnds","validUntil")
QUALIFIERS=("priceType","validForMemberTier","eligibleQuantity","eligibleRegion","eligibleTransactionVolume","referenceQuantity","billingDuration","billingIncrement","businessFunction","itemCondition","condition","eligibleCustomerType","ineligibleRegion","discountCode","couponCode")
INHERITED_FIELDS={*START_FIELDS,*END_FIELDS,*QUALIFIERS,"seller","sku","availability","currency"}


def boundary(raw, end=False):
    """Dates cover the stated calendar day. A timestamp needs an explicit offset."""
    value=str(raw or "").strip()
    try:
        if re.fullmatch(r"\d{4}-\d\d-\d\d",value):
            return datetime.combine(date.fromisoformat(value),time.max if end else time.min,timezone.utc)
        stamp=datetime.fromisoformat(value.replace("Z","+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.tzinfo else None
    except (ValueError,OverflowError):
        return None


def amount_key(raw):
    try:
        amount=Decimal(str(raw))
        return amount if amount.is_finite() and amount>=0 else None
    except (InvalidOperation,ValueError):
        return None


def offer_quality(offer, stamp, inherited=()):
    """Use offer-specific evidence. A page timestamp never supplies a validity date."""
    field_values=defaultdict(set)
    for row in [*inherited,*offer.get("fields",[])]:
        if row.get("field") and row.get("value") not in (None,""):
            field_values[row["field"]].add(str(row["value"]).strip())
    for field in (*INHERITED_FIELDS,*MONEY_FIELDS):
        if offer.get(field) not in (None,""):
            field_values[field].add(str(offer[field]).strip())
    def edges(fields,end):
        dates=[]
        ambiguous=False
        for field in fields:
            points=[(boundary(value,end),value) for value in sorted(field_values[field])]
            if any(t is None for t,_ in points) or len({t for t,_ in points})>1:
                ambiguous=True
            dates.extend(p for p in points if p[0] is not None)
        return ((min(dates) if end else max(dates)) if dates else (None,None)),ambiguous
    (starts,start),bad_start=edges(START_FIELDS,False)
    (ends,expiry),bad_end=edges(END_FIELDS,True)
    as_of=boundary(stamp)
    status="unknown"
    if bad_start or bad_end or (starts and ends and ends<starts):
        status="conflicting-or-invalid"
    elif as_of:
        if ends and as_of>ends:status="expired"
        elif starts and as_of<starts:status="future"
        elif ends:status="within-window"
    stocks={re.sub(r"[^a-z\u3400-\u9fff]","",v.rsplit("/",1)[-1].casefold()) for v in field_values["availability"]}
    positive={"instock","limitedavailability","available","有货","现货"}
    negative={"discontinued","outofstock","soldout","backorder","preorder","presale","unavailable","nostock","停产","无货","售罄","预售"}
    availability="reported-available" if stocks and stocks<=positive else "reported-unavailable" if stocks & negative else "unknown"
    conditional=any(field_values[k] for k in QUALIFIERS if k not in {"priceType","itemCondition","condition","businessFunction"})
    conditional |= any(re.search(r"\b(?:coupon|voucher|subscribe|subscription|members?[- ]only|with (?:a |the )?(?:code|membership)|minimum purchase)\b|会员专享|优惠券|满减|需订阅",v,re.I)
                       for key in ("name","description") for v in field_values[key])
    conditional |= bool(field_values["conditionalParent"])
    for field, allowed in (("priceType",{"saleprice","regularprice","currentprice"}),("itemCondition",{"newcondition","new"}),("condition",{"newcondition","new"}),("businessFunction",{"sell"})):
        conditional |= any(v.rsplit("/",1)[-1].rsplit("#",1)[-1].casefold() not in allowed for v in field_values[field])
    conditional |= (offer.get("type")=="AggregateOffer" or any(field_values[k] for k in ("lowPrice","highPrice","minPrice","maxPrice"))
                    or any(len(field_values[k])>1 for k in ("sku","seller")))
    currencies={v.upper() for v in field_values["currency"]}
    currency=next(iter(currencies)) if len(currencies)==1 else ""
    amounts={amount_key(v) for v in field_values["price"]}
    eligible=(status=="within-window" and availability=="reported-available" and not conditional and
              bool(re.fullmatch(r"[A-Z]{3}",currency)) and len(amounts)==1 and None not in amounts)
    terms={"observedAt":stamp,"validityStatus":status,"availabilityStatus":availability,
           "conditionalPrice":bool(conditional),"actionablePrice":bool(eligible)}
    if start:terms["effectiveDate"]=start
    if expiry:terms["expiresAt"]=expiry
    return terms


def tag_offer(offer,stamp,inherited=()):
    own=offer.get("fields",[])
    inherited=[r for r in inherited if r.get("field") in INHERITED_FIELDS or r.get("field")=="conditionalParent"]
    # A nested price specification shares its enclosing offer's explicit terms.
    # Include inherited record locators so each parent qualifier remains auditable.
    terms=offer_quality(offer,stamp,inherited)
    offer.update(terms)
    for field in ("price","lowPrice","highPrice"):
        represented=[row["value"] for row in own if row["field"]==field]
        amounts={amount_key(v) for v in represented}
        if len(amounts)==1 and None not in amounts:
            offer[field]=represented[0]
    for key in INHERITED_FIELDS:
        vals={str(row["value"]) for row in [*own,*inherited] if row.get("field")==key}
        if len(vals)==1:offer[key]=next(iter(vals))
    if inherited:
        offer["scopeRecords"]=[{"field":row["field"],"value":row["value"],"recordLocator":row["recordLocator"],"recordUrl":row["recordUrl"]} for row in inherited]
    for row in own:
        if row["field"] in MONEY_FIELDS or row["field"]=="availability":
            row.update(terms)
            if inherited:
                row["scopeRecords"]=offer["scopeRecords"]
            if row["field"] in MONEY_FIELDS and not row.get("currency") and offer.get("currency"):
                row["currency"]=offer["currency"]
    return offer


class Records:
    def __init__(self,parser,url,stamp):
        self.page=url;self.stamp=stamp;self.parser=parser
        self.base=link(url,parser.base) or url
        canonicals={u for raw,_ in parser.canonical if (u:=link(self.base,raw))}
        self.canonical=next(iter(canonicals)) if len(canonicals)==1 else None
        self.nodes=[];self.loc={};self.ids=defaultdict(list);self.inverses=defaultdict(list);self.offers_by_item=defaultdict(list)
        self.grouped=set();self.offered=set();self.listed=set();self.nproducts=0;self.noffers=0;self.nrows=0
        stack=[(node,loc,0) for node,loc in reversed(parser.roots[:90])]
        while stack and len(self.loc)<MAX_NODES:
            obj,where,depth=stack.pop()
            if depth>24:continue
            if isinstance(obj,list):
                stack.extend((v,f"{where}[{i}]",depth+1) for i,v in reversed(list(enumerate(obj[:200]))))
            elif isinstance(obj,dict):
                self.loc[id(obj)]=parser.micro_locations.get(id(obj),where)
                self.nodes.append(obj)
                if obj.get("@id") and len(obj)>1 and isinstance(obj["@id"],str):
                    self.ids[self.identity(obj["@id"])].append(obj)
                stack.extend((v,where+"."+str(k)[:60],depth+1) for k,v in reversed(list(obj.items())[:100]) if k!="@context" and isinstance(v,(dict,list)))
        for node in self.nodes:
            kind=types(node)
            if kind & {"Product","ProductModel","IndividualProduct","ProductGroup"}:
                for ref in values(node.get("isVariantOf"))[:20]:
                    ident=ref.get("@id") if isinstance(ref,dict) else ref
                    if isinstance(ident,str):self.inverses[self.identity(ident)].append(node)
                self.grouped.update(id(v) for v in self.related(node.get("hasVariant")) if v is not node)
                self.offered.update(id(v) for v in self.related(node.get("offers")))
            if kind & {"Offer","AggregateOffer"}:
                for item in self.related(node.get("itemOffered")):
                    self.offers_by_item[id(item)].append(node)
            if "ItemList" in kind:
                for entry in self.related(node.get("itemListElement")):
                    self.listed.add(id(entry))
                    self.listed.update(id(item) for item in self.related(entry.get("item")))
        for group in self.nodes:
            if "ProductGroup" in types(group) and isinstance(group.get("@id"),str):
                self.grouped.update(id(v) for v in self.inverses[self.identity(group["@id"])])

    def identity(self,ref):
        return link(self.base,ref) or ref

    def related(self,value):
        for entry in values(value)[:28]:
            ident=entry.get("@id") if isinstance(entry,dict) else entry
            if isinstance(ident,str) and (not isinstance(entry,dict) or len(entry)==1):
                yield from self.ids.get(self.identity(ident),[])[:8]
            elif isinstance(entry,dict) and id(entry) in self.loc:yield entry

    def observed(self,field,label,val,loc,variant=None,**extra):
        if not val or self.nrows>=MAX_ROWS:return None
        self.nrows+=1
        return {"field":field,"label":label,"value":val,"status":"sourced","source":self.page,"recordUrl":self.page,
                "recordLocator":loc,"checkedAt":self.stamp,**({"variant":variant} if variant else {}),**{k:v for k,v in extra.items() if v}}

    def fields(self,obj,mapping,variant=None,conditions=None,money_fields=()):
        rows=[]
        for key,label in mapping.items():
            for i,value in enumerate(values(obj.get(key))[:6]):
                resolved=list(self.related(value)) if isinstance(value,dict) else []
                items=resolved or [value]
                for item in items:
                    val=human(item)
                    if isinstance(item,dict) and not val and key in {*QUALIFIERS,"inventoryLevel","returnShippingFeesAmount"}:
                        val=self.structured_value(item) or text(item.get("@id")) or "Publisher specifies a restriction; see record"
                    path=self.loc.get(id(obj),"Structured record")+"."+key+(f"[{i}]" if isinstance(obj.get(key),list) else "")
                    path=self.parser.field_locations.get((id(obj),key,i),path)
                    if resolved and item is not value:path+=" → "+self.loc.get(id(item),"referenced record")
                    currencies={human(c) for c in values(obj.get("priceCurrency")) if human(c)}
                    currency=next(iter(currencies)) if key in money_fields and len(currencies)==1 else None
                    if key=="returnShippingFeesAmount" and isinstance(item,dict):currency=human(item.get("currency"))
                    row=self.observed("currency" if key=="priceCurrency" else key,label,val,path,variant,conditions=conditions,currency=currency)
                    if row:rows.append(row)
        return rows

    @staticmethod
    def structured_value(obj):
        if not isinstance(obj,dict):return human(obj)
        return ", ".join(f"{key} {human(obj[key])}" for key in ("value","minValue","maxValue","currency","unitCode","unitText","addressCountry","addressRegion","postalCode") if human(obj.get(key)))

    def policies(self,obj,variant):
        rows=[]
        for policy in self.related(obj.get("hasMerchantReturnPolicy")):
            scope=human(policy.get("applicableCountry"))
            rows+=self.fields(policy,RETURNS,variant,"Merchant return policy"+(" for "+scope if scope else ""))
        for details in self.related(obj.get("shippingDetails")):
            destinations=[self.structured_value(d) for d in values(details.get("shippingDestination"))[:6]]
            scope="Merchant shipping terms"+(" · "+", ".join(filter(None,destinations)) if any(destinations) else "")
            for field,label in (("shippingDestination","Shipping destination"),("shippingOrigin","Shipping origin"),("shippingRate","Stated shipping rate"),("doesNotShip","Shipping exclusion"),("shippingSettingsLink","Shipping policy link")):
                for i,item in enumerate(values(details.get(field))[:4]):
                    resolved=list(self.related(item)) if isinstance(item,dict) else []
                    for value in resolved or [item]:
                        row=self.observed(field,label,self.structured_value(value),self.loc.get(id(details),"Shipping details")+f".{field}[{i}]",variant,conditions=scope,
                                          currency=human(value.get("currency")) if field=="shippingRate" and isinstance(value,dict) else None)
                        if row:rows.append(row)
            for timing in self.related(details.get("deliveryTime")):
                for field in ("handlingTime","transitTime"):
                    for value in self.related(timing.get(field)):
                        row=self.observed(field,"Handling time" if field=="handlingTime" else "Transit time",self.structured_value(value),self.loc[id(value)],variant,conditions=scope)
                        if row:rows.append(row)
        return rows

    def offer(self,node,variant,spec=False,inherited=()):
        if self.noffers>=MAX_OFFERS:return []
        self.noffers+=1
        scope="Published price specification" if spec else "Merchant listing; observed asking price or availability"
        terms=[f"{key}: {human(node[key])}" for key in ("eligibleQuantity","validFrom","validThrough","priceValidUntil") if human(node.get(key))]
        if terms:scope+=" · "+" · ".join(terms)
        if spec:
            qualifiers=[human(node.get(k)) for k in ("priceType","validForMemberTier","billingDuration","referenceQuantity","eligibleQuantity")]
            scope+=" · "+", ".join(filter(None,qualifiers)) if any(qualifiers) else ""
        mapping={**OFFER,**({"minPrice":"Minimum specified price","maxPrice":"Maximum specified price","priceType":"Price type",
                       "validForMemberTier":"Member tier","referenceQuantity":"Reference quantity"} if spec else {})}
        rows=self.fields(node,mapping,variant,scope,{"price","lowPrice","highPrice","minPrice","maxPrice"})+self.policies(node,variant)
        result={"fields":rows,"recordLocator":self.loc[id(node)],"recordUrl":self.page,
                "type":"PriceSpecification" if spec else ("AggregateOffer" if "AggregateOffer" in types(node) else "Offer")}
        for field in ("price","lowPrice","highPrice","currency","availability","sku"):
            distinct={r["value"] for r in rows if r["field"]==field}
            if len(distinct)==1:result[field]=next(iter(distinct))
        u=link(self.base,node.get("url"))
        if u:
            result["url"]=u
            r=self.observed("url","Declared offer URL",u,self.loc[id(node)]+".url",variant)
            if r:rows.append(r)
        return [tag_offer(result,self.stamp,inherited)] if rows else []

    def product(self,node,as_variant=False):
        self.nproducts+=1
        names={human(v) for v in values(node.get("name")) if human(v)};skus={human(v) for v in values(node.get("sku")) if human(v)}
        name=next(iter(names)) if len(names)==1 else None
        sku=next(iter(skus)) if len(skus)==1 else None
        variant=sku or name or None
        rows=self.fields(node,PRODUCT,variant,"Merchant product declaration")+self.policies(node,variant)
        for rating in self.related(node.get("aggregateRating")):
            rows+=self.fields(rating,RATING,variant,"Published customer feedback; counts measure ratings or reviews")
        for review in list(self.related(node.get("review")))[:4]:
            rows+=self.fields(review,{"reviewBody":"Review excerpt","author":"Review author","datePublished":"Review publication date"},variant,"Merchant-published review")
            for rating in self.related(review.get("reviewRating")):rows+=self.fields(rating,RATING,variant,"Individual review")
        u=link(self.base,node.get("url")) or (link(self.base,node["@id"]) if isinstance(node.get("@id"),str) and not node["@id"].startswith("#") else None)
        if u:
            r=self.observed("url","Declared product URL",u,self.loc[id(node)]+(".url" if node.get("url") else ".@id"),variant)
            if r:rows.append(r)
        main_page=not as_variant and id(node) not in self.listed and (not u or urldefrag(u)[0] in {urldefrag(self.page)[0],self.canonical})
        if main_page:
            for raw,loc in self.parser.canonical[:4]:
                r=self.observed("canonicalUrl","Page canonical link",link(self.base,raw),loc,variant,conditions="Publisher-declared canonical link")
                if r:rows.append(r)
        result={"name":name or sku or None,"url":u,"pageUrl":self.page,"pageCanonicalUrl":self.canonical,
                "canonicalUrl":self.canonical if main_page else None,
                "evidenceKind":"structured-product","recordLocator":self.loc[id(node)],"fields":rows,"offers":[],"variants":[]}
        for key in ("sku","brand","manufacturer","description"):
            distinct={r["value"] for r in rows if r["field"]==key}
            if len(distinct)==1:result[key]=next(iter(distinct))
        seen=set()
        def add_offer(offer,depth=0,inherited=()):
            if id(offer) in seen or depth>4 or self.noffers>=MAX_OFFERS:return
            seen.add(id(offer)); self.offered.add(id(offer))
            added=self.offer(offer,variant,inherited=inherited)
            result["offers"]+=added
            context=[*inherited,*(r for o in added for r in o["fields"] if r["field"] in INHERITED_FIELDS)]
            if added and added[0].get("conditionalPrice") and added[0]["type"]!="AggregateOffer":
                context.append({"field":"conditionalParent","value":"Enclosing offer has purchase conditions","conditionalPrice":True,
                                "recordUrl":self.page,"recordLocator":self.loc[id(offer)]})
            for spec in self.related(offer.get("priceSpecification")):result["offers"]+=self.offer(spec,variant,True,context)
            for child in self.related(offer.get("offers")):add_offer(child,depth+1,context)
        for offer in list(self.related(node.get("offers")))+self.offers_by_item.get(id(node),[]):add_offer(offer)
        if not as_variant:
            refs=list(self.related(node.get("hasVariant")))
            if isinstance(node.get("@id"),str):refs+=self.inverses[self.identity(node["@id"])]
            seen_variants=set()
            for child in refs[:36]:
                if child is node or id(child) in seen_variants or self.nproducts>=MAX_PRODUCTS:continue
                seen_variants.add(id(child));result["variants"].append(self.product(child,True))
        return result

    def metadata(self):
        metadata=self.parser.meta
        visible=[(VISIBLE[k],k,v,p) for k,v,p in self.parser.specs if k in VISIBLE]
        evidence={k for k,_,_,_ in visible}
        declared=any(text(v).lower() in {"product","product.item","product.group"} for v,_ in metadata.get("og:type",[])) or any(k.startswith("product:") for k in metadata)
        if not declared and not (len(self.parser.headings["h1"])==1 and evidence&{"sku","model"} and evidence&{"displayPrice","availability"}):return None
        rows=[];offers=[]
        props={"og:title":("name","Product name"),"og:description":("description","Page description"),
               "product:brand":("brand","Brand"),"product:retailer_item_id":("sku","Retailer item ID"),
               "product:condition":("condition","Item condition"),"product:availability":("availability","Listed availability"),
               "product:price:amount":("price","Listed price"),"product:price:currency":("currency","Price currency"),
               "og:price:amount":("price","Listed price"),"og:price:currency":("currency","Price currency")}
        for key,(field,label) in props.items():
            for val,where in metadata.get(key,[])[:5]:
                row=self.observed(field,label,text(val),where,conditions="Product page metadata; variant applicability requires confirmation")
                if row:rows.append(row)
        if not any(r["field"]=="name" for r in rows):
            headings=self.parser.headings["h1"] or self.parser.headings["title"]
            if len(headings)==1:
                val,where=headings[0]
                row=self.observed("name","Displayed product heading",val,where,conditions="Heading on a page with product-specific evidence")
                if row:rows.append(row)
        if not any(r["field"]=="description" for r in rows):
            for val,where in metadata.get("description",[])[:1]:
                row=self.observed("description","Page description",text(val),where,conditions="Publisher's product-page description")
                if row:rows.append(row)
        for field,label,val,where in visible:
            row=self.observed(field,label.capitalize(),val,where,conditions="Labeled visible specification; seller's displayed text")
            if row:rows.append(row)
        if not rows:return None
        offer_rows=[r for r in rows if r["field"] in {"price","currency","availability","condition"}]
        if offer_rows:
            currencies={r["value"] for r in offer_rows if r["field"]=="currency"}
            for row in offer_rows:
                if row["field"]=="price" and len(currencies)==1:row["currency"]=next(iter(currencies))
            o={"fields":offer_rows,"type":"Page metadata","recordUrl":self.page}
            for field in ("price","currency","availability"):
                distinct={r["value"] for r in offer_rows if r["field"]==field}
                if len(distinct)==1:o[field]=next(iter(distinct))
            offers=[tag_offer(o,self.stamp)]
        item={"fields":[r for r in rows if r not in offer_rows],"offers":offers,"variants":[],"pageUrl":self.page,"canonicalUrl":self.canonical,
              "url":next((u for v,_ in metadata.get("og:url",[]) if (u:=link(self.base,v))),self.canonical or self.page),
              "evidenceKind":"product-metadata","recordLocator":"Product page metadata","name":None}
        for field in ("name","brand","sku","manufacturer","description"):
            matching={r["value"] for r in item["fields"] if r["field"]==field}
            if len(matching)==1:item[field]=next(iter(matching))
        return item


def extract_products(html,page_url,checked_at=None):
    """Return attributed product observations from this response, with no network access."""
    if not isinstance(html,str) or not isinstance(page_url,str) or not link(page_url,page_url):return []
    parser=Markup()
    try:parser.feed(html[:MAX_HTML]);parser.close()
    except (ValueError,AssertionError,RecursionError):pass
    records=Records(parser,page_url,checked_at or now()); output=[]
    for node in records.nodes:
        if records.nproducts>=MAX_PRODUCTS:break
        if types(node)&{"Product","ProductGroup","ProductModel","IndividualProduct"} and id(node) not in records.grouped:
            item=records.product(node)
            if item["fields"] or item["offers"] or item["variants"]:output.append(item)
    # Standalone priced offers without a typed product are explicitly labeled as limited identity.
    for node in records.nodes:
        if records.nproducts>=MAX_PRODUCTS or records.noffers>=MAX_OFFERS:break
        if types(node)&{"Offer","AggregateOffer"} and id(node) not in records.offered:
            subjects=[s for s in records.related(node.get("itemOffered")) if human(s.get("name")) and not types(s)]
            if subjects:
                for subject in subjects[:3]:
                    if records.nproducts>=MAX_PRODUCTS:break
                    item=records.product(subject);item["evidenceKind"]="product-metadata"
                    output.append(item)
                continue
            if not human(node.get("name")):continue
            offers=records.offer(node,None)
            if offers:
                records.nproducts+=1
                name=human(node["name"]);row=records.observed("name","Offer name",name,records.loc[id(node)]+".name",conditions="Standalone offer; limited product identity")
                output.append({"name":name,"pageUrl":page_url,"canonicalUrl":records.canonical,"url":link(records.base,node.get("url")),
                               "evidenceKind":"product-metadata","recordLocator":records.loc[id(node)],"fields":[row] if row else [],"variants":[],"offers":offers})
    meta=records.metadata()
    if meta and len(output)<MAX_PRODUCTS:output.append(meta)
    if len(output)==1 and not output[0]["url"] and not records.listed:output[0]["url"]=output[0]["canonicalUrl"] or page_url
    return output

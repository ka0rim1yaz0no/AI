"""Observe an exact US retailer listing and its order restrictions independently of web search."""
import re
from datetime import datetime

from cn_market_charts import ChartPage
from site_crawl import scan_site
from site_products import amount_key, offer_quality
from sources import SourceError, SourceHTTPError


ORIGIN="https://www.myhardwaresupply.com"
LISTING=ORIGIN+"/oxo-good-grips-swivel-vegetable-peeler-swivel-peeler.aspx"
FAQ=ORIGIN+"/store/pg/11-Frequently-Asked-Questions.aspx"
TITLE=r"OXO Good Grips Swivel (?:Vegetable )?Peeler"
IDENTITY=re.compile(r"(?:"+TITLE+r"(?: (?:model )?20081)?|OXO (?:model )?20081|(?:UPC |GTIN )?0?719812200811)",re.I)
SPEC="OXO International Model No 20081 UPC 719812200811"


def eligible(name):
    return bool(IDENTITY.fullmatch(name.strip()))


def read(url,on_page=None):
    scan=scan_site(url,max_pages=1,max_seconds=6,max_bytes=1_700_000,on_page=on_page)
    page=next((p for p in scan["pages"] if p["url"]==url),None)
    if not page:
        issue=next(iter(scan.get("skipped",[])),{})
        if issue.get("httpStatus"):
            raise SourceHTTPError(issue["httpStatus"])
        raise SourceError(issue.get("reason") or "The source did not return its exact public record.")
    return page


def declared_origin(html):
    doc=ChartPage(html).root
    headings=[node for node in doc.elements("div") if node.attrs.get("id")=="desc4-tab"]
    panels=[node for node in doc.elements("div") if node.attrs.get("id")=="desc4" and node.attrs.get("aria-labelledby")=="desc4-tab"]
    if len(headings)==len(panels)==1 and headings[0].text()=="Origin" and panels[0].text()=="China":
        return "China"
    return ""


def order_terms(page):
    lines=page["passages"]
    def answer(question):
        indexes=[i for i,line in enumerate(lines[:-1]) if line==question]
        return lines[indexes[0]+1] if len(indexes)==1 else ""
    lower_48="only ship to the lower 48 Continental United States" in answer("Q) Do you ship Internationally ?")
    minimum_text=answer("Q) Do you have a minimum order size ?")
    minimum=re.match(r"A\) Yes, the minimum order size is \$([0-9]+(?:\.\d\d)?) of product price\. \(this excludes the shipping amount\)",minimum_text)
    return lower_48, amount_key(minimum[1]) if minimum else None


def normalize_offer(offer,stamp):
    def normalized(raw):
        if isinstance(raw,str) and re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}",raw):
            try:
                return datetime.strptime(raw,"%m/%d/%Y").date().isoformat()
            except ValueError:
                pass
        return raw
    fields=[{**field,"value":normalized(field["value"])} if field.get("field")=="priceValidUntil" else field for field in offer["fields"]]
    return offer_quality({**offer,"fields":fields,"priceValidUntil":normalized(offer.get("priceValidUntil"))},stamp)


def observations(name,direction):
    if not eligible(name) or direction not in ("US_CN","CN_US"):
        return [],[]
    origins=[]
    page=read(LISTING,lambda url,body:origins.append(declared_origin(body)) if url==LISTING else None)
    if SPEC not in page["passages"]:
        return [],[]
    matches=[p for p in page["products"] if p.get("canonicalUrl")==LISTING and p.get("url")==LISTING and
             re.fullmatch(TITLE+r"(?: 20081 Swivel Peeler)?",p.get("name",""),re.I) and
             p.get("name") in page["headings"] and p.get("manufacturer","").casefold()=="oxo international" and
             {f["value"] for f in p["fields"] if f["field"]=="mpn"}=={"20081"} and p.get("sku")=="DB619771"]
    if len(matches)!=1:
        return [],[]
    item=matches[0]
    stamp=page["checkedAt"]
    base={"sourceName":"Hardware Supply","source":LISTING,"recordUrl":LISTING,"checkedAt":stamp,"observationDate":stamp[:10],
          "matchedProduct":name,"variant":item["name"],"sku":item["sku"],"mpn":"20081","gtin":"719812200811",
          "brand":"OXO","status":"sourced","displayOnly":True,"actionablePrice":False,"useForCost":False}
    rows=[{**base,"label":"Merchant product identification · UPC","value":base["gtin"],"priceRole":"merchant-product-identity",
           "recordLocator":"Specifications > Model No and UPC","conditions":"Matches the brand, model 20081 and UPC on this retailer’s original item."}]
    if origins==["China"]:
        rows.append({**base,"label":"Merchant-declared manufacturing origin","value":"China","priceRole":"merchant-declared-origin",
                     "recordLocator":"#desc4[aria-labelledby=desc4-tab] (Origin)","conditions":"Manufacturing origin declared by the US seller for model 20081. Shipment-specific customs treatment requires separate evidence."})
    if len(item["offers"])!=1 or not re.search(r"\bPkg Qty: 1\b",item.get("description","")):
        return rows,[]
    offer=item["offers"][0]
    quality=normalize_offer(offer,stamp)
    prices=[f for f in offer["fields"] if f["field"]=="price" and f.get("recordLocator")]
    amount=amount_key(offer.get("price"))
    if (quality["validityStatus"] not in ("unknown","within-window") or quality["availabilityStatus"]!="reported-available" or
        quality["conditionalPrice"] or offer.get("type")!="Offer" or offer.get("seller")!="Hardware Supply" or
        offer.get("currency")!="USD" or not amount or amount<=0 or len(prices)!=1 or amount_key(prices[0]["value"])!=amount):
        return rows,[]
    from evidence_prices import checked
    try:
        policy=read(FAQ)
    except SourceError as exc:
        attempt=checked("Hardware Supply order terms",FAQ,"blocked" if getattr(exc,"status",None)==403 else "unavailable",exc)
        if isinstance(exc,SourceHTTPError): attempt["httpStatus"]=exc.status
        return rows,[attempt]
    domestic,minimum=order_terms(policy)
    detail=checked("Hardware Supply order terms",FAQ,"confirmed" if domestic else "opened-no-match",
                   "Checked domestic delivery coverage and the published order minimum.")
    if not domestic:
        return rows,[detail]
    terms="US retail offer for one carded unit. The seller serves only the lower 48 US states."
    if minimum is not None:
        terms+=f" The merchandise subtotal must be at least USD {minimum:.2f} before shipping."
        rows.append({**base,"priceRole":"merchant-order-minimum","label":"US seller’s minimum merchandise subtotal",
                     "value":f"USD {minimum:.2f}","amount":str(minimum),"currency":"USD","unit":"order","country":"US",
                     "source":FAQ,"recordUrl":FAQ,"recordLocator":"Do you have a minimum order size ?",
                     "checkedAt":policy["checkedAt"],"observationDate":policy["checkedAt"][:10],
                     "conditions":"Whole-order minimum before shipping. This retailer delivers only in the lower 48 US states."})
    else:
        terms+=" The minimum merchandise total could not be confirmed."
    role="us-source-retail-ask" if direction=="US_CN" else "merchant-retail-ask"
    rows.append({**base,"priceRole":role,"label":"US retail asking price","value":f"USD {amount:.2f}","amount":str(amount),"currency":"USD",
                 "unit":"retail unit","packQuantity":1,"country":"US","market":"US retail","recordLocator":prices[0]["recordLocator"],
                 "seller":"Hardware Supply","condition":"New" if str(offer.get("itemCondition")).endswith("/NewCondition") else None,
                 "marketRecordUrl":FAQ,"marketRecordLocator":"Do you ship Internationally ?","orderTermsUrl":FAQ,
                 "orderTermsLocator":"Do you have a minimum order size ?","orderTermsCheckedAt":policy["checkedAt"],
                 "minimumMerchandiseSubtotal":str(minimum) if minimum is not None else None,
                 "standalonePurchase":minimum is not None and amount>=minimum,"conditions":terms,
                 "availabilityStatus":quality["availabilityStatus"],"expiresAt":quality.get("expiresAt")})
    return rows,[detail]

"""Seller-specific reference observations for the exact OXO peeler on other storefronts."""
import re
from datetime import datetime

from cn_market_charts import ChartPage
from hardware_supply import read
from sources import SourceError, SourceHTTPError


KT="https://www.kitchentime.com"
KT_ITEM=KT+"/brands/oxo-good-grips/potato-peeler/?variantId=608421-01"
KT_SHIPPING=KT+"/customer-service/shipping-information/"
NL="https://www.meesterslijpers.nl"
NL_ITEM=NL+"/en/oxo-dunschiller"
NL_SHIPPING=NL+"/en/helpdesk/shipping/shipping-cost-world-wide"
GTIN="719812200811"


def row(page,seller,name,role,label,value,locator,conditions,**scope):
    return {"sourceName":seller,"seller":seller,"recordUrl":page["url"],"source":page["url"],"checkedAt":page["checkedAt"],
            "observationDate":page["checkedAt"][:10],"status":"sourced","recordLocator":locator,"priceRole":role,
            "label":label,"value":value,"variant":"OXO Good Grips Swivel Peeler","gtin":GTIN,"matchedProduct":name,
            "conditions":conditions,"useForCost":False,"displayOnly":True,"actionablePrice":False,**scope}


def policy_page(seller,url,inspect):
    from evidence_prices import checked
    try:
        page=read(url,inspect)
    except SourceError as exc:
        check=checked(seller+" delivery policy",url,"blocked" if getattr(exc,"status",None)==403 else "unavailable",exc)
        if isinstance(exc,SourceHTTPError):
            check["httpStatus"]=exc.status
        return None,[check]
    return page,[]


def kitchen_time(name,direction):
    page=read(KT_ITEM)
    matches=[p for p in page["products"] if p.get("sku")=="608421-01" and p.get("name")=="Potato peeler, Black stainless steel"
             and {f["value"].casefold() for f in p["fields"] if f["field"]=="brand"}=={"oxo good grips"}
             and {f["value"] for f in p["fields"] if f["field"].startswith("gtin")}=={GTIN}]
    if len(matches)!=1 or len(page["products"])!=1:
        return [],[]
    rows=[]
    def add(role,label,value,locator,conditions):
        rows.append(row(page,"KitchenTime",name,role,label,value,locator,conditions,sku="608421-01"))
    offers=[o for o in matches[0]["offers"] if o.get("type")=="Offer"]
    statuses={"BackOrder":"Backorder","InStock":"In stock","OutOfStock":"Out of stock","PreOrder":"Preorder"}
    if len(offers)==1 and (status:=statuses.get(str(offers[0].get("availability")).rsplit("/",1)[-1])):
        add("alternate-seller-availability","KitchenTime listing availability",status,offers[0]["recordLocator"]+".availability",
            "Reported for this independent storefront and variant. Current stock at another seller requires its own record.")
    weights=[m[1] for line in page["passages"] if (m:=re.fullmatch(r"Gross weight \(kg\) (\d+(?:\.\d+)?)",line))]
    if len(weights)==1 and 0<float(weights[0])<100:
        add("alternate-listing-gross-weight","KitchenTime product gross weight",weights[0]+" kg","Product details > Gross weight (kg)",
            "Gross weight for this retailer’s item. Its outer shipping carton, billable weight and other sellers’ packaging are unconfirmed.")
    destination="China" if direction=="US_CN" else "United States"
    covered=[]
    def inspect(url,body):
        if url==KT_SHIPPING:
            covered.extend(node.text() for node in ChartPage(body).root.elements("p")
                           if node.text().startswith("Albania, Australia, Austria, Belgium,"))
    policy,checks=policy_page("KitchenTime",KT_SHIPPING,inspect)
    if policy:
        lines=policy["passages"]
        countries={c.strip(" .*") for text in covered for c in text.split(",")}
        if (destination in countries and any("exact shipping cost" in line and "at checkout" in line for line in lines)
                and any("not included in your payment at checkout" in line and "buyer" in line for line in lines)):
            rows.append(row(policy,"KitchenTime",name,"alternate-seller-delivery-policy","KitchenTime delivery coverage",
                            destination+" listed; shipping calculated at checkout","Shipping destinations; Shipping costs; Customs & duties",
                            "Store-wide destination coverage. Buyer pays applicable import charges. Product eligibility, dispatch country and the parcel charge require a shipment-specific record.",
                            listingUrl=KT_ITEM,sku="608421-01"))
    return rows,checks


def dutch_schedule(body):
    doc=ChartPage(body).root
    dated={m[1] for node in doc.elements() if node.tag in ("time","p","small","em","span") and
           (m:=re.fullmatch(r"Updated on (\d{2}/\d{2}/\d{4})",node.text()))}
    rows=[]
    for tr in doc.elements("tr"):
        cols=[td.text() for td in tr.elements("td")]
        if len(cols)==3:
            rows.append(cols)
    return dated,rows


def meesterslijpers(name,direction):
    page=read(NL_ITEM)
    product_tables=[t["rows"] for t in page["tables"] if t.get("rows",[])[:1]==[["Product Details"]]]
    if ("Oxo Thin Peeler" not in page["headings"] or len(product_tables)!=1 or
            [r[1:] for r in product_tables[0] if r and r[0]=="EAN"]!=[[GTIN]]):
        return [],[]
    seller="Meesterslijpers"
    rows=[row(page,seller,name,"alternate-seller-availability","Meesterslijpers exact listing","Matching product record",
              "Product Details > EAN","The exact product is listed. The reader did not establish a current stock-backed price for the destination.")]
    schedule=[]
    policy,checks=policy_page(seller,NL_SHIPPING,lambda url,body:schedule.append(dutch_schedule(body)) if url==NL_SHIPPING else None)
    if not policy or len(schedule)!=1:
        return rows,checks
    dates,table=schedule[0]
    if len(dates)!=1:
        return rows,checks
    try:
        day=datetime.strptime(dates.pop(),"%d/%m/%Y").date()
        age=(datetime.fromisoformat(policy["checkedAt"][:10]).date()-day).days
    except ValueError:
        return rows,checks
    if not 0<=age<=366:
        return rows,checks
    if direction=="US_CN":
        qualified=[cells for cells in table if re.search(r"(?:^| · )China(?: · |$)",cells[0]) and "Knives and sharpening products only." in cells[0]]
        if len(qualified)!=1:
            return rows,checks
        value="China schedule excludes this peeler"
        locator="Worldwide shipping table > China > Knives and sharpening products only"
        conditions="The Dutch store lists knives and sharpening products for this destination. It requests a separate enquiry for other products."
    else:
        qualified=[cells for cells in table if cells[0].startswith("United States") and "Log in to see prices including import duties." in cells[0]]
        if len(qualified)!=1:
            return rows,checks
        _,charge,threshold=qualified[0]
        rate=re.fullmatch(r"€\s*(\d+(?:[.,]\d{1,2})?)",charge)
        minimum=re.fullmatch(r"from €\s*(\d+(?:[.,]\d{1,2})?)",threshold)
        if not rate or not minimum:
            return rows,checks
        value=f"US delivery EUR {rate[1]} below EUR {minimum[1]}"
        locator="Worldwide shipping table > United States > Shipping / Free"
        conditions="This is the Dutch store’s shipping schedule. It requires login for duty-inclusive US pricing. Dispatch from China and a parcel-specific quote have not been established."
    rows.append(row(policy,seller,name,"alternate-seller-delivery-policy",seller+" delivery coverage",value,locator,
                    conditions,listingUrl=NL_ITEM,publicationDate=day.isoformat(),policyObservationDate=day.isoformat()))
    return rows,checks

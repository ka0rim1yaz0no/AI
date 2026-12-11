"""Destination-scoped duty-paid offers from approved eBay Browse access."""
from datetime import timedelta
from decimal import Decimal
import http.client
import re
import time
from urllib.parse import parse_qs, quote, urlencode, urlsplit

import ebay_auto
import ebay_listings
from completed_sale_records import identity
from delivered_offers import DELIVERED, FREIGHT, PREPAID, cash, components
from delivery_scope import PORTLAND_ZIP
from product_variants import VARIANT_FIELDS, same_variant_details
from site_crawl import Robots
from site_products import boundary
from sources import Page, SourceError, SourceHTTPError, now, read_public
from tradelane_identity import merchandise_type
from tradelane_shipping import OREGON, TAX, _shared_record


POLICY_HOST = "https://export.ebay.com"
DDP_POLICY = POLICY_HOST + "/sea-en/fees-regulations-policies/ebay-policies/shipping-policy/"
SELLER_GUIDANCE = POLICY_HOST + "/en/resources/important-updates/us-tariffs/"
BROWSE_DOCS = "https://developer.ebay.com/api-docs/buy/static/api-browse.html"
POLICY_EFFECTIVE = "2025-06-13"
SERVICES = {"usstandardsppedpak", "usexpeditedsppedpak", "usexpressspeedpak",
            "ebayspeedpakstandard", "ebayspeedpakexpedited", "ebayspeedpakexpress"}
SPECIAL_TAX = re.compile(r"\b(?:alcohol|beer|wine|spirits|whisk[ey]+|vodka|cigarettes?|tobacco|vape|nicotine|"
                         r"cannabis|marijuana|gasoline|diesel|automobile|vehicle|motorcycle|suv)\b", re.I)
CARD_NUMBER = re.compile(r"\b([a-z0-9]{2,6})\s*[-# ]\s*([0-9][0-9a-z]{0,6})\b", re.I)


def listing_id(url):
    link = ebay_listings.capture_url(url) if isinstance(url, str) else None
    if link:
        return "v1|" + link[0] + "|" + parse_qs(urlsplit(link[1]).query).get("var", ["0"])[0]
    return None


def listing_url(value):
    _, item, variation = value.split("|")
    return ebay_listings.WEB + "/itm/" + item + (f"?var={variation}" if variation != "0" else "")


def traits(item):
    values = {}
    for row in ebay_auto.array(item.get("localizedAspects")):
        if isinstance(row, dict) and row.get("name") and row.get("value"):
            values.setdefault(identity(row["name"]), set()).add(identity(row["value"]))
    return values


def same_product(item, product, anchors, condition):
    title = item.get("title")
    name = product["name"]
    if not isinstance(title, str) or merchandise_type(title) - merchandise_type(name):
        return None
    facts = traits(item)
    gtin = {identity(item.get("gtin"))} | facts.get("upc", set()) | facts.get("ean", set())
    model = facts.get("mpn", set()) | facts.get("manufacturer part number", set()) | facts.get("model", set())
    brand = facts.get("brand", set())
    card_anchors = [r for r in anchors if r.get("marketplace") == "mana-pool-us" and r.get("status") == "sourced"
                    and r.get("priceRole") == "marketplace-completed-sale" and r.get("variant") and r.get("bundleKey")]
    if card_anchors:
        # Match the catalog edition, language and finish. A shortened marketplace
        # title such as "Chinese-Regular" does not identify a Chinese language variant.
        for anchor in card_anchors:
            parts = anchor["variant"].split(" · ")
            if len(parts) != 4 or item.get("conditionId") != "4000":
                continue
            card, edition, language, finish = parts
            code = CARD_NUMBER.fullmatch(edition)
            signals = " " + identity(title + " " + " ".join(v for items in facts.values() for v in items)) + " "
            card_no = " " + identity(code.group()) + " " if code else None
            language = identity(language)
            languages = {language, " ".join(reversed(language.split()))}
            correct_language = any(f" {value} " in signals for value in languages)
            if language in {"simplified chinese", "traditional chinese"}:
                contrary = "traditional" if language.startswith("simplified") else "simplified"
                correct_language = correct_language and f" {contrary} " not in signals
            correct_finish = (bool(re.search(r"\b(?:non foil|nonfoil|regular)\b",signals))
                              and not re.search(r"(?<!non )\bfoil\b|\betched\b", signals)
                              if identity(finish) in {"non foil","nonfoil"} else f" {identity(finish)} " in signals)
            if (card_no and f" {identity(card)} " in signals and card_no in signals and correct_language and correct_finish
                    and not re.search(r"\b(?:lot|playset|proxy|reprint|graded|artist proof)\b",identity(title))
                    and condition.casefold() == str(anchor.get("condition","")).casefold()):
                return {k: anchor[k] for k in ("variant","brand","mpn","gtin","bundleKey","condition") if anchor.get(k)}
        return None
    candidates = [product, *(r for r in anchors if r.get("status") == "sourced" and r.get("packQuantity") == 1
                            and r.get("variant") and identity(r["variant"]) == identity(name))]
    detail = {"name":title,**{field:next(iter(facts[field])) for field in VARIANT_FIELDS if len(facts.get(field, ())) == 1}}
    for candidate in candidates:
        item_name = candidate.get("variant") or name
        item_condition = candidate.get("condition") or product.get("condition") or "new"
        if (identity(condition) != identity(item_condition) or candidate.get("packQuantity") not in (None, 1, "1")
                or not same_variant_details(candidate,detail)):
            continue
        if (candidate.get("gtin") and identity(candidate["gtin"]) in gtin or
                candidate.get("mpn") and identity(candidate["mpn"]) in model and
                candidate.get("brand") and identity(candidate["brand"]) in brand and identity(item_name) == identity(title) or
                not any(candidate.get(k) for k in ("gtin","mpn","bundleKey")) and identity(item_name) == identity(title)):
            return {"variant": item_name, "condition": condition,
                    **{k: candidate[k] for k in ("brand","mpn","gtin","bundleKey",*VARIANT_FIELDS) if candidate.get(k)}}
    return None


def speedpak_option(item, postal_code):
    options = []
    for index, option in enumerate(ebay_auto.array(item.get("shippingOptions"))):
        if not isinstance(option, dict):
            continue
        where = option.get("shipToLocationUsedForEstimate") or {}
        price = ebay_auto.usd(option.get("shippingCost"))
        service = re.sub(r"[^a-z0-9]+", "", str(option.get("shippingServiceCode","")).lower())
        if (isinstance(where, dict) and price is not None and where.get("country") == "US" and
                where.get("postalCode") == postal_code and type(option.get("quantityUsedForEstimate")) is int and
                option["quantityUsedForEstimate"] == 1 and service in SERVICES and
                not any(option.get(k) for k in ("importCharges","customsCharges","pickUpLocation"))):
            options.append((Decimal(price), index, option["shippingServiceCode"]))
    return min(options, default=None)


def validate_offer(item_id, item, product, anchors, postal_code, checked):
    link_id = listing_id(item.get("itemWebUrl"))
    if item.get("itemId") != item_id or not link_id or link_id.split("|")[1] != item_id.split("|")[1] or (
            not link_id.endswith("|0") and link_id != item_id):
        raise SourceError("The Browse item and listing ID did not agree.")
    end = boundary(item.get("itemEndDate"))
    location = item.get("itemLocation") or {}
    stock = ebay_auto.array(item.get("estimatedAvailabilities"))
    if (not isinstance(location, dict) or location.get("country") != "CN" or "FIXED_PRICE" not in ebay_auto.array(item.get("buyingOptions"))
            or item.get("lotSize") not in (None, 1) or isinstance(item.get("lotSize"),bool)
            or item.get("primaryItemGroup") and item_id.endswith("|0")
            or item.get("itemEndDate") and (not end or end <= checked)
            or not stock or any(not isinstance(row, dict) or row.get("estimatedAvailabilityStatus") not in
                               {"IN_STOCK","LIMITED_STOCK"} for row in stock)):
        raise SourceError("The offer is not a current fixed-price single unit shipping from Mainland China.")
    seller = (item.get("seller") or {}).get("username") if isinstance(item.get("seller"),dict) else None
    condition = "new" if item.get("conditionId") == "1000" else str(item.get("condition") or "").strip()
    if item.get("conditionId") == "4000" and re.search(r"\bnear mint\b", str(item.get("title")), re.I):
        # Trading card listings use an ungraded status with a separate condition.
        card_conditions = traits(item).get("card condition", set())
        if (condition.casefold() in {"ungraded","near mint or better","ungraded near mint or better"} and
                not card_conditions - {"near mint","near mint or better"} and
                not re.search(r"\b(?:not near mint|lightly played|heavily played|damaged)\b",identity(item["title"]))):
            condition = "Near Mint"
    variant = same_product(item,product,anchors,condition)
    price = ebay_auto.usd(item.get("price"))
    freight = speedpak_option(item,postal_code)
    if not variant or not seller or not price or Decimal(price) <= 0:
        raise SourceError("The listing did not establish a matching variant, condition, seller and USD price.")
    if not freight:
        raise SourceError(f"No supported eBay SpeedPAK service was returned for one unit to ZIP {postal_code}.")
    if Decimal(price) + freight[0] >= 2500:
        raise SourceError("The order falls outside the published eBay duty-paid policy limit.")
    if SPECIAL_TAX.search(variant["variant"]):
        raise SourceError("This product may have a separate Oregon tax. A checkout record is required.")
    return variant, seller, location, Decimal(price), freight, end


def policy_text(url, deadline):
    if url not in (DDP_POLICY, SELLER_GUIDANCE, TAX):
        raise SourceError("Only the published route and tax rules can support an eBay quote.")
    host = "https://" + urlsplit(url).hostname

    def load():
        def guard(target):
            # This helper is only called for the three fixed public policy pages.
            if target not in (url, host + "/robots.txt"):
                raise SourceError("The publisher did not allow this policy lookup.")
        robots = read_public(host+"/robots.txt", guard=guard, until=deadline, limit=150_000)[1]
        if not re.search(r"^\s*User-agent\s*:",robots,re.I|re.M) or not Robots(robots).allows(url):
            raise SourceError("The publisher's crawling policy could not be confirmed.")
        page = Page()
        page.feed(read_public(url, guard=guard, until=deadline, limit=1_200_000)[1])
        return " ".join(" ".join(page.parts).split()).casefold().replace("’","'")
    return _shared_record(url, load)


def policy_proof(deadline):
    rules = policy_text(DDP_POLICY,deadline)
    tariff = policy_text(SELLER_GUIDANCE,deadline)
    tax = policy_text(TAX,deadline)
    if not all(re.search(proof,rules) for proof in (r"13th june[' ]+2025",r"less than us\$2,500 \(including shipping costs\)",
               r"all shipments use delivered duty paid")) or "speedpak from china, buyers will see prices that include all tariffs and fees" not in tariff:
        raise SourceError("The current eBay policy did not confirm prepaid tariffs for the selected China shipment.")
    if "doesn't have a general sales or use/transaction tax" not in tax:
        raise SourceError("Oregon's tax terms could not be confirmed for this estimate.")


def evidence(item_id, endpoint, verified, subject, stamp, postal_code):
    variant, seller, location, price, (freight, option, service), listing_end = verified
    expires = boundary(stamp) + timedelta(hours=3)
    if listing_end:
        expires = min(expires, listing_end)
    common = {"recordUrl":listing_url(item_id),"sourceName":"eBay Browse · "+seller,"checkedAt":stamp,
              "observationDate":stamp[:10],"evidenceMode":"ebay-browse-portland","expiresAt":expires.isoformat(),
              "platform":"eBay","offerRecordEndpoint":endpoint,"variantId":item_id,"matchedSubject":subject, **variant,
              "packQuantity":1,"quantity":1,"country":"US","currency":"USD","shipsFromCountry":"CN",
              "shippingOrigin":location.get("city") or "Mainland China","postalCode":postal_code,"destinationRegion":"Portland, OR",
              "route":"CN_US","seller":seller,"status":"sourced","displayOnly":True,"useForCost":False,
              "availabilityStatus":"reported-available"}
    goods = {**common,"priceRole":"merchant-retail-ask","crossBorderOffer":True,"label":"China seller’s eBay asking price",
             "amount":str(price),"value":cash("USD",price),"unit":"USD per listing unit",
             "recordLocator":item_id+" · price","conditions":"One in-stock fixed-price listing unit."}
    shipping = {**common,"priceRole":FREIGHT,"label":"eBay SpeedPAK shipping to Portland "+postal_code,
                "recordLocator":f"{item_id} · shippingOptions[{option}] · shippingCost, quantity and destination",
                "shippingTerms":service,"amount":str(freight),"value":cash("USD",freight),"unit":"USD per order",
                "conditions":f"Browse API returned this service for one unit to ZIP {postal_code}."}
    policy = {**common,"recordUrl":DDP_POLICY,"sourceName":"eBay seller export policy","termsInForceSince":POLICY_EFFECTIVE,
              "observationDate":None,"recordLocator":"Mainland China to US · under $2,500 including shipping · rule 3",
              "label":"eBay route policy","value":"Delivered duty paid required",
              "conditions":"Current policy was reopened. eBay lists this rule as effective June 13, 2025."}
    customs = {**common,"priceRole":PREPAID,"label":"Import duty and clearance","value":"Included under eBay shipping policy",
               "unit":"one delivered order","recordLocator":"What you need to know · SpeedPAK from China tariff and fee scope",
               "recordUrl":SELLER_GUIDANCE,"sourceName":"eBay export guidance",
               "conditions":"This service includes applicable import charges. eBay does not itemize a duty amount."}
    tax = {**common,"recordUrl":TAX,"sourceName":"Oregon Department of Revenue","recordLocator":"About sales tax in Oregon",
           "label":"Oregon general sales tax","value":"No general sales tax"}
    operands = components(goods,shipping,policy,customs,tax)
    landed = {**common,"priceRole":DELIVERED,"status":"calculated","label":"eBay duty-paid delivered estimate to Portland",
              "amount":str(price+freight),"value":cash("USD",price+freight),"unit":"USD per delivered order",
              "recordLocator":f"{item_id} · price and shippingOptions[{option}] plus eBay policy",
              "conditional":True,"taxTreatment":"Import charges included",
              "formula":f"{cash('USD', price)} item + {cash('USD', freight)} shipping = {cash('USD', price+freight)}",
              "conditions":"One exact unit from Mainland China. The selected SpeedPAK service includes customs under published policy. Confirm the final checkout total before purchasing.",
              "calculationInputs":operands}
    return [goods, shipping, customs, landed]


def duty_paid_lookup(product, direction, *, quantity=1, postal_code=PORTLAND_ZIP, product_urls=(), anchors=()):
    result = {"rows":[],"attempts":[]}
    name = product.get("name","")
    if direction != "CN_US" or type(quantity) is not int or quantity != 1 or postal_code != PORTLAND_ZIP or not name:
        return result
    stamp = now()
    ids = dict.fromkeys(i for url in product_urls if (i := listing_id(url)))

    def report(url, status, reason):
        result["attempts"].append({"sourceName":"eBay Browse API","url":url,"status":status,"reason":str(reason),"checkedAt":stamp})

    if not ebay_auto.configured():
        report(listing_url(next(iter(ids))) if ids else BROWSE_DOCS, "requires-approved-api",
               f"eBay Browse is not configured. A current price and one-unit SpeedPAK quote for ZIP {postal_code} require approved Browse access or a dated checkout record.")
        return result
    deadline = time.monotonic() + 15
    # Catalogue queries exclude private prompts and addresses. Look up a safe product label only.
    if re.fullmatch(r"[\w .,+'/()×#-]{2,170}",name) and not re.search(r"\b(?:password|e-?mail|my address|phone number|token)\b",name,re.I):
        criteria = f"buyingOptions:{{FIXED_PRICE}},itemLocationCountry:CN,deliveryCountry:US,deliveryPostalCode:{postal_code}"
        try:
            _, body = ebay_auto.browse_record("item_summary/search?"+urlencode({"q":name,"filter":criteria,"limit":"8"}),
                                               deadline=deadline,shipping=True,postal_code=postal_code)
            for hit in ebay_auto.array(body.get("itemSummaries")):
                if isinstance(hit,dict) and not hit.get("priorityListing"):
                    item_id = hit.get("itemId")
                    if isinstance(item_id,str) and re.fullmatch(r"v1\|\d{9,15}\|\d{1,18}",item_id):
                        ids.setdefault(item_id)
        except SourceError as exc:
            report(BROWSE_DOCS,"unavailable",exc)
            if isinstance(exc,SourceHTTPError) and exc.status in (401,403,429):
                return result
    confirmed = []
    for item_id in list(ids)[:4]:
        url = listing_url(item_id)
        try:
            endpoint, item = ebay_auto.browse_record("item/"+quote(item_id,safe="")+"?quantity_for_shipping_estimate=1",
                                                      deadline=deadline,shipping=True,postal_code=postal_code)
            record = validate_offer(item_id,item,product,anchors,postal_code,boundary(stamp))
            confirmed.append((item_id,endpoint,record))
        except SourceError as exc:
            report(url,"unavailable" if isinstance(exc,SourceHTTPError) else "opened-no-match",exc)
            if isinstance(exc,SourceHTTPError) and exc.status in (401,403,429):
                break
    if not confirmed:
        if not result["attempts"]:
            report(BROWSE_DOCS,"opened-no-match","No matching Mainland China eBay offer was returned.")
        return result
    try:
        policy_proof(deadline)
    except (SourceError, OSError, ValueError, http.client.HTTPException) as exc:
        report(DDP_POLICY,"unavailable",exc if isinstance(exc,SourceError) else "The standing shipping or tax policy could not be reopened.")
        return result
    for item_id,endpoint,record in confirmed:
        result["rows"].extend(evidence(item_id,endpoint,record,name,stamp,postal_code))
        report(listing_url(item_id),"confirmed",f"Verified one exact unit, fixed USD price and duty-paid SpeedPAK delivery estimate to ZIP {postal_code}.")
    return result

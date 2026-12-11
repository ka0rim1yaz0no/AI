"""Describe what each record establishes and whether its dates support current costs."""
import calendar
import re
from datetime import date, datetime, time, timezone, timedelta
from urllib.parse import urlsplit


UTC = timezone.utc
COSTS = {"unitPrice","sellingPrice","fx","dutyRate","additionalRate","taxRate","freight","insurance","fees","sellingFee",
         "fulfillment","customsValue","taxBase","recoveryRate","recoveryAmount"}
LIVE_OFFER_ROLES = {"merchant-retail-ask", "china-seller-ask", "us-source-retail-ask", "county-retail-ask",
                    "merchant-buyer-shipping", "exact-international-freight", "ebay-browse-observation"}
PUBLISHERS = {
    "zol.com.cn":"ZOL / ZDC", "census.gov":"U.S. Census Bureau", "worldbank.org":"World Bank",
    "usitc.gov":"U.S. International Trade Commission", "cbp.gov":"U.S. Customs and Border Protection",
    "un.org":"United Nations", "stats.gov.cn":"National Bureau of Statistics of China", "ecb.europa.eu":"European Central Bank",
    "federalreserve.gov":"Federal Reserve Board", "ebay.com":"eBay", "npc.gov.cn":"National People’s Congress of China",
    "apple.com":"Apple", "shopify.github.io":"Shopify",
}
LABELS = {"expired":"Validity ended", "future":"Future-dated", "stale":"Recheck required",
          "date-unknown":"Date unconfirmed", "historical":"Historical observation", "observed":"Observed on the source",
          "cached":"Previously checked", "dated":"Dated publisher record", "user-provided":"User-provided",
          "calculated":"Calculated", "reference":"Versioned reference", "directory":"Source directory",
          "unverified":"No attributable record"}
DATE_TOKEN = r"\d{4}-\d{2}-\d{2}(?:[Tt]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:[Zz]|[+-]\d{2}:?\d{2})?)?"


def stamp_value(mapping,*keys):
    for key in keys:
        value = mapping.get(key)
        if isinstance(value,(str,int)) and not isinstance(value,bool) and str(value).strip():
            return str(value).strip()[:180]
    return None


def instant(value, end=False):
    """Date-only validity includes the whole printed UTC day; timestamps retain their offset."""
    value = str(value or "").strip()
    try:
        if re.fullmatch(r"\d{4}(?:-\d{2})?(?:-\d{2})?",value):
            parts = [int(n) for n in value.split("-")]
            year = parts[0]
            month = parts[1] if len(parts)>1 else (12 if end else 1)
            day = parts[2] if len(parts)>2 else (calendar.monthrange(year,month)[1] if end else 1)
            return datetime.combine(date(year,month,day), time.max if end else time.min,UTC)
        if re.fullmatch(DATE_TOKEN,value,re.I):
            parsed = datetime.fromisoformat(value.upper().replace("Z","+00:00"))
            return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        pass
    return None


def period_starts(value):
    """Recognize common printed periods without assigning the retrieval date to the statistic."""
    value = str(value or "").strip()
    first = re.match(r"^(\d{4}(?:-\d{2})?(?:-\d{2})?)(?:\s*(?:to|至|/|–|—)\s*\d|$)",value,re.I)
    if first:
        return instant(first[1])
    years = re.findall(r"\b(?:19|20)\d{2}\b",value)
    months = {name.casefold():number for number in range(1,13) for name in (calendar.month_abbr[number],calendar.month_name[number])}
    start = re.match(r"^([A-Za-z]+)\b",value)
    if years and start and start[1].casefold() in months:
        return datetime(int(years[0]),months[start[1].casefold()],1,tzinfo=UTC)
    return None


def host_for(url):
    try:
        return urlsplit(str(url or "")).hostname or ""
    except ValueError:
        return ""


def publisher_name(host, url, document):
    if host == "github.com" and str(url).startswith("https://github.com/Shopify/product-taxonomy/"):
        return "Shopify"
    for suffix,name in PUBLISHERS.items():
        if host == suffix or host.endswith("."+suffix):
            return name
    return stamp_value(document,"publisher","provider") or host or None


def scoped_date(row, evidence, document, keys):
    # Offer dates may only transfer from the matching individual offer, never its sibling.
    return stamp_value(row,*keys) or stamp_value(evidence,*keys) or stamp_value(document,*keys)


def term_date(row, *labels):
    conditions = str(row.get("conditions") or "")[:3000]
    choices = "|".join(re.escape(v) for v in labels)
    match = re.search(r"(?:^|[\s·.;])(?:"+choices+r")\s*(?::|：)?\s*("+DATE_TOKEN+r")\b",conditions,re.I)
    return match[1] if match else None


def offer_dates(row, doc):
    if row.get("label") not in ("Listed asking price","挂牌要价") or not row.get("variant"):
        return {}
    matches = [offer for offer in doc.get("offers",[]) if isinstance(offer,dict) and
               (offer.get("name") or doc.get("title")) == row["variant"] and
               (not row.get("sku") or row["sku"] == offer.get("sku")) and
               (not offer.get("currency") or not row.get("currency") or offer["currency"] == row["currency"]) and
               re.search(r"(?<![\d.])"+re.escape(str(offer.get("price") or ""))+r"(?![\d.])",str(row.get("value") or ""))]
    return matches[0] if len(matches)==1 else {}


def assess(row, evidence, doc, report, field=None, as_of=None):
    as_of = as_of or datetime.now(UTC)
    url = evidence.get("recordUrl") or evidence.get("referenceUrl")
    host = host_for(url)
    kind = evidence.get("kind","missing")
    user = kind == "user-evidence"
    calc = kind == "calculation"
    publisher = "User-supplied record" if user else publisher_name(host,url,doc)
    label = str(row.get("label") or "").lower()
    check = stamp_value(evidence,"checkedAt") or stamp_value(row,"checkedAt")
    observed = scoped_date(row,evidence,{},("observationDate",))
    effective = scoped_date(row,evidence,{},("effectiveDate","quoteDate"))
    published = scoped_date(row,evidence,{} if user else doc,("publicationDate","publishedDate","datePublished"))
    modified = stamp_value(doc,"pageModifiedDate") if not user else None
    disagreements = {} if user else {k:[str(v)[:60] for v in values[:10]] for k,values in (doc.get("dateDisagreements") or {}).items()
                                     if k in ("publicationDate","pageModifiedDate") and isinstance(values,list)}
    if "publicationDate" in disagreements and not (row.get("publicationDate") or evidence.get("publicationDate")):
        published=None
    if "pageModifiedDate" in disagreements:
        modified=None
    offer = offer_dates(row,doc)
    valid_until = scoped_date(row,evidence,offer,("expiresAt","validUntil","priceValidUntil","validThrough","expiry"))
    valid_from = scoped_date(row,evidence,offer,("validFrom","availabilityStarts"))
    valid_until = valid_until or term_date(row,"priceValidUntil","validThrough","valid until","valid through","expires")
    valid_from = valid_from or term_date(row,"validFrom","valid from")
    raw_metric = str(row.get("field") or "")
    if raw_metric in ("priceValidUntil","validThrough"):
        valid_until = valid_until or stamp_value(row,"value")
    if raw_metric=="validFrom":
        valid_from = valid_from or stamp_value(row,"value")
    rank = report.get("chinaTrend") or {}
    is_rank = bool(rank and rank.get("chartUrl")==url)
    live_offer = row.get("priceRole") in LIVE_OFFER_ROLES
    is_listing = bool(row.get("siteField") or doc.get("websiteRecord") or offer or live_offer or label in ("listed asking price","挂牌要价"))
    is_price = bool(field in COSTS or live_offer or raw_metric in ("price","offerPrice","highPrice","lowPrice","minPrice","maxPrice","availability") or
                    re.search(r"asking price|shipment quote|挂牌要价",label))
    is_fx = field=="fx" or "reference cross-rate" in label
    is_series = (any(host==d or host.endswith("."+d) for d in ("worldbank.org","census.gov","comtradeapi.un.org","stats.gov.cn")) and
                 bool(re.search(r"series|trade|imports|exports|consumption|retail sales|growth|calendar year|annual|month",label+" "+str(evidence.get("unit") or ""),re.I)))
    is_series = is_series or bool(doc.get("period") and label in ("published marketplace metric","发布的市场指标"))
    period = stamp_value(evidence,"period","observationPeriod") or stamp_value(row,"period","observationPeriod")
    if is_series:
        period = period or stamp_value(doc,"period") or effective or observed
    if is_rank:
        period = rank.get("period")
    checked = instant(check)
    begins, ends = instant(valid_from), instant(valid_until,True)
    observation_moment, effective_moment, pub_moment = instant(observed), instant(effective), instant(published)
    fresh_check = bool(checked and 0 <= (as_of-checked).total_seconds() <= 86400)
    use = field in COSTS
    def finding(status,detail,eligible=False,basis=None):
        return {"status":status,"label":LABELS[status],"publisher":publisher,"publisherHost":host or None,
                "checkedAt":check,"observationDate":observed,"effectiveDate":effective,"publicationDate":published,
                "validUntil":valid_until,"validFrom":valid_from,"period":period,"periodStart":(rank.get("periodStart") if is_rank else row.get("periodStart")),
                "periodEnd":(rank.get("periodEnd") if is_rank else row.get("periodEnd")),"pageModifiedDate":modified,
                "dateDisagreements":disagreements,"detail":detail + (" The page declares conflicting dates; the disputed date remains unconfirmed." if disagreements else ""),
                "useForCurrentCost":bool(eligible and use),"basis":basis or kind,
                "validityStatus":row.get("validityStatus"),"availabilityStatus":row.get("availabilityStatus")}
    if kind in ("directory","missing"):
        return finding("directory" if kind=="directory" else "unverified",
                       "A reference or search link identifies where to look. This figure has no attributable underlying record.")
    if calc and not url and not publisher:
        publisher="AI/SSISTLY"
    if row.get("validityStatus")=="conflicting-or-invalid":
        return finding("date-unknown","The offer declares conflicting or invalid validity terms. Resolve them on the underlying record.")
    if valid_until and not ends or valid_from and not begins:
        return finding("date-unknown","The stated validity date could not be interpreted. Confirm the publisher’s original terms.")
    if begins and ends and ends < begins:
        return finding("date-unknown","The validity end precedes its start. Confirm both dates at the source.")
    if (ends and ends < as_of) or row.get("validityStatus")=="expired":
        return finding("expired",f"The stated validity ended on {valid_until}. Keep this as a past observation and request a renewed quote.")
    record_day=as_of.astimezone(timezone(timedelta(hours=8))).date() if row.get("chartTiming") or is_rank else None
    if row.get("releaseDate") and (launch := report.get("launchResearch")) and row.get("country")==launch.get("targetMarket"):
        from manufacturer_releases import local_day
        record_day=local_day(launch["targetMarket"],as_of,launch.get("timezone"))
    def ahead(moment,raw):
        if not moment:
            return False
        if record_day and re.fullmatch(r"\d{4}-\d{2}-\d{2}",str(raw or "")):
            return moment.date()>record_day
        return moment>as_of
    period_start=period_starts(period)
    future_period=bool(period_start and (period_start.date()>record_day if record_day else period_start>as_of))
    if row.get("validityStatus")=="future" or future_period or any(ahead(moment,raw) for moment,raw in
            ((begins,valid_from),(effective_moment,effective),(observation_moment,observed),(pub_moment,published),(checked,check))):
        return finding("future","A stated start, observation, publication or check date is still ahead. The record cannot establish a current figure.")
    if user:
        return finding("user-provided","This value came from the supplied material. It can be used as a scenario assumption, subject to its dates and terms.",True)
    if row.get("chartTiming"):
        timing=row["chartTiming"]
        details={"today":("dated","The publisher dates this chart to the stated China calendar day."),
                 "recent":("historical","The chart records a recent dated snapshot. See its original date."),
                 "rolling":("date-unknown","The publisher labels the rolling window. Its precise cutoff is unconfirmed."),
                 "undated":("date-unknown","The chart was opened, but its measurement date is unknown."),
                 "previous":("cached","The live recheck was unavailable. This is the earlier capture."),
                 "historical":("historical","This chart covers an earlier period."),
                 "conflicting":("date-unknown","The reported chart dates conflict."),
                 "future":("future","The stated chart date is in the future.")}
        status,detail=details.get(timing,("date-unknown","The chart’s measurement date is unconfirmed."))
        if row.get("cached") and timing!="previous":
            detail+=" Reused the source capture from the displayed check time."
        return finding(status,detail)
    if is_fx:
        if not effective_moment:
            return finding("date-unknown","The exchange-rate observation needs a dated original record.")
        if (as_of.date()-effective_moment.date()).days>7:
            return finding("stale","The FX observation is more than seven days old. Obtain the applicable payment or valuation rate.")
        return finding("calculated" if calc else "dated","A dated publisher observation supports the reference rate. Payment fees and spreads are separate.",True)
    if calc:
        return finding("calculated","This is arithmetic on the stated inputs. The calculation inherits their scope and validity.",bool(not is_price or evidence.get("recordUrl")))
    if is_rank:
        if rank.get("measurementStatus")=="unknown":
            return finding("date-unknown","The publisher displays this model in its first row. Its measurement dates are unconfirmed, so today's leader remains unverified.")
        if rank.get("measurementStatus")=="future":
            return finding("future","The chart’s stated measurement dates are ahead of this check. It does not establish today’s result.")
        if rank.get("measurementStatus")=="historical":
            return finding("historical",f"The publisher’s displayed chart covers {period}; the check time does not make it a current measurement.")
        if rank.get("measurementStatus")=="conflicting":
            return finding("date-unknown","The chart’s stated start and end dates conflict. Its measurement period remains unconfirmed.")
        if not checked:
            return finding("date-unknown","The chart row has no dated capture. Reopen the publisher’s ranking to establish what it currently displays.")
        if rank.get("cached") or not fresh_check:
            return finding("cached","The publisher’s first-ranked model was recorded at the stated check time. A newer ranking requires a fresh lookup.")
        return finding("observed","The model and rank were read from the named publisher chart. Its scope is online product attention.")
    if is_series:
        if not period:
            return finding("date-unknown","The statistical observation needs its own reporting period.")
        return finding("historical",f"This published statistic describes {period}. Page retrieval does not change that period.")
    if "taxonomy" in str(doc.get("title","")).lower() and ("blob/" in str(url) or "releases/" in str(url)):
        return finding("reference","This exact taxonomy version supports the category label. Product prices and customs classification need separate records.")
    if is_listing:
        if not checked:
            return finding("date-unknown","The page has no dated capture for this claim. Reopen the original listing to establish what the publisher displays.")
        if is_price and row.get("availabilityStatus")=="reported-unavailable":
            return finding("observed","The page reported this offer as unavailable when checked. Its displayed price cannot establish a purchasable cost.")
        if is_price and not fresh_check:
            return finding("stale","This offer needs a fresh page check. The captured amount or stock may have changed since it was read.")
        if live_offer and observation_moment and checked and (checked.date() - observation_moment.date()).days > 1:
            return finding("stale","The current check found an older observation. Its amount does not establish a current offer.")
        if is_price and row.get("actionablePrice") is False:
            return finding("observed","The page displayed this amount, but its currency, availability, applicability or validity does not establish a purchasable unit cost.")
        return finding("observed","The publisher displayed this claim when the page was opened. Merchant asking prices, stock and terms can change.",bool(fresh_check))
    if effective_moment or observation_moment or pub_moment:
        if is_price and not (begins or ends or effective_moment or observation_moment):
            return finding("date-unknown","Publication date alone does not establish the effective date of a current cost.")
        if is_price and field not in ("dutyRate","additionalRate","taxRate") and not ends and not (fresh_check and (observed or effective or "")[:10]==as_of.date().isoformat()):
            return finding("stale","The dated amount has no documented validity covering the current purchase. Request a current observation.")
        return finding("dated","The publisher supplies a date for this record. Applicability still depends on the stated scope and transaction.",True)
    return finding("date-unknown","The record was located, but the underlying publication, effective date or measurement period is unconfirmed.")

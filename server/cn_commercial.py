"""Read China's time-limited commercial tariff measure on goods of U.S. origin."""
from calendar import monthrange
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import re
import time
from urllib.parse import urljoin

from cn_market_charts import ChartPage
from site_products import amount_key, boundary
from sources import SourceError, now, read_public


POLICY_INDEX = "https://gss.mof.gov.cn/gzdt/zhengcefabu/"
PUBLISHER = "Customs Tariff Commission of China's State Council"
NOTICE_URL = re.compile(re.escape(POLICY_INDEX)+r"\d{6}/t(\d{8})_\d+\.htm")
TITLE = re.compile(r"原产于美国.{0,12}加征关税|对美加征关税")
WINDOW = re.compile(
    r"自(20\d{2})年(\d{1,2})月(\d{1,2})日(\d{1,2})时(\d{1,2})分起.{1,260}?"
    r"在(\d{1,3})(个月|天)内继续暂停实施\d+(?:\.\d+)?%的对美加征关税税率[，,]保留(\d+(?:\.\d+)?)%的对美加征关税税率"
)
CHINA_TIME = timezone(timedelta(hours=8))
ENTRY_DATE = re.compile(r"(?:entry date|declaration date|进口申报日期|报关日期)\s*[:：]?\s*(20\d{2}-\d{2}-\d{2})\b", re.I)
PERSONAL = re.compile(r"\b(?:personal use|personal parcel|CBEC|B2C)\b|个人自用|个人邮递|跨境电商零售", re.I)
ORIGIN_LABEL = "Merchant-declared manufacturing origin"
REFERENCE = "China additional tariff for U.S.-origin goods"
SCENARIO = "China U.S.-origin surcharge scenario"


def latest_notice():
    deadline = time.monotonic()+7

    def page(url):
        _, html = read_public(url, redirects=0, limit=450_000, until=deadline)
        return ChartPage(html).root

    links = []
    for node in page(POLICY_INDEX).elements("a"):
        target = urljoin(POLICY_INDEX, node.attrs.get("href") or "")
        if (match := NOTICE_URL.fullmatch(target)) and TITLE.search(node.attrs.get("title") or node.text()):
            links.append((match[1], target))
    if not links:
        raise SourceError("The official index did not identify the latest U.S.-origin tariff notice.")
    newest = max(day for day, _ in links)
    choices = {target for day,target in links if day==newest}
    if len(choices)!=1:
        raise SourceError("More than one new U.S.-origin measure requires an applicability check.")
    url = choices.pop()
    text = re.sub(r"\s+", "", page(url).text())
    windows = WINDOW.findall(text)
    number = re.search(r"税委会公告(20\d{2})年第(\d{1,4})号", text)
    if len(windows)!=1 or not number or "原产于美国" not in text:
        raise SourceError("The latest notice did not establish one temporary U.S.-origin rate and term.")
    y,m,d,h,minute,length,unit,percent = windows[0]
    start = datetime(*map(int,(y,m,d,h,minute)), tzinfo=CHINA_TIME)
    count = int(length)
    if not 1 <= count <= (12 if unit=="个月" else 366):
        raise SourceError("The notice's temporary coverage could not be bounded.")
    if unit=="个月":
        year, month = divmod(start.year*12+start.month-1+count,12)
        end = start.replace(year=year,month=month+1,day=min(start.day,monthrange(year,month+1)[1]))
    else:
        end = start+timedelta(days=count)
    rate = Decimal(percent)
    if not 0 < rate <= 300:
        raise SourceError("The retained rate was outside the expected range.")
    return url, f"Tariff Commission Notice {number[1]} No. {number[2]} · retained U.S.-origin rate", start, end, rate


def published_origin(report, stamp):
    checks = (report.get("productEvidence") or {}).get("facts", [])
    named = str(report.get("description") or "").casefold().strip()
    rows = [row for row in checks if row.get("priceRole")=="merchant-declared-origin" and row.get("status")=="sourced"
            and str(row.get("matchedProduct") or "").casefold().strip()==named and row.get("recordLocator")
            and str(row.get("recordUrl") or "").startswith("https://")
            and (checked:=boundary(row.get("checkedAt"))) and -300<=(stamp-checked).total_seconds()<=86400]
    if rows and all(re.fullmatch(r"US|USA|United States(?: of America)?|美国",str(row.get("value") or "").strip(),re.I) for row in rows):
        return rows[0]
    return None


def scenario(report, row, start, end, rate, stamp):
    state = report.get("investmentContext") or {}
    fields = state.get("fields") or {}
    query = str(report.get("query") or "")
    if (PERSONAL.search(query) or fields.keys() & {"extraDuty","extraRate","allEntry"}
            or "customs" in state.get("shipmentChargeBlocks", [])):
        return None
    value = fields.get("customs") or {}
    basis = amount_key(value.get("amount"))
    if value.get("currency")!="CNY" or not basis or basis>=1_000_000_000_000:
        return None
    entry = ENTRY_DATE.search(query)
    day = date.fromisoformat(entry[1]) if entry else stamp.astimezone(CHINA_TIME).date()
    if not start.date()<day<end.date() or not (origin:=published_origin(report,stamp)):
        return None
    amount = (basis*rate/100).quantize(Decimal("0.01"),rounding=ROUND_HALF_UP)
    return {**row,"label":SCENARIO,"priceRole":"china-us-origin-surcharge-scenario","status":"calculated",
            "value":f"CNY {amount:,.2f}","amount":str(amount),"currency":"CNY","unit":"CNY for the stated order",
            "variant":origin.get("variant") or report.get("description"), "conditional":True,
            "formula":f"CNY {basis:,.2f} stated customs value × {rate}% = CNY {amount:,.2f}",
            "conditions":f"If declared on {day.isoformat()} under commercial import rules and Customs accepts the published U.S. origin and stated customs value. "
                         "Shows only this additional tariff. Base duty, other trade measures, import VAT, any consumption tax and entry fees remain separate.",
            "calculationInputs":[{key:origin[key] for key in ("label","value","recordUrl","recordLocator","checkedAt")}],
            "displayOnly":True,"actionablePrice":False,"useForCost":False}


def references(report):
    url, locator, start, end, rate = latest_notice()
    checked = now()
    stamp = boundary(checked)
    if not stamp or not start<=stamp<end:
        raise SourceError("The latest U.S.-origin notice does not establish a rate for this check date.")
    row = {"label":REFERENCE,"priceRole":"china-us-origin-surcharge-reference","status":"sourced",
           "value":f"{rate}%","country":"China","unit":"percent of customs dutiable value","sourceName":PUBLISHER,
           "source":url,"recordUrl":url,"recordLocator":locator,"checkedAt":checked,"observationDate":checked[:10],
           "effectiveDate":start.isoformat(),"expiresAt":end.isoformat(),"displayOnly":True,"useForCost":False,
           "conditions":("Applies to covered goods of U.S. customs origin during the cited time window. The place of purchase or dispatch cannot establish origin. "
                         "Shows a separate additional tariff from the notice. Classification, base duty, other measures and tax still need shipment evidence.")}
    try:
        example = scenario(report,row,start,end,rate,stamp)
    except ValueError:
        example = None
    return [row,example] if example else [row]

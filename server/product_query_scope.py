"""Filter focused product answers by the publisher's market and measurement dates."""
import re
from datetime import date, timedelta
from urllib.parse import urlsplit

from resale_economics import DOCUMENTED_SALES
from site_products import boundary


SALES_ROLES = {"merchant-reported-sold-units", "county-reported-sold-units", "municipal-sold-lots"}
PRICE_ROLES = {"merchant-retail-ask", "china-seller-ask", "us-source-retail-ask", "county-retail-ask"}
COMPLETED_ROLE = "marketplace-completed-sale"
DATED_SALE_ROLES = {COMPLETED_ROLE, "municipal-completed-sale", "auction-archive-hammer"}
COMPLETED_QUERY = re.compile(r"\b(?:completed (?:sale|transaction)s?|sold (?:prices?|records?|listings?)|what .{0,15} actually (?:sold for|pay))\b|成交价|成交记录", re.I)
CURRENT = re.compile(r"\b(?:today|current(?:ly)?|latest|right now|up[- ]to[- ]date|as of now)\b|今日|今天|最新|当前|现在", re.I)
PRICE = re.compile(
    r"^(?:(?:please|can you|could you|and)\s+)*(?:(?:what(?:'s| is)|show me|check|find|look up|give me|tell me)\s+)?"
    r"(?:(?:me|the|its)\s+)*(?:(?:current|latest|today'?s)\s+(?:retail |asking |listing )?price|"
    r"(?:retail |asking |listing )?price\s+(?:today|right now))\b(?:\s+(?:of|for)\s+(.+))?|"
    r"^(?:(?:what's|what is)\s+)?(?:its|the)\s+(?:retail |asking |listing )?price\s+(?:today|right now)\b", re.I)
CHANNEL = re.compile(r"\b(?:on|via|through|using|from)\s+(?:the\s+)?(eBay|Amazon|Mercari|Etsy|Walmart|Shopify|Taobao|Tmall|JD)(?:\.com)?\b|(?:在|通过)(京东|淘宝|天猫)", re.I)
METRIC_CHANNEL = re.compile(r"\b(eBay|Amazon|Mercari|Etsy|Walmart|Shopify|Taobao|Tmall|JD)\s+"
                            r"(?=(?:completed|sold|asking|retail|sale|sales|prices?|shipping|stock)\b)", re.I)
PERIOD = re.compile(r"\b(?:today|yesterday|(?:this|last) (?:week|month|year)|(?:past|last) \d{1,4} days)\b|今天|今日|昨天|本周|上周|本月|上月|今年|去年", re.I)
DATES = re.compile(r"\b(?:on|for|from|between|since)\s+(\d{4}-\d\d-\d\d)(?:\s+(?:through|to|and)\s+(\d{4}-\d\d-\d\d))?\b", re.I)
SALE_WINDOW_SEPARATOR = re.compile(
    r"[;!?\n。；！？]|\b(?:and|plus|also|as well as|shipping|freight|landed cost|profit|tax(?:es)?|dut(?:y|ies)|fees)\b|以及|并且|到岸成本|运费|关税|利润", re.I)
MARKET = re.compile(r"\b(?:in|for|to)\s+(?:the\s+)?(mainland China|China|United States|U\.?S(?:\.?A)?\.?)(?![A-Za-z])|(?:在|销往)(中国|美国)", re.I)
CHINA_CHANNELS = {"jd", "taobao", "tmall", "京东", "淘宝", "天猫"}
DOMAINS = {"eBay": "ebay.com", "Amazon": "amazon.com", "Mercari": "mercari.com", "Etsy": "etsy.com",
           "Walmart": "walmart.com", "Shopify": "shopify.com", "Taobao": "taobao.com",
           "Tmall": "tmall.com", "JD": "jd.com", "京东": "jd.com", "淘宝": "taobao.com", "天猫": "tmall.com"}


def requested_channel(query):
    match = CHANNEL.search(query) or METRIC_CHANNEL.search(query)
    channel = next((group for group in match.groups() if group), "") if match else ""
    return next((key for key in DOMAINS if key.casefold() == channel.casefold()), None)


def requested_country(query):
    if match := MARKET.search(query):
        value = (match[1] or match[2]).casefold()
        return "CN" if value in ("china", "mainland china", "中国") else "US"
    return None


def period_for(query, today):
    if explicit := DATES.search(query):
        try:
            start = date.fromisoformat(explicit[1])
            end = date.fromisoformat(explicit[2]) if explicit[2] else today if explicit[0].lower().startswith("since ") else start
            return start, end
        except ValueError:
            return today, today - timedelta(days=1)
    match = PERIOD.search(query)
    if not match:
        return None
    term = match[0].casefold()
    if term in ("today", "今天", "今日"):
        return today, today
    if term in ("yesterday", "昨天"):
        day = today - timedelta(days=1)
        return day, day
    if re.search(r"\d", term):
        count = int(re.search(r"\d+", term)[0])
        return today - timedelta(days=max(count - 1, 0)), today if count else today - timedelta(days=1)
    if term in ("this week", "last week", "本周", "上周"):
        start = today - timedelta(days=today.weekday())
    elif term in ("this month", "last month", "本月", "上月"):
        start = today.replace(day=1)
    else:
        start = today.replace(month=1, day=1)
    if term.startswith("this") or term in ("本周", "本月", "今年"):
        return start, today
    end = start - timedelta(days=1)
    if term in ("last week", "上周"):
        return start - timedelta(days=7), end
    return (end.replace(day=1) if term in ("last month", "上月") else end.replace(month=1, day=1)), end


def dated(value):
    try:
        return date.fromisoformat(str(value or "")[:10])
    except ValueError:
        return None


def market_day(country, channel, clock):
    from manufacturer_releases import local_day

    zone = ("Asia/Shanghai" if country == "CN" else
            "America/Los_Angeles" if channel == "eBay" else "America/New_York")
    return local_day("China" if country == "CN" else "USA", clock, zone), zone


def country_matches(row, country):
    if country is None:
        return True
    aliases = {"CN": {"cn", "china", "mainland china", "中国"}, "US": {"us", "usa", "united states", "美国"}}
    return str(row.get("country") or row.get("market") or "").strip().casefold() in aliases[country]


def completed_sale_window(query, direction, channel, clock):
    """Resolve a period attached to a completed-sales phrase, in the requested market."""
    if not clock:
        return None
    attached = []
    for sales in COMPLETED_QUERY.finditer(query):
        for period in (*DATES.finditer(query), *PERIOD.finditer(query)):
            gap = query[sales.end():period.start()] if sales.start() < period.start() else query[period.end():sales.start()]
            if len(gap) <= 100 and not SALE_WINDOW_SEPARATOR.search(gap):
                attached.append((len(gap), period.start(), period[0]))
    if not attached:
        return None
    channel = requested_channel(query) or channel
    country = requested_country(query) or ("CN" if direction == "US_CN" or (channel or "").casefold() in CHINA_CHANNELS else "US")
    today, _ = market_day(country, channel, clock)
    return period_for(min(attached)[2], today)


def completed_sale_day(row):
    raw = row.get("soldAt") or row.get("observationDate")
    if isinstance(raw, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", raw):
        return dated(raw)
    if clock := boundary(raw):
        country = "CN" if country_matches(row, "CN") else "US"
        return market_day(country, "eBay" if channel_matches(row, "eBay") else None, clock)[0]
    return None


def filter_completed_sales(rows, window):
    if window is None:
        return rows
    excluded = set()
    selected = []
    for row in rows:
        if row.get("priceRole") in DATED_SALE_ROLES:
            sold = completed_sale_day(row)
            if not sold or not window[0] <= sold <= window[1]:
                if row.get("transactionId"):
                    excluded.add((row.get("marketplace"), row["transactionId"]))
                continue
        selected.append(row)
    return [row for row in selected if (row.get("marketplace"), row.get("transactionId")) not in excluded]


def channel_matches(row, channel):
    if not channel:
        return True
    domain = DOMAINS.get(channel)
    host = urlsplit(row.get("recordUrl") or "").hostname or ""
    platform = str(row.get("marketplace") or "").casefold()
    return (platform == channel.casefold() or platform == channel.casefold() + "-us" or
            bool(domain and (host == domain or host.endswith("." + domain))))


def focus_product_report(report, query, metric, *, checked_at=None):
    """Retain the original dossier while selecting exact rows for the requested answer."""
    clock = boundary(checked_at or report.get("checkedAt"))
    if not clock:
        return report
    state = report.get("investmentContext") or {}
    channel = requested_channel(query) or state.get("channel")
    country = requested_country(query)
    if country is None and (metric in {"sales", "completed"} or channel):
        country = "CN" if (channel or "").casefold() in CHINA_CHANNELS or state.get("destination") == "China" else "US"
    today, zone = market_day(country or ("CN" if report.get("direction") == "US_CN" else "US"), channel, clock)
    period = period_for(query, today) if metric in {"sales", "completed"} else None
    rows = []
    seen = set()
    for group in report.get("sections", []):
        for row in group.get("items", []):
            role = row.get("priceRole")
            sample = metric == "sales" and role == DOCUMENTED_SALES and row.get("status") == "calculated"
            if ((row.get("status") != "sourced" and not sample) or not row.get("recordUrl") or not row.get("recordLocator")
                    or not country_matches(row, country) or not channel_matches(row, channel)):
                continue
            if metric == "sales":
                start, end = dated(row.get("periodStart")), dated(row.get("periodEnd"))
                if (role not in SALES_ROLES and not sample) or not start or not end or not start <= end <= today:
                    continue
                if sample and period and not period[0] <= start <= end <= period[1]:
                    continue
                if not sample and (period and (start, end) != period or not period and (today - end).days > 31):
                    continue
            elif metric == "completed":
                from resale_economics import usable_completed_sale

                sold = completed_sale_day(row)
                if (role != COMPLETED_ROLE or row.get("saleState") != "completed" or row.get("priceBasis") != "item-only"
                        or not sold or sold > today or period and not period[0] <= sold <= period[1]
                        or not usable_completed_sale(row, clock)):
                    continue
            else:
                checked = boundary(row.get("checkedAt"))
                observed = boundary(row.get("observationDate"))
                quoted = role in PRICE_ROLES or role == "ebay-browse-observation" and row.get("label") == "Asking price"
                if (not quoted or not checked or not observed or not 0 <= (clock - checked).total_seconds() <= 86400
                        or row.get("availabilityStatus") == "reported-unavailable"):
                    continue
                observation = row["observationDate"]
                row_country = "CN" if country_matches(row, "CN") else "US"
                day_now, _ = market_day(row_country, channel, clock)
                row_day = dated(observation) if len(str(observation)) == 10 else market_day(row_country, channel, observed)[0]
                if row_day != day_now or market_day(row_country, channel, checked)[0] != day_now:
                    continue
            key = (row["recordUrl"], row["recordLocator"], row.get("value"), row.get("periodStart"), row.get("periodEnd"))
            if key not in seen:
                seen.add(key)
                rows.append(row)
    if metric == "sales" and not period:
        newest = {}
        for row in rows:
            key = (row.get("sourceName"), row["label"], row.get("country"), row.get("variant"))
            day = row["periodEnd"]
            if key not in newest or day > newest[key]:
                newest[key] = day
        rows = [row for row in rows if row["periodEnd"] == newest[(row.get("sourceName"), row["label"], row.get("country"), row.get("variant"))]]
    if metric == "completed":
        rows.sort(key=lambda row: row["observationDate"], reverse=True)
    place = {"US": "USA", "CN": "mainland China"}.get(country)
    scope = f"{place} on {channel}" if place and channel else place or channel or "seller markets checked"
    if period:
        start, end = period
        window = str(end) if start == end else f"{start} to {end}"
    else:
        window = {"sales":f"latest dated counts through {today}", "completed":f"completed transactions verified through {today}"}.get(
            metric, f"seller observations checked through {today}")
    what = {"sales":"dated sales count", "completed":"completed transaction price"}.get(metric, "current asking price")
    subject = report.get("description") or (report.get("productEvidence") or {}).get("subject")
    scope_text = f"{subject} in {scope}" if subject else scope
    timeframe = f" ({window})" if period else ""
    empty = f"The sources checked did not establish a {what} for {scope_text}{timeframe}."
    if metric == "sales" and channel:
        empty += (f" Total units sold remain unverified. A sales export from {channel} with dates, model, "
                  "quantities and returns would let me check the count.")
    available = {"sales":"sales figures", "completed":"completed sale prices"}.get(metric, "asking prices")
    answer = f"The table shows the published {available} for the requested scope. Each figure covers its named source." if rows else empty
    if rows and all(row.get("priceRole") == DOCUMENTED_SALES for row in rows):
        answer = "The table counts the completed transactions I could verify. Total sales for the requested market and period remain unverified."
    report["productQueryScope"] = {"metric": metric, "scope": scope, "window": window, "timeZone": zone, "checkedAt": checked_at or report["checkedAt"],
                                   "summary": answer, "empty": empty, "items": rows}
    report["answer"] = answer
    return report

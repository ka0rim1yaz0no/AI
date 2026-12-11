"""Read Huawei China's purchase guides for model-specific first-sale dates."""
import concurrent.futures
import http.client
import re
import time
import unicodedata
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from cn_market_charts import ChartPage
from sources import SourceError, SourceHTTPError, discover, now, read_public


HOST = "consumer.huawei.com"
CHINA = timezone(timedelta(hours=8))
GUIDE = re.compile(r"/cn/support/content/zh-cn\d{8}/?", re.I)
SALE_FIELDS = {"正式开售时间", "正式发售时间", "首次开售时间", "首销时间"}
MODEL_FIELDS = ("产品传播名", "产品名称", "产品型号", "产品对外名称")
DATE = re.compile(r"(20\d\d)(?:年|[-/])(\d{1,2})(?:月|[-/])(\d{1,2})日?(?:\s*(\d{1,2}):(\d{2})(?::(\d{2}))?)?")
CATEGORIES = (
    ("watches", r"WATCH|手表|智能手环|维感"),
    ("laptops", r"MateBook|笔记本"),
    ("tablets", r"MatePad|平板"),
    ("headphones", r"FreeBuds|FreeClip|FreeLace|耳机"),
    ("phones", r"Mate\s*(?:X\s*)?\d|nova|Pura|Pocket|畅享"),
    ("lighting", r"灯具|吊灯|台灯"),
    ("appliances", r"净化器|扫地|扫拖|冰箱|洗衣机|空调"),
    ("smart home", r"鸿蒙智家|智能开关|智能门锁"),
    ("displays", r"Vision|智慧屏|显示器"),
    ("audio", r"Sound|音箱"),
    ("networking", r"路由器|随行WiFi"),
)
CHANNELS = {"JD": "京东", "Tmall": "天猫", "Taobao": "淘宝"}


def guide_url(url):
    """Discard tracking and require a known first-party support record."""
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.netloc == HOST and GUIDE.fullmatch(parsed.path):
        return "https://" + HOST + parsed.path.rstrip("/") + "/"
    return None


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def match_key(text):
    return re.sub(r"[^\w]|_", "", normalize(text).casefold()).removeprefix("huawei").removeprefix("华为")


def time_value(value):
    match = DATE.fullmatch(normalize(value))
    if not match:
        return None
    year, month, day, hour, minute, second = (int(part or 0) for part in match.groups())
    try:
        return datetime(year, month, day, hour, minute, second, tzinfo=CHINA)
    except ValueError:
        return None


def table_grid(table):
    """Resolve HTML row and column spans before reading labelled date columns."""
    grid = {}
    for i, row in enumerate(table.elements("tr")):
        if i >= 150:
            raise ValueError("The purchase guide table exceeds its row limit.")
        column = 0
        for cell in (child for child in row.children if getattr(child, "tag", "") in ("th", "td")):
            while (i, column) in grid:
                column += 1
            height = int(cell.attrs.get("rowspan") or "1")
            width = int(cell.attrs.get("colspan") or "1")
            if not 1 <= height <= 100 or not 1 <= width <= 24 or column + width > 24:
                raise ValueError("The purchase guide has invalid cell spans.")
            for y in range(i, i + height):
                for x in range(column, column + width):
                    if (y, x) in grid:
                        raise ValueError("The purchase guide has overlapping cells.")
                    grid[y, x] = cell
            column += width
        while (i, column) in grid:
            column += 1
        yield [grid.get((i, col)) for col in range(column)]


def source_rows(table):
    data = []
    fields = []
    for index, cells in enumerate(table_grid(table), 1):
        if not cells or not all(cells):
            continue
        if all(cell.tag == "th" for cell in cells):
            if not fields:
                fields = [normalize(cell.text()) for cell in cells]
            elif len(fields) == len(cells):
                fields = [normalize(cell.text()) for cell in cells]
            continue
        if len(cells) == len(fields):
            data.append((index, dict(zip(fields, (normalize(cell.text()) for cell in cells)))))
    if len(SALE_FIELDS.intersection(fields)) != 1 or not any(field in fields for field in MODEL_FIELDS):
        return []
    return [(index, item) for index, item in data if any(field in item for field in SALE_FIELDS)]


def edition_selection(name, variant, category, scope):
    exact = scope.get("exactModels") or ()
    if exact:
        target = {match_key(name), match_key(variant)}
        return any(match_key(model) in target for model in exact)
    requested = scope.get("categories") or ()
    if requested and category not in requested:
        return False
    latent = (scope.get("category") or "")
    if not requested and latent and not latent.startswith("physical products in the searched") and match_key(latent) not in match_key(name):
        return False
    from manufacturer_releases import term_ok
    term = (scope.get("categoryFilters") or {}).get(category) or scope.get("termFilter")
    return term_ok(term, name, variant)


def support_rows(body, url, scope, checked=None):
    if not guide_url(url) or scope.get("targetMarket") != "China":
        return []
    root = ChartPage(body).root
    header = next((normalize(h.text()) for h in root.elements("h1") if h.attrs.get("id") == "knowledgeTitle"), "")
    if not header.endswith(("购买指引", "购买指南", "开售指引", "发售指引")):
        return []
    article = next((el for el in root.elements("div") if el.attrs.get("id") == "jd-content"), None)
    if not article:
        return []
    checked = checked or now()
    today = datetime.fromisoformat(checked.replace("Z", "+00:00")).astimezone(CHINA)
    brand_channel_lines = [n.text() for n in article.elements()
                           if n.tag in ("p", "li") and "线上" in n.text() and "旗舰店" in n.text()]
    channels = [market for market, local in CHANNELS.items()
                if any(local in line for line in brand_channel_lines)]
    grouped = {}
    for table in article.elements("table"):
        for index, item in source_rows(table):
            field = next(key for key in SALE_FIELDS if key in item)
            released = time_value(item[field])
            name = next((item[f] for f in MODEL_FIELDS if item.get(f)), "")
            variant = item.get("产品对外名称") or name
            normalized_name = match_key(name)
            if not name or not normalized_name or len(name) > 160 or not released:
                continue
            category = next((kind for kind, pattern in CATEGORIES if re.search(pattern, name, re.I)), "other physical products")
            if not edition_selection(name, variant, category, scope):
                continue
            announcement = time_value(item.get("发布时间", ""))
            if announcement and announcement > released:
                continue
            # The earliest first sale for this publisher-labelled model determines its release.
            previous = grouped.get(normalized_name)
            if not previous or released < previous[0]:
                grouped[normalized_name] = released, name, category, [(index, item[field], variant, field, announcement)]
            elif released == previous[0]:
                previous[3].append((index, item[field], variant, field, announcement))
    output = []
    for released, name, category, details in grouped.values():
        day = released.date().isoformat()
        if released > today or not scope["from"] <= day <= scope["to"]:
            continue
        index, printed_date, variant, field, announcement = details[0]
        variants = list(dict.fromkeys(detail[2] for detail in details))
        excerpt = name + " | " + field + "：" + printed_date + " | " + "、".join(variants)
        conditions = "Huawei China's purchase guide identifies the formal first sale for the listed variants."
        if channels:
            conditions += " The brand names these launch channels: " + ", ".join(channels) + "."
        output.append({"label": "Huawei verified first sale", "value": name, "variant": variant,
                       "category": category, "source": url, "recordUrl": url, "sourceName": "Huawei",
                       "effectiveDate": day, "releaseDate": day, "launchDateTime": released.isoformat(),
                       "announcementDate": announcement.date().isoformat() if announcement else None,
                       "marketplaceChannels": channels, "country": "China", "checkedAt": checked,
                       "recordLocator": f"Huawei purchase guide · {field} · table row {index} · {variant}",
                       "status": "sourced", "excerpt": excerpt, "launchExcerpt": excerpt, "conditions": conditions})
    return output


def open_guide(url, scope, deadline):
    def guard(candidate):
        if guide_url(candidate) != url:
            raise SourceError("Huawei redirected outside the requested purchase guide.")
    check = {"url": url, "publisher": "Huawei", "checkedAt": now()}
    try:
        final, body = read_public(url, guard=guard, limit=1_500_000, until=min(deadline, time.monotonic()+6))
        guard(final)
        rows = support_rows(body, url, scope, check["checkedAt"])
        return rows, {**check, "status": "opened", "reason": (
            "Read the exact Huawei first-sale table." if rows else
            "The guide did not establish an eligible first sale in the requested scope.")}
    except SourceHTTPError as error:
        return [], {**check, "status": "unavailable", "reason": f"Huawei returned HTTP {error.status}."}
    except (OSError, ValueError, SourceError, http.client.HTTPException, UnicodeError):
        return [], {**check, "status": "unavailable", "reason": "The public Huawei purchase guide could not be read."}


def candidate_guides(query):
    try:
        return [firm for url in discover(query, "zh-CN", limit=10) if (firm := guide_url(url))]
    except (OSError, SourceError, ValueError, http.client.HTTPException):
        return []


def lookup(scope, links=()):
    """Free link discovery and bounded exact-record lookup. No search snippets become evidence."""
    if scope.get("targetMarket") != "China" or "Huawei" not in scope.get("manufacturers", ()):
        return [], []
    urls = list(dict.fromkeys(v for url in links if (v := guide_url(url))))
    start, end = (date.fromisoformat(scope[k]) for k in ("from", "to"))
    months = list(dict.fromkeys((f"{end.year}年{end.month}月", f"{start.year}年{start.month}月")))
    prefix = 'site:consumer.huawei.com/cn/support/content "购买指引" "正式开售时间" '
    exact = scope.get("exactModels") or ()
    queries = [prefix + f'"{model[:80]}"' for model in exact[:2]] or [prefix + f'"{month}"' for month in months]
    if not exact:
        queries.append(prefix + '"首销渠道" "京东" "天猫" ' + months[0])
    attempts = []
    if not urls:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            for query, results in zip(queries, pool.map(candidate_guides, queries)):
                urls.extend(results)
                attempts.append({"url": "https://consumer.huawei.com/cn/support/search/?" + urlencode({"keyword": query[len(prefix):].replace('"', "") + " 购买指引"}),
                                 "publisher": "Huawei guide discovery", "checkedAt": now(),
                                 "status": "opened" if results else "unavailable",
                                 "reason": ("Located Huawei support links for direct confirmation." if results else
                                            "Free discovery returned no exact Huawei purchase-guide URL.")})
    if not urls:
        return [], attempts
    deadline = time.monotonic() + 8
    rows = []
    urls = list(dict.fromkeys(urls))[:9]
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as pool:
        for found, check in pool.map(lambda url: open_guide(url, scope, deadline), urls):
            rows.extend(found)
            attempts.append(check)
    return rows, attempts

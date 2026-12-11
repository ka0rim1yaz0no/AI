"""Read original verified China brand posts and their stated first-sale dates."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import http.client
import re
import time
from urllib.parse import urljoin, urlsplit

from cn_market_charts import ChartPage, Element
from manufacturer_releases import CN, NONDURABLE, NON_RELEASE, instant, term_ok
from sources import Page, SourceError, now, read_public


ORIGIN = "https://www.sina.cn"
ISSUERS = (
    ("JOTOYS", "7984440285", "JOTOYS", "深圳奇偶潮乐文化娱乐有限公司", {
        "toys": r"[\u3400-\u9fffA-Za-z0-9]{2,22}系列(?:毛绒挂件|搪胶毛绒|手办|毛绒公仔|公仔)?盲盒",
    }),
    ("POP MART", "1726303567", "POPMART泡泡玛特", "北京泡泡玛特文化创意有限公司", {
        "toys": r"[\u3400-\u9fffA-Za-z0-9 -]{2,34}系列(?:[-－ ]*(?:手办|搪胶毛绒挂件盲盒|搪胶毛绒公仔|毛绒挂件|盲盒))",
    }),
    ("Xiaomi", "6505884329", "小米官方旗舰店", "小米电商官方微博", {
        "lighting": r"米家[\u3400-\u9fffA-Za-z0-9]{0,14}(?:台灯|吊灯|落地灯|吸顶灯|夜灯|灯带)(?:\s*(?:Pro|Max|\d{1,2}))?",
        "appliances": r"米家[\u3400-\u9fffA-Za-z0-9]{0,16}(?:饮水机|茶吧机|洗碗机|冰箱|洗烘机|洗衣机|水暖毯|电热毯|吸尘器|按摩仪|空气净化器)(?:\s*(?:Pro|Max|\d{1,2}))?",
    }),
    ("KAILAS FUGA", "8457545679", "凯乐石FUGA", "广东鲁朗运动科技有限公司", {
        "footwear": r"\bFUGA\s+(?:EX|PRO|ELITE|YA[OU]|DU)\s*\d{1,3}(?:\s*(?:PRO|ELITE|GTX|Max))?\b",
    }),
    ("Xiaomi", "5836533026", "小米智能生态", "北京小米移动软件有限公司", {
        "appliances": r"米家[\u3400-\u9fff]{0,14}(?:空气净化器|净化加湿器|加湿器)\s*\d{1,2}(?:\s*(?:[A-Z]|Pro|Max))?(?![A-Za-z0-9])",
        "audio": r"(?:小米|Xiaomi|米家)\s*(?:蓝牙音箱|智能音箱)\s*(?:Pro|Max|Mini|\d{1,2})",
    }),
    ("Huawei", "1839167003", "华为终端", "华为终端官方微博", {
        "phones": r"(?:华为\s*|HUAWEI\s+)?Mate\s*(?:X\s*)?\d{1,3}(?:\s*(?:Pro Max|Pro\+|Pro|Ultra|Plus|Air|SE))?(?![A-Za-z0-9])",
        "watches": r"(?:华为\s*|HUAWEI\s+)?WATCH\s+(?:Air|GT\s*\d{1,2}(?:\s*Pro)?)",
    }),
)
SALE = r"(?:首次|现货|正式|全新|新品|率先|首发)(?:开售|发售)|现已(?:正式)?(?:开售|发售)|(?:开售|发售)"
WRITTEN_DATE = (r"(?:(?P<year>20\d{2})\s*[年./-]\s*)?(?P<month>\d{1,2})\s*[月./-]\s*(?P<day>\d{1,2})(?:\s*[日号])?"
                r"\s*(?:(?P<hour>\d{1,2})[：:](?P<minute>\d{2}))?")
TIMED_SALE = re.compile(WRITTEN_DATE + r"\s*(?:起|线上)?\s*(?P<sale>" + SALE + r")", re.I)
ONLINE_SALE = re.compile(r"线上(?:平台)?发售时间[：:]\s*" + WRITTEN_DATE)
TONIGHT_SALE = re.compile(r"(?:今日|今天|今晚)\s*(?P<hour>\d{1,2})[：:](?P<minute>\d{2})\s*(?P<sale>" + SALE + r")")
SAME_DAY = re.compile(r"(?:今日|今天)(?:[\s，,:：]*(?:现货|正式|首次|全新|新品|首发))?(?:开售|发售)")
NOW_ON_SALE = re.compile(r"现已\s*(?:正式|全渠道|现货)?\s*(?:开售|发售)")
STRONG_SALE = re.compile(r"正式(?:开售|发售)|首次(?:开售|发售)|新品(?:开售|发售)|现货(?:开售|发售)|率先(?:开售|发售)|全新(?:开售|发售)")
DISALLOWED = re.compile(r"补货|重新上架|返场|翻新|降价|预售|预订|预约|抽签|体验活动|发布会|停产|延期|取消|直播开售|七天前|去年|周年庆")
OUTSIDE = re.compile(r"美国|日本|韩国|英国|香港|台湾|澳大利亚|加拿大|欧洲|海外|新加坡|马来西亚|法国|印度")
POST = re.compile(r"/news/detail/\d{12,20}\.html")
GENERAL_TERMS = {
    "footwear": {"footwear", "shoes", "running shoes", "trail running shoes", "running footwear", "跑鞋", "运动鞋", "越野跑鞋"},
    "appliances": {"appliances", "home appliances", "household appliances", "家电", "家用电器"},
    "lighting": {"lighting", "light fixtures", "灯具"},
    "toys": {"toys", "toy products", "玩具"},
}


def candidates(body, uid, scope, checked=None):
    """Use the profile only to discover the URLs of posts worth opening."""
    profile = f"{ORIGIN}/media/{uid}"
    recent = datetime.fromisoformat(scope["from"]).date() - timedelta(days=45)
    links = {}
    for a in ChartPage(body).root.elements("a", "post-link"):
        url = urljoin(profile, a.attrs.get("href", ""))
        path = urlsplit(url)
        if path.netloc != "www.sina.cn" or path.scheme != "https" or not POST.fullmatch(path.path) or path.query or path.fragment:
            continue
        excerpts = list(a.elements(css="post-text"))
        timestamps = list(a.elements(css="time"))
        if len(excerpts) != 1 or len(timestamps) != 1:
            continue
        published = timestamps[0].text()[:10]
        if not recent.isoformat() <= published <= scope["to"]:
            continue
        snippet = excerpts[0].text()
        hints = [match[0] for pattern in (TIMED_SALE, ONLINE_SALE, TONIGHT_SALE, SAME_DAY, NOW_ON_SALE) for match in pattern.finditer(snippet)]
        if not hints:
            continue
        if checked is None:
            links[url] = published
            continue
        try:
            posted = datetime.fromisoformat(timestamps[0].text()[:16]).replace(tzinfo=CN)
        except ValueError:
            continue
        dates = [sale[0].date().isoformat() for hint in hints if (sale := sale_time(hint, posted, checked))]
        if scoped := [day for day in dates if scope["from"] <= day <= scope["to"]]:
            links[url] = max(scoped)
    return sorted(links, key=links.get, reverse=True)[:8]


def paragraphs(node):
    for child in node.children:
        if isinstance(child, str):
            yield child
        elif isinstance(child, Element):
            if child.tag == "br":
                yield "\n"
            else:
                yield from paragraphs(child)


def sale_time(line, publication, checked):
    if DISALLOWED.search(line) or OUTSIDE.search(line) or NON_RELEASE.search(line) or NONDURABLE.search(line):
        return None
    if SAME_DAY.search(line) and not re.search(r"(?:今日|今天).{0,16}(?:晚上|下午|\d{1,2}[:：]\d{2})", line):
        return publication, "brand-reported-on-sale"
    if NOW_ON_SALE.search(line):
        return publication, "brand-sale-announcement"
    match = TIMED_SALE.search(line)
    if match and not STRONG_SALE.search(match["sale"]):
        match = None
    match = match or ONLINE_SALE.search(line) or TONIGHT_SALE.search(line)
    if match is None:
        return None
    fields = match.groupdict()
    day = int(fields.get("day") or publication.day)
    month = int(fields.get("month") or publication.month)
    year = int(fields.get("year") or publication.year)
    try:
        stamp = datetime(year, month, day, int(fields["hour"] or 0), int(fields["minute"] or 0), tzinfo=CN)
        if not fields.get("year") and publication - stamp > timedelta(days=320):
            stamp = stamp.replace(year=year + 1)
        elif not fields.get("year") and stamp - publication > timedelta(days=320):
            stamp = stamp.replace(year=year - 1)
    except ValueError:
        return None
    if abs(stamp - publication) > timedelta(days=45) or stamp > checked:
        return None
    # A same-day announced date without a time cannot establish that it has already begun.
    if (stamp > publication or (stamp.date() == publication.date() and not match["hour"])):
        if not match["hour"] and checked.date() <= stamp.date():
            return None
        return stamp, "brand-announced-date"
    return stamp, "brand-reported-on-sale"


def from_post(body, url, issuer, scope, checked):
    brand, uid, user, verification, families = issuer
    doc = Page()
    doc.feed(body)
    articles = [entry for item in doc.structured if isinstance(item, dict) for entry in item.get("@graph", [])
                if isinstance(entry, dict) and entry.get("@type") == "NewsArticle"]
    if len(articles) != 1:
        return []
    item = articles[0]
    author = item.get("author")
    if (item.get("url") != url or not isinstance(author, dict) or author.get("name") != user or
            author.get("url") != f"https://weibo.com/u/{uid}"):
        return []
    try:
        publication = datetime.fromisoformat(item["datePublished"]).replace(tzinfo=CN)
    except (KeyError, TypeError, ValueError):
        return []
    if publication > checked or publication.date().isoformat() > scope["to"]:
        return []
    root = ChartPage(body).root
    meta = list(root.elements(css="user-meta"))
    article = list(root.elements("article", "article-content"))
    if len(meta) != 1 or ("微博认证：" + verification) not in meta[0].text() or len(article) != 1:
        return []
    place = next(iter(article[0].elements(css="publish-info")), None)
    if place is None or not place.text().startswith("发布于 ") or OUTSIDE.search(place.text()):
        return []
    lines = [line.strip().replace("#", "") for p in article[0].elements("p") for line in "".join(paragraphs(p)).splitlines() if line.strip()]
    rows = []
    for kind, pattern in families.items():
        if scope.get("categories") and kind not in scope["categories"]:
            continue
        named = {model.group().strip() for line in lines for model in re.finditer(pattern, line, re.I)}
        online_times = [line for line in lines if ONLINE_SALE.search(line)]
        for index, line in enumerate(lines):
            if len(line) > 240:
                continue
            for model in re.finditer(pattern, line, re.I):
                qualifier = (scope.get("categoryFilters") or {}).get(kind) or scope.get("termFilter")
                if (qualifier or "").casefold() not in GENERAL_TERMS.get(kind, ()) and not term_ok(qualifier, model.group(), f"{kind} {line}"):
                    continue
                if scope.get("exactModels") and model.group().lower() not in [m.lower() for m in scope["exactModels"]]:
                    continue
                event = line[model.end():].strip(" #|｜，,：:。 ")
                if not re.search(SALE,event,re.I) and index + 1 < len(lines) and re.match(r"(?:今天|今日|现已|(?:⏰\s*)?\d{1,2}[.月])",lines[index+1]):
                    event = lines[index + 1]
                source = sale_time(event, publication, checked)
                if source is None and len(named) == 1 and len(online_times) == 1:
                    event = online_times[0]
                    source = sale_time(event, publication, checked)
                if source is None:
                    continue
                start, basis = source
                release = start.date().isoformat()
                if not scope["from"] <= release <= scope["to"]:
                    continue
                name = model.group().strip()
                reason = ("The brand published this first-sale schedule. The scheduled time has passed. Checkout and stock were not verified."
                          if basis == "brand-announced-date" else
                          "The brand announced the product was already on sale by this date. It did not state a separate first-sale date."
                          if basis == "brand-sale-announcement" else
                          "The brand reported the product went on sale that day.")
                rows.append({"label": brand + (" announced first sale" if basis == "brand-announced-date" else " reported on sale"),
                             "value": name, "variant": name, "source": url, "sourceName": brand, "recordUrl": url,
                             "country": "China", "category": kind, "releaseDate": release, "effectiveDate": release,
                             "publicationDate": publication.date().isoformat(), "checkedAt": checked.isoformat(),
                             "status": "sourced", "launchBasis": basis, "launchAt": start.isoformat(),
                             "recordLocator": f"Verified {user} post · line {index+1} · {name}",
                             "excerpt": (line + " " + event if event != line else line)[:500], "conditions": reason})
    return rows


def inspect(issuer, scope, checked, deadline):
    brand, uid, _, _, _ = issuer
    profile = f"{ORIGIN}/media/{uid}"
    attempts = []

    def get(url):
        def guard(target):
            if target != url:
                raise SourceError("The publisher redirected away from the exact public record.")
        try:
            return read_public(url, guard=guard, limit=575_000, until=min(deadline, time.monotonic()+4))[1]
        except (OSError, ValueError, SourceError, http.client.HTTPException, UnicodeError):
            attempts.append({"publisher": brand, "url": url, "status": "unavailable",
                             "reason": "The public verified brand page could not be opened."})
            return ""

    profile_body = get(profile)
    if not profile_body:
        return [], attempts
    try:
        links = candidates(profile_body, uid, scope, checked)
    except ValueError:
        links = []
    attempts.append({"publisher": brand, "url": profile, "status": "opened",
                     "reason": f"Read the verified brand profile and found {len(links)} potential sale posts to check."})
    verified = []
    for url in links:
        if time.monotonic() >= deadline:
            break
        body = get(url)
        if not body:
            continue
        try:
            sale = from_post(body, url, issuer, scope, checked)
        except (ValueError, OverflowError):
            sale = []
        attempts.append({"publisher": brand, "url": url, "status": "opened",
                         "reason": "Read the exact verified brand post." if sale else
                         "The opened post did not establish an in-window first sale for an exact product."})
        verified.extend(sale)
    return verified, attempts


def lookup(scope):
    if scope.get("targetMarket") != "China" or scope.get("future"):
        return [], []
    category = scope.get("category", "")
    names = scope.get("categories") or ([category] if category and not category.startswith("physical products") else [])
    issuers = [issuer for issuer in ISSUERS if not names or any(kind in issuer[4] for kind in names)]
    if not issuers:
        return [], []
    checked = instant(now()).astimezone(CN)
    deadline = time.monotonic() + 10
    rows, attempts = [], []
    with ThreadPoolExecutor(max_workers=len(issuers)) as pool:
        for found, trail in pool.map(lambda issuer: inspect(issuer, scope, checked, deadline), issuers):
            rows.extend(found)
            attempts.extend(trail)
    unique = {}
    for row in sorted(rows, key=lambda entry: (entry["launchBasis"] == "brand-reported-on-sale", entry["publicationDate"]), reverse=True):
        unique.setdefault((row["sourceName"], re.sub(r"\s+", "", row["value"].lower()), row["releaseDate"]), row)
    return sorted(unique.values(), key=lambda row: row["releaseDate"], reverse=True), attempts

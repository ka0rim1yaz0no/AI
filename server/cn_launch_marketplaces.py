"""Find China launch candidates on public marketplaces and corroborate them with brands."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import re
import time
from urllib.parse import parse_qs, urljoin, urlsplit

import manufacturer_releases as releases
from cn_market_charts import ChartPage
from site_crawl import PageSkip, Robots, ScanStop, pace
from sources import Page, SourceError, SourceHTTPError, discover, now, products, read_public


PLATFORMS = {
    "JD": ("jd.com", "https://pro.m.jd.com/mall/active/3J8WtgfxdFtgSMc4iL3aiNzYNhHR/index.html"),
    "Tmall": ("tmall.com", "https://www.tmall.com/"),
    "Taobao": ("taobao.com", "https://www.taobao.com/"),
}
ALIASES = {"JD": r"\b(?:jd(?:\.com)?|jingdong)\b|京东", "Tmall": r"\btmall(?:\.com)?\b|天猫", "Taobao": r"\btaobao(?:\.com)?\b|淘宝"}
SEARCH_CATEGORIES = {"appliances":"家电", "footwear":"运动鞋", "lighting":"灯具", "cosmetics":"美妆", "furniture":"家具",
                     "toys":"玩具", "phones":"手机", "laptops":"笔记本电脑", "watches":"智能手表", "headphones":"耳机", "audio":"音箱"}
JD_CATALOGS = {"appliances":"https://www.jd.com/xinkuan/7376ffbfceacfc60d6f.html",
               "footwear":"https://www.jd.com/xinkuan/131884cea41f2f43018f.html"}
ITEMS = {"item.jd.com": "JD", "item.m.jd.com": "JD", "detail.tmall.com": "Tmall", "item.taobao.com": "Taobao"}
PROBLEMS = re.compile(r"访问受限|安全验证|请完成验证|请登录|账号登录|商品不存在|页面不存在|已下架|anti[- ]?bot|captcha|access denied|not found", re.I)


def requested(text):
    return [name for name, pattern in ALIASES.items() if re.search(pattern, text, re.I)]


def item_url(url):
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    if p.scheme != "https" or p.netloc not in ITEMS or p.fragment:
        return None
    if ITEMS[p.netloc] == "JD":
        prefix = "/product/" if p.netloc == "item.m.jd.com" else "/"
        return f"https://{p.netloc}{p.path}" if re.fullmatch(prefix + r"\d{6,22}\.html", p.path) else None
    ids = parse_qs(p.query, keep_blank_values=True).get("id", [])
    if p.path == "/item.htm" and len(ids) == 1 and re.fullmatch(r"\d{6,22}", ids[0]):
        return f"https://{p.netloc}/item.htm?id={ids[0]}"
    return None


def marketplace_for(url):
    return ITEMS[urlsplit(link).netloc] if (link := item_url(url)) else None


def entry_page(url, name):
    try:
        p = urlsplit(url)
    except ValueError:
        return False
    if p.scheme != "https" or p.fragment:
        return False
    if item_url(url):
        return marketplace_for(url) == name
    if url == PLATFORMS[name][1]:
        return True
    if name == "JD":
        return (p.netloc == "www.jd.com" and bool(re.fullmatch(r"/(?:xinkuan|brand|chanpin|hprm|jiage)/[\w-]{6,40}\.html", p.path))
                or p.netloc == "pro.m.jd.com" and bool(re.fullmatch(r"/mall/active/[A-Za-z0-9]{12,40}/index\.html", p.path)))
    return name == "Tmall" and p.netloc == "www.tmall.com" and bool(re.fullmatch(r"/wow/[\w/-]{6,90}", p.path))


def failure(name, url, exc):
    status = getattr(exc, "status", None)
    return {"publisher": name, "url": url, "checkedAt": now(), "httpStatus": status,
            "status": "blocked" if status in (401, 403, 429) or isinstance(exc, PageSkip) else "unavailable",
            "reason": str(exc)[:220] or "The public page could not be read."}


def public_page(url, name, policies, deadline):
    origin = "https://" + urlsplit(url).netloc
    if origin not in policies:
        robots_url = origin + "/robots.txt"
        def robots_guard(link):
            if link != robots_url:
                raise PageSkip("access", "The marketplace did not expose its crawl policy at this address.")
        try:
            _, body = read_public(robots_url, guard=robots_guard, until=deadline, limit=400_000)
            if body.lstrip().startswith("<"):
                raise PageSkip("access", "The marketplace did not return a public crawl policy.")
            policies[origin] = Robots(body)
        except SourceHTTPError as exc:
            policies[origin] = Robots() if exc.status in (404, 410) else exc
        except (OSError, SourceError, ValueError, http.client.HTTPException) as exc:
            policies[origin] = exc
    policy = policies[origin]
    if isinstance(policy, Exception):
        raise policy
    def guard(link):
        if not entry_page(link, name) or urlsplit(link).netloc != urlsplit(origin).netloc:
            raise PageSkip("access", "The marketplace redirected outside the public record, possibly to login or an app.")
        if not policy.allows(link):
            raise PageSkip("robots", "The marketplace's robots.txt disallows an automated check of this page.")
    guard(url)
    pace(origin, policy.delay, deadline)
    return read_public(url, guard=guard, until=deadline, limit=2_400_000)


def product_on_page(url, body):
    page = Page()
    page.feed(body)
    entries = [p for p in products(page.structured) if p.get("name") and
               (not p.get("url") or item_url(urljoin(url, str(p["url"]))) == url)]
    if len(entries) == 1:
        product = entries[0]
        brand = product.get("brand") or product.get("manufacturer")
        return (str(product["name"]), str(brand.get("name") or "") if isinstance(brand, dict) else str(brand or ""),
                str(product.get("mpn") or product.get("model") or ""))
    root = ChartPage(body).root
    titles = {n.text() for n in root.elements("h1") if n.text()}
    if not titles and marketplace_for(url) == "JD":
        titles = {n.text() for n in root.elements(css="sku-name") if n.text()}
    return (titles.pop(), "", "") if len(titles) == 1 else ("", "", "")


def model_in(model, title):
    if not model or releases.ACCESSORY.search(title) or releases.NON_RELEASE.search(title):
        return False
    # Flexible internal spacing without letting an adjacent model or suffix match.
    parts = re.findall(r"[A-Za-z]+|\d+|[\u3400-\u9fff]+", model)
    if not parts:
        return False
    pat = r"[\s-]*".join(map(re.escape, parts))
    return bool(re.search(r"(?<![A-Za-z0-9])" + pat + r"(?![A-Za-z0-9]|[\s-]*(?:Pro|Max|Plus|Ultra|Lite|SE|X)(?:\b|[\u3400-\u9fff]))", title, re.I))


def check_platform(name, scope, brand_records):
    domain, hub = PLATFORMS[name]
    categories = scope.get("categories") or []
    term = " ".join(SEARCH_CATEGORIES.get(category,category) for category in categories) or scope.get("termFilter") or ""
    first_by_category = {}
    for row in sorted(brand_records, key=lambda row:row["releaseDate"],reverse=True):
        first_by_category.setdefault(row.get("category") or row["value"],row["value"])
    first_models = list(first_by_category.values())[:3]
    search = f"site:{domain} 新品 首发 {scope['to'][:7]} {term}"
    tries = []
    picked = []
    try:
        picked = discover(search, "zh-CN", limit=8)
        if first_models and not any(marketplace_for(u) == name for u in picked):
            models = " OR ".join('"' + n.replace('"', '')[:65] + '"' for n in first_models)
            picked = [*discover(f"site:{domain} ({models})", "zh-CN", limit=6), *picked]
    except (SourceError, OSError, ValueError, http.client.HTTPException) as exc:
        tries.append(failure(name, hub, exc))
    policies = {}
    deadline = time.monotonic() + 7
    items = {link: "" for raw in scope.get("marketplaceSeeds", []) + picked if marketplace_for(raw) == name and (link := item_url(raw))}
    catalog_matches = {}
    scoped_catalogs = [JD_CATALOGS[key] for key in (categories or first_by_category) if name == "JD" and key in JD_CATALOGS]
    discovery_pages = list(dict.fromkeys([*scoped_catalogs, *(u for u in picked if entry_page(u, name) and not item_url(u)), hub]))[:3]
    for url in discovery_pages:
        try:
            final, body = public_page(url, name, policies, min(deadline,time.monotonic()+3))
            links = {link: a.text() for a in ChartPage(body).root.elements("a")
                     if (link := item_url(urljoin(final, a.attrs.get("href", "")))) and marketplace_for(link) == name}
            for link, title in links.items():
                if title and (any(model_in(m, title) for m in first_models) or re.search(r"新品|首发|新上市|正式开售", title)):
                    if not items.get(link):
                        items[link] = title
                if title and any(model_in(m,title) for m in first_models):
                    catalog_matches.setdefault(link,{"marketplace":name,"title":title[:350],"recordUrl":final,"itemUrl":link,
                                                    "checkedAt":now(),"recordLocator":"Linked product title on the public marketplace catalog"})
            tries.append({"publisher": name, "url": final, "checkedAt": now(), "status": "opened",
                          "reason": "Opened a public discovery page. Listing text cannot establish a brand’s launch date."})
        except (OSError, SourceError, ValueError, PageSkip, ScanStop, http.client.HTTPException) as exc:
            tries.append(failure(name, url, exc))
    candidates = []
    for url, _ in sorted(items.items(), key=lambda pair: not any(model_in(m, pair[1]) for m in first_models))[:3]:
        try:
            final, body = public_page(url, name, policies, deadline)
            if item_url(final) != url:
                raise PageSkip("access", "The exact marketplace listing could not be reopened.")
            title, brand, model = product_on_page(url, body)
            if not title or PROBLEMS.search(title):
                raise PageSkip("access", "The marketplace returned no readable exact product title.")
            candidates.append({"marketplace": name, "title": title[:350], "brand": brand, "model": model,
                               "siteRecord": url, "recordUrl": url, "checkedAt": now()})
        except (OSError, SourceError, ValueError, PageSkip, ScanStop, http.client.HTTPException) as exc:
            tries.append(failure(name, url, exc))
    opened = {item["recordUrl"] for item in candidates}
    tries.append({"publisher": name, "url": hub, "checkedAt": now(), "status": "checked" if candidates else "no public listing",
                  "reason": f"Reopened {len(candidates)} exact public listings for brand cross-checks in {scope['from']}–{scope['to']}." if candidates else
                            "No exact public listing could be reopened. The brand’s own dated records remain available when published."})
    return candidates + [entry for link,entry in catalog_matches.items() if link not in opened][:4], tries


def lookup(scope, brand_records=()):
    names = scope.get("marketplaces") or list(PLATFORMS)
    scoped = {**scope, "marketplaceSeeds":list(scope.get("marketplaceSeeds") or [])}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(check_platform, name, scoped, brand_records) for name in names]
        results = [job.result() for job in jobs]
    attempts = [attempt for _, trail in results for attempt in trail]
    listings = [item for group, _ in results for item in group]
    rows = [dict(row) for row in brand_records]
    remaining = []
    for listing in listings:
        matches = [row for row in rows if model_in(row.get("variant") or row["value"], listing["title"])]
        variant_keys = {releases.model_key(row.get("variant") or row["value"]) for row in matches}
        if len(variant_keys) == 1:
            for row in matches:
                key = "marketplaceCatalogMatches" if listing.get("itemUrl") else "marketplaceMatches"
                row[key] = [*(row.get(key) or []),listing]
        elif not matches and not listing.get("itemUrl"):
            remaining.append(listing)
    brand_attempts = []
    for idx, row in releases.verify_listing_launches(remaining[:3], "China", scope["to"], brand_attempts,
                                                      zone=scope["timezone"], start_day=scope["from"]):
        if scope.get("exactModels") and releases.model_key(row["value"]) not in map(releases.model_key, scope["exactModels"]):
            continue
        categories = scope.get("categories") or [scope["category"]]
        if any(releases.category_match(row["value"], category) for category in categories) and releases.term_ok(scope.get("termFilter"),row["value"],row.get("excerpt", "")):
            rows.append({**row, "marketplaceMatches":[remaining[idx]]})
    return rows, attempts + brand_attempts

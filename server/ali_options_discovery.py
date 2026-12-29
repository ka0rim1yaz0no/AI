"""Find public Melovo variant tables. Directory slugs are leads, never price evidence."""

from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, wait
import math
import os
import re
import threading
import time

from ali_public_catalog import _delay
from marketplace_directory import record_restriction
from site_crawl import Robots, WALL, pace
from sources import SourceHTTPError, read_public


BASE = "https://melovo.shop"
_ROBOTS = BASE + "/robots.txt"
_INDEX = BASE + "/sitemap.xml"
_CATEGORY = re.compile(r"https://melovo\.shop/sitemap-([a-z0-9-]{2,60})-products\.xml")
ITEM = re.compile(r"https://melovo\.shop/([a-z0-9-]{2,60})/([a-z0-9-]{2,175})-([1-9][0-9]{7,21})/")
_LOC = re.compile(r"<loc>(https://melovo\.shop/[^<]{1,260})</loc>")
_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ali-options")
_LOCK = threading.RLock()
_CACHE = OrderedDict()
_PENDING = {}
_RESUME = 0.0


def _active(deadline):
    return (os.getenv("AISSISTLY_OFFLINE", "").lower() not in {"true", "yes", "1"}
            and math.isfinite(deadline) and _RESUME <= time.monotonic() < deadline)


def _read(url, rules, deadline):
    global _RESUME
    if not _active(deadline) or record_restriction(url):
        return None
    pace(BASE, rules.delay if rules else .2, deadline)
    if not _active(deadline):
        return None
    category = _CATEGORY.fullmatch(url)
    limit = 1_500_000 if category else 450_000 if ITEM.fullmatch(url) else 64_000
    try:
        final, body = read_public(url, redirects=0, limit=limit, socket_timeout=3,
                                  until=min(deadline, time.monotonic()+3))
    except SourceHTTPError as exc:
        if exc.status in {401, 403, 429, 451, 503}:
            with _LOCK:
                _RESUME = max(_RESUME, time.monotonic()+max(60, _delay(exc.retry_after)))
        return None
    if final != url or WALL.search(body[:3000]):
        return None
    if url == _ROBOTS:
        if re.search(r"(?im)^\s*user-agent\s*:", body) and not re.search("<html", body, re.I):
            rules = Robots(body)
            if _INDEX in rules.sitemaps:
                return rules
        return None
    if url == _INDEX:
        return tuple(dict.fromkeys(p for p in _LOC.findall(body) if _CATEGORY.fullmatch(p)))[:16]
    if category:
        return tuple((m[2], p) for p in _LOC.findall(body)
                     if (m := ITEM.fullmatch(p)) and m[1] == category[1])[:6000]
    return body


def _save(url, task):
    with _LOCK:
        _PENDING.pop(url, None)
        if task.cancelled() or task.exception():
            return
        data = task.result()
        ttl = 45 if not data else 600 if ITEM.fullmatch(url) else 900 if url == _ROBOTS else 21600
        _CACHE[url] = (time.monotonic()+ttl, data)
        if len(_CACHE) > 64:
            _CACHE.popitem(last=False)


def _load(urls, deadline, rules=None, refresh=False):
    """Coalesce simultaneous reads by public URL. Never cache the user's question."""
    found, pending = {}, {}
    for url in urls:
        if not _active(deadline):
            break
        if url != _ROBOTS and (not rules or not rules.allows(url)):
            continue
        with _LOCK:
            expiry, data = _CACHE.get(url, (0, None))
            if not refresh and expiry > time.monotonic():
                _CACHE.move_to_end(url)
                found[url] = data
            elif url in _PENDING:
                pending[_PENDING[url]] = url
            elif len(_PENDING) < 22:
                task = _POOL.submit(_read, url, rules, deadline)
                pending[task] = url
                _PENDING[url] = task
                task.add_done_callback(lambda f, key=url: _save(key, f))
    if pending:
        done, _ = wait(pending, timeout=max(0, deadline-time.monotonic()))
        for task in done:
            if not task.cancelled() and not task.exception():
                found[pending[task]] = task.result()
    return found


def read_items(urls, deadline, refresh=False):
    """Read independent option tables within the same deadline and origin budget."""
    selected = {}
    for url in urls:
        match = ITEM.fullmatch(url) if isinstance(url, str) else None
        if match:
            selected.setdefault(match[3], url)
        if len(selected) == 8:
            break
    if not selected or not _active(deadline):
        return {}
    rules = _load([_ROBOTS], deadline).get(_ROBOTS)
    if not rules:
        return {}
    pages = _load(selected.values(), deadline, rules, refresh)
    return {url: pages[url] for url in selected.values() if pages.get(url)}


def read_item(url, deadline, refresh=False):
    """Return HTML for an allowed product page, with no affiliate redirects."""
    return read_items([url], deadline, refresh).get(url, "") if isinstance(url, str) else ""


def search_catalog(term, deadline, refresh=False, *, preferred=(), excluded=(), limit=4):
    """Match locally, including a base model when individual options carry the suffix."""
    from ali_variant_tables import option_search_term
    from product_prices import MODEL_CODE, PACK, product_tokens
    if (not isinstance(term, str) or not 1 <= len(term.strip()) <= 180 or not _active(deadline)
            or type(limit) is not int or limit <= 0):
        return []
    wanted = product_tokens(PACK.sub(" ", term)) - {"kit", "set", "bundle"}
    if not wanted:
        return []
    # A family match only authorizes opening the variant table. The caller
    # must match the exact suffix, quantity and option on the same row.
    # Slugs usually advertise the family ("KT-03"), while both model letter
    # and bundle ("KT-03A-B") live in the option table. Strip selectors first
    # so the cheap string filter cannot reject the family before inspection.
    hint = option_search_term(term)
    code = MODEL_CODE.search(hint)
    family = product_tokens(PACK.sub(" ", hint)) - {"kit", "set", "bundle"} if code else wanted
    base = {re.sub(r"(?<=\d)[a-z]$", "", token) for token in family}
    revision = code[0].lower().replace("-", "") if code else ""
    model = re.sub(r"(?<=\d)[a-z]$", "", revision)
    # A plug, color or included count frequently appears only in the option
    # selector. Preserve the full query for downstream verification.
    anchor = model if len(model) >= 4 else max(base, key=lambda s: (len(s), s))
    if anchor.endswith("y"):
        anchor = anchor[:-1]
    until = min(deadline-.5, time.monotonic()+5.5)
    rules = _load([_ROBOTS], until).get(_ROBOTS)
    if not rules:
        return []
    maps = _load([_INDEX], until, rules).get(_INDEX) or ()
    pages = _load(maps, until, rules)
    ranked = []
    # Keep the regional listing in scope if a title changes or the
    # sitemap truncates the model. Every row still needs to pass option_match.
    preferred = {number:i for i,number in enumerate(dict.fromkeys(preferred))}
    excluded = set(excluded)
    for entries in pages.values():
        for slug, url in entries or ():
            number = url.rsplit("-",1)[-1].rstrip("/")
            if number in excluded:
                continue
            previous = number in preferred
            if not previous and anchor not in slug.replace("-", ""):
                continue
            tokens = product_tokens(slug)
            if (not previous and not wanted <= tokens and not base <= tokens and not
                    (len(model) >= 4 and (model in tokens or revision in tokens))) or not rules.allows(url):
                continue
            rank = (preferred.get(number,len(preferred)), bool((tokens-wanted) &
                    {"replacement", "accessory", "case", "tip", "part", "barebone", "keycap", "tester", "clicker"}),
                    not wanted <= tokens, not family <= tokens, len(base-tokens), len(tokens-base), url)
            ranked.append(rank)
        if time.monotonic() >= deadline:
            return []
    # Multiple category slugs can refer to the same listing. Spend the page
    # budget on different listing IDs before the exact-option check.
    distinct = {}
    for entry in sorted(ranked):
        url = entry[-1]
        distinct.setdefault(ITEM.fullmatch(url)[3], url)
        if len(distinct)==min(16,limit):
            break
    return list(distinct.values())


def additional_tables(term, deadline, *, preferred=(), excluded=()):
    """Read up to six distinct tables outside the first pass, sharing the same public index."""
    if not _active(deadline):
        return {}
    urls = search_catalog(term,deadline,preferred=preferred,excluded=excluded,limit=16)
    if not urls or not _active(deadline):
        return {}
    # Reuse the site rules. Never refetch a denied page, or make a second
    # refresh of an option table that the primary search already examined.
    rules = _load([_ROBOTS],deadline).get(_ROBOTS)
    if not rules:
        return {}
    selected = {}
    for url in urls:
        item = ITEM.fullmatch(url)
        if not item or item[3] in excluded:
            continue
        # Cached rejections never use the extra page budget.
        with _LOCK:
            expiry, data = _CACHE.get(url,(0,None))
        if expiry>time.monotonic() and not data:
            continue
        selected.setdefault(item[3],url)
        if len(selected)==6:
            break
    return {url:body for url,body in _load(selected.values(),deadline,rules).items() if body}

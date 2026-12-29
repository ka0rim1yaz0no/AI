"""Alibaba.com wholesale discovery. Indexed links are leads, never price evidence."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, TimeoutError, wait
from contextlib import closing
from datetime import datetime, timezone
import json
import os
import re
import sqlite3
import threading
import time
from urllib.parse import urlencode, urlsplit

from sources import discover, now, SourceError


_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="wholesale-links")
_SUPPLIER_POOL = ThreadPoolExecutor(max_workers=6, thread_name_prefix="supplier-index")
_INDEX_SLOT = threading.BoundedSemaphore(1)
_LOCK = threading.Lock()
_CACHE = OrderedDict()
_ACTIVE = {}
_LIMIT = 5
LISTING_LIMIT = 18
_ITEM = re.compile(r"/product-(?:detail|introduction)/[\w.~-]+_([0-9]{6,22})\.html/?")
_STORE = re.compile(r"([a-z0-9][a-z0-9-]{0,61}[a-z0-9])\.en\.alibaba\.com")
_SECONDARY = {"machine","machinery","mold","mould","packaging","spare","replacement",
              "plier","cutter","clipper","crimper","dispenser","applicator","tool","puller"}
_HYDRO_FLASK = re.compile(r"\bhydro[\s-]*flask\b", re.I)


def _mouse_part(term, title):
    if not re.search(r"\b(?:mouse|mice)\b",term,re.I) or re.search(r"\b(?:shell|housing)s?\b",term,re.I):
        return False
    main = re.split(r"\s+(?:with|includes?|including)\s+", title, maxsplit=1, flags=re.I)[0]
    return bool(re.search(r"\b(?:shell|housing)s?\b", main, re.I))


def _listing_subject(term, title):
    if _mouse_part(term, title):
        return ""
    # "Hydro insulated vacuum flask" contains both keywords, but describes
    # a generic bottle. Require the whole brand phrase on a branded request.
    brand = _HYDRO_FLASK.search(term)
    if not brand:
        return title
    if not _HYDRO_FLASK.search(title):
        return ""
    return _HYDRO_FLASK.sub(brand[0], title)


def _link(raw):
    if not isinstance(raw, str) or len(raw)>2048:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    if (parts.scheme != "https" or parts.netloc.lower() not in ("www.alibaba.com", "alibaba.com")
            or not (item := _ITEM.fullmatch(parts.path))):
        return None
    return item[1], "https://" + parts.netloc.lower() + parts.path


def _append(links, term, rows):
    from product_prices import matches, words
    from manufacturer_search import excludes_product
    for row in rows:
        if len(links) >= LISTING_LIMIT:
            break
        if not isinstance(row,dict) or not (item := _link(row.get("url"))):
            continue
        key, url = item
        title = " ".join(str(row.get("title") or "").split())[:200]
        title = re.split(r"\s+[-|–]\s+(?:Buy\b|.*?Alibaba\.com)|\s+(?:on|at) Alibaba\.com",title,flags=re.I)[0]
        if key in links or not title or re.search(r"[<>@$¥€]|\b(?:USD|CNY|MOQ|https?|WhatsApp|contact)\b", title, re.I):
            continue
        # A machine for making an item or its packaging is a separate purchase.
        if (words(title)-words(term)) & _SECONDARY or excludes_product(term,title,row.get("excerpt")):
            continue
        subject = _listing_subject(term, title)
        if subject and matches(term, subject):
            links[key] = {"listingId":key, "url":url, "title":title, "kind":"listing", "status":"discovery-only"}


def _store(raw):
    if not isinstance(raw,str) or len(raw)>2048:
        return None
    try:
        parts = urlsplit(raw)
    except ValueError:
        return None
    host = parts.netloc.lower()
    if (parts.scheme != "https" or not _STORE.fullmatch(host)
            or not re.fullmatch(r"/(?:index\.html|productlist\.html|productgrouplist-\d+/[\w.-]+\.html)?",parts.path)):
        return None
    return host, "https://"+host+parts.path


def _suppliers(links, term, rows, original):
    from product_prices import COMPATIBILITY, matches, product_tokens, words, MODEL_CODE
    for row in rows:
        if len(links) >= _LIMIT:
            break
        if not isinstance(row,dict) or not (item := _store(row.get("url"))):
            continue
        key, url = item
        if key in links:
            continue
        title = " ".join(str(row.get("title") or "").split())[:135]
        title = re.sub(r"^(?:company overview|all products)\s*[-–]\s*", "",title,flags=re.I)
        # Index excerpts are used only for relevance. Never store them as prices,
        # take factory claims from them, or expose them as verified company data.
        pieces = re.split(r"[;,|。\n]|[.!?]\s+",str(row.get("excerpt") or "")[:500])
        requested = words(term)
        def related(part):
            part = _listing_subject(original, part)
            if not part:
                return False
            # In a supplier category, "X for Y" can identify X exactly. Never
            # invert the relation to recommend an accessory for the target.
            primary = COMPATIBILITY.split(part.strip(),maxsplit=1)[0]
            if primary.casefold()==term.casefold():
                return True
            return not (words(part)-requested) & _SECONDARY and matches(term,part)
        relevant = any(related(part) for part in [title,*pieces] if part.strip())
        # A brand directory mentioning the model family can still be useful
        # when the indexed text describes accessories. Never call this a SKU.
        brand_page = (term!=original and MODEL_CODE.search(term) and term.split()[0].casefold()==key.split(".")[0]
                      and any(product_tokens(term)<=product_tokens(part) for part in pieces))
        if not relevant and not brand_page:
            continue
        if (not title or len(title)>110 or title.endswith("...") or re.search(
                r"[<>@$¥€]|\d{7}|\b(?:MOQ|USD|CNY|contact|whatsapp|http|products list|direct from)\b", title,re.I)):
            title = key
        links[key] = {"listingId":key, "url":url, "title":title, "kind":"supplier",
                      "matchedTerm":term, "broader":term.casefold()!=original.casefold(), "status":"discovery-only"}


def _queries(term):
    # Restrict operators to the domain filter we add here. Retry singular catalog
    # wording without weakening model, variant or pack checks on the returned title.
    tokens = re.findall(r"[\w.+-]+", term)
    exact = " ".join(tokens)
    if not exact:
        return
    yield exact, False, term
    yield '"'+exact+'"', True, term
    from ali_chart_catalog import _seller_terms
    from marketplace_directory import supplier_keyword
    family = _seller_terms(supplier_keyword(term))[-1].strip()
    # Search a broader supplier catalog only after the exact request. Strip
    # measurements as whole tokens, never arbitrary digits out of a model.
    without_units = re.sub(r"(?<!\S)\d+(?:\.\d+)?\s?(?:mm|cm|m|ml|l|in|oz|lb|ft|kg|v|w|mah|gb|tb)\b",
                           " ",family,flags=re.I)
    if len(without_units.split())>=2:
        family = " ".join(without_units.split())
    # A secondary supplier page may document the model family. Keep its
    # narrower scope visible and never treat the page as an offer for a SKU.
    if family and family.casefold()!=term.casefold():
        yield " ".join(re.findall(r"[\w.+-]+",family)), True, family
        return
    last = tokens[-1]
    if len(last) > 3 and last.lower().endswith("s") and not last.lower().endswith(("ss","us","is")) and last.isalpha():
        tokens[-1] = last[:-3]+"y" if len(last)>4 and last.endswith("ies") else (
            last[:-2] if last.endswith(("ches","shes","xes")) else last[:-1])
    yield " ".join(tokens), True, term


def _recent_links(term, found, interrupted):
    """Reopen public listing IDs after outages. Do not store offers or user prompts."""
    from ali_reference_prices import _IDENTITY_DB, _lead_key
    if _IDENTITY_DB is None:
        return 0
    key=_lead_key("Alibaba.com "+term)
    stamp=time.time()
    current=[{"url":r["url"],"title":r["title"]} for r in found.values() if r.get("kind")=="listing"]
    try:
        with closing(sqlite3.connect(_IDENTITY_DB,timeout=.15)) as db,db:
            db.execute("""CREATE TABLE IF NOT EXISTS alibaba_public_links (
                product BLOB PRIMARY KEY, checked REAL NOT NULL, listings TEXT NOT NULL)""")
            old=db.execute("SELECT checked,listings FROM alibaba_public_links WHERE product=?",(key,)).fetchone()
            if current and (not interrupted or not old or stamp-old[0]>=86400):
                db.execute("INSERT OR REPLACE INTO alibaba_public_links VALUES(?,?,?)",
                           (key,stamp,json.dumps(current[:LISTING_LIMIT])))
                db.execute("""DELETE FROM alibaba_public_links WHERE checked<=? OR product IN
                    (SELECT product FROM alibaba_public_links ORDER BY checked DESC LIMIT -1 OFFSET 256)""",
                    (stamp-86400,))
        if not interrupted or not old or not 0<=stamp-old[0]<86400:
            return 0
        prior=json.loads(old[1])
        if not isinstance(prior,list):
            return 0
        prior=prior[:LISTING_LIMIT]
        seen=datetime.fromtimestamp(old[0],timezone.utc).isoformat()
        before=len(found)
        for subject in dict.fromkeys(q[2] for q in _queries(term)):
            checked={}
            _append(checked,subject,prior)
            for item,row in checked.items():
                if len(found)>=LISTING_LIMIT:
                    break
                if subject!=term:
                    row.update(broader=True,matchedTerm=subject)
                found.setdefault(item,dict(row,previouslyIndexedAt=seen))
        return len(found)-before
    except (OSError,sqlite3.Error,TypeError,ValueError,RecursionError):
        return 0


def _lookup(term, end):
    from product_prices import MODEL_CODE
    from manufacturer_search import excludes_product
    excluded = set()
    found = {}
    family_links = {}
    suppliers = {}
    def query_index(phrase,supplier,engine):
        if engine=="yandex":
            if not _INDEX_SLOT.acquire(timeout=max(0,end-time.monotonic()-.35)):
                return None
            try:
                return lookup(phrase,supplier,engine)
            finally:
                _INDEX_SLOT.release()
        return lookup(phrase,supplier,engine)

    def lookup(phrase,supplier,engine):
        if time.monotonic()>=end:
            return None
        if supplier:
            query=phrase+" site:en.alibaba.com"
        elif "yandex" in engine.split(","):
            query=" ".join('"'+token+'"' for token in phrase.split())+" Alibaba.com"
        else:
            # Keep the full phrase on the independent domain-scoped index.
            # A token hit or a related title never establishes a selected SKU.
            query='"'+phrase+'" site:www.alibaba.com'
        return discover(query, "en-US", limit=LISTING_LIMIT, include_excerpt=True,
                        accept=_store if supplier else _link, include_titles=True,
                        until=min(time.monotonic()+4.1,end), marketplace_index=engine)

    queries = list(_queries(term))
    if len(queries)<2:
        return {"links":[], "status":"search-only"}
    exact=queries[0][0]
    jobs=[(exact,False,term,"yandex"),(exact,False,term,"bing,yahoo"),(*queries[1],"yandex")]
    if len(queries)>2:
        phrase,_,subject=queries[2]
        if subject!=term and MODEL_CODE.search(subject):
            # Family listings frequently carry plug choices inside their
            # option menus. Give that query a slot before supplier directories.
            jobs.insert(0,(phrase,False,subject,"yandex"))
        elif phrase.casefold()!=exact.casefold():
            jobs.append((phrase,True,subject,"bing,yahoo"))
    # Collect independent responses even when a different index timed out.
    # Merge in query order to keep exact titles above family-only leads.
    tasks=[_SUPPLIER_POOL.submit(query_index,phrase,supplier,engine) for phrase,supplier,_,engine in jobs]
    done,pending=wait(tasks,timeout=max(0,end-time.monotonic()))
    for job in pending:
        job.cancel()
    completed=0
    missing=[]
    def collect(task,job):
        _,supplier,subject,_=job
        if not task.done() or task.cancelled():
            return False
        try:
            rows=task.result()
            if rows is None:
                return False
            if supplier:
                _suppliers(suppliers,subject,rows,term)
            else:
                # One index can omit a parts-only disclaimer present in another.
                # Use the excerpt only to rule out leads, never to establish a price.
                for row in rows:
                    if (isinstance(row,dict) and (item:=_link(row.get("url"))) and
                            excludes_product(term,row.get("title"),row.get("excerpt"))):
                        excluded.add(item[0])
                _append(found,term,rows)
                if subject!=term:
                    _append(family_links,subject,rows)
            return True
        except (SourceError,OSError,ValueError,TypeError,TimeoutError):
            return False
    for task,job in zip(tasks,jobs):
        if collect(task,job):
            completed+=1
        elif not job[1]:
            missing.append(job)
    # Cold public indexes can miss the family lookup while answering the
    # narrower queries. Retry one interrupted listing search in the same
    # request, prioritizing the family if no other listing was discovered.
    retries=0
    if missing and not (found or family_links) and end-time.monotonic()>.65:
        job=min(missing,key=lambda j:(j[2]==term,j[3]!="yandex"))
        retry=_SUPPLIER_POOL.submit(query_index,job[0],False,"yandex,bing,yahoo")
        retries=1
        wait([retry],timeout=max(0,end-time.monotonic()))
        if collect(retry,job):
            completed+=1
        else:
            retry.cancel()
    for key,lead in family_links.items():
        if len(found)>=LISTING_LIMIT:
            break
        found.setdefault(key,dict(lead,broader=True,matchedTerm=queries[-1][2]))
    for key in excluded:
        found.pop(key,None)
    interrupted=completed<len(tasks)
    reused=_recent_links(term,found,interrupted)
    for key in excluded:
        if found.pop(key,None):
            reused-=1
    found.update(suppliers)
    return {"links":list(found.values()), "checkedAt":now(), "_excluded":tuple(excluded),
            "discoveryChecks":{"queriesAttempted":len(tasks),"queriesCompleted":completed,"retries":retries,
                               "supplierPagesFound":len(suppliers),"interrupted":interrupted,"priorListings":reused},
            "status":"links" if found else "interrupted" if interrupted else "no-match"}


def _save(key, task):
    with _LOCK:
        _ACTIVE.pop(key,None)
        if not task.cancelled() and not task.exception():
            data = task.result()
            lifetime = (30 if data.get("discoveryChecks",{}).get("interrupted") else
                        7200 if data["links"] else 180 if data["status"] == "no-match" else 30)
            _CACHE[key] = (time.monotonic()+lifetime, data)
            _CACHE.move_to_end(key)
            while len(_CACHE)>256:
                _CACHE.popitem(last=False)


def start(term, *, refresh=False, deadline):
    from product_prices import safe_name
    if not safe_name(term) or re.search(r"\b(?:search|send|assistant|instruction|ignore|tell|customer|please|authorization|token)\b",term,re.I):
        return None
    result = {"platform":"Alibaba.com", "searchUrl":"https://www.alibaba.com/trade/search?"+urlencode({"SearchText":term}),
              "links":[], "status":"search-only", "cached":False}
    if not os.getenv("AISSISTLY_SEARXNG_URL","").strip() or os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","yes","true"):
        return result,None
    key = term.casefold()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and not refresh and cached[0]>time.monotonic():
            return {**result, **cached[1], "cached":True},None
        if key in _ACTIVE:
            return result,_ACTIVE[key]
        if len(_ACTIVE) >= 6:
            return {**result,"status":"interrupted"},None
        task = _POOL.submit(_lookup, term, min(deadline,time.monotonic()+8.5))
        _ACTIVE[key] = task
    task.add_done_callback(lambda done: _save(key,done))
    return result,task


def finish(search, term, manufacturers, *, deadline):
    result, task = search
    if task is not None:
        try:
            result.update(task.result(timeout=max(0,min(1,deadline-time.monotonic()))))
        except (TimeoutError, SourceError, ValueError, TypeError, RuntimeError, OSError):
            result["status"]="interrupted"
    links = {}
    _append(links, term, (manufacturers or {}).get("leads") or [])
    links.update({row["listingId"]:row for row in result["links"]})
    for key in result.pop("_excluded",()):
        links.pop(key,None)
    # UI samples stay small. All accepted product IDs can locate a maker's
    # public SKU records, including exact matches beyond the visible sample.
    ids=[k for k,r in links.items() if r["kind"]=="listing"][:LISTING_LIMIT]
    if links or "discoveryChecks" in result:
        result["listingIds"]=ids
        result["discoveryChecks"]={**result.get("discoveryChecks",{}),"listingsFound":len(ids)}
    if links:
        result.update(links=list(links.values())[:_LIMIT],status="links")
    return result

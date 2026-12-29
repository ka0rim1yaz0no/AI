"""AI/SSISTLY local WSGI API and single-origin static site."""
import argparse
import hashlib
import hmac
import json
import logging
import math
import mimetypes
import os
import queue
import secrets
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import closing
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from pathlib import Path
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs, unquote, urlsplit
from wsgiref.simple_server import WSGIServer, make_server

import chat_history
from chat_history import Problem
from research import ROUTES, generate, image_payload
from conversation import respond
import county_sales_cache
from evidence import annotate_report
import openai_provider
import trend_roundup
from resale_economics import DOCUMENTED_SALES
from sources import MODEL_CONCURRENCY, model_progress, now


ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "dist"
HOSTED = os.getenv("AISSISTLY_HOSTED", "") == "1"
PUBLIC = HOSTED or os.getenv("AISSISTLY_PUBLIC", "") == "1"
DB = Path(os.getenv("AISSISTLY_DB", str(ROOT / "server" / "data" / "AISSISTLY.sqlite3")))
BODY_LIMIT = 6 * 1024 * 1024
REPORT_LIMIT = 12 * 1024 * 1024
SECRET = None
JOBS = {}
WORKER_COUNT = 3
WAITING_LIMIT = 12
PENDING = queue.Queue(maxsize=WAITING_LIMIT + WORKER_COUNT)
WORKERS = []
GUARD = threading.RLock()
REPORT_SAVES = {}


def connect():
    db = sqlite3.connect(DB, timeout=8)
    db.row_factory = sqlite3.Row
    return db


def initialize():
    global SECRET
    with GUARD:
        if SECRET is not None:
            return
        DB.parent.mkdir(parents=True, exist_ok=True)
        with closing(connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS config (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY, owner TEXT NOT NULL, family TEXT NOT NULL,
                    version INTEGER NOT NULL, created TEXT NOT NULL, title TEXT NOT NULL,
                    direction TEXT NOT NULL, body TEXT NOT NULL, UNIQUE(family, version)
                );
                CREATE INDEX IF NOT EXISTS reports_owner ON reports(owner, created);
                CREATE TABLE IF NOT EXISTS tradelane_questions (owner TEXT NOT NULL, asked REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS tradelane_quota ON tradelane_questions(owner, asked);
                CREATE INDEX IF NOT EXISTS tradelane_expiry ON tradelane_questions(asked);
            """)
            chat_history.initialize(db)
            db.execute("INSERT OR IGNORE INTO config VALUES ('signing', ?)", (secrets.token_hex(32),))
            signing = bytes.fromhex(db.execute("SELECT value FROM config WHERE key='signing'").fetchone()[0])
            recovered = chat_history.recover(db)
        if PUBLIC and os.getenv("AISSISTLY_OFFLINE", "").lower() not in ("1", "true", "yes"):
            import ali_reference_prices
            ali_reference_prices.enable_public_cache(DB)
            trend_roundup.enable_public_cache(DB)
            county_sales_cache.enable_public_cache(DB)
        for turn in recovered:
            key = turn["job"]
            JOBS[key] = {"id": key, "owner": turn["owner"], "chatId": turn["chat"], "turnId": turn["id"],
                         "time": time.monotonic(), "status": "queued"}
            PENDING.put_nowait((key, None))
        while len(WORKERS) < WORKER_COUNT:
            thread = threading.Thread(target=worker, name=f"research-{len(WORKERS)+1}", daemon=True)
            thread.start()
            WORKERS.append(thread)
        SECRET = signing


def session(env):
    def sign(key):
        return hmac.new(SECRET, key.encode(), hashlib.sha256).hexdigest()
    cookies = SimpleCookie()
    try:
        cookies.load(env.get("HTTP_COOKIE", ""))
    except CookieError:
        pass
    cookie = cookies.get("aissistly_workspace")
    if cookie:
        key, _, signature = cookie.value.partition(".")
        if key.isascii() and len(key) == 48 and hmac.compare_digest(sign(key), signature):
            return hashlib.sha256(key.encode()).hexdigest(), []
    key = secrets.token_hex(24)
    flag = "; Secure" if PUBLIC or env["wsgi.url_scheme"] == "https" else ""
    return hashlib.sha256(key.encode()).hexdigest(), [("Set-Cookie",
        f"aissistly_workspace={key}.{sign(key)}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000{flag}")]


def check_origin(env):
    if env.get("HTTP_SEC_FETCH_SITE") == "cross-site":
        raise Problem(403, "Open the app in its own browser tab.")
    origin = env.get("HTTP_ORIGIN")
    if origin and urlsplit(origin).netloc != env.get("HTTP_HOST"):
        loopback = ("localhost", "127.0.0.1", "::1")
        if PUBLIC or urlsplit(origin).hostname not in loopback or urlsplit("//" + env.get("HTTP_HOST", "")).hostname not in loopback:
            raise Problem(403, "Open the app on the same address as its server.")


def json_body(env, limit=BODY_LIMIT):
    check_origin(env)
    if env.get("CONTENT_TYPE", "").split(";")[0].strip() != "application/json":
        raise Problem(415, "Send a JSON request.")
    try:
        length = int(env.get("CONTENT_LENGTH") or 0)
    except ValueError as exc:
        raise Problem(400, "Invalid request length.") from exc
    if not 0 < length <= limit:
        raise Problem(413, f"Keep this request under {limit // 1024**2} MiB.")
    try:
        data = json.loads(env["wsgi.input"].read(length))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Problem(400, "Unable to read this request.") from exc
    if not isinstance(data, dict):
        raise Problem(400, "Send a JSON object.")
    return data


def check_research(data):
    query = data.get("query", "")
    if not isinstance(query, str) or len(query) > 16000:
        raise Problem(400, "Use up to 16,000 characters in one message.")
    image = data.get("image")
    if image:
        if not isinstance(image, str):
            raise Problem(400, "Choose an image file.")
        try:
            image_payload(image)
        except ValueError as exc:
            raise Problem(400, str(exc)) from exc
    if not query.strip() and not image:
        raise Problem(400, "Enter a product name, quote, question or image.")
    if data.get("direction") not in ROUTES:
        raise Problem(400, "Select China to USA or USA to China.")
    if data.get("previousDirection") is not None and data.get("previousDirection") not in ROUTES:
        raise Problem(400, "The original route is invalid.")
    if data.get("marketFocus") not in (None, "", "buyers", "suppliers"):
        raise Problem(400, "Choose buyers or suppliers for the research focus.")
    mode = data.get("mode","research")
    if "allowExternalAi" in data and not isinstance(data["allowExternalAi"],bool):
        raise Problem(400,"Choose a valid external AI preference for this message.")
    if mode not in ("chat","research"):
        raise Problem(400, "Choose a conversation or a report.")
    messages = data.get("messages", [])
    if not isinstance(messages,list) or len(messages)>64:
        raise Problem(400, "Send a short list of recent conversation turns.")
    context=[]
    for m in messages[-12:]:
        if not isinstance(m,dict) or m.get("role") not in ("user","assistant") or not isinstance(m.get("content"),str):
            raise Problem(400,"Conversation history must contain user and assistant text.")
        context.append({"role":m["role"],"content":m["content"][:1800]})
    previous_id=data.get("previousJobId")
    if previous_id is not None and (not isinstance(previous_id,str) or len(previous_id)>100):
        raise Problem(400,"Invalid previous conversation reference.")
    return {"query": query, "image": image, "direction": data["direction"], "previousDirection":data.get("previousDirection"), "marketFocus": data.get("marketFocus"),
            "budget": data.get("budget") if isinstance(data.get("budget"), (int, float)) else None,
            "mode":mode, "messages":context,"previousJobId":previous_id,"allowExternalAi":data.get("allowExternalAi") is True}


def claim_lane_question(owner):
    stamp = time.time()
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM tradelane_questions WHERE asked<=?", (stamp-3600,))
        count, first = db.execute("SELECT COUNT(*), MIN(asked) FROM tradelane_questions WHERE owner=?", (owner,)).fetchone()
        if count >= 20:
            raise Problem(429, "This workspace has used its 20 Product Analyst questions this hour.",
                          retry_after=max(1, math.ceil(first + 3600 - stamp)))
        db.execute("INSERT INTO tradelane_questions VALUES (?,?)", (owner, stamp))


def submit(owner, data, *, tradelane=False):
    payload = check_research(data)
    from product_prices import initial_search
    price_search = initial_search(payload) if tradelane or payload["mode"] == "chat" else None
    with GUARD:
        current = time.monotonic()
        for key, job in list(JOBS.items()):
            if current - job["time"] > 3600 and job["status"] in ("done", "error", "stopped"):
                del JOBS[key]
        busy = [j for j in JOBS.values() if j["status"] in ("queued", "running")]

        def capacity():
            if sum(j["owner"] == owner for j in busy) >= 3:
                raise Problem(429, "Three requests are already active in this workspace. A slot opens when one finishes.", retry_after=3)
            # A queued job may already fit in a free worker slot, even before the thread picks it up.
            if len(busy) >= WAITING_LIMIT + WORKER_COUNT:
                raise Problem(429, "The research queue is busy. Your message can be retried as soon as a slot opens.", retry_after=3)
            if PUBLIC and DB.stat().st_size >= 1024**3:
                raise Problem(507, "The hosted storage limit has been reached.")

        if tradelane:
            capacity()
            budget = data.get("budget")
            if budget is not None and (type(budget) not in (int, float) or not 0 < budget <= 1e15):
                raise Problem(400, "Enter a positive USD budget.")
            previous = None
            if payload["previousJobId"]:
                prior = JOBS.get(payload["previousJobId"])
                if not prior or not prior.get("tradelane") or prior["owner"] != owner or prior["status"] != "done":
                    raise Problem(404, "This earlier Product Analyst answer has expired. Send the product again.")
                if prior["result"].get("direction") == payload["direction"]:
                    previous = prior["result"]
            claim_lane_question(owner)
            payload.update(previous=previous, mode="tradelane", messages=[])
            ack = {"id": secrets.token_urlsafe(18), "status": "queued", "tradelane": True}
        elif payload["mode"] == "chat":
            with closing(connect()) as db, db:
                ack, added = chat_history.create_turn(db, owner, data, payload, capacity)
            if not added:
                return {**ack, "ahead": 0, **({"priceSearch":price_search} if price_search else {})}
            payload = None
        else:
            capacity()
            ack = {"id": secrets.token_urlsafe(18), "status": "queued"}
        if len(JOBS) >= 120:
            finished = next((k for k,j in JOBS.items() if j["status"] in ("done","error","stopped")), None)
            if finished:
                del JOBS[finished]
        key = ack["id"]
        if price_search:
            ack["priceSearch"] = price_search
        JOBS[key] = {**ack, "owner": owner, "time": current, "createdAt": chat_history.stamp()}
        PENDING.put_nowait((key, payload))
        return {**ack, "ahead": max(0,len(busy) - WORKER_COUNT + 1)}


def previous_evidence(owner, result, chat_id=None):
    if not result["warnings"] or HOSTED:
        return
    with closing(connect()) as db:
        sql = "SELECT body FROM reports WHERE owner=? AND direction=? AND title=?"
        params = [owner, result["direction"], result["title"]]
        if chat_id:
            sql += """ AND (id IN (SELECT snapshot FROM chat_turns WHERE owner=? AND chat=?)
                        OR id=(SELECT parent_report FROM chats WHERE owner=? AND id=?))"""
            params.extend([owner, chat_id, owner, chat_id])
        row = db.execute(sql + " ORDER BY created DESC, version DESC LIMIT 1", params).fetchone()
    if not row:
        return
    old = json.loads(row["body"]).get("report", {})
    seen = {s["url"] for s in result["sources"]}
    prior = [s for s in old.get("sources", []) if isinstance(s, dict) and s.get("url") not in seen and s.get("checkedAt")]
    if prior:
        result["sources"].extend([{**s, "previousVersion": True} for s in prior])
        result["warnings"].append("Some lookups failed. Previously saved source passages retain their original check dates.")


def update_phase(job, phase):
    with GUARD:
        job["phase"] = phase
        if "chatId" in job:
            with closing(connect()) as db, db:
                db.execute("UPDATE chat_turns SET phase=? WHERE owner=? AND job=? AND status='running'",
                           (phase, job["owner"], job["id"]))


def finish_job(job, result=None, error=None):
    with GUARD:
        if job.get("stopRequested"):
            job.update(status="stopped", phase=None, finishedAt=chat_history.stamp(), time=time.monotonic())
            return
        if "chatId" in job:
            with closing(connect()) as db, db:
                chat_history.finish(db, job["owner"], job["id"], result, error)
        elif result is not None:
            job["result"] = result
        if error:
            job["error"] = error
        job.update(status="error" if error else "done", phase=None, finishedAt=chat_history.stamp(), time=time.monotonic())


def worker():
    while True:
        key, payload = PENDING.get()
        job = None
        try:
            with GUARD:
                job = JOBS.get(key)
                if job is None or job["status"] != "queued":
                    continue
                if job.get("stopRequested"):
                    finish_job(job)
                    continue
                job.update(status="running", phase="research", startedAt=chat_history.stamp())
            if job.get("tradelane"):
                from tradelane_research import analyze
                from product_prices import attach_search
                prior_job = payload.pop("previous", None)
                result = analyze(payload, prior_job, phase=lambda p: update_phase(job, p),
                                 cancelled=lambda: bool(job.get("stopRequested")), cache_owner=job["owner"])
                if isinstance(result.get("report"), dict):
                    attach_search(result["report"], payload["query"], (prior_job or {}).get("report"))
                finish_job(job, result)
                continue
            previous = None
            if "chatId" in job:
                with closing(connect()) as db, db:
                    started = chat_history.start(db, job["owner"], key)
                if started is None:
                    # SQLite has no queued turn for this dispatch. Its existing durable state is authoritative.
                    with GUARD:
                        JOBS.pop(key, None)
                    continue
                payload, previous = started
            with model_progress(lambda phase: update_phase(job, phase)),openai_provider.request_scope(payload) as external:
                result = respond({**payload, "_preferAliexpress":True}, previous) if payload["mode"] == "chat" else generate(payload)
            if external["status"]:
                result["externalAIStatus"]=external["status"]
                result["modelProvider"]="openai" if external["status"]=="used" else "local-fallback"
            for report in (*result.get("productReports", ()), result):
                from product_prices import attach_search
                attach_search(report, payload["query"], previous)
                if report.get("kind") == "general":
                    continue
                sourcing = (payload["mode"] == "chat" and report.get("productOverview")
                            and (report.get("productEvidence") or {}).get("aliexpress") and not report.get("productQueryScope"))
                if sourcing:
                    from tradelane_pages import merchant_locations
                    from tradelane_research import supplement_delivery

                    supplement_delivery(report)
                    merchant_locations(report)
                previous_evidence(job["owner"], report, job.get("chatId"))
                annotate_report(report)
                if sourcing:
                    from tradelane_research import attach_sourcing_comparison

                    attach_sourcing_comparison(report)
                if focus := report.get("productQueryScope"):
                    excluded = {"future", "expired", "unverified", "directory", "date-unknown"}
                    if focus["metric"] == "price":
                        excluded.update(("stale", "historical", "cached"))
                    focus["items"] = [row for row in focus["items"] if (row.get("status") == "sourced"
                                      or focus["metric"] == "sales" and row.get("status") == "calculated"
                                      and row.get("priceRole") == DOCUMENTED_SALES) and
                                      row.get("quality", {}).get("status") not in excluded]
                    report["answer"] = focus["summary"] if focus["items"] else focus["empty"]
                elif report.get("productOverview"):
                    from product_investment import apply_import_decision
                    apply_import_decision(report)
            finish_job(job, result)
        except Exception:
            logging.exception("Research worker interrupted")
            if job is not None:
                try:
                    finish_job(job, error="This request could not finish. Retry this message or submit it again.")
                except sqlite3.Error:
                    logging.exception("Unable to persist research failure")
        finally:
            PENDING.task_done()


def save_report(owner, data):
    if HOSTED:
        raise Problem(409, "Save this report in this browser's report library.")
    report = data.get("report")
    direction = data.get("direction")
    if not isinstance(report, dict) or direction not in ROUTES or report.get("direction") != direction:
        raise Problem(400, "A report and its original direction are required.")
    title = str(data.get("title") or report.get("title") or "").strip()[:250]
    if not title:
        raise Problem(400, "A report title is required.")
    if len(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()) > REPORT_LIMIT:
        raise Problem(413, "This report exceeds the 12 MiB snapshot limit.")
    validate_report_links(data)
    key, stamp, parent = secrets.token_urlsafe(18), now(), data.get("parentId") or None
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if PUBLIC:
            usage = db.execute("SELECT COUNT(*), COALESCE(SUM(length(body)), 0) FROM reports WHERE owner=?", (owner,)).fetchone()
            if usage[0] >= 500 or usage[1] > 50 * 1024**2 or DB.stat().st_size > 1024**3:
                raise Problem(507, "The hosted report storage limit has been reached. Download the current report for safekeeping.")
        family, version = key, 1
        if parent:
            row = db.execute("SELECT family, direction FROM reports WHERE id=? AND owner=?", (parent, owner)).fetchone()
            if not row:
                raise Problem(404, "The earlier report is unavailable in this workspace.")
            if row["direction"] != direction:
                raise Problem(400, "Save the other direction as a new report.")
            family = row["family"]
            version = db.execute("SELECT MAX(version)+1 FROM reports WHERE family=?", (family,)).fetchone()[0]
        snapshot = {**data, "id": key, "parentId": parent, "version": version, "createdAt": stamp, "title": title, "direction": direction}
        db.execute("INSERT INTO reports VALUES (?,?,?,?,?,?,?,?)",
                   (key, owner, family, version, stamp, title, direction, json.dumps(snapshot, ensure_ascii=False)))
        chat_history.link_report(db, owner, data.get("chatId"), data.get("turnId"), key, direction)
    return snapshot


def validate_report_links(data):
    pending = [data]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            for key, val in node.items():
                if key in ("url", "source", "sourceUrl") and isinstance(val, str) and val.strip():
                    parsed = urlsplit(val.strip())
                    if key in ("url", "sourceUrl") and (parsed.scheme not in ("http", "https") or not parsed.hostname):
                        raise Problem(400, "Use a full HTTP or HTTPS address for a source link.")
                    if parsed.scheme in ("javascript", "data", "file", "vbscript"):
                        raise Problem(400, "Use HTTP or HTTPS links, or a plain text evidence reference.")
                elif isinstance(val, (dict, list)):
                    pending.append(val)
        elif isinstance(node, list):
            pending.extend(node)


def limit_report_saves(owner):
    if not PUBLIC:
        return
    stamp = time.monotonic()
    with GUARD:
        for old in list(REPORT_SAVES):
            if REPORT_SAVES[old][-1] <= stamp - 3600:
                del REPORT_SAVES[old]
        recent = REPORT_SAVES.setdefault(owner, deque())
        while recent and recent[0] <= stamp - 3600:
            recent.popleft()
        if len(recent) >= 90:
            raise Problem(429, "This workspace has reached its hourly report-save limit. You can continue chatting.", retry_after=int(3600-stamp+recent[0])+1)
        recent.append(stamp)


def api(method, path, owner, env):
    if method == "POST" and path in ("/api/product-prices", "/api/manufacturer-alternatives"):
        from product_prices import order_quantity, search_prices
        data = json_body(env, limit=2048)
        if any(type(data[field]) is not bool for field in ("refresh", "supplierOnly") if field in data):
            raise Problem(400, "Choose valid price search options.")
        direction = data.get("direction", "CN_US")
        quantity = order_quantity(data.get("orderQuantity"))
        if not isinstance(direction, str) or direction not in ROUTES or ("orderQuantity" in data and quantity is None):
            raise Problem(400, "Choose a trade direction and a whole order quantity from 1 to 1,000,000.")
        destination = data.get("deliveryDestination")
        if destination is not None and (not isinstance(destination, str) or len(destination) > 80 or not destination.isprintable()):
            raise Problem(400, "Use a U.S. ZIP code or a short destination name for delivery.")
        if path == "/api/manufacturer-alternatives":
            from product_prices import factory_alternatives
            if direction != "CN_US" or data.get("supplierOnly"):
                raise Problem(400, "Manufacturer comparisons require a China to USA search across suppliers.")
            return 200, factory_alternatives(data.get("query"), quantity=quantity, destination=destination,
                                             refresh=data.get("refresh", False))
        return 200, search_prices(data.get("query"), refresh=data.get("refresh", False),
                                  supplier_only=data.get("supplierOnly", False), direction=direction,
                                  quantity=quantity, destination=destination,
                                  **({"automatic":True} if env.get("HTTP_X_PRICE_REFRESH")=="scheduled" else {}))
    if path == "/api/tradelane/config" and method == "GET":
        from tradelane_index import source_counts, source_audit
        from tradelane_research import enabled
        return 200, {"openaiAvailable": enabled(), "sourceCounts": source_counts(), "sourceAudit": source_audit()}
    if path == "/api/tradelane/sources" and method == "GET":
        from tradelane_index import select_sources
        args = parse_qs(env.get("QUERY_STRING", ""))
        direction = args.get("direction", ["CN_US"])[0]
        if direction not in ROUTES:
            raise Problem(400, "Select a trade direction.")
        return 200, {"sources": select_sources(args.get("q", [""])[0], direction, for_research=False)}
    if method == "POST" and path == "/api/tradelane/research":
        return 202, submit(owner, {**json_body(env), "mode": "research"}, tradelane=True)
    if method == "DELETE" and path.startswith("/api/tradelane/jobs/"):
        check_origin(env)
        with GUARD:
            job = JOBS.get(path.removeprefix("/api/tradelane/jobs/"))
            if not job or not job.get("tradelane") or job["owner"] != owner:
                raise Problem(404, "This Product Analyst job is unavailable in this workspace.")
            if job["status"] in ("running", "queued"):
                job["stopRequested"] = True
            return 200, {"status": "stopped" if job.get("stopRequested") else job["status"]}
    if method=="POST" and path=="/api/freight-worksheet":
        from freight_worksheet import Incomplete, calculate
        data = json_body(env,limit=24_000)
        if not isinstance(data.get("worksheet"),str) or data.get("direction") not in ("CN_US","US_CN"):
            raise Problem(400,"Supply a text carrier worksheet and its trade direction.")
        try:
            mode,quote = calculate(data["worksheet"],data["direction"])
        except Incomplete as exc:
            raise Problem(400,str(exc)) from exc
        return 200,{"mode":mode,"quote":quote}
    if method=="GET" and path=="/api/marketplaces":
        from marketplace_directory import catalog
        return 200, catalog()
    if method == "GET" and path == "/api/status":
        offline = os.getenv("AISSISTLY_OFFLINE", "").lower() in ("1", "yes", "true")
        return 200, {"searchConfigured": not offline, "searchProvider": "SearXNG" if os.getenv("AISSISTLY_SEARXNG_URL") else "DuckDuckGo HTML",
                     "researchWorkers": WORKER_COUNT, "maxWaitingJobs": WAITING_LIMIT, "modelConcurrency": MODEL_CONCURRENCY,**openai_provider.availability(),
                     "chatConfigured":os.getenv("AISSISTLY_CHAT","on").lower()!="off",
                     "visionConfigured": not HOSTED and os.getenv("AISSISTLY_VISION", "on").lower() != "off", "hosted": HOSTED}
    if method == "POST" and path == "/api/research":
        return 202, submit(owner, json_body(env))
    if path == "/api/chats" and method == "GET":
        with closing(connect()) as db:
            return 200, chat_history.list_chats(db, owner)
    if path.startswith("/api/chats/") and method in ("GET", "DELETE"):
        chat_id = chat_history.ident(path.removeprefix("/api/chats/"), "chat identifier")
        with closing(connect()) as db, db:
            if method == "DELETE":
                check_origin(env)
                return 200, chat_history.remove(db, owner, chat_id)
            db.execute("BEGIN")
            return 200, chat_history.detail(db, owner, chat_id)
    if method == "GET" and path.startswith("/api/jobs/"):
        key = path.removeprefix("/api/jobs/")
        with GUARD:
            job = JOBS.get(key)
            if job and job["owner"] == owner and "chatId" not in job:
                public_job = {k: v for k, v in job.items() if k not in ("owner", "time", "stopRequested")}
                if job.get("stopRequested"):
                    public_job.update(status="stopped", phase=None)
                return 200, public_job
        with closing(connect()) as db:
            saved = chat_history.job(db, owner, key)
        if saved:
            return 200, saved
        raise Problem(404, "This job is unavailable in this workspace.")
    if method == "POST" and path == "/api/reports":
        limit_report_saves(owner)
        return 201, save_report(owner, json_body(env, REPORT_LIMIT))
    if method == "GET" and path == "/api/reports":
        with closing(connect()) as db:
            rows = db.execute("SELECT id, version, created AS createdAt, title, direction FROM reports "
                              "WHERE owner=? ORDER BY created DESC, version DESC, rowid DESC", (owner,)).fetchall()
        return 200, {"reports": [dict(r) for r in rows]}
    if method == "GET" and path.startswith("/api/reports/"):
        with closing(connect()) as db:
            row = db.execute("SELECT body FROM reports WHERE owner=? AND id=?", (owner, path.split("/")[-1])).fetchone()
        if row:
            return 200, json.loads(row["body"])
    raise Problem(404, "This resource is unavailable in this workspace.")


def application(env, start_response):
    path, method = env["PATH_INFO"], env["REQUEST_METHOD"]
    headers = [("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"), ("Cache-Control", "no-store")]
    mime = "application/json; charset=utf-8"
    try:
        if path.startswith("/api/"):
            initialize()
            owner, cookie = session(env)
            headers.extend(cookie)
            status, obj = api(method, path, owner, env)
            body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode()
        else:
            if method not in ("GET", "HEAD"):
                raise Problem(405, "Use GET to open the app.")
            target = (STATIC / unquote(path).lstrip("/")).resolve()
            if not target.is_relative_to(STATIC.resolve()):
                raise Problem(404, "Page unavailable.")
            if not target.is_file() and not target.suffix:
                target = STATIC / "index.html"
            if not target.is_file():
                raise Problem(404, "Build the frontend with npm run build, then reopen the app.")
            mime = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
            if target.suffix in (".js", ".mjs"):
                mime = "application/javascript"
            status, body = 200, target.read_bytes()
    except Problem as exc:
        status, body = exc.code, json.dumps({"error": str(exc)}).encode()
        if exc.retry_after:
            headers.append(("Retry-After",str(exc.retry_after)))
    except (ValueError, TypeError, OverflowError):
        status, body = 400, b'{"error":"Invalid input. Check the supplied fields."}'
    except sqlite3.Error:
        logging.exception("SQLite operation failed")
        status, body = 503, b'{"error":"Local storage is unavailable. Check disk space and retry."}'
    headers.extend([("Content-Type", mime), ("Content-Length", str(len(body)))])
    start_response(f"{status} {HTTPStatus(status).phrase}", headers)
    return [b"" if method == "HEAD" else body]


class ThreadedServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    initialize()
    with make_server(args.host, args.port, application, server_class=ThreadedServer) as httpd:
        print(f"AI/SSISTLY is ready at http://{args.host}:{args.port}. Press Ctrl+C to stop.", flush=True)
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            sys.exit(0)

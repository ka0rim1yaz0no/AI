"""Open original public pages and extract attributable text and product offers."""
import concurrent.futures
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import threading
import time
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, ProxyHandler, build_opener
import xml.etree.ElementTree as ET


class SourceError(Exception):
    pass


class SourceHTTPError(SourceError):
    def __init__(self,status,retry_after=None):
        self.status=status
        self.retry_after=retry_after
        super().__init__(f"The site returned HTTP {status}.")


DNS_WORKERS=concurrent.futures.ThreadPoolExecutor(max_workers=3,thread_name_prefix="site-dns")
DNS_SLOTS=threading.BoundedSemaphore(3)


class SocketDeadlines:
    """One watchdog interrupts overdue public reads, even when a peer trickles headers."""

    def __init__(self):
        self.condition = threading.Condition()
        self.deadlines = {}
        self.worker = None

    def register(self, sock, until):
        with self.condition:
            if time.monotonic() >= until:
                raise SourceError("The website scan reached its time limit.")
            if self.worker is None:
                worker = threading.Thread(target=self._run, name="source-deadlines", daemon=True)
                try:
                    worker.start()
                except RuntimeError as exc:
                    raise SourceError("The website deadline worker is temporarily unavailable.") from exc
                self.worker = worker
            self.deadlines[sock] = until
            self.condition.notify()

    def discard(self, sock):
        with self.condition:
            if self.deadlines.pop(sock, None) is not None:
                self.condition.notify()

    def _run(self):
        while True:
            with self.condition:
                while not self.deadlines:
                    self.condition.wait()
                sock = min(self.deadlines, key=self.deadlines.__getitem__)
                remaining = self.deadlines[sock] - time.monotonic()
                if remaining > 0:
                    self.condition.wait(remaining)
                    continue
                del self.deadlines[sock]
            try:
                # SSLSocket.shutdown clears the TLS object. Doing that from
                # this thread can interrupt connect() between TCP setup and
                # do_handshake(). Interrupt only the underlying transport.
                if isinstance(sock, ssl.SSLSocket):
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
                else:
                    sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass  # The request may have closed the socket while the watchdog woke.


SOCKET_DEADLINES = SocketDeadlines()


def public_addresses(host,port,until):
    if until is None:
        return socket.getaddrinfo(host,port,type=socket.SOCK_STREAM)
    remaining=until-time.monotonic()
    if remaining<=0 or not DNS_SLOTS.acquire(timeout=max(0,remaining)):
        raise SourceError("The website scan reached its time limit.")
    try:
        lookup=DNS_WORKERS.submit(socket.getaddrinfo,host,port,0,socket.SOCK_STREAM)
    except RuntimeError as exc:
        DNS_SLOTS.release()
        raise SourceError("The website lookup worker is temporarily unavailable.") from exc
    lookup.add_done_callback(lambda _: DNS_SLOTS.release())
    try:
        return lookup.result(timeout=max(0,until-time.monotonic()))
    except concurrent.futures.TimeoutError as exc:
        lookup.cancel()
        raise SourceError("The website lookup exceeded its time limit.") from exc


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clipped(text, length):
    return " ".join(str(text or "").split())[:length]


def read_public(url, redirects=3, json_data=False, *, guard=None, limit=1_500_000, until=None,
                on_bytes=None, on_headers=None, socket_timeout=5, csv_data=False, pdf_data=False,
                user_agent="AISSISTLY/1.0 (local product research)", json_media_types=(), head_only=False):
    """Read a public record or return its HTTP status without a body or redirect follow-up."""
    for _ in range(redirects + 1):
        if guard:
            guard(url)
        parsed = urlsplit(url)
        if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
            raise SourceError("Only public HTTP or HTTPS pages can be opened.")
        if len(url) > 3000 or any(ord(c) < 32 for c in url):
            raise SourceError("Invalid listing URL.")
        host = parsed.hostname.encode("idna").decode("ascii")
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        if port not in (80, 443):
            raise SourceError("The listing must use a standard public web port.")
        addresses = public_addresses(host, port, until)
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global or ipaddress.ip_address(a[4][0]).is_multicast for a in addresses):
            raise SourceError("This address is private or unavailable.")
        address = next((a for a in addresses if a[0] == socket.AF_INET), addresses[0])
        sock = socket.socket(address[0], socket.SOCK_STREAM)
        timeout=socket_timeout if until is None else min(socket_timeout,until-time.monotonic())
        if timeout<=0:
            sock.close()
            raise SourceError("The website scan reached its time limit.")
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
        res = None
        try:
            sock.settimeout(timeout)
            if parsed.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            if until is not None:
                # Creating a trust context may have used the last of the
                # deadline. Do not start a fresh full-length connect here.
                remaining=until-time.monotonic()
                if remaining<=0:
                    raise SourceError("The website scan reached its time limit.")
                sock.settimeout(min(timeout,remaining))
                SOCKET_DEADLINES.register(sock, until)
            sock.connect(address[4])
            if until is not None and time.monotonic()>=until:
                raise SourceError("The website connection took too long.")
            conn.sock = sock
            path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
            query = quote(parsed.query, safe="=&%+/?@:$,;!()*'-._~")
            conn.request("HEAD" if head_only else "GET", urlunsplit(("", "", path, query, "")), headers={
                "User-Agent": user_agent,
                "Accept": "application/pdf" if pdf_data else "text/csv" if csv_data else "application/json" if json_data else "text/html, application/xml, application/xhtml+xml, text/plain",
                "Accept-Encoding": "identity",
            })
            res = conn.getresponse()
            if head_only:
                return url, res.status
            if res.status in (301, 302, 303, 307, 308) and res.getheader("Location"):
                url = urljoin(url, res.getheader("Location"))
                continue
            if res.status != 200:
                raise SourceHTTPError(res.status,res.getheader("Retry-After"))
            if on_headers:
                on_headers(url,res.headers)
            mime = res.headers.get_content_type()
            json_attachment = (json_data and host == "hts.usitc.gov" and parsed.path == "/reststop/exportList"
                               and mime == "application/octet-stream" and res.headers.get_filename()=="htsdata.json")
            if pdf_data and mime != "application/pdf":
                raise SourceError("The publisher did not return a PDF.")
            json_response = json_data and (mime == "application/json" or mime in json_media_types)
            if not pdf_data and mime not in ("text/html", "application/xhtml+xml", "text/plain", "text/xml", "application/xml", "application/rss+xml", "application/atom+xml") and not json_response and not (csv_data and mime == "text/csv") and not json_attachment:
                raise SourceError("This source requires a text or HTML version.")
            deadline = min(time.monotonic() + 8,until if until is not None else float("inf"))
            raw = bytearray()
            while len(raw) <= limit:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SourceError("The page took too long to download.")
                # A bounded read also handles peers that dribble an oversized body.
                part = res.read1(min(65536, limit+1-len(raw)))
                if time.monotonic() >= deadline:
                    raise SourceError("The page took too long to download.")
                if not part:
                    break
                if on_bytes:
                    on_bytes(len(part))
                raw.extend(part)
            if len(raw) > limit:
                raise SourceError("The page exceeds its research byte limit.")
            return url, bytes(raw) if pdf_data else raw.decode(res.headers.get_content_charset() or "utf-8", errors="replace")
        finally:
            if until is not None:
                SOCKET_DEADLINES.discard(sock)
            if res is not None:
                res.close()
            conn.close()
            sock.close()
    raise SourceError("The listing redirected too many times.")


def public(url, json_data=False, *, guard=None):
    try:
        return read_public(url, json_data=json_data, guard=guard) if guard else read_public(url, json_data=json_data)
    except (OSError, UnicodeError, ValueError, LookupError, http.client.HTTPException) as exc:
        raise SourceError(f"Unable to open this source ({type(exc).__name__}).") from exc


def official_response(url, *, json_data=False):
    """An official-series adapter can only attribute records served by that publisher."""
    final, body = public(url, json_data=json_data) if json_data else public(url)
    expected, actual = urlsplit(url), urlsplit(final)
    if actual.scheme!="https" or actual.hostname!=expected.hostname or actual.path.rstrip("/")!=expected.path.rstrip("/"):
        raise SourceError("The response did not come from the expected publisher and record endpoint.")
    return final, body


PUBLISHER_DATE_FIELDS = {
    "article:published_time":"publicationDate", "datepublished":"publicationDate",
    "datepublishedutc":"publicationDate", "citation_publication_date":"publicationDate",
    "article:modified_time":"pageModifiedDate", "datemodified":"pageModifiedDate",
    "og:updated_time":"pageModifiedDate",
}


def collect_page_date(attrs, dates):
    key = (attrs.get("property") or attrs.get("itemprop") or attrs.get("name") or "").casefold()
    field = PUBLISHER_DATE_FIELDS.get(key)
    raw = (attrs.get("content") or attrs.get("datetime") or "").strip()
    if not field or not re.match(r"^\d{4}-\d\d-\d\d(?:[T\s]|$)",raw):
        return
    try:
        day = datetime.fromisoformat(raw[:10]).date().isoformat()
    except ValueError:
        return
    dates.setdefault(field,set()).add(day)


def publisher_dates(dates):
    result = {key:next(iter(values)) for key,values in dates.items() if len(values)==1}
    conflicts = {key:sorted(values) for key,values in dates.items() if len(values)>1}
    if conflicts:
        result["dateDisagreements"]=conflicts
    return result


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title = self.meta = ""
        self.dates = {}
        self.parts, self.structured, self.links = [], [], []
        self.result_anchor = None
        self.tag = ""
        self.hidden = 0
        self.script = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tag = tag
        if tag in ("script", "style", "noscript", "svg"):
            self.hidden += 1
        if tag == "script" and (a.get("type") or "").lower() == "application/ld+json":
            self.script = []
        if tag == "meta" and a.get("name") == "description":
            self.meta = clipped(a.get("content"), 550)
        if tag in ("meta","time"):
            collect_page_date(a,self.dates)
        if tag == "a":
            self.result_anchor = None
            if "result__a" in (a.get("class") or "").split():
                self.result_anchor = {"url": a.get("href", ""), "title": ""}
                self.links.append(self.result_anchor)

    def handle_endtag(self, tag):
        if tag == "a":
            self.result_anchor = None
        if tag in ("script", "style", "noscript", "svg"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "script" and self.script is not None:
            try:
                self.structured.append(json.loads("".join(self.script)))
            except (ValueError, RecursionError):
                pass
            self.script = None
        self.tag = ""

    def handle_data(self, data):
        if self.result_anchor is not None and not self.hidden:
            self.result_anchor["title"] = (self.result_anchor["title"] + data)[:500]
        if self.script is not None:
            self.script.append(data)
        if self.tag == "title":
            self.title += data.strip()
        if not self.hidden and data.strip():
            self.parts.append(data.strip())


def products(blocks):
    pending = list(blocks)
    while pending:
        block = pending.pop()
        if isinstance(block, list):
            pending.extend(block)
        elif isinstance(block, dict):
            kinds = block.get("@type", "")
            if "Product" in (kinds if isinstance(kinds, list) else [kinds]):
                yield block
            else:
                for key in ("@graph","itemListElement","item","mainEntity"):
                    if isinstance(block.get(key),(dict,list)):
                        pending.append(block[key])


def open_source(url, subject=""):
    from marketplace_directory import record_restriction
    def access_check(target):
        if reason:=record_restriction(target):
            raise SourceError(reason)
    access_check(url)
    final_url, body = public(url, guard=access_check)
    page = Page()
    page.feed(body)
    if re.search(r"captcha|just a moment|robot check|access denied|verify you are human|security verification", page.title, re.I):
        raise SourceError("The site requested verification before showing the listing.")
    words = set(re.findall(r"[\w\u3400-\u9fff]{3,}", subject.lower()))
    relevant = [p for p in page.parts if len(p) > 35 and any(w in p.lower() for w in words)]
    excerpt = clipped((relevant or [page.meta or " ".join(page.parts)])[0], 550)
    items,details = [],[]
    for p in products(page.structured):
        if p.get("name"):
            fields={}
            for key in ("name","brand","sku","mpn","category","material","description"):
                raw=p.get(key)
                if isinstance(raw,dict): raw=raw.get("name")
                if isinstance(raw,(str,int,float)) and raw!="":
                    fields[key]=clipped(raw,180 if key!="description" else 300)
            if fields.get("name"): details.append(fields)
        offers = p.get("offers", [])
        offers = offers if isinstance(offers, list) else [offers]
        for offer in offers:
            if not isinstance(offer, dict) or not re.fullmatch(r"\d+(?:\.\d+)?", str(offer.get("price", ""))):
                continue
            currency = offer.get("priceCurrency", "")
            if isinstance(currency, str) and re.fullmatch("[A-Z]{3}", currency):
                items.append({"name": clipped(p.get("name"), 120), "sku":clipped(offer.get("sku") or p.get("sku") or p.get("mpn"),85),
                              "price": str(offer["price"]),
                              "currency": currency, "validUntil": clipped(offer.get("priceValidUntil") or offer.get("validThrough"), 30),
                              "validFrom": clipped(offer.get("validFrom"), 30),
                              "condition": clipped(offer.get("itemCondition"), 150)})
    if len(excerpt) < 24 and not items and not details:
        raise SourceError("The page did not expose a readable product or evidence passage.")
    launch_passages=[p for p in page.parts if 30<len(p)<3000 and re.search(r"availab|pre.order|goes on sale|on sale|推出|上市",p,re.I)]
    dates=publisher_dates(page.dates)
    return {"url": final_url, "title": clipped(page.title or urlsplit(final_url).hostname, 180),
            "text": excerpt, "checkedAt": now(), "offers": items[:4],"productDetails":details[:8],"publishedDate":dates.get("publicationDate",""),**dates,
            "availabilityPassage":clipped(" ".join(launch_passages[:3]),800)}


MODEL_CONCURRENCY = 2 if os.getenv("AISSISTLY_MODEL_CONCURRENCY") == "2" else 1
MODEL_SLOT = threading.BoundedSemaphore(MODEL_CONCURRENCY)
MODEL_PROGRESS = ContextVar("aissistly_model_progress", default=None)


@contextmanager
def model_progress(report):
    token = MODEL_PROGRESS.set(report)
    try:
        yield
    finally:
        MODEL_PROGRESS.reset(token)


@contextmanager
def model_slot(wait=None):
    report = MODEL_PROGRESS.get()
    if report:
        report("waiting-model")
    if not (MODEL_SLOT.acquire() if wait is None else MODEL_SLOT.acquire(timeout=wait)):
        if report:
            report("research")
        raise SourceError("The fallback model is busy. Retry this turn shortly.")
    try:
        if report:
            report("generating")
        yield
    finally:
        MODEL_SLOT.release()
        if report:
            report("research")


def local_json(url, payload=None, timeout=5, *, slot_wait=None):
    # These addresses come only from operator configuration.
    parsed = urlsplit(url)
    if parsed.hostname not in ("localhost", "127.0.0.1", "::1") or parsed.scheme not in ("http", "https"):
        raise SourceError("Configure the adapter with a loopback address on this PC.")
    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *args):
            return None
    model = payload is not None and parsed.path.rstrip("/") in ("/api/chat", "/api/generate")
    # Chat and photos share a CPU model. Keep a follow-up chat from resetting
    # the vision model's warm interval to the shorter server default.
    if (model and isinstance(payload,dict) and "keep_alive" not in payload and
            payload.get("model") and payload["model"] == os.getenv("AISSISTLY_VISION_MODEL")):
        payload = {**payload,"keep_alive":"60m"}
    request = Request(url, data=json.dumps(payload).encode() if payload is not None else None,
                      headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with model_slot(slot_wait) if model else nullcontext():
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=timeout) as response:
                raw = response.read(1_500_001)
                if len(raw) > 1_500_000:
                    raise SourceError("The local adapter returned more than 1.5 MB.")
                return json.loads(raw)
    except HTTPError as exc:
        raise SourceHTTPError(exc.code) from exc
    except (OSError, ValueError) as exc:
        raise SourceError(f"The local service did not answer ({type(exc).__name__}).") from exc


def model_timeout():
    try:
        return max(10, min(240, int(os.getenv("AISSISTLY_MODEL_TIMEOUT", "150"))))
    except ValueError:
        return 150


def discover(query, language, *, limit=3, accept=None, include_titles=False, until=None, marketplace_index=False,
             include_excerpt=False):
    """Return indexed URLs, optionally with their same-result anchor titles."""
    engine = os.getenv("AISSISTLY_SEARXNG_URL", "").strip()
    if engine:
        arguments = {"q": query, "format": "json", "language": language}
        # Product searches need providers that retain the marketplace domain
        # filter. Leave the general research path and its provider order alone.
        providers_to_try = (marketplace_index,) if marketplace_index else ("", "bing,yahoo")
        for providers in providers_to_try:
            params = urlencode({**arguments, **({"engines": providers} if providers else {})})
            try:
                url = engine.rstrip("/") + "/search?" + params
                if until is None:
                    result = local_json(url)
                else:
                    remaining = until - time.monotonic()
                    if remaining <= 0:
                        return []
                    result = local_json(url, timeout=min(remaining, 5))
            except SourceHTTPError as exc:
                if exc.status in (401, 403):
                    break
                continue
            except SourceError:
                continue
            rows = result.get("results") if isinstance(result, dict) else None
            if isinstance(rows, list):
                matches = [r for r in rows if isinstance(r, dict) and isinstance(r.get("url"), str)
                           and r["url"].startswith(("https://","http://")) and (not accept or accept(r["url"]))]
                if matches:
                    if include_titles:
                        return [{"url": r["url"], "title": clipped(r.get("title"), 400),
                                 **({"excerpt": clipped(r.get("content"), 500)} if include_excerpt else {})}
                                for r in matches[:limit]]
                    return [r["url"] for r in matches[:limit]]
                if marketplace_index and not result.get("unresponsive_engines"):
                    return []
        if marketplace_index:
            # Let the caller choose a separate bounded fallback. An outage
            # must not be reported to the UI as a successful empty lookup.
            raise SourceError("A public product index did not complete the search.")
    location = "cn-zh" if language.startswith("zh") else "us-en"
    url = "https://html.duckduckgo.com/html/?" + urlencode({"q": query, "kl": location})
    if until is None:
        _, body = public(url)
    elif time.monotonic() < until:
        _, body = read_public(url, until=until)
    else:
        return []
    page = Page()
    page.feed(body)
    candidates = []
    for record in page.links[:limit * 8 if accept else limit]:
        link = record["url"]
        parsed = urlsplit(link)
        target = parse_qs(parsed.query).get("uddg", [link])[0] if parsed.hostname in ("duckduckgo.com", "www.duckduckgo.com") else link
        if target.startswith(("http://", "https://")) and (not accept or accept(target)):
            candidates.append({"url": target, "title": clipped(record["title"], 400)} if include_titles else target)
            if len(candidates) == limit:
                break
    return candidates


CATALOGS = (
    ("thermos.com", (("bottle", r"bottles?|flasks?|水瓶|水杯|保温杯"), ("tumbler", r"tumblers?|mugs?"), ("food jar", r"lunch|food jars?"))),
    ("www.ugreen.com", (("charger", r"chargers?|electronics|充电器"), ("cable", r"cables?|数据线"), ("hub", r"usb|hubs?"), ("power bank", r"power banks?|充电宝"))),
    ("www.muji.us", (("pen", r"pens?\b|stationery|文具"), ("organizer", r"organizers?|storage|desk accessories|收纳"),
                     ("bag", r"bags?|包袋"), ("notebook", r"notebooks?|笔记本"), ("cup", r"cups?|ceramics?"))),
)


def catalog_queries(subject, generic_budget):
    matches = []
    for domain, choices in CATALOGS:
        for term, pattern in choices:
            if re.search(pattern, subject, re.I):
                matches.append((domain, term))
                break
    if not matches and generic_budget:
        matches = [("thermos.com", "bottle"), ("www.muji.us", "pen")]
    return matches[:2]


def merchant_candidates(domain, term):
    query = urlencode({"q": term, "resources[type]": "product", "resources[limit]": 2})
    url, data = public(f"https://{domain}/search/suggest.json?{query}", json_data=True)
    matches = []
    for row in json.loads(data).get("resources", {}).get("results", {}).get("products", []):
        path = urlsplit(row.get("url") or "").path
        title = clipped(row.get("title"), 160)
        if re.fullmatch(r"/products/[\w%-]+", path) and title:
            matches.append({"title": title, "url": f"https://{domain}{path}"})
    if not matches:
        raise SourceError("No matching merchant catalog entries were returned.")
    return {"url": url, "title": f"{domain} product catalog", "checkedAt": now(), "text": ", ".join(v["title"] for v in matches), "matches":matches}


ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"


def exchange():
    final, xml = official_response(ECB)
    root = ET.fromstring(xml)
    observations={}
    for node in root.iter():
        day=node.get("time","")
        if not re.fullmatch(r"\d{4}-\d\d-\d\d",day) or day>now()[:10]:
            continue
        try:
            datetime.strptime(day,"%Y-%m-%d")
        except ValueError:
            continue
        same_day=observations.setdefault(day,{"USD":set(),"CNY":set()})
        for child in node:
            ccy=child.get("currency")
            if ccy not in same_day:
                continue
            try:
                value=float(child.get("rate",""))
            except ValueError:
                continue
            if math.isfinite(value) and value>0:
                same_day[ccy].add(value)
    if not observations:
        raise SourceError("The ECB feed did not contain a dated rate observation.")
    day=max(observations)
    rates=observations[day]
    if any(len(values)!=1 for values in rates.values()):
        raise SourceError("The latest ECB observation lacks one unambiguous USD and CNY rate for the same date.")
    usd,cny=next(iter(rates["USD"])),next(iter(rates["CNY"]))
    return {"title": "ECB euro reference rates", "url": final, "text": f"1 EUR = {usd} USD and {cny} CNY on {day}.",
            "checkedAt": now(), "effectiveDate": day, "rate": usd / cny, "formula": f"{usd} ÷ {cny}"}


def exact_tariff_line(code):
    api="https://hts.usitc.gov/reststop/exportList?" + urlencode({"from":code,"to":code,"format":"JSON","styles":"false"})
    final,raw=official_response(api,json_data=True)
    rows=json.loads(raw)
    exact=[r for r in rows if isinstance(r,dict) and r.get("htsno")==code] if isinstance(rows,list) else []
    if not exact:
        raise SourceError("No exact HTS line was returned for that code.")
    entries={(clipped(re.sub("<[^>]+>"," ",str(record.get("description") or "")),260),clipped(record.get("general"),80)) for record in exact}
    if len(entries)!=1:
        raise SourceError("The export returned conflicting text or General rates for the same HTS line.")
    desc,general=entries.pop()
    text=f"{code} · {desc}"
    if general:
        text+=f" · General column: {general}"
    stamp=now()
    return {"title":"USITC HTS line "+code,"url":final,"text":text,"checkedAt":stamp,
            "generalRate":general,"description":desc,
            "row":{"label":"USITC candidate heading","value":f"{code} · {desc}","source":final,"status":"sourced","checkedAt":stamp,
                   "country":"USA","recordLocator":"HTS "+code+", exact export row","variant":desc,
                   "conditions":f"General column: {general or 'verify parent provision'}. Confirm edition, entry date, material, use, origin, Chapter 99 and separate trade orders. Classification is pending."}}


def tariff_candidates(term):
    url = "https://hts.usitc.gov/reststop/search?" + urlencode({"keyword": term})
    final, raw = official_response(url, json_data=True)
    rows = json.loads(raw)
    if not isinstance(rows, list):
        raise SourceError("The USITC schedule returned an unreadable result.")
    stamp = now()
    items = []
    digits = re.sub(r"[. ]", "", term)
    words = {w for w in re.findall(r"[a-z]{3,}", term.lower()) if w not in ("the", "with", "and", "for")}
    for row in rows:
        if not isinstance(row, dict):
            continue
        code = str(row.get("htsno") or "")
        description = clipped(re.sub("<[^>]*>", "", str(row.get("description") or "")), 260)
        if not re.fullmatch(r"[0-9.]{4,14}", code) or not description:
            continue
        if digits.isdigit() and not code.replace(".", "").startswith(digits):
            continue
        if words and not any(word in description.lower() for word in words):
            continue
        items.append({"label":"USITC search lead","value":f"{code} · {description}","code":code,"source":final,"checkedAt":stamp,"status":"unverified",
                      "conditions":"Keyword search lead. The exact schedule line, revision and product applicability require confirmation."})
        if len(items) >= 3:
            break
    if not items:
        raise SourceError("USITC returned no coded candidate for this search. Supply a more specific product term or tariff code.")
    related=[]
    for position,result,error in in_parallel([(n,exact_tariff_line,(i["code"],)) for n,i in enumerate(items)],workers=3):
        if not error:
            items[position]=result.pop("row")
            related.append(result)
    return {"title": "USITC Harmonized Tariff Schedule search", "url": final, "checkedAt": stamp,
            "text": " | ".join(i["value"] for i in items), "items": items,"relatedSources":related,"evidenceRole":"discovery"}


def trade_observations(code, direction, year):
    reporter, partner = (842, 156) if direction == "CN_US" else (156, 842)
    url = "https://comtradeapi.un.org/public/v1/preview/C/A/HS?" + urlencode({
        "reporterCode":reporter, "partnerCode":partner, "flowCode":"M", "period":year, "cmdCode":code})
    final, raw = official_response(url, json_data=True)
    items = []
    stamp = now()
    for row in json.loads(raw).get("data") or []:
        if (str(row.get("cmdCode")) != code or row.get("flowCode") != "M" or row.get("reporterCode") != reporter
                or row.get("partnerCode") != partner or row.get("partner2Code") != 0 or row.get("motCode") != 0
                or row.get("customsCode") != "C00" or str(row.get("period")) != str(year)):
            continue
        number = row.get("primaryValue")
        if type(number) not in (int,float) or not math.isfinite(number) or number < 0:
            continue
        year = str(row["period"])
        items.append({"label": f"{year} bilateral imports for HS {code}", "value": f"USD {number:,.2f}",
                      "source": final, "checkedAt": stamp, "effectiveDate": year, "unit": "calendar year", "currency": "USD",
                      "recordLocator":f"UN Comtrade {year}, reporter {reporter}, partner {partner}, imports HS {code}, primaryValue",
                      "country":f"{'USA' if reporter==842 else 'China'} as reporter","variant":f"HS {code}, classification {row.get('classificationCode') or 'not reported'}",
                      "quantity":"All goods within the reported HS category",
                      "status": "sourced", "conditions": f"{'USA' if reporter == 842 else 'China'} reported imports from {'China' if partner == 156 else 'USA'}. "
                          "Trade value for the entire HS category. Consumer sell-through needs separate evidence."})
    if not items:
        raise SourceError("UN Comtrade returned no matched annual observation for this route and supplied HS code.")
    return {"title": "UN Comtrade annual bilateral import value", "url": final, "checkedAt": stamp, "items": items,
            "text": " | ".join(f"{item['label']}: {item['value']}" for item in items)}


def consumption(country):
    series = "NE.CON.PRVT.KD.ZG"
    code = "CHN" if country == "China" else "USA"
    url, raw = official_response(f"https://api.worldbank.org/v2/country/{code}/indicator/{series}?format=json&mrnev=3", json_data=True)
    data = json.loads(raw)
    if not isinstance(data, list) or len(data) < 2 or not isinstance(data[1], list):
        raise SourceError("The World Bank did not return usable country observations.")
    stamp = now()
    items = []
    for row in data[1][:3]:
        year = str(row.get("date") or "")
        if (row.get("countryiso3code") != code or row.get("indicator", {}).get("id") != series or
                not re.fullmatch(r"\d{4}", year) or year>stamp[:4] or type(row.get("value")) not in (float,int) or not math.isfinite(row["value"])):
            continue
        items.append({"label": f"{country} household consumption growth, {year}", "value":f"{row['value']:.2f}%",
                      "status":"sourced", "source":url, "checkedAt":stamp, "effectiveDate":year, "unit":"annual percent change",
                      "recordLocator":f"World Bank {series}, {code}, {year}","country":country,"variant":"National household and nonprofit consumption",
                      "conditions":"World Development Indicators. Real final consumption spending by households and nonprofits serving households. National background; individual product sales need separate evidence."})
    if not items:
        raise SourceError("No dated consumption growth observation matched this country.")
    return {"title":"World Bank · Household and nonprofit consumption growth", "url":url, "checkedAt":stamp, "items":items,
            "text":" | ".join(f"{i['label']}: {i['value']}" for i in items)}


def launch_scope(country, question):
    from manufacturer_releases import scope_for
    return scope_for(country, question)


def supplier_news(country, subject):
    from manufacturer_releases import lookup
    scope = launch_scope(country, subject)
    rows, attempts = lookup(scope)
    if not rows:
        raise SourceError("No original manufacturer record verified a model's commercial release in the requested market and period.")
    row = rows[0]
    return {"title": row["value"], "url": row["recordUrl"], "checkedAt": row["checkedAt"],
            "text": row["excerpt"], "items": rows, "launchScope": {**scope, "attempts": attempts}}


def in_parallel(calls, workers=6):
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [(key, pool.submit(fn, *args)) for key, fn, args in calls]
        for key, f in futures:
            try:
                yield key, f.result(), None
            except (SourceError, ValueError, KeyError, TypeError, ET.ParseError, RecursionError) as exc:
                yield key, None, str(exc)

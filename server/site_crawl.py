"""Read linked public shop pages with a bounded, robots-aware, same-origin crawler."""
import http.client
import ipaddress
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit, urlunsplit

from sources import SourceError, SourceHTTPError, clipped, collect_page_date, now, publisher_dates, read_public


BOT = "aissistly"
MAX_LINKS = 96
PAGE_BYTES = 1_500_000
SITEMAP_BYTES = 512_000
UNSAFE_PATH = re.compile(r"(?:^|/)(?:wp-admin|wp-login\.php|admin|login|log-in|sign-in|signin|signup|register|logout|account|accounts|my-account|user|users|customer|customers|cart|basket|checkout|order-status|orders|payment|payments|wishlists?|wishlist|graphql|api|cdn-cgi)(?:/|\.|$)",re.I)
FILE_PATH = re.compile(r"\.(?:zip|rar|gz|exe|dmg|pdf|png|jpe?g|avif|webp|svg|gif|mp[34]|json|xml|atom|rss|css|js|woff2?|xlsx?|docx?|ico)(?:$|/)",re.I)
TRACKING = re.compile(r"^(?:utm_.+|gclid|fbclid|msclkid|gad_source|ref_|_pos|_sid|_ss|srsltid)$",re.I)
PUBLIC_PARAMS = {"id","p","product","productid","product_id","itemid","item","sku","variant","variant_id","category","collection","page","paged","cat","me","seller","store","shop"}
PRIVATE_PARAMS = re.compile(r"(?:token|secret|passw|auth|session|signature|credential|email|address|phone|password|ticket|checkout|add.to.cart|action|redirect|return_url|^key$|^code$)",re.I)
SHARED_HOST = re.compile(r"(?:^|\.)(?:amazon\.[a-z.]+|ebay\.[a-z.]+|etsy\.com|walmart\.com|aliexpress\.(?:com|us)|alibaba\.com|1688\.com|taobao\.com|tmall\.com|jd\.com|temu\.com|rakuten\.[a-z.]+|yangkeduo\.com)$")
PRODUCT = re.compile(r"(?:^|/)(?:products?|item|itm|listing|dp|goods|p|pd|pdp)(?:/|$)|商品|产品详情",re.I)
COLLECTION = re.compile(r"collection|catalog|category|categories|shop all|products|商品分类|所有商品|产品目录",re.I)
POLICY = re.compile(r"shipping|deliver|returns?|refund|warranty|wholesale|payment terms|minimum order|delivery terms|运费|物流|退货|退款|保修|批发|起订",re.I)
ABOUT = re.compile(r"(?:/|\b)(?:about|contact|faq|materials|manufactur|specification)|关于|联系|材质|规格|厂家",re.I)
WALL = re.compile(r"captcha|just a moment|verify (?:you are|you.re) human|robot check|access denied|security verification|sign in to continue|please log in to continue|验证您的身份|安全验证|登录后查看",re.I)


class ScanStop(SourceError):
    pass


class PageSkip(SourceError):
    def __init__(self,kind,reason):
        self.kind=kind
        super().__init__(reason)


class SiteHTTPError(SourceHTTPError):
    def __init__(self,status,url,purpose):
        super().__init__(status)
        self.url=url
        self.purpose=purpose


def normalize(url, base=""):
    if not isinstance(url,str) or len(url)>3000 or any(ord(c)<32 for c in url) or "\\" in url:
        return ""
    try:
        parsed=urlsplit(urljoin(base,url.strip()))
        if parsed.scheme not in ("http","https") or not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return ""
        port=parsed.port or (443 if parsed.scheme=="https" else 80)
        if port not in (80,443):
            return ""
        host=parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        if host=="localhost" or host.endswith((".local",".internal",".localhost")):
            return ""
        try:
            address=ipaddress.ip_address(host)
        except ValueError:
            address=None
        if address and (not address.is_global or address.is_multicast):
            return ""
        query=parse_qsl(parsed.query,keep_blank_values=True,max_num_fields=24)
        if any(PRIVATE_PARAMS.search(k) for k,_ in query):
            return ""
        path=parsed.path or "/"
        decoded=unquote(path)
        if any(ord(c)<32 for c in decoded) or "\\" in decoded or any(p in (".","..") for p in decoded.split("/")):
            return ""
        hostname=f"[{host}]" if ":" in host else host
        netloc=hostname if (parsed.scheme,port) in (("http",80),("https",443)) else f"{hostname}:{port}"
        # Preserve the publisher's meaningful query path and order. Strip tracking keys only.
        query_string="&".join(part for part in parsed.query.split("&") if part and not TRACKING.fullmatch(unquote(part.split("=",1)[0])))
        return urlunsplit((parsed.scheme,netloc,path,query_string,""))
    except (ValueError,UnicodeError):
        return ""


def origin_of(url):
    parsed=urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def shop_scope(seed):
    parsed=urlsplit(seed)
    if not SHARED_HOST.search(parsed.hostname) or parsed.hostname.endswith(".en.alibaba.com"):
        return None
    match=re.match(r"^/(?:str|shops?|stores?)/[^/]+/?",parsed.path,re.I)
    if match:
        return match[0].rstrip("/")
    return parsed.path or "/"


def path_kind(url,label=""):
    path=unquote(urlsplit(url).path).lower()
    # Wholesale is an adjective in catalog slugs, while a wholesale policy
    # still belongs in the policy tab. Keep all other policy checks intact.
    scope=re.sub(r"(/products?/)(?:wholesale-)(?=[a-z0-9])",r"\1",path)
    if POLICY.search(scope+" "+label):
        return "policy"
    if PRODUCT.search(path) and not re.search(r"/(?:products?|items?)/?$",path):
        return "product"
    if COLLECTION.search(path+" "+label):
        return "collection"
    if ABOUT.search(path+" "+label):
        return "about"
    return "home" if path=="/" else "other"


LANDMARKS = {"main","article","section","header","nav","aside","footer","div","ol","ul","li"}
CARD_CLASS = re.compile(r"(?:^|[\s_-])(?:product|catalog|collection)[_-](?:card|grid|listing|list|tile|item)(?:[\s_-]|$)", re.I)
QUERY_FILLER = {"the","this","that","scan","website","store","category","collection","catalog","product","products",
                "item","items","with","which","what","from","have","and","public","records"}


PRICE_GATE = re.compile(r"\b(?:(?:see|view|show) (?:our |the )?price in (?:your |the )?cart|"
                        r"add to cart to (?:see|view) (?:our |the )?price|"
                        r"(?:call|contact us) for (?:a |the )?price)\b", re.I)


class ShopPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title=""
        self.description=""
        self.dates={}
        self.headings=[]
        self.passages=[]
        self.links=[]
        self.landmarks=[]
        self.extra_depth=0
        self.tables=[]
        self.robots=set()
        self.password=False
        self.sitemap=""
        self.hidden=0
        self.store_script=False
        self.storefront_markets=set()
        self.price_gate=False
        self.in_title=False
        self.block=""
        self.words=[]
        self.link=None
        self.table=None
        self.row=None
        self.cell=None
        self.caption=False

    def handle_starttag(self,tag,attrs):
        attr={k:(v or "") for k,v in attrs}
        if tag=="script":
            self.store_script=not self.hidden and "src" not in attr and attr.get("type","").lower() in ("","text/javascript","application/javascript")
        if tag in ("script","style","noscript","svg","template"):
            self.hidden+=1
        if self.hidden:
            return
        if tag in LANDMARKS and len(self.landmarks)>=128:
            self.extra_depth+=1
        elif tag in LANDMARKS:
            priority=self.landmarks[-1][1] if self.landmarks else 0
            role=attr.get("role","").lower()
            if tag in ("nav","header","footer","aside") or role in ("navigation","banner","contentinfo","complementary"):
                priority=-4
            elif priority>=0:
                if re.search(r"schema\.org/(?:Product(?:Group|Model)?|ItemList)(?:$|\s)",attr.get("itemtype",""),re.I) or CARD_CLASS.search(attr.get("class","")):
                    priority=10
                elif tag in ("main","article") or role=="main":
                    priority=max(priority,3)
            self.landmarks.append((tag,priority))
        if tag=="title":
            self.in_title=True
        if tag=="input" and attr.get("type","").lower()=="password":
            self.password=True
        if tag in ("meta","time"):
            collect_page_date(attr,self.dates)
        if tag=="meta":
            key=(attr.get("name") or attr.get("property","")).lower()
            if key in ("robots",BOT):
                self.robots.update(re.findall(r"[a-z]+",attr.get("content","").lower()))
            if key in ("description","og:description") and not self.description:
                self.description=clipped(attr.get("content",""),550)
        if tag=="link" and "sitemap" in attr.get("rel","").lower().split():
            self.sitemap=attr.get("href","")
        if tag in ("h1","h2","h3","p","li","dt","dd","div","section"):
            self.flush()
            self.block=tag
        if tag=="a" and "nofollow" not in attr.get("rel","").lower().split() and attr.get("href"):
            priority=self.landmarks[-1][1] if self.landmarks else 0
            # Reserve room for catalog cards after a long site-wide navigation menu.
            if len(self.links)<350 or (priority>0 and len(self.links)<650):
                self.link={"url":attr["href"][:3000],"text":(attr.get("aria-label") or attr.get("title",""))[:160],"priority":priority}
        if tag=="table" and len(self.tables)<6:
            self.table={"caption":"","rows":[]}
        if self.table is not None:
            if tag=="tr":
                self.row=[]
            if tag in ("td","th") and self.row is not None:
                self.cell=[]
            if tag=="caption":
                self.caption=True

    def handle_data(self,data):
        if self.store_script and re.search(r'(?m)^\s*Shopify\.shop\s*=\s*["\'][\w-]+\.myshopify\.com["\']\s*;',data):
            self.storefront_markets.update(re.findall(r'(?m)^\s*Shopify\.country\s*=\s*["\']([A-Z]{2})["\']\s*;',data))
        if self.hidden or not data.strip():
            return
        if self.in_title:
            self.title=clipped(self.title+" "+data,220)
            return
        if self.link is not None:
            self.link["text"]=clipped(self.link["text"]+" "+data,160)
        if self.cell is not None and len(self.cell)<40:
            self.cell.append(data[:300])
        if self.table is not None and self.caption:
            self.table["caption"]=clipped(self.table["caption"]+" "+data,180)
        if len(self.words)<50:
            self.words.append(data[:450])

    def flush(self):
        value=clipped(" ".join(self.words),440)
        if not self.price_gate and PRICE_GATE.search(value):
            self.price_gate=True
        if self.block in ("h1","h2","h3") and value and len(self.headings)<30:
            self.headings.append(value)
        elif len(value)>=18 and len(self.passages)<55 and value not in self.passages:
            self.passages.append(value)
        self.words=[]
        self.block=""

    def handle_endtag(self,tag):
        if tag=="script":self.store_script=False
        if tag in ("script","style","noscript","svg","template"):
            self.hidden=max(0,self.hidden-1)
            return
        if self.hidden:
            return
        if tag in LANDMARKS and self.extra_depth:
            self.extra_depth-=1
        elif tag in LANDMARKS:
            for index in range(len(self.landmarks)-1,-1,-1):
                if self.landmarks[index][0]==tag:
                    del self.landmarks[index:]
                    break
        if tag=="title":
            self.in_title=False
        if tag==self.block:
            self.flush()
        if tag=="a" and self.link is not None:
            self.links.append(self.link)
            self.link=None
        if tag in ("td","th") and self.cell is not None:
            if self.row is not None and len(self.row)<12:
                self.row.append(clipped(" ".join(self.cell),180))
            self.cell=None
        if tag=="tr" and self.row is not None:
            if self.table is not None and self.row and len(self.table["rows"])<30:
                self.table["rows"].append(self.row)
            self.row=None
        if tag=="caption":
            self.caption=False
        if tag=="table" and self.table is not None:
            if self.table["rows"]:
                self.tables.append(self.table)
            self.table=None


def robots_path(value):
    # REP compares encoded octets except that unreserved ASCII has a single representation.
    def unreserved(match):
        char=chr(int(match[1],16))
        return char if re.fullmatch(r"[A-Za-z0-9._~-]",char) else "%"+match[1].upper()
    return re.sub(r"%([0-9a-fA-F]{2})",unreserved,quote(value,safe="/%?:@&=+$,;!()*'~"))


class Robots:
    def __init__(self,body=""):
        groups=[]
        agents=[]
        rules=[]
        self.sitemaps=[]
        for raw in body.splitlines():
            key,sep,value=raw.split("#",1)[0].partition(":")
            if not sep:
                continue
            key,value=key.strip().lower(),value.strip()
            if key=="sitemap" and value and len(self.sitemaps)<8:
                self.sitemaps.append(value)
            elif key=="user-agent":
                if rules:
                    groups.append((agents,rules)); agents=[]; rules=[]
                agents.append(value.lower())
            elif agents and key in ("allow","disallow","crawl-delay","request-rate"):
                rules.append((key,value))
        groups.append((agents,rules))
        specific=[r for a,r in groups if BOT in a]
        selected=specific or [r for a,r in groups if "*" in a]
        self.patterns=[]
        self.delay=0.15
        for group in selected:
            for key,value in group:
                if len(self.patterns)>3000:
                    raise PageSkip("robots","The site's crawl policy exceeds this scan's processing budget.")
                if key in ("allow","disallow") and value.startswith("/"):
                    path=robots_path(value)
                    if len(path)>2000 or path.count("*")>10:
                        if key=="disallow":
                            self.patterns.append((10_000,False,"*"))
                        continue
                    pattern=path[:-1] if path.endswith("$") else path+"*"
                    self.patterns.append((len(path.replace("*","").rstrip("$")),key=="allow",pattern))
                elif key=="crawl-delay" and re.fullmatch(r"\d+(?:\.\d+)?",value) and len(value)<12:
                    self.delay=max(self.delay,float(value))
                elif key=="request-rate" and re.fullmatch(r"\d{1,6}/\d{1,6}",value):
                    n,seconds=(int(x) for x in value.split("/"))
                    if n:
                        self.delay=max(self.delay,seconds/n)

    def allows(self,url):
        parsed=urlsplit(url)
        path=robots_path(parsed.path+("?"+parsed.query if parsed.query else ""))
        matches=[(n,allow) for n,allow,pattern in self.patterns if rule_matches(path,pattern)]
        return max(matches)[1] if matches else True


def rule_matches(path,pattern):
    """Robots defines one wildcard. Match literal URL query marks and square brackets."""
    parts=pattern.split("*")
    if len(parts)==1:
        return path==pattern
    if not path.startswith(parts[0]) or not path.endswith(parts[-1]):
        return False
    offset=len(parts[0])
    end=len(path)-len(parts[-1])
    for part in parts[1:-1]:
        offset=path.find(part,offset,end)
        if offset<0:
            return False
        offset+=len(part)
    return offset<=end


HOST_GUARD=threading.Lock()
HOST_TIMES={}


def pace(origin,delay,until):
    with HOST_GUARD:
        current=time.monotonic()
        for host,stamp in list(HOST_TIMES.items()):
            if stamp<current-120:
                del HOST_TIMES[host]
        visit=max(current,HOST_TIMES.get(origin,0)+delay)
        if visit>=until:
            raise ScanStop("The time budget cannot accommodate the site's request interval.")
        HOST_TIMES[origin]=visit
    if visit>current:
        time.sleep(visit-current)


def viable(url,seed,scope,in_sitemap=False):
    if not url or origin_of(url)!=origin_of(seed):
        return False
    parsed=urlsplit(url)
    path=unquote(parsed.path)
    if UNSAFE_PATH.search(path):
        return False
    if in_sitemap:
        return scope is None and path.lower().endswith(".xml")
    if FILE_PATH.search(path):
        return False
    if scope is not None:
        storefront=re.match(r"^/(?:str|shops?|stores?)/[^/]+",scope,re.I)
        if storefront:
            if path.rstrip("/")!=scope and not path.startswith(scope+"/"):
                return False
        elif url!=seed:
            return False
    if url==seed:
        return True
    for key,val in parse_qsl(parsed.query):
        if key.casefold() not in PUBLIC_PARAMS or len(val)>120:
            return False
        if key.casefold() in ("page","paged") and (not re.fullmatch(r"\d{1,2}",val) or not 1<=int(val)<=25):
            return False
    return not re.search(r"/(?:calendar|search|feed|tag|tags)/|/\d{4}/\d{1,2}/\d{1,2}/",path,re.I)


def map_locations(body):
    if "<!doctype" in body.lower() or "<!entity" in body.lower():
        raise PageSkip("sitemap","The sitemap uses unsupported declarations.")
    tree=ET.fromstring(body)
    root=tree.tag.rsplit("}",1)[-1]
    if root not in ("urlset","sitemapindex"):
        raise PageSkip("sitemap","The linked file did not contain a sitemap.")
    urls=[]
    for child in tree:
        location=next((n.text for n in child if n.tag.rsplit("}",1)[-1]=="loc"),"")
        if location:
            urls.append(location.strip())
        if len(urls)>=450:
            break
    return root,urls


def scan_site(seed_url,query="",*,max_pages=8,max_seconds=24,max_bytes=6_000_000,frontier=None,visited=None,on_page=None):
    """Return bounded page records and a resumable URL frontier for an explicitly supplied site."""
    count_limit=max(1,min(int(max_pages),12))
    seconds=max(0.1,min(float(max_seconds),45))
    byte_limit=max(1024,min(int(max_bytes),10_000_000))
    limits={"maxPages":count_limit,"maxSeconds":seconds,"maxBytes":byte_limit,"maxPageBytes":PAGE_BYTES,
            "maxRequests":count_limit*2+5,"maxNextUrls":MAX_LINKS}
    started=time.monotonic()
    until=started+seconds
    seed=normalize(seed_url)
    origin=origin_of(seed) if seed else ""
    robots_url=origin+"/robots.txt" if origin else ""
    scope=shop_scope(seed) if seed else None
    coverage={"pagesRead":0,"pagesAttempted":0,"requests":0,"totalBytes":0,"candidateCount":0,"sitemapsRead":0,
              "robotsUrl":robots_url,"robotsStatus":"unchecked","stopReason":"","limits":limits,
              "scope":"Eligible linked public pages on this origin and shop. Unlinked or inaccessible inventory may exist."}
    result={"seedUrl":seed,"origin":origin,"checkedAt":now(),"status":"blocked","pages":[],"skipped":[],
            "coverage":coverage,"nextUrls":[],"blocked":False,"loginRequired":False,"recovery":""}
    pending={}
    seen=set()
    attempted=set()
    refused=set()
    counted=set()
    map_queue=[]
    read_maps=set()
    tags={}
    reasons=Counter()
    robots=Robots()
    default_recovery="Share a public product or collection URL, a dated screenshot, or an authorized catalog export."
    words=re.sub(r"https?://\S+"," ",str(query).lower()[:500])
    terms=set(re.findall(r"[a-z0-9]{3,}|[\u3400-\u9fff]{2,5}",words))-QUERY_FILLER
    frontier_cut=False

    def skip(url,kind,reason,*,http_status=None,purpose=None):
        reasons[kind]+=1
        if len(result["skipped"])<36:
            record={"url":url,"kind":kind,"reason":str(reason)[:230]}
            if http_status is not None:
                record["httpStatus"]=http_status
            if purpose:
                record["purpose"]=purpose
            result["skipped"].append(record)
        if kind in ("login","access","robots","challenge"):
            result["blocked"]=True
        if kind=="login":
            result["loginRequired"]=True

    def skip_http(error):
        kind=("robots" if error.purpose=="robots" else
              "login" if error.status==401 else "access" if error.status in (403,429) else
              "sitemap" if error.purpose=="sitemap" else "unavailable")
        reason=str(error)+(" The site's crawl policy could not be confirmed." if error.purpose=="robots" else "")
        skip(error.url,kind,reason,http_status=error.status,purpose=error.purpose)

    def queue_url(url,label="",boost=0):
        nonlocal frontier_cut
        if not viable(url,seed,scope) or url in seen or url in attempted:
            return
        if not robots.allows(url):
            if url not in counted:
                skip(url,"robots","Disallowed by this site's robots.txt.")
                counted.add(url)
            return
        rank={"product":3,"policy":4,"collection":2,"about":3,"home":1,"other":0}[path_kind(url,label)]
        relevance=sum(term in (unquote(urlsplit(url).path)+" "+label).lower() for term in terms)
        score=rank+min(4,relevance)*2+boost
        if url in pending:
            pending[url]=(max(pending[url][0],score),pending[url][1])
            return
        if len(counted)>=900:
            frontier_cut=True
            return
        if len(pending)>=MAX_LINKS:
            frontier_cut=True
            lowest=min(pending,key=pending.get)
            if score<=pending[lowest][0]:
                return
            del pending[lowest]
        counted.add(url)
        pending[url]=(score,-len(counted))

    def byte_counter(size):
        coverage["totalBytes"]+=size
        if coverage["totalBytes"]>byte_limit:
            raise ScanStop("The scan reached its total byte budget.")

    def fetch(url,purpose):
        maximum={"robots":512_000,"sitemap":SITEMAP_BYTES,"page":PAGE_BYTES}[purpose]
        remaining=byte_limit-coverage["totalBytes"]
        if remaining<=1:
            raise ScanStop("The scan reached its total byte budget.")
        checked_target=url

        def guard(target):
            nonlocal checked_target
            canonical=normalize(target)
            if not canonical or origin_of(canonical)!=origin:
                raise PageSkip("scope","Redirect left the supplied public origin.")
            if purpose!="robots":
                if restriction:=record_restriction(canonical):
                    raise PageSkip("access",restriction)
                if not viable(canonical,seed,scope,in_sitemap=purpose=="sitemap"):
                    if re.search(r"/(?:login|sign-?in|accounts?)(?:/|$)",urlsplit(canonical).path,re.I):
                        raise PageSkip("login","The page redirected to a sign-in or account area.")
                    raise PageSkip("scope","This URL is outside the public shop or page scope.")
                if not robots.allows(canonical):
                    raise PageSkip("robots","Disallowed by this site's robots.txt.")
                if canonical in refused:
                    raise PageSkip("duplicate","This URL already refused access during the scan.")
                if purpose=="page" and canonical in seen:
                    raise PageSkip("duplicate","This page was already opened.")
            elif UNSAFE_PATH.search(unquote(urlsplit(canonical).path)):
                raise PageSkip("access","The site's robots file redirected to a restricted path.")
            if coverage["requests"]>=limits["maxRequests"]:
                raise ScanStop("The scan reached its HTTP request budget.")
            pace(origin,robots.delay if purpose!="robots" else .15,until)
            coverage["requests"]+=1
            checked_target=canonical

        def headers(final,values):
            tags[final]=values.get("X-Robots-Tag","").lower()

        try:
            final,body=read_public(url,guard=guard,limit=min(maximum,remaining-1),until=until,on_bytes=byte_counter,on_headers=headers)
        except SourceHTTPError as exc:
            raise SiteHTTPError(exc.status,checked_target,purpose) from exc
        except (OSError,UnicodeError,ValueError,LookupError,http.client.HTTPException) as exc:
            raise SourceError(f"The public page could not be read ({type(exc).__name__}).") from exc
        canonical=normalize(final)
        if not canonical or origin_of(canonical)!=origin:
            raise PageSkip("scope","The opened document left the supplied public origin.")
        return canonical,body

    def page_record(requested):
        from site_products import extract_products
        final,html=fetch(requested,"page")
        doc=ShopPage()
        doc.feed(html)
        doc.close()
        doc.flush()
        title=doc.title or (doc.headings[0] if doc.headings else urlsplit(final).hostname)
        headline=title+" "+" ".join(doc.headings[:2])
        if doc.password and re.search(r"sign.?in|log.?in|password|members only|登录|密码",headline,re.I):
            raise PageSkip("login","This page requires a sign-in.")
        if WALL.search(headline):
            raise PageSkip("challenge","The site requested access verification.")
        publication=doc.robots|set(re.findall(r"[a-z]+",tags.get(final,"")))
        if publication.intersection(("noindex","none")):
            raise PageSkip("robots","The page's robots directives declined indexing.")
        checked=now()
        products=extract_products(html,final,checked)
        if not (doc.passages or doc.headings or doc.tables or products or doc.description or doc.links):
            raise PageSkip("unreadable","No readable product, policy or catalog content was available in the public HTML.")
        if on_page is not None:
            on_page(final,html)
        seen.update((requested,final))
        pending.pop(final,None)
        useful=[]
        links=list(doc.links)
        for product in products:
            for item in (product, *product.get("variants", [])):
                if item.get("url"):
                    links.append({"url":item["url"],"text":item.get("name") or "", "priority":10})
        for link in sorted(links,key=lambda entry:entry["priority"],reverse=True):
            link_url=normalize(link["url"],final)
            if viable(link_url,seed,scope) and link_url!=final:
                item={"url":link_url,"text":link["text"]}
                if item not in useful and len(useful)<65:
                    useful.append(item)
                if "nofollow" not in publication:
                    boost=link["priority"] if final==seed or link["priority"]<0 else 0
                    queue_url(link_url,link["text"],boost=boost)
        if doc.sitemap and "nofollow" not in publication and scope is None:
            site_map=normalize(doc.sitemap,final)
            if viable(site_map,seed,scope,in_sitemap=True):
                map_queue.append(site_map)
        kind=path_kind(final)
        if kind in ("home","other") and len(products)==1:
            kind="product"
        store_market={"storefrontMarket":(next(iter(doc.storefront_markets)),"Shopify.country on the product storefront")} if len(doc.storefront_markets)==1 else {}
        price_gate={"publicOfferPriceGated":True} if kind=="product" and doc.price_gate else {}
        return {"url":final,"requestedUrl":requested,"title":title,"description":doc.description,"kind":kind,**store_market,**price_gate,**publisher_dates(doc.dates),
                "checkedAt":checked,"passages":doc.passages,"headings":doc.headings,"links":useful,"tables":doc.tables,
                "products":products}

    def read_sitemap(location):
        read_maps.add(location)
        final,body=fetch(location,"sitemap")
        kind,items=map_locations(body)
        coverage["sitemapsRead"]+=1
        if len(items)>=450:
            coverage["sitemapSampleLimited"]=True
        if kind=="sitemapindex":
            for item in sorted(items,key=lambda link:0 if "product" in link.lower() else 1):
                target=normalize(item,final)
                if viable(target,seed,scope,in_sitemap=True) and target not in read_maps:
                    map_queue.append(target)
                    break
        else:
            for item in items:
                queue_url(normalize(item,final))

    try:
        if not seed or not viable(seed,seed,scope):
            raise PageSkip("scope","Supply an ordinary public HTTP or HTTPS shop page.")
        from marketplace_directory import record_restriction
        if restriction:=record_restriction(seed):
            raise PageSkip("access",restriction)
        if os.getenv("AISSISTLY_OFFLINE","").lower() in ("1","yes","true"):
            raise PageSkip("offline","Live website retrieval is disabled.")
        try:
            _,body=fetch(robots_url,"robots")
            if re.search(r"<!doctype\s+html|<html[\s>]",body[:400],re.I):
                if WALL.search(body[:2500]):
                    raise PageSkip("challenge","The site's robots file was replaced by an access challenge.")
                raise PageSkip("robots","The site returned an HTML page instead of its public crawl policy.")
            robots=Robots(body)
            coverage["robotsStatus"]="read"
        except SiteHTTPError as exc:
            if exc.status not in (404,410):
                raise
            coverage["robotsStatus"]="absent"
        for url in list(visited or [])[:300]:
            canonical=normalize(url)
            if viable(canonical,seed,scope):
                seen.add(canonical)
        if frontier is None:
            queue_url(seed,boost=100)
        else:
            for raw in list(frontier)[:MAX_LINKS]:
                queue_url(normalize(raw))
        if scope is None and frontier is None and pending:
            map_queue=[m for raw in robots.sitemaps if viable(m:=normalize(raw,origin+"/"),seed,scope,in_sitemap=True)][:2]
        while pending or map_queue:
            if time.monotonic()>=until:
                raise ScanStop("The scan reached its time budget.")
            if coverage["pagesAttempted"]>=count_limit:
                coverage["stopReason"]="Page limit reached."
                break
            if map_queue and len(read_maps)<2 and result["pages"]:
                location=map_queue.pop(0)
                if location not in read_maps:
                    try:
                        read_sitemap(location)
                    except ScanStop:
                        raise
                    except SiteHTTPError as exc:
                        read_maps.add(exc.url)
                        if exc.status==403:
                            refused.add(exc.url)
                        skip_http(exc)
                        if exc.status==429:
                            raise ScanStop("The site requested fewer requests (HTTP 429).") from exc
                    except (SourceError,ET.ParseError,ValueError,RecursionError) as exc:
                        skip(location,"sitemap",exc)
                continue
            if not pending:
                break
            url=max(pending,key=pending.get)
            pending.pop(url)
            attempted.add(url)
            coverage["pagesAttempted"]+=1
            try:
                record=page_record(url)
                result["pages"].append(record)
            except ScanStop:
                pending[url]=(0,0)
                raise
            except SiteHTTPError as exc:
                attempted.add(exc.url)
                pending.pop(exc.url,None)
                if exc.status==403:
                    refused.add(exc.url)
                skip_http(exc)
                if exc.status==429:
                    raise ScanStop("The site requested fewer requests (HTTP 429).") from exc
            except PageSkip as exc:
                skip(url,exc.kind,exc)
            except (SourceError,RecursionError,ValueError) as exc:
                if time.monotonic()>=until:
                    pending[url]=(0,0)
                    raise ScanStop("The scan reached its time budget.") from exc
                skip(url,"unavailable",exc)
        if not coverage["stopReason"]:
            if not result["pages"] and result["skipped"]:
                coverage["stopReason"]=result["skipped"][0]["reason"]
            else:
                coverage["stopReason"]="Eligible discovered links exhausted."
    except ScanStop as exc:
        coverage["stopReason"]=str(exc)
    except SiteHTTPError as exc:
        skip_http(exc)
        if exc.purpose=="robots":
            coverage["robotsStatus"]="unavailable"
        coverage["stopReason"]=str(exc)
    except (SourceError,RecursionError,ValueError) as exc:
        location=robots_url if seed and coverage["robotsStatus"]=="unchecked" else seed
        skip(location,getattr(exc,"kind","unavailable"),exc)
        coverage["stopReason"]=str(exc)
    result["nextUrls"]=sorted(pending,key=pending.get,reverse=True)[:MAX_LINKS]
    coverage.update(pagesRead=len(result["pages"]),candidateCount=len(counted),elapsedSeconds=round(time.monotonic()-started,2),
                    frontierLimited=frontier_cut,skipCounts=dict(reasons))
    if result["pages"]:
        partial=bool(result["nextUrls"] or frontier_cut or coverage.get("sitemapSampleLimited") or any(k!="duplicate" for k in reasons)
                     or coverage["stopReason"]!="Eligible discovered links exhausted.")
        result["status"]="partial" if partial else "complete"
    if reasons or not result["pages"]:
        result["recovery"]=default_recovery
    elif result["nextUrls"]:
        result["recovery"]="Continue with the remaining eligible public links."
    return result

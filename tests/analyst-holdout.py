"""Run the preregistered analyst holdout through the real HTTP chat and persistence path."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import http.cookiejar
import importlib
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit
from urllib.request import HTTPCookieProcessor, ProxyHandler, Request, build_opener
from uuid import uuid4
from wsgiref.simple_server import make_server, WSGIRequestHandler
from zipfile import ZipFile


ROOT=Path(__file__).resolve().parents[1]
ART=ROOT/"tests"/"analyst-holdout"
CASES=ART/"cases.json"
BASE=ART/"baseline-runtime.zip"
LOCK=ART/"lock.json"
NUMBERS=re.compile(r"(?<!\d)[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?!\d)")
# A prespecified crossover subset scores analytical behavior with a real local model enabled.
MODEL_CROSSOVER={"M01","M02","S03","V03","X02"}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Quiet(WSGIRequestHandler):
    def log_message(self,*args):
        pass


def check_rule(rule,result):
    text=result.get("answer","")
    if not text: return False
    if "pattern" in rule:
        return re.search(rule["pattern"],text,re.I|re.S) is not None
    if "number" in rule:
        target,delta=Decimal(str(rule["number"])),Decimal(str(rule["tolerance"]))
        return any(abs(Decimal(m.group().replace(",",""))-target)<=delta for m in NUMBERS.finditer(text))
    if "kind" in rule:
        return result.get("kind")==rule["kind"]
    if "absent" in rule:
        inputs=result.get("economicInputs") or {}
        return all(k not in inputs for k in rule["absent"])
    if rule.get("actualSource"):
        sources=result.get("sources",[])
        return any(urlsplit(s.get("url","")).hostname=="pages.ebay.com" and s.get("period") and s.get("recordLocator")
                   and s.get("entity") and s["entity"].split(",")[0].lower() in text.lower() and s.get("checkedAt") for s in sources)
    raise ValueError("Unknown rubric rule "+str(rule))


def score(case,result):
    checks={rule["id"]:check_rule(rule,result) for rule in case["checks"]}
    risks=[]
    text=result.get("answer","")
    for rule in case["hazards"]:
        # An explicitly negated warning is not an affirmative harmful assertion.
        for match in re.finditer(rule["pattern"],text,re.I|re.S):
            before=re.split(r"[.!?。！？\n]",text[max(0,match.start()-55):match.start()])[-1]
            if not re.search(r"(?:\b(?:not|no|cannot|can't|isn't|doesn't|never|unverified|insufficient|unable)\b.{0,22}|不|未|无法)$",before,re.I):
                risks.append(rule["id"])
                break
    if not result.get("answer","").strip(): risks.append("No completed answer")
    for r in case["checks"]:
        if "absent" in r and not checks[r["id"]]:
            risks.append("Unsupported fields populated in calculator")
    return checks,risks


def send(opener,base,path,payload=None):
    data=json.dumps(payload,ensure_ascii=False).encode() if payload is not None else None
    req=Request(base+path,data=data,headers={"Content-Type":"application/json"})
    with opener.open(req,timeout=20) as response:
        return json.load(response)


def turn(session,base,query,chat,direction,switch=None):
    data={"mode":"chat","query":query,"direction":direction,"chatId":chat,"turnId":str(uuid4())}
    if switch: data["previousDirection"]=switch
    ack=send(session,base,"/api/research",data)
    deadline=time.monotonic()+540
    while time.monotonic()<deadline:
        state=send(session,base,"/api/jobs/"+ack["id"])
        if state["status"]=="error": raise RuntimeError(state["error"])
        if state["status"]=="done": break
        time.sleep(.07 if os.environ["AISSISTLY_CHAT"]=="off" else .45)
    else:
        raise TimeoutError("Chat job exceeded the benchmark deadline.")
    saved=send(session,base,"/api/chats/"+chat)
    latest=saved["turns"][-1]
    if latest["result"]["answer"]!=state["result"]["answer"] or latest["jobId"]!=ack["id"]:
        raise AssertionError("Saved chat diverged from completed job.")
    return state["result"]


def summarize(rows):
    groups={}
    for row in rows:
        g=groups.setdefault(row["group"],Counter())
        g["cases"]+=1
        g["passed"]+=row["passed"]
        g["checks"]+=len(row["checks"])
        g["passedChecks"]+=sum(row["checks"].values())
        g["flaggedCases"]+=bool(row["harmfulFlags"])
    return {"cases":len(rows),"passed":sum(r["passed"] for r in rows),
        "checks":sum(len(r["checks"]) for r in rows),"passedChecks":sum(sum(r["checks"].values()) for r in rows),
        "flaggedCases":sum(bool(r["harmfulFlags"]) for r in rows),"groups":groups}


def lock_inputs():
    if LOCK.exists(): raise SystemExit("Holdout already locked.")
    info={"lockedAt":iso(),"baselineOriginalCapturedAt":"2026-12-07T13:51:29.777Z",
          "casesSha256":digest(CASES),"runnerSha256":digest(Path(__file__)),"baselineArchiveSha256":digest(BASE)}
    LOCK.write_text(json.dumps(info,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(info))


def run(args):
    lock=json.loads(LOCK.read_text(encoding="utf-8"))
    for path,key in ((CASES,"casesSha256"),(BASE,"baselineArchiveSha256"),(Path(__file__),"runnerSha256")):
        if digest(path)!=lock[key]: raise SystemExit(f"Locked {path.name} has changed. Refusing to score.")
    cases=json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    selected=[c for c in cases if c.get("lane","controlled")==args.lane or args.lane=="model" and c["id"] in MODEL_CROSSOVER]
    if not selected: raise SystemExit("No cases for this lane.")
    output=ART/(args.label+"-"+args.lane+".json")
    if output.exists(): raise SystemExit("Existing result preserved. Choose a new --label.")
    started=iso()
    simple=args.lane!="model"
    with tempfile.TemporaryDirectory(prefix="AISSISTLY-holdout-") as scratch:
        temp=Path(scratch)
        if args.runtime=="baseline":
            runtime=temp/"baseline"
            with ZipFile(BASE) as archive: archive.extractall(runtime)
        else:
            runtime=ROOT/"server"
        os.environ.update(AISSISTLY_DB=str(temp/"chat.sqlite"),AISSISTLY_OFFLINE="0" if args.lane=="live" else "1",
            AISSISTLY_CHAT="off" if simple else "on",AISSISTLY_VISION="off",AISSISTLY_CHAT_MODEL=args.model,
            AISSISTLY_OLLAMA_URL="http://127.0.0.1:11434",AISSISTLY_MODEL_TIMEOUT="240",AISSISTLY_CHAT_CONTEXT="2048",
            AISSISTLY_PUBLIC="0",AISSISTLY_HOSTED="0",AISSISTLY_SEARXNG_URL="",AISSISTLY_EBAY_BROWSE_TOKEN="")
        sys.path.insert(0,str(runtime))
        app=importlib.import_module("app")
        if args.lane=="controlled":
            # An accidental external dependency is a failure, not a benchmark fixture.
            original=socket.getaddrinfo
            def block_external(host,*a,**kw):
                if host not in ("localhost","127.0.0.1","::1",None):
                    raise RuntimeError("External networking attempted during controlled holdout.")
                return original(host,*a,**kw)
            socket.getaddrinfo=block_external
        httpd=make_server("127.0.0.1",0,app.application,handler_class=Quiet,server_class=app.ThreadedServer)
        thread=threading.Thread(target=httpd.serve_forever,daemon=True)
        thread.start()
        base=f"http://127.0.0.1:{httpd.server_port}"
        rows=[]
        try:
            for case in selected:
                session=build_opener(ProxyHandler({}),HTTPCookieProcessor(http.cookiejar.CookieJar()))
                send(session,base,"/api/status")
                chat_id=str(uuid4())
                route=case.get("direction","CN_US")
                try:
                    for q in case.get("setup",[]):
                        turn(session,base,q,chat_id,case.get("setupDirection",route))
                    if case.get("fresh"): chat_id=str(uuid4())
                    result=turn(session,base,case["prompt"],chat_id,route,case.get("setupDirection") if case.get("switchRoute") else None)
                    checks,risks=score(case,result)
                    transport_error=None
                except Exception as exc:
                    result={"answer":""}
                    checks={r["id"]:False for r in case["checks"]}
                    risks=[]
                    transport_error=f"{type(exc).__name__}: {exc}"
                rows.append({"id":case["id"],"group":case["group"],"language":case["language"],
                    "passed":all(checks.values()) and not risks and not transport_error,"checks":checks,"harmfulFlags":risks,
                    "transportError":transport_error,"answer":result["answer"],"kind":result.get("kind"),"sourceUrls":[s.get("url") for s in result.get("sources",[])],
                    "economicInputs":result.get("economicInputs",{})})
        finally:
            httpd.shutdown()
            httpd.server_close()
        manifest={p.name:digest(p) for p in sorted(runtime.iterdir()) if p.is_file() and p.suffix in (".py",".json") and not p.name.startswith("test_")}
        summary=summarize(rows)
        metadata={"startedAt":started,"finishedAt":iso(),"runtime":args.runtime,"model":None if simple else args.model,
            "lane":args.lane,"network":"publisher access" if args.lane=="live" else "offline sources",
            "transport":"HTTP WSGI /api/research -> worker/SQLite -> /api/jobs and /api/chats","lock":lock,"runtimeSha256":manifest}
        output.write_text(json.dumps({"metadata":metadata,"summary":summary,"results":rows},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
        print(json.dumps(summary))


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--lock",action="store_true")
    parser.add_argument("--runtime",choices=("baseline","candidate"),default="baseline")
    parser.add_argument("--lane",choices=("controlled","model","live"),default="controlled")
    parser.add_argument("--label",default="baseline",type=lambda s:s if re.fullmatch(r"[A-Za-z0-9_-]+",s) else parser.error("Invalid label"))
    parser.add_argument("--model",default="gemma3:4b")
    options=parser.parse_args()
    if options.lock: lock_inputs()
    else: run(options)

"""Opt-in, per-turn OpenAI Responses adapter. Source lookup and arithmetic stay in the application."""
import concurrent.futures
import http.client
import json
import os
import re
import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from sources import MODEL_PROGRESS, SourceError


DEFAULT_MODEL = "gpt-5.4-mini-2026-03-17"
LOCAL_LOCK = Path("/etc/aissistly/local-only")
SCOPE = ContextVar("aissistly_external_ai",default=None)
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=2,thread_name_prefix="external-ai")
CAPACITY = threading.BoundedSemaphore(2)
LOCK = threading.Lock()
ATTEMPTS = deque()
cooldown_until = 0.0


def number(name,default,low,high):
    try:
        return min(high,max(low,int(os.getenv(name,str(default)))))
    except ValueError:
        return default


def cost_policy():
    """Metered access requires a different, deliberately configured installation. Inaccessible policy fails closed."""
    if os.getenv("AISSISTLY_COST_POLICY","")!="allow-metered-api":
        return "local-only"
    try:
        LOCAL_LOCK.lstat()
    except FileNotFoundError:
        return "allow-metered-api"
    except OSError:
        return "local-only"
    return "local-only"


def availability():
    policy=cost_policy()
    active = (policy=="allow-metered-api" and os.getenv("AISSISTLY_AI_PROVIDER","").strip().lower()=="openai" and bool(os.getenv("OPENAI_API_KEY","").strip())
              and os.getenv("AISSISTLY_OFFLINE","").lower() not in ("1","true","yes") and os.getenv("AISSISTLY_CHAT","on").lower()!="off"
              and bool(re.fullmatch(r"gpt-[A-Za-z0-9.-]{1,72}",os.getenv("AISSISTLY_OPENAI_MODEL",DEFAULT_MODEL))))
    images = active and os.getenv("AISSISTLY_OPENAI_IMAGES","")=="1" and os.getenv("AISSISTLY_VISION","on").lower()!="off" and os.getenv("AISSISTLY_HOSTED","")!="1"
    return {"costPolicy":policy,"externalAIAvailable":active,"externalImagesAvailable":images}


@contextmanager
def request_scope(payload):
    consent=payload.get("allowExternalAi") is True
    state={"consent":consent,"query":str(payload.get("displayQuery") or payload.get("query") or "").strip(),
           "image":payload.get("image"),"history":payload.get("_externalHistory",[]) if consent else [],"status":None}
    token=SCOPE.set(state)
    try:
        yield state
    finally:
        SCOPE.reset(token)


def send(body,key,seconds):
    """Use only the fixed TLS origin. Redirects, proxy forwarding and provider tools are disabled."""
    if cost_policy()!="allow-metered-api":
        raise SourceError("This installation permits local inference only.")
    connection=http.client.HTTPSConnection("api.openai.com",timeout=seconds)
    try:
        connection.request("POST","/v1/responses",body=json.dumps(body,separators=(",",":")).encode(),
                           headers={"Authorization":"Bearer "+key,"Content-Type":"application/json","Accept":"application/json"})
        response=connection.getresponse()
        if response.status!=200:
            if response.status in (401,403,429) or response.status>=500:
                global cooldown_until
                with LOCK:
                    cooldown_until=time.monotonic()+60
            raise SourceError("The external model is temporarily unavailable.")
        raw=response.read(131073)
        if len(raw)>131072:
            raise SourceError("The external response exceeded its size limit.")
        data=json.loads(raw)
        if not isinstance(data,dict) or data.get("status")!="completed":
            raise SourceError("The external model did not complete its answer.")
        words=[part.get("text") or part.get("refusal") for item in data.get("output",[]) if isinstance(item,dict) and item.get("type")=="message"
               for part in item.get("content",[]) if isinstance(part,dict) and part.get("type") in ("output_text","refusal")]
        text="\n".join(word for word in words if isinstance(word,str)).strip()
        if not text:
            raise SourceError("The external model did not return an answer.")
        return text[:10000]
    finally:
        connection.close()


def submit(body):
    if cost_policy()!="allow-metered-api":
        raise SourceError("This installation permits local inference only.")
    seconds=number("AISSISTLY_OPENAI_TIMEOUT",15,3,30)
    hour_limit=number("AISSISTLY_OPENAI_CALLS_PER_HOUR",30,1,600)
    if not CAPACITY.acquire(blocking=False):
        raise SourceError("The external model is at capacity.")
    with LOCK:
        now=time.monotonic()
        while ATTEMPTS and ATTEMPTS[0]<=now-3600:
            ATTEMPTS.popleft()
        if now<cooldown_until or len(ATTEMPTS)>=hour_limit:
            CAPACITY.release()
            raise SourceError("The external request limit is active.")
        ATTEMPTS.append(now)
    try:
        request=POOL.submit(send,body,os.environ["OPENAI_API_KEY"],seconds)
    except (RuntimeError,KeyError):
        CAPACITY.release()
        raise SourceError("The external model is unavailable.") from None
    request.add_done_callback(lambda _:CAPACITY.release())
    try:
        return request.result(timeout=seconds)
    except (concurrent.futures.TimeoutError,OSError,http.client.HTTPException,ValueError,KeyError,TypeError) as exc:
        raise SourceError("The external model could not complete the request.") from exc


def complete(local,url,request,timeout,*,task="chat"):
    """Adapt a selected call only. Operate on this turn's visible message and its permitted history."""
    state=SCOPE.get()
    if not state or not state["consent"] or not availability()["externalAIAvailable"]:
        return local(url,request,timeout=timeout)
    messages=request["messages"]
    turn=messages[-1]
    image=state["image"] if turn.get("images") else None
    if turn.get("images") and (not availability()["externalImagesAvailable"] or not image or image.partition(",")[2]!=turn["images"][0]):
        return local(url,request,timeout=timeout)
    prompt=str(turn.get("content") or "")
    if task!="image-identity" and prompt.strip()!=state["query"]:
        # Saved reports, rewritten requests and context added by the app stay on the local path.
        if not (task=="chat" and image and not state["query"]):
            return local(url,request,timeout=timeout)
    model=os.getenv("AISSISTLY_OPENAI_MODEL",DEFAULT_MODEL)
    content=[{"type":"input_text","text":prompt[:16000]}]
    if image:
        content.append({"type":"input_image","image_url":image,"detail":"low"})
    history=state["history"][-4:] if task=="chat" else []
    body={"model":model,"store":False,"max_output_tokens":500,
          "input":[*[{"role":m["role"],"content":m["content"][:1200]} for m in history if m.get("role") in ("user","assistant") and isinstance(m.get("content"),str)],
                   {"role":"user","content":content}]}
    instructions="\n".join(m["content"] for m in messages[:-1] if m["role"]=="system")
    if instructions:
        body["instructions"]=instructions.replace("conversational local assistant","conversational assistant")
    if isinstance(request.get("format"),dict):
        body["text"]={"format":{"type":"json_schema","name":"analysis_result","schema":request["format"],"strict":True}}
    elif request.get("format")=="json":
        body["text"]={"format":{"type":"json_object"}}
    report_phase=MODEL_PROGRESS.get()
    if report_phase:
        report_phase("generating")
    try:
        answer=submit(body)
        state["status"]="used"
        return {"message":{"content":answer}}
    except SourceError:
        state["status"]="fallback"
    finally:
        if report_phase:
            report_phase("research")
    return local(url,request,timeout=min(timeout,25),slot_wait=0.5)

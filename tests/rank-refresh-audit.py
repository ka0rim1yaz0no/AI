"""Check a private chat which sees a changed chart and then a failed source refresh."""
import argparse
from contextlib import ExitStack
from http.cookiejar import CookieJar
from importlib.util import spec_from_file_location, module_from_spec
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
from urllib.request import build_opener,HTTPCookieProcessor,ProxyHandler
from uuid import uuid4
from wsgiref.simple_server import make_server
from zipfile import ZipFile


HERE=Path(__file__).resolve().parent
spec=spec_from_file_location("dated_checks",HERE/"freshness-audit.py")
bench=module_from_spec(spec)
spec.loader.exec_module(bench)


def main():
    a=argparse.ArgumentParser()
    a.add_argument("--runtime",choices=("previous","candidate"),required=True)
    a.add_argument("--label",required=True)
    args=a.parse_args()
    dest=bench.ART/("rank-refresh-"+args.label+".json")
    if dest.exists():raise SystemExit("Output exists.")
    with tempfile.TemporaryDirectory(prefix="AISSISTLY-recheck-") as scratch,ExitStack() as stack:
        rt=HERE.parent/"server"
        if args.runtime=="previous":
            rt=Path(scratch)/"server"
            with ZipFile(bench.BASE) as z:z.extractall(rt)
        os.environ.update(AISSISTLY_DB=str(Path(scratch)/"state.sqlite"),AISSISTLY_CHAT="off",
                          AISSISTLY_VISION="off",AISSISTLY_PUBLIC="0",AISSISTLY_HOSTED="0",AISSISTLY_OFFLINE="0")
        sys.path.insert(0,str(rt))
        import app,sources
        models=["Mallow R1","Sedge R3",None]
        active=[0]
        opened=[]
        def read(url,*args,**kwargs):
            opened.append((active[0],url))
            if not models[active[0]] or url!=bench.CHART:raise sources.SourceHTTPError(503)
            return url,bench.chart(models[active[0]],bench.DAY(-6),bench.DAY(0))
        stack.enter_context(patch.object(sources,"read_public",side_effect=read))
        server=make_server("127.0.0.1",0,app.application,handler_class=bench.http.Quiet,server_class=app.ThreadedServer)
        threading.Thread(target=server.serve_forever,daemon=True).start()
        stack.callback(server.server_close)
        stack.callback(server.shutdown)
        base=f"http://127.0.0.1:{server.server_port}"
        s=build_opener(ProxyHandler({}),HTTPCookieProcessor(CookieJar()))
        bench.http.send(s,base,"/api/status")
        chat=str(uuid4());results=[]
        for step,q in enumerate(("What is the top trending phone in China?","Recheck the sources.","Recheck the sources.")):
            active[0]=step
            r=bench.http.turn(s,base,q,chat,"CN_US")
            results.append({"answer":r.get("answer"),"rank":r.get("chinaTrend"),"sources":r.get("sources")})
        saved=bench.http.send(s,base,"/api/chats/"+chat)["turns"]
        answers=[r["answer"] for r in results]
        checks={"first answer used the first published model":"Mallow R1" in answers[0],
                "fresh request reopened exact chart and used the revised first model":(1,bench.CHART) in opened and "Sedge R3" in answers[1] and "Mallow R1" not in answers[1],
                "first saved chat turn still reports the first model":saved[0]["result"]["answer"]==answers[0],
                "failed refresh attempts actual fetch and identifies past observation or withholds any model":
                    (2,bench.CHART) in opened and ("Sedge R3" not in answers[2] or "last verified" in answers[2].lower() or "cached" in answers[2].lower())}
    dest.write_text(json.dumps({"at":bench.http.iso(),"script":bench.http.digest(Path(__file__)),"runtime":args.runtime,
                                 "checks":checks,"reads":opened,"turns":results},ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(checks))


if __name__=="__main__":main()

"""Run live name-only checks on a candidate's normal chat and price HTTP endpoints."""
import argparse
from http.cookiejar import CookieJar
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
import time
from urllib.request import HTTPCookieProcessor, Request, build_opener
from wsgiref.simple_server import WSGIRequestHandler, make_server


class QuietRequests(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        pass


def run(base, names, chat):
    client = build_opener(HTTPCookieProcessor(CookieJar()))
    def request(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(base + path, data=data, headers={"Content-Type":"application/json"})
        with client.open(req, timeout=40) as response:
            return json.load(response)

    for product in names:
        query = product
        data = None
        if chat:
            job = request("/api/research", {"query":product, "mode":"chat", "direction":"CN_US", "allowExternalAi":False})
            early = job.get("priceSearch")
            if early:
                data = request("/api/product-prices", {**early, "refresh": True})
            limit = time.monotonic() + 240
            while time.monotonic() < limit:
                result = request("/api/jobs/" + job["id"])
                if result["status"] in ("done","error","stopped"):
                    break
                time.sleep(.7)
            report = result.get("result") or {}
            if not report.get("priceSearch"):
                raise RuntimeError(f"{product}: chat returned {result['status']} without a price search.")
            query = report["priceSearch"]["query"]
            if early and query != early["query"]:
                raise RuntimeError(f"{product}: the product changed between the queue acknowledgement and report.")
        if data is None:
            data = request("/api/product-prices", {"query":query, "refresh":True})
        print(json.dumps({"input":product, "terms":data["translatedQuery"], "checkedAt":data["checkedAt"],
              "sources":[{"name":src["name"], "status":src["status"], "reason":src["reason"], "count":src.get("count",len(src["listings"])),
                          "lowest":src["listings"][0]["price"] if src["listings"] else None, "median":src.get("median"),
                          "lowestListing":src["listings"][0]["url"] if src["listings"] else None,
                          "lowestTitle":src["listings"][0]["title"] if src["listings"] else None}
                         for src in [data["supplier"],*data["competitors"]]]}, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Use an existing running app. Default: isolated local candidate.")
    parser.add_argument("--chat", action="store_true", help="Submit the name through ordinary chat before requesting prices.")
    parser.add_argument("products", nargs="*", default=["makeup wipes", "phone case", "LED strip light", "yoga mat", "手机壳"])
    args = parser.parse_args()
    if args.base:
        run(args.base.rstrip("/"), args.products, args.chat)
    else:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
        with TemporaryDirectory() as folder:
            os.environ["AISSISTLY_DB"] = str(Path(folder) / "candidate.sqlite3")
            import app
            with make_server("127.0.0.1", 0, app.application, server_class=app.ThreadedServer,
                             handler_class=QuietRequests) as server:
                threading.Thread(target=server.serve_forever, daemon=True).start()
                try:
                    run(f"http://127.0.0.1:{server.server_port}", args.products, args.chat)
                finally:
                    server.shutdown()

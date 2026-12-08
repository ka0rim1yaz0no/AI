"""Check public directory entry points from the deployment network, without signing in."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from sources import SourceHTTPError, now, read_public
from tradelane_index import index


def check(row):
    url = row["url"]
    result = {"id": row["id"], "title": row["title"], "url": url}
    def guard(target):
        host = (urlsplit(target).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in ("github.com", "githubusercontent.com")):
            raise ValueError("Reference maintained locally")
    try:
        guard(url)
        _, body = read_public(url, guard=guard, until=time.monotonic()+12, limit=4_000_000)
        if re.search(r"<title[^>]*>[^<]*(?:just a moment|access denied|robot check|authentication required|captcha)", body[:5000], re.I):
            status = "Access challenge"
        else:
            status = "Page opened"
    except SourceHTTPError as exc:
        status = ("Missing page" if exc.status in (404,410) else "Access blocked" if exc.status in (401,403,429,451)
                  else "Publisher error") + f" (HTTP {exc.status})"
    except Exception:
        status = "Could not confirm access"
    return {**result, "status": status}


if __name__ == "__main__":
    rows = [r for r in index()[0] if r["access"] == "public_reference" or
            (r["role"] == "Trade reference" and r["access"].startswith(("Official", "Public dated", "Public marketplace")))
            or r["role"] == "Analyst knowledge"]
    with ThreadPoolExecutor(max_workers=4) as pool:
        data = {"checkedAt": now(), "scope": "Public directory entry points checked from Hostinger. Access can vary by location.",
                "results": list(pool.map(check, rows))}
    print(json.dumps(data, ensure_ascii=True))

#!/usr/bin/env python3
"""Install an active free Omkar key on the existing AI/SSISTLY VPS.

Use a private terminal on the VPS, or pipe a single key through SSH with
--stdin. Do not put the value on the command line or in a deployment.
"""
from getpass import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

CONFIG = Path("/etc/aissistly/app.env")
SERVER = "/opt/aissistly/current/server"
NAME = "AISSISTLY_OMKAR_FREE_KEY"


def save(data):
    dest = tempfile.NamedTemporaryFile(dir=CONFIG.parent, prefix=".omkar-", delete=False)
    temp = Path(dest.name)
    try:
        with dest:
            os.fchmod(dest.fileno(), 0o600)
            dest.write(data)
            dest.flush()
            os.fsync(dest.fileno())
        temp.replace(CONFIG)
    finally:
        temp.unlink(missing_ok=True)


def restart():
    if subprocess.run(["systemctl", "restart", "aissistly"], check=False).returncode:
        return False
    for _ in range(15):
        try:
            with build_opener(ProxyHandler({})).open("http://127.0.0.1:8786/api/status",timeout=2) as r:
                if r.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1)
    return False


def install(token):
    import ali_live_lookup as api
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{12,512}",token):
        return "Key format rejected"
    usage = api._get("/account/usage",token,time.monotonic()+7)
    if not api._allow(usage):
        return "Free AliExpress plan with remaining requests could not be confirmed"
    before = CONFIG.read_bytes()
    if re.search(rb"(?m)^\s*(?:export\s+)?"+NAME.encode()+rb"\s*=",before):
        return "Existing key left intact"
    if CONFIG.read_bytes()!=before:
        return "Configuration changed during verification"
    after = before + (b"" if before.endswith(b"\n") else b"\n") + (NAME+"="+token+"\n").encode("ascii")
    save(after)
    try:
        if restart():
            return "Connected to free AliExpress plan. Requests remaining %d of %d" % (
                usage["requests_remaining"],usage["requests_limit"])
    except Exception:
        pass
    if CONFIG.read_bytes()==after:
        save(before)
        return "Restored previous configuration" if restart() else "Restored file. Check service health"
    return "Configuration changed during restart. Check service health"


def main():
    if (os.geteuid()!=0 or CONFIG.is_symlink() or not CONFIG.is_file() or CONFIG.stat().st_uid!=0
            or CONFIG.stat().st_mode & 0o077):
        return "Expected root and a private service configuration"
    sys.path.insert(0,SERVER)
    if sys.argv[1:]==["--stdin"] and not sys.stdin.isatty():
        key = sys.stdin.read(514).strip()
    elif len(sys.argv)==1 and sys.stdin.isatty():
        key = getpass("Omkar API key (hidden) ").strip()
    else:
        return "Use an interactive terminal or SSH stdin"
    return install(key)


if __name__=="__main__":
    try:
        status=main()
    except Exception:
        status="Could not finish verification. Check service health"
    print(status)
    raise SystemExit(0 if status.startswith("Connected ") else 1)

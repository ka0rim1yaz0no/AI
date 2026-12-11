#!/usr/bin/env python3
"""Enter approved eBay production keys privately on the AI/SSISTLY VPS."""
import getpass
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import warnings
from urllib.parse import urlencode
from urllib.request import urlopen


CONFIG = Path("/etc/aissistly/app.env")
SERVER = "/opt/aissistly/current/server"
SERVICE = "aissistly"
KEY_NAMES = ("EBAY_CLIENT_ID", "EBAY_CLIENT_SECRET")
KEY_LINE = re.compile(r"^\s*(?:export\s+)?(?:EBAY_CLIENT_ID|EBAY_CLIENT_SECRET|AISSISTLY_EBAY_BROWSE_TOKEN)\s*=")
KEY_VALUE = re.compile(r"[a-zA-Z0-9_-]{8,128}\Z")


def save_config(data):
    with tempfile.NamedTemporaryFile(dir=CONFIG.parent, prefix=".ebay-", delete=False) as staged:
        path = Path(staged.name)
        try:
            os.fchmod(staged.fileno(), 0o600)
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
            path.replace(CONFIG)
        finally:
            path.unlink(missing_ok=True)


def replacement(original, keys):
    preserved = [line for line in original.decode("utf-8").splitlines(keepends=True) if not KEY_LINE.match(line)]
    text = "".join(preserved)
    if text and not text.endswith(("\r", "\n")):
        text += "\n"
    return (text + "".join(f"{name}={value}\n" for name, value in zip(KEY_NAMES, keys))).encode("utf-8")


def service_ready():
    if subprocess.run(["systemctl", "restart", SERVICE], check=False).returncode:
        return False
    for _ in range(15):
        try:
            with urlopen("http://127.0.0.1:8786/api/status", timeout=2) as response:
                if response.status == 200:
                    return True
        except OSError:
            pass
        time.sleep(1)
    return False


def main():
    if os.geteuid() != 0 or not sys.stdin.isatty() or not CONFIG.is_file() or CONFIG.is_symlink():
        print("Open the Hostinger root terminal for this VPS and run this command there.")
        return 1
    print("Enter the two values under Production in eBay Application Keys. Both inputs are hidden.")
    try:
        keys = tuple(getpass.getpass(label).strip() for label in (
            "Production App ID (Client ID): ", "Production Cert ID (Client Secret): "))
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        print("\nSetup cancelled.")
        return 1
    if not all(KEY_VALUE.fullmatch(value) for value in keys):
        print("The key format is invalid. The server config was not changed.")
        return 1

    # Use the same fixed eBay transport as the deployed app. Try one read-only
    # Browse search before modifying the file or restarting the service.
    sys.path.insert(0, SERVER)
    from ebay_auto import browse_record
    from sources import SourceError, SourceHTTPError

    os.environ.pop("AISSISTLY_EBAY_BROWSE_TOKEN", None)
    os.environ.update(zip(KEY_NAMES, keys))
    try:
        browse_record("item_summary/search?" + urlencode({"q":"Nykthos Shrine to Nyx","limit":"1"}),
                      shipping=True, postal_code="97201")
    except SourceHTTPError as error:
        print(f"eBay rejected the production connection (HTTP {error.status}). The server config was not changed.")
        return 1
    except SourceError:
        print("The production Browse check could not complete. The server config was not changed.")
        return 1

    original = CONFIG.read_bytes()
    healthy = False
    updated = False
    try:
        save_config(replacement(original, keys))
        updated = True
        healthy = service_ready()
        if healthy:
            print("eBay production Browse verified. AI/SSISTLY restarted and is healthy.")
            return 0
    except (OSError, KeyboardInterrupt):
        print("The configuration update was interrupted.")
    if updated and not healthy:
        save_config(original)
        restored = service_ready()
        print("The previous configuration was restored." if restored
              else "The previous configuration was restored, but the web service still needs attention.")
    return 1


if __name__ == "__main__":
    warnings.filterwarnings("error", category=getpass.GetPassWarning)
    raise SystemExit(main())

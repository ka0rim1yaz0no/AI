"""Find candidate storefront listings through Shopify's anonymous Shop MCP search."""

import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from sources import SourceError, SourceHTTPError, clipped


SHOP = "https://mcp.shop.com/"
GUIDE = "https://shop.dev/docs/quickstart"
VERSION = "2026-07-28"
VARIANT_ID = re.compile(r"gid://shopify/ProductVariant/([1-9]\d{6,19})")
SHOP_DOMAIN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\.myshopify\.com")
PRODUCT_PATH = re.compile(r"/(?:collections/[\w-]+/)?products/[\w-]+/?", re.ASCII)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def candidates(document):
    if not isinstance(document, dict) or not isinstance(document.get("products"), list):
        raise SourceError("Shop did not return a product records list.")
    rows = []
    for product in document["products"][:30]:
        if not isinstance(product, dict) or not isinstance(product.get("title"), str) or not isinstance(product.get("variants"), list):
            continue
        for variant in product["variants"][:10]:
            if not isinstance(variant, dict):
                continue
            seller, stock, price = (variant.get(field) for field in ("seller", "availability", "price"))
            if not all(isinstance(row, dict) for row in (seller, stock, price)):
                continue
            vendor = seller.get("domain") or ""
            if (not isinstance(vendor, str) or not SHOP_DOMAIN.fullmatch(vendor) or stock.get("available") is not True
                    or price.get("currency") != "USD" or type(price.get("amount")) is not int or price["amount"] <= 0):
                continue
            encoded_id, url = variant.get("id"), variant.get("url")
            if not isinstance(encoded_id, str) or not isinstance(url, str) or len(url) > 2000:
                continue
            try:
                gid = VARIANT_ID.fullmatch(encoded_id)
                parts = urlsplit(url)
                selector = parse_qs(parts.query, max_num_fields=20).get("variant", [])
                if (not gid or selector != [gid[1]] or parts.scheme != "https" or not parts.hostname or parts.username is not None
                        or parts.password is not None or parts.port not in (None, 443) or not PRODUCT_PATH.fullmatch(parts.path)):
                    continue
            except ValueError:
                continue
            options = variant.get("options")
            labels = [clipped(option.get("label"), 80) for option in options[:12] if isinstance(option, dict)] if isinstance(options, list) else []
            rows.append({"title": clipped(product["title"], 220), "optionLabels": labels, "origin": f"https://{parts.hostname}",
                         "listing": urlunsplit(("https", parts.hostname, parts.path.rstrip("/"), f"variant={gid[1]}", "")),
                         "merchantDomain": vendor, "variantId": gid[1], "seller": clipped(seller.get("name"), 100) or parts.hostname,
                         "catalogPriceCents": price["amount"]})
    return rows


def discover_sellers(name, deadline, *, merchant_country="US", limit=28):
    tool, method = "search_catalog", "tools/call"
    catalog = {"query": name, "context": {"address_country": "US", "currency": "USD"},
               "filters": {"condition": ["new"], "available": True, "ships_from": [{"country": merchant_country}],
                           "ships_to": {"country": "US", "region": "OR", "postal_code": "97201"}},
               "pagination": {"limit": limit}}
    body = {"jsonrpc": "2.0", "id": 1, "method": method,
            "params": {"name": tool, "arguments": {"catalog": catalog},
                       "_meta": {"io.modelcontextprotocol/protocolVersion": VERSION,
                                 "io.modelcontextprotocol/clientInfo": {"name": "AI/SSISTLY", "version": "1.0.0"},
                                 "io.modelcontextprotocol/clientCapabilities": {}}}}
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SourceError("The seller search reached its time limit.")
    request = Request(SHOP, data=json.dumps(body).encode(), headers={"Content-Type": "application/json",
                      "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": VERSION,
                      "Mcp-Method": method, "Mcp-Name": tool})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=min(5, remaining)) as response:
            raw = response.read(750_001)
        if len(raw) > 750_000:
            raise SourceError("The Shop catalog response exceeded the lookup limit.")
        payload = json.loads(raw)
        result = payload.get("result") or {}
        if payload.get("error") or result.get("isError"):
            raise SourceError("The Shop catalog did not complete the search.")
        document = result.get("structuredContent")
        matches = candidates(document)
        messages = document.get("messages")
        warnings = [clipped(row.get("content"), 220) for row in messages[:8] if isinstance(row, dict)
                    and row.get("type") == "warning" and isinstance(row.get("content"), str)] if isinstance(messages, list) else []
        return matches, warnings
    except HTTPError as exc:
        exc.close()
        raise SourceHTTPError(exc.code) from None
    except (OSError, ValueError, AttributeError, RecursionError) as exc:
        raise SourceError("The Shop catalog response was unavailable.") from exc

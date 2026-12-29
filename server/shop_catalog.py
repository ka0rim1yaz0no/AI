"""Find candidate storefront listings through Shopify's anonymous Shop MCP search."""

import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from catalog_scope import (bind_storefront_variant, deal_listing, restricted_catalog_price,
                           storefront_variant, uncertain_new_condition)
from sources import SourceError, SourceHTTPError, clipped


SHOP = "https://mcp.shop.com/"
GUIDE = "https://shop.dev/docs/quickstart"
VERSION = "2026-07-28"
VARIANT_ID = re.compile(r"gid://shopify/ProductVariant/([1-9]\d{6,19})")
SHOP_DOMAIN = re.compile(r"[a-z0-9][a-z0-9-]{0,62}\.myshopify\.com")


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
                    or price.get("currency") != "USD" or type(price.get("amount")) is not int or not 0 < price["amount"] <= 10**11):
                continue
            encoded_id, url = variant.get("id"), variant.get("url")
            if not isinstance(encoded_id, str) or not isinstance(url, str) or len(url) > 2000:
                continue
            try:
                gid = VARIANT_ID.fullmatch(encoded_id)
                if not gid or not bind_storefront_variant(url, gid[1]):
                    continue
                parts = urlsplit(url)
                # An unselected URL is only usable if this seller independently
                # identifies that storefront and the exact variant supplied it.
                origin = seller.get("url")
                if origin or not storefront_variant(url):
                    allowed = {vendor}
                    if isinstance(origin, str) and origin.startswith("https://"):
                        store = urlsplit(origin)
                        if store.hostname and store.username is None and store.port in (None, 443):
                            allowed.add(store.hostname.removeprefix("www."))
                    if parts.hostname.removeprefix("www.") not in allowed:
                        continue
            except ValueError:
                continue
            options = variant.get("options")
            labels = [clipped(option.get("label"), 80) for option in options[:12] if isinstance(option, dict)] if isinstance(options, list) else []
            description = variant.get("description")
            if (deal_listing(parts.hostname) or restricted_catalog_price(product["title"],description) or
                    parts.hostname.partition(".")[0] in {"beta","staging","sandbox","demo","test"} or
                    variant.get("condition",["new"]) not in (["new"],"new") or
                    uncertain_new_condition(" · ".join([product["title"],*labels]),seller.get("name"),
                                            description.get("plain") if isinstance(description,dict) else description)):
                continue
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

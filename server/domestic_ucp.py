"""Read a one-unit Portland shipping estimate through merchant-published Shopify UCP carts."""
from decimal import Decimal
import http.client
import ipaddress
import json
import re
import socket
import ssl
import time
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from open_prices import sku_key
from sources import SOCKET_DEADLINES, SourceError, SourceHTTPError, now, public_addresses, read_public


VERSION = "2026-08-25"
PROFILE_PATH = "/.well-known/ucp"
AGENT_PROFILE = "https://aissistly.srv1624366.hstgr.cloud/commerce-profile.json"
SAMPLE_PROFILE = "https://shopify.dev/ucp/agent-profiles/examples/2026-08-25/valid-with-capabilities.json"
PORTLAND = "Portland, OR 97201"
ADDRESS = {"address_locality": "Portland", "address_region": "OR", "postal_code": "97201", "address_country": "US"}
MERCHANTS = {
    "https://aeropress.com": "aeropress-coffee",
    "https://www.ifixit.com": "ifixit-us",
    "https://altex.com": "altex-computers-electronics",
    "https://www.coastaltool.com": "coastal-tool-supply",
    "https://shop.amdigitaltechnologies.com": "amdt1",
    "https://www.nossacoffee.com": "nossa-coffee",
    "https://www.akardesign.com": "akardesign1",
}
VARIANT = re.compile(r"[1-9]\d{6,19}")
CART = re.compile(r"gid://shopify/Cart/[\w-]{5,150}(?:\?key=[\w-]{5,150})?")
MONEY_FIELDS = {"subtotal", "items_discount", "fulfillment", "tax", "duty", "total"}
RPC_PATH = "/api/ucp/mcp"
CATALOG_LOOKUP = "dev.ucp.shopping.catalog.lookup"
CART_CAPABILITIES = {"dev.ucp.shopping.cart", "dev.ucp.shopping.fulfillment"}
HOST = re.compile(r"(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
SHOPIFY_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.myshopify\.com")
MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9./-]{2,35}")
NONRETAIL = re.compile(r"\b(?:refurbished|renewed|open[ -]box|pre[ -]owned|secondhand|used|demo unit|"
                       r"bundle|multipack|case of (?:[2-9]|\d{2,})|(?:[2-9]|\d{2,})[- ](?:pack|piece lot)|pack of (?:[2-9]|\d{2,})|"
                       r"membership only|subscription only|parts only)\b", re.I)


def web_origin(value):
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        if (parts.scheme == "https" and parts.netloc == host and HOST.fullmatch(host)
                and not host.endswith((".local", ".localhost", ".internal", ".test", ".invalid"))):
            return f"https://{host}"
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def scoped_endpoint(origin, value):
    target = web_origin(value)
    if not target or value != target + RPC_PATH:
        return False
    return target == origin or bool(SHOPIFY_HOST.fullmatch(urlsplit(target).hostname))


def listing_path(origin, url, variant, *, allow_www=False):
    try:
        parts = urlsplit(url)
        params = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=1)
        page_origin = web_origin(url)
        same_site = page_origin == origin or allow_www and page_origin and urlsplit(page_origin).hostname.removeprefix("www.") == urlsplit(origin).hostname.removeprefix("www.")
        path = re.fullmatch(r"/(?:collections/[a-z0-9-]+/)?(products/[a-z0-9-]+)/?", parts.path)
        return path[1] if same_site and path and not parts.fragment and (not params or params == [("variant", variant)]) else None
    except (AttributeError, ValueError, TypeError):
        return None


def allowed_listing(origin, url, variant):
    return bool(listing_path(origin, url, variant))


def resolve_merchant_profile(origin, deadline, *, dynamic=False, canonical_domain=None, lookup=False):
    discovery = origin + PROFILE_PATH
    _, raw = read_public(discovery, redirects=0, json_data=True, until=deadline, limit=160_000)
    try:
        profile = json.loads(raw)
    except ValueError:
        raise SourceError("The merchant did not publish a readable UCP discovery record.") from None
    if not isinstance(profile, dict) or not isinstance(profile.get("ucp"), dict):
        raise SourceError("The merchant did not publish a readable UCP discovery record.")
    setup = profile["ucp"]
    services = setup.get("services", {}).get("dev.ucp.shopping", [])
    capabilities = setup.get("capabilities", {})
    expected = ("https://" + canonical_domain + RPC_PATH if canonical_domain else None) if dynamic else (
        "https://" + MERCHANTS[origin] + ".myshopify.com" + RPC_PATH)
    endpoints = {service["endpoint"] for service in services if isinstance(service, dict) and service.get("transport") == "mcp"
                 and service.get("version") == VERSION and isinstance(service.get("endpoint"), str)
                 and (service["endpoint"] == expected or dynamic and not canonical_domain and scoped_endpoint(origin, service["endpoint"]))}
    required = CART_CAPABILITIES | {CATALOG_LOOKUP} if lookup else CART_CAPABILITIES
    if (setup.get("version") != VERSION or len(endpoints) != 1 or not isinstance(capabilities, dict)
            or not required <= capabilities.keys()):
        raise SourceError("The merchant did not advertise the required Shopify UCP service.")
    return next(iter(endpoints))


def merchant_profile(origin, deadline):
    return resolve_merchant_profile(origin, deadline)


def post_public_rpc(endpoint, body, deadline):
    """Resolve once, reject nonpublic addresses, and pin the selected address for TLS and POST."""
    origin = web_origin(endpoint)
    if not origin or endpoint != origin + RPC_PATH:
        raise SourceError("The advertised UCP endpoint is not a supported HTTPS service.")
    host = urlsplit(origin).hostname
    addresses = public_addresses(host, 443, deadline)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global or ipaddress.ip_address(a[4][0]).is_multicast for a in addresses):
        raise SourceError("The advertised UCP endpoint did not resolve to a public address.")
    family, kind, proto, _, address = next((a for a in addresses if a[0] == socket.AF_INET), addresses[0])
    timeout = min(3, deadline - time.monotonic())
    if timeout <= 0:
        raise SourceError("The merchant request reached its lookup deadline.")
    conn = http.client.HTTPConnection(host, 443, timeout=timeout)
    sock = socket.socket(family, kind, proto)
    try:
        sock.settimeout(timeout)
        sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        SOCKET_DEADLINES.register(sock, deadline)
        sock.connect(address)
        conn.sock = sock
        conn.request("POST", RPC_PATH, body=body, headers={"Content-Type": "application/json", "Host": host,
                     "Accept": "application/json, text/event-stream", "Accept-Encoding": "identity"})
        response = conn.getresponse()
        # No HTTP redirect is followed and the request is never replayed to another host.
        if response.status != 200:
            raise SourceHTTPError(response.status, response.getheader("Retry-After"))
        return response.read(300_001)
    except (OSError, http.client.HTTPException):
        raise SourceError("The official Shopify UCP endpoint did not answer.") from None
    finally:
        SOCKET_DEADLINES.discard(sock)
        conn.close()
        sock.close()


def merchant_rpc(endpoint, tool, payload, profile_url, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SourceError("The merchant estimate reached its lookup deadline.")
    meta = {"ucp-agent": {"profile": profile_url}}
    if tool == "cancel_cart":
        meta["idempotency-key"] = str(uuid4())
    body = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
            "params": {"name": tool, "arguments": {"meta": meta, **payload}}}
    raw = post_public_rpc(endpoint, json.dumps(body).encode("utf-8"), deadline)
    if len(raw) > 300_000:
        raise SourceError("The official Shopify UCP response exceeded the lookup limit.")
    try:
        reply = json.loads(raw)
        result = reply.get("result") or {}
        structured = result.get("structuredContent") or {}
        if not structured and result.get("content"):
            structured = json.loads(result["content"][0]["text"])
        if reply.get("error") or result.get("isError") or not isinstance(structured, dict) or not structured:
            raise ValueError
        return structured
    except (ValueError, AttributeError, IndexError, KeyError, TypeError, RecursionError):
        raise SourceError("The merchant did not return an accepted UCP result.") from None


def rpc_cart(endpoint, tool, payload, profile_url, deadline):
    if tool not in {"create_cart", "update_cart", "cancel_cart"}:
        raise SourceError("This lookup only supports an anonymous estimate cart.")
    structured = merchant_rpc(endpoint, tool, payload, profile_url, deadline)
    return structured.get("cart") or structured


def text_field(value):
    return " ".join(value.split())[:200] if isinstance(value, str) else ""


def standalone_catalog_variant(product, variant):
    title = text_field(product.get("title"))
    detail = text_field(variant.get("title"))
    label = title if detail.casefold() in {"", "default title"} else f"{title} · {detail}"
    explicit_condition = variant.get("condition") or product.get("condition") or []
    if isinstance(explicit_condition, str):
        explicit_condition = [explicit_condition]
    new = {text_field(value).casefold() for value in explicit_condition}
    requirements = variant.get("requires") or {}
    quantity_rule = variant.get("quantity_rule") or variant.get("quantityRule") or {}
    if (not title or NONRETAIL.search(label) or new - {"new"} or product.get("gift_card") or requirements.get("shipping") is False
            or requirements.get("selling_plan") or requirements.get("subscription")
            or any(quantity_rule.get(key) not in (None, 1, "1") for key in ("min", "minimum", "increment"))
            or any(row.get(key) not in (None, 1, "1") for row in (product, variant)
                   for key in ("minimum_quantity", "minimum_order_quantity", "pack_quantity", "quantity_min"))):
        return None, None
    return label, "new" if new == {"new"} else None


def catalog_identifiers(product, variant, expected_mpn, expected_gtin):
    sku = text_field(variant.get("sku"))
    mpn = text_field(variant.get("mpn") or product.get("mpn"))
    barcode = sku_key(text_field(variant.get("gtin") or variant.get("barcode") or sku))
    if not barcode and len(product.get("variants") or []) == 1:
        barcode = sku_key(text_field(product.get("gtin") or product.get("barcode")))
    if expected_gtin and barcode and barcode != expected_gtin or expected_mpn and mpn and mpn.casefold() != expected_mpn.casefold():
        return None
    if expected_mpn and sku and sku.casefold() != expected_mpn.casefold():
        family = re.match(r"^[a-z]+(?=\d)|^\d+(?=[a-z])", expected_mpn, re.I)
        if family and sku.casefold().startswith(family[0].casefold()) and len(sku) == len(expected_mpn):
            return None
    return sku, mpn, barcode


def source_attempt(url, status, reason, http_status=None):
    return {"sourceName": "Merchant Shopify UCP", "url": url, "status": status, "checkedAt": now(), "reason": reason,
            **({"httpStatus": http_status} if http_status else {})}


def subtotal_fields(values):
    if not isinstance(values, list):
        return {}
    amounts = {}
    for entry in values:
        if not isinstance(entry, dict) or type(entry.get("amount")) is not int:
            return {}
        role, amount = entry.get("type"), entry["amount"]
        if (abs(amount) >= 10**9 or role in amounts or (role not in MONEY_FIELDS and amount)
                or (role == "items_discount" and amount > 0) or (role != "items_discount" and amount < 0)):
            return {}
        amounts[role] = amount
    return amounts


def shipping_option(cart):
    methods = (cart.get("fulfillment") or {}).get("methods", [])
    options = []
    for method in methods:
        if method.get("type") != "shipping" or len(method.get("groups") or []) != 1:
            continue
        destinations = [row for row in method.get("destinations", []) if all(str(row.get(key, "")).casefold() == value.casefold()
                         for key, value in ADDRESS.items())]
        selected = method.get("selected_destination_id")
        if len(destinations) != 1 or selected != destinations[0].get("id") or not selected:
            continue
        group = method["groups"][0]
        options.extend(row for row in group.get("options", []) if row.get("id") == group.get("selected_option_id") and row.get("id"))
    return options[0] if len(options) == 1 else None


def parse_quote(cart, variant, *, expected_mpn=None, expected_gtin=None):
    if cart.get("currency") != "USD" or len(cart.get("line_items") or []) != 1:
        raise SourceError("The UCP cart did not establish exactly one USD retail offer.")
    line = cart["line_items"][0]
    item = line.get("item") or {}
    mpn = str(item.get("mpn") or "").strip().casefold()
    sku = str(item.get("sku") or "").strip().casefold()
    expected = str(expected_mpn or "").strip().casefold()
    gtin = sku_key(str(item.get("gtin") or item.get("barcode") or ""))
    if not gtin and sku:
        gtin = sku_key(sku)
    expected_barcode = sku_key(str(expected_gtin or ""))
    distinctive_prefix = re.match(r"^[a-z]+(?=\d)|^\d+(?=[a-z])", expected)
    conflicting_sku = (sku and sku != expected and distinctive_prefix and sku.startswith(distinctive_prefix[0])
                       and len(sku) == len(expected))
    if (type(line.get("quantity")) is not int or line["quantity"] != 1
            or item.get("id") != f"gid://shopify/ProductVariant/{variant}"
            or (expected and mpn and mpn != expected) or conflicting_sku
            or (expected_barcode and gtin and gtin != expected_barcode)):
        raise SourceError("The UCP cart did not match the verified merchant variant and quantity.")
    choice = shipping_option(cart)
    if not choice:
        raise SourceError("The UCP cart did not return a shipping service to the Portland reference address.")
    totals, line_totals, delivery = (subtotal_fields(entry) for entry in (cart.get("totals"), line.get("totals"), choice.get("totals")))
    required = {"subtotal", "fulfillment", "total"}
    discount = -totals.get("items_discount", 0)
    charges = sum(totals[field] for field in ("tax", "duty") if field in totals)
    if (not required <= totals.keys() or totals["subtotal"] < 1 or line_totals.get("subtotal") != totals["subtotal"]
            or line_totals.get("total") != totals["subtotal"] - discount or totals["subtotal"] <= discount
            or delivery.get("total") != totals["fulfillment"] or not choice.get("title")
            or totals["total"] != totals["subtotal"] - discount + totals["fulfillment"] + charges):
        raise SourceError("The UCP cart did not publish a reconcilable merchandise and shipping total.")

    def money(cents):
        return str(Decimal(cents).scaleb(-2)) if cents is not None else None

    return {"price": money(totals["subtotal"] - discount), "itemSubtotal": money(totals["subtotal"]),
            "shipping": money(totals["fulfillment"]), "tax": money(totals.get("tax")), "duty": money(totals.get("duty")),
            "discount": money(discount), "total": money(totals["total"]), "service": str(choice["title"])[:120],
            "sku": item.get("sku") or item.get("mpn"), "gtin": gtin or None}


def lookup_domestic_ucp(merchant_origin, product_url, variant_id, *, expected_mpn=None, expected_gtin=None,
                        as_of=None, postal_code="97201", profile_url=None, deadline=None):
    """Quote only configured seller variants and the shared reference destination."""
    variant = str(variant_id)
    profile_url = profile_url or AGENT_PROFILE
    result = {"quote": None, "attempts": []}
    if (merchant_origin not in MERCHANTS or postal_code != "97201" or not VARIANT.fullmatch(variant)
            or not allowed_listing(merchant_origin, product_url, variant) or profile_url not in {AGENT_PROFILE, SAMPLE_PROFILE}):
        return result
    deadline = min(time.monotonic() + 8, deadline) if deadline is not None else time.monotonic() + 8
    return _quote_cart(merchant_origin, product_url, variant, expected_mpn, expected_gtin, postal_code, profile_url,
                       deadline, lambda: merchant_profile(merchant_origin, deadline))


def quote_discovered_variant(merchant_origin, product_url, variant_id, *, merchant_domain, expected_mpn=None,
                             expected_gtin=None, deadline=None, profile_url=None):
    """Quote a variant independently verified against the approved marketplace's exact listing."""
    variant = str(variant_id)
    canonical = text_field(merchant_domain).casefold()
    profile_url = profile_url or AGENT_PROFILE
    if (web_origin(merchant_origin) != merchant_origin or not SHOPIFY_HOST.fullmatch(canonical)
            or not VARIANT.fullmatch(variant) or not allowed_listing(merchant_origin, product_url, variant)
            or not (MODEL.fullmatch(text_field(expected_mpn)) or sku_key(text_field(expected_gtin)))
            or profile_url not in {AGENT_PROFILE, SAMPLE_PROFILE}):
        return {"quote": None, "attempts": []}
    deadline = min(time.monotonic() + 8, deadline) if deadline is not None else time.monotonic() + 8
    return _quote_cart(merchant_origin, product_url, variant, expected_mpn, expected_gtin, "97201", profile_url, deadline,
                       lambda: resolve_merchant_profile(merchant_origin, deadline, dynamic=True, canonical_domain=canonical))


def matched_catalog_variant(response, origin, listing, variant_id, expected_mpn, expected_gtin):
    requested_path = listing_path(origin, listing, variant_id, allow_www=True)
    gid = f"gid://shopify/ProductVariant/{variant_id}"
    matches = []
    for product_index, product in enumerate((response.get("products") or [])[:8]):
        for variant_index, row in enumerate((product.get("variants") or [])[:24]):
            if row.get("id") != gid:
                continue
            url = row.get("url") or product.get("url")
            price = row.get("price") or {}
            identifiers = catalog_identifiers(product, row, expected_mpn, expected_gtin)
            label, condition = standalone_catalog_variant(product, row)
            if (not requested_path or listing_path(origin, url, variant_id, allow_www=True) != requested_path
                    or (row.get("availability") or {}).get("available") is not True
                    or price.get("currency") != "USD" or type(price.get("amount")) is not int or not 0 < price["amount"] < 10**9
                    or identifiers is None or not label):
                continue
            if row.get("inputs") and not any(entry.get("id") == gid and entry.get("match") == "exact" for entry in row["inputs"]):
                continue
            sku, mpn, gtin = identifiers
            matches.append({"variant": label, "variantId": variant_id, "condition": condition, "sku": sku or None,
                            "mpn": mpn or None, "gtin": gtin or None, "price": str(Decimal(price["amount"]).scaleb(-2)),
                            "productUrl": url, "currency": "USD", "checkedAt": now(),
                            "recordLocator": f"Shopify UCP lookup_catalog · products[{product_index}].variants[{variant_index}] · {variant_id}"})
    return matches[0] if len(matches) == 1 else None


def quote_verified_storefront_variant(origin, listing, variant, *, expected_gtin=None, expected_mpn=None, deadline=None):
    """Bind an Ajax-verified listing to its exact official catalog GID before attempting a cart estimate."""
    variant_id, mpn, gtin = str(variant), text_field(expected_mpn), sku_key(text_field(expected_gtin))
    empty = {"quote": None, "attempts": []}
    if (not origin or web_origin(origin) != origin or not VARIANT.fullmatch(variant_id) or not (gtin or MODEL.fullmatch(mpn))
            or not listing_path(origin, listing, variant_id, allow_www=True)):
        return empty
    deadline = min(time.monotonic() + 9, deadline) if deadline is not None else time.monotonic() + 9
    target = origin + PROFILE_PATH
    try:
        endpoint = resolve_merchant_profile(origin, deadline, dynamic=True, lookup=True)
        target = endpoint
        response = merchant_rpc(endpoint, "lookup_catalog", {"catalog": {"ids": [f"gid://shopify/ProductVariant/{variant_id}"],
                                "context": {"address_country": "US", "language": "en-US", "currency": "USD"}}}, AGENT_PROFILE, deadline)
        catalog = matched_catalog_variant(response, origin, listing, variant_id, mpn, gtin)
        if not catalog:
            empty["attempts"].append(source_attempt(endpoint, "opened-no-match", "Official catalog lookup did not match the exact in-stock USD listing."))
            return empty
    except (SourceError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        code = exc.status if isinstance(exc, SourceHTTPError) else None
        reason = str(exc) if isinstance(exc, SourceError) else "The merchant returned an unsupported UCP catalog record."
        empty["attempts"].append(source_attempt(target, "blocked" if code in (401, 403) else "unavailable", reason, code))
        return empty
    result = _quote_cart(origin, listing, variant_id, mpn or None, gtin or None, "97201", AGENT_PROFILE, deadline, lambda: endpoint)
    if quote := result["quote"]:
        quote.update(catalogCheckedAt=catalog["checkedAt"], catalogRecordUrl=endpoint, catalogRecordLocator=catalog["recordLocator"])
    result["attempts"].insert(0, source_attempt(endpoint, "confirmed", "Official catalog matched the exact in-stock USD variant and merchant product page."))
    return result


def _quote_cart(merchant_origin, product_url, variant, expected_mpn, expected_gtin, postal_code, profile_url, deadline, resolve):
    result = {"quote": None, "attempts": []}
    discovery = merchant_origin + PROFILE_PATH
    endpoint = None
    cart_id = None
    try:
        endpoint = resolve()
        context = {"address_country": "US", "address_region": "OR", "postal_code": postal_code, "language": "en-US",
                   "currency": "USD", "intent": "Estimate shipping only"}
        payload = {"cart": {"currency": "USD", "context": context,
                            "line_items": [{"item": {"id": f"gid://shopify/ProductVariant/{variant}"}, "quantity": 1}],
                            "fulfillment": {"methods": [{"type": "shipping", "destinations": [ADDRESS]}]}}}
        cart = rpc_cart(endpoint, "create_cart", payload, profile_url, deadline - 0.65)
        cart_id = str(cart.get("id") or "")
        lines = cart.get("line_items") or []
        line = lines[0] if len(lines) == 1 and isinstance(lines[0], dict) else {}
        line_id = line.get("id")
        if (not shipping_option(cart) and CART.fullmatch(cart_id) and isinstance(line_id, str)
                and line_id.startswith("gid://shopify/CartLine/") and len(line_id) <= 300
                and (line.get("item") or {}).get("id") == f"gid://shopify/ProductVariant/{variant}"
                and type(line.get("quantity")) is int and line["quantity"] == 1):
            payload["cart"]["fulfillment"]["methods"][0]["line_item_ids"] = [line_id]
            cart = rpc_cart(endpoint, "update_cart", {"id": cart_id, **payload}, profile_url, deadline - 0.65)
            if cart.get("id") != cart_id:
                raise SourceError("The shipping update did not return the same one-unit quote cart.")
        quote = parse_quote(cart, variant, expected_mpn=expected_mpn, expected_gtin=expected_gtin)
        stamp = now()
        locator = f"Shopify UCP create_cart · variant {variant} × 1 · {PORTLAND}"
        result["quote"] = {**quote, "recordUrl": endpoint, "productUrl": product_url, "discoveryUrl": discovery,
                           "checkedAt": stamp, "catalogCheckedAt": None, "expiresAt": None, "providerExpiresAt": cart.get("expires_at"),
                           "variantId": variant, "quantity": 1, "currency": "USD", "country": "US", "postalCode": postal_code,
                           "destinationRegion": PORTLAND, "priceLocator": locator + " · line_items[].totals",
                           "shippingLocator": locator + " · selected shipping group and totals.fulfillment",
                           "totalLocator": locator + " · totals.total",
                           "shippingTerms": f"One-unit cart estimate for {quote['service']} to {PORTLAND}, provided without buyer details."}
        if quote["tax"] is not None:
            result["quote"]["taxLocator"] = locator + " · totals.tax"
        if quote["duty"] is not None:
            result["quote"]["dutyLocator"] = locator + " · totals.duty"
        result["attempts"].append({"sourceName": "Merchant Shopify UCP", "url": endpoint, "status": "confirmed", "checkedAt": stamp,
                                   "reason": "Verified the selected variant, shipping and cart total for the reference destination."})
    except (SourceError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        status = exc.status if isinstance(exc, SourceHTTPError) else None
        result["attempts"].append({"sourceName": "Merchant Shopify UCP", "url": endpoint or discovery,
                                   "status": "blocked" if status in (401, 403) else "unavailable", "checkedAt": now(),
                                   "reason": str(exc) if isinstance(exc, SourceError) else "The merchant returned an unsupported UCP cart record.",
                                   **({"httpStatus": status} if status else {})})
    finally:
        canceled = False
        if endpoint and cart_id and CART.fullmatch(cart_id):
            try:
                rpc_cart(endpoint, "cancel_cart", {"id": cart_id}, profile_url, deadline)
                canceled = True
            except SourceError:
                pass
        if result["quote"]:
            result["quote"]["cartCancelled"] = canceled
    return result

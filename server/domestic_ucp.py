"""Read a one-unit Portland shipping estimate through merchant-published Shopify UCP carts."""
from decimal import Decimal
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4

from open_prices import sku_key
from sources import SourceError, SourceHTTPError, now, read_public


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


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def allowed_listing(origin, url, variant):
    try:
        parts = urlsplit(url)
        params = parse_qsl(parts.query, keep_blank_values=True, max_num_fields=1)
        return (f"{parts.scheme}://{parts.netloc}" == origin and re.fullmatch(r"/(?:collections/[a-z0-9-]+/)?products/[a-z0-9-]+/?", parts.path)
                and not parts.fragment and (not params or params == [("variant", variant)]))
    except (AttributeError, ValueError, TypeError):
        return False


def merchant_profile(origin, deadline):
    discovery = origin + PROFILE_PATH
    _, raw = read_public(discovery, redirects=0, json_data=True, until=deadline, limit=160_000)
    try:
        profile = json.loads(raw)
    except ValueError:
        raise SourceError("The merchant did not publish a readable UCP discovery record.") from None
    if not isinstance(profile, dict) or not isinstance(profile.get("ucp"), dict):
        raise SourceError("The merchant did not publish a readable UCP discovery record.")
    setup = profile["ucp"]
    expected = "https://" + MERCHANTS[origin] + ".myshopify.com/api/ucp/mcp"
    services = setup.get("services", {}).get("dev.ucp.shopping", [])
    capabilities = setup.get("capabilities", {})
    if (setup.get("version") != VERSION or not {"dev.ucp.shopping.cart", "dev.ucp.shopping.fulfillment"} <= set(capabilities)
            or not any(isinstance(service, dict) and service.get("endpoint") == expected and service.get("transport") == "mcp"
                       and service.get("version") == VERSION for service in services)):
        raise SourceError("The merchant did not advertise the expected Shopify cart and fulfillment capabilities.")
    return expected


def rpc_cart(endpoint, tool, payload, profile_url, deadline):
    if tool not in {"create_cart", "update_cart", "cancel_cart"}:
        raise SourceError("This lookup only supports an anonymous estimate cart.")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SourceError("The merchant estimate reached its lookup deadline.")
    meta = {"ucp-agent": {"profile": profile_url}}
    if tool == "cancel_cart":
        meta["idempotency-key"] = str(uuid4())
    body = {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
            "params": {"name": tool, "arguments": {"meta": meta, **payload}}}
    request = Request(endpoint, data=json.dumps(body).encode("utf-8"),
                      headers={"Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=min(3, remaining)) as response:
            raw = response.read(300_001)
    except HTTPError as exc:
        status, retry = exc.code, exc.headers.get("Retry-After")
        exc.close()
        raise SourceHTTPError(status, retry) from None
    except OSError:
        raise SourceError("The official Shopify UCP endpoint did not answer.") from None
    if len(raw) > 300_000:
        raise SourceError("The official Shopify UCP response exceeded the lookup limit.")
    try:
        reply = json.loads(raw)
        result = reply.get("result") or {}
        structured = result.get("structuredContent") or {}
        if not structured and result.get("content"):
            structured = json.loads(result["content"][0]["text"])
        cart = structured.get("cart") or structured
        if reply.get("error") or result.get("isError") or not isinstance(cart, dict) or not cart:
            raise ValueError
        return cart
    except (ValueError, AttributeError, IndexError, KeyError, TypeError):
        raise SourceError("The merchant did not return an accepted UCP cart outcome.") from None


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
    discovery = merchant_origin + PROFILE_PATH
    endpoint = None
    cart_id = None
    try:
        endpoint = merchant_profile(merchant_origin, deadline)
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
        if endpoint and cart_id and CART.fullmatch(cart_id):
            try:
                rpc_cart(endpoint, "cancel_cart", {"id": cart_id}, profile_url, deadline)
            except SourceError:
                pass
    return result

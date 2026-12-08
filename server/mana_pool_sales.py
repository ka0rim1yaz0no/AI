"""Read recent exact-variant card sales from Mana Pool's documented public API."""
import http.client
import json
import os
import re
import time
from datetime import timedelta
from decimal import Decimal
from urllib.parse import urlencode

from site_crawl import pace
from site_products import boundary
from sources import SourceError, SourceHTTPError, now, read_public


SCRYFALL = "https://api.scryfall.com"
MANA_POOL = "https://manapool.com"
API = MANA_POOL + "/api/v1/products/singles"
DOCS = MANA_POOL + "/api/docs/v1/openapi.json"
PUBLISHER = "Mana Pool"
ROLE = "marketplace-completed-sale"
MARKETPLACE = "mana-pool-us"
SALE_WINDOW_DAYS = 30

CARD_PREFIX = re.compile(r"^(?:mtg|magic\s*:\s*the gathering)\b\s*[:–-]?\s*", re.I)
EDITION = re.compile(r"\s+\(?([a-z0-9]{2,6})\s+#([a-z0-9-]{1,16})\)?$", re.I)
UUID = re.compile(r"[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}")
NAME = re.compile(r"[\w][\w .,!'’/&+–-]{1,95}")
PRIVATE = re.compile(r"\b(?:i|my|mine|me|we|our|your|yours|address|e-?mail|contact|password|credential|token|"
                     r"invoice|supplier|quote|profit|freight|shipping|order|checkout|phone|account)\b", re.I)
CONDITIONS = {"NM": "Near Mint", "LP": "Lightly Played", "MP": "Moderately Played", "HP": "Heavily Played", "DMG": "Damaged"}
FINISHES = {"NF": "Non-foil", "FO": "Foil", "ET": "Etched"}
LANGUAGES = {"EN": "English", "JA": "Japanese", "FR": "French", "IT": "Italian", "DE": "German", "ES": "Spanish",
             "CS": "Simplified Chinese", "CT": "Traditional Chinese", "PT": "Portuguese", "KO": "Korean"}
OPTIONS = (CONDITIONS, FINISHES, LANGUAGES)
FIELDS = ("condition", "finish", "language")
READ_ERRORS = (SourceError, OSError, ValueError, http.client.HTTPException)


def key(value):
    return " ".join(value.casefold().replace("’", "'").split()) if isinstance(value, str) else ""


def option(value, choices):
    return next((code for code, label in choices.items() if key(value) in (key(code), key(label))), None)


def subject_scope(subject, direction):
    product = subject if isinstance(subject, dict) else {"name": subject}
    name = product.get("name")
    if (direction != "CN_US" or not isinstance(name, str) or len(name) > 160
            or product.get("kind") in {"photo candidate", "photo category"}
            or product.get("packQuantity") not in (None, 1, "1")):
        return None
    name = " ".join(name.strip().split())
    prefixed = bool(CARD_PREFIX.match(name))
    name = CARD_PREFIX.sub("", name)
    selected = {}
    for field, choices in zip(FIELDS, OPTIONS):
        value = product.get(field)
        if value is not None:
            if (code := option(value, choices)) is None:
                return None
            selected[field] = code

    # Read ordinary appended qualifiers without passing them as part of the card name.
    while name:
        suffix = next(((field, code, match) for field, choices in zip(FIELDS, OPTIONS)
                       for code, label in choices.items()
                       if (match := re.search(r"(?:\s+|,\s*)" + re.escape(label) + r"$", name, re.I))), None)
        if suffix is None:
            break
        field, code, match = suffix
        if field in selected and selected[field] != code:
            return None
        selected[field], name = code, name[:match.start()].rstrip(", ")
    printing = EDITION.search(name)
    if printing:
        set_code, number = printing[1].lower(), printing[2].lower()
        name = name[:printing.start()].rstrip(", ")
    else:
        set_code, number = None, None
    if not NAME.fullmatch(name) or PRIVATE.search(name) or "_" in name:
        return None
    return {"name": name, "set_code": set_code, "number": number, "explicit": bool(prefixed or printing or selected),
            "selected": selected, "condition": selected.get("condition", "NM"), "finish": selected.get("finish", "NF"),
            "language": selected.get("language", "EN")}


def eligible(subject, direction):
    """Run eagerly for explicit Magic singles; a caller can also try a bare product name on fallback."""
    scope = subject_scope(subject, direction)
    return bool(scope and scope["explicit"])


def open_record(url, origin, deadline):
    pace(origin, 0.2, deadline)
    final_url, data = read_public(url, redirects=0, json_data=True, until=deadline, limit=180_000, socket_timeout=4,
                                  user_agent="AISSISTLY/1.0 (public product research)")
    if final_url != url or not isinstance((record := json.loads(data)), dict):
        raise SourceError("The publisher did not return the expected catalog record.")
    return record


def identity_matches(card, scope):
    return (card.get("object") == "card" and key(card.get("name")) == key(scope["name"])
            and isinstance(card.get("id"), str) and UUID.fullmatch(card["id"])
            and isinstance(card.get("set"), str) and re.fullmatch(r"[a-z0-9]{2,6}", card["set"])
            and isinstance(card.get("collector_number"), str) and re.fullmatch(r"[A-Za-z0-9-]{1,16}", card["collector_number"])
            and (scope["set_code"] is None or (card["set"], key(card["collector_number"])) == (scope["set_code"], scope["number"])))


def variant_matches(variant, scope):
    return (isinstance(variant, dict) and variant.get("product_type") == "mtg_single"
            and isinstance(variant.get("product_id"), str) and UUID.fullmatch(variant["product_id"])
            and (variant.get("condition_id"), variant.get("finish_id"), variant.get("language_id"))
            == (scope["condition"], scope["finish"], scope["language"]))


def sale_figures(payload, card, scope, url, stamp, clock):
    meta, data = payload.get("meta"), payload.get("data")
    snapshot = boundary(meta.get("as_of")) if isinstance(meta, dict) else None
    if not snapshot or not timedelta(0) <= clock - snapshot <= timedelta(days=1):
        raise SourceError("Mana Pool's sale data has no current publisher timestamp.")
    if not isinstance(data, list) or len(data) > 1:
        raise SourceError("Mana Pool did not confirm a unique printing.")
    if not data:
        return []
    item = data[0]
    if (not isinstance(item, dict) or (item.get("scryfall_id"), key(item.get("name")), item.get("set_code"), item.get("number"))
            != (card["id"], key(card["name"]), card["set"].upper(), card["collector_number"])):
        raise SourceError("Mana Pool's edition did not match the exact catalog printing.")
    variants = item.get("variants")
    matches = [variant for variant in variants if variant_matches(variant, scope)] if isinstance(variants, list) else []
    if len(matches) > 1:
        raise SourceError("Mana Pool did not confirm a unique card variant.")
    if not matches or not isinstance((sales := matches[0].get("recent_sales")), list):
        return []

    records = set()
    for record in sales:
        if not isinstance(record, dict) or type(record.get("quantity")) is not int or record["quantity"] != 1:
            continue
        # A one-copy transaction needs no interpretation of multi-copy price fields.
        cents = record.get("price")
        day = boundary(record.get("created_at"))
        if (type(cents) is int and 0 < cents <= 100_000_000 and day and day <= snapshot
                and (clock.date() - day.date()).days < SALE_WINDOW_DAYS):
            records.add((day, cents))

    edition = f"{card['set'].upper()} #{card['collector_number']}"
    condition, finish, language = (choices[scope[field]] for field, choices in zip(FIELDS, OPTIONS))
    title = f"{card['name']} · {edition} · {language} · {finish}"
    assumptions = [label for field, label in zip(FIELDS, (condition, finish, language)) if field not in scope["selected"]]
    assumed = f" Compared {', '.join(assumptions)} where unspecified." if assumptions else ""
    printing = f" The catalog resolved the bare card name to {edition}." if scope["set_code"] is None else ""
    rows = []
    for sold_at, cents in sorted(records, key=lambda record: (record[0], -record[1]), reverse=True)[:3]:
        observed = sold_at.date().isoformat()
        amount = Decimal(cents).scaleb(-2)
        rows.append({"label": "Mana Pool · completed card sale", "value": f"USD {amount:,.2f}", "amount": f"{amount:.2f}",
                     "currency": "USD", "market": "Mana Pool · United States and Canada", "marketplace": MARKETPLACE,
                     "marketplaceVariantId": matches[0]["product_id"], "condition": condition, "quantity": 1, "packQuantity": 1,
                     "unit": "USD per card copy", "variant": title, "category": "Trading cards", "categoryId": "mtg-single",
                     "brand":"Wizards of the Coast", "mpn":card["id"], "bundleKey":f"mtg-{scope['language']}-{scope['finish']}",
                     "status": "sourced", "priceRole": ROLE, "saleState": "completed", "saleMarketType": "consumer-resale",
                     "priceBasis": "item-only",
                     "recordLocator": f"{edition}, {language}, {finish}, {condition} · recent_sales · {sold_at.isoformat()} · {cents} USD cents",
                     "recordUrl": url, "source": url, "sourceName": PUBLISHER, "methodologyUrl": DOCS, "checkedAt": stamp,
                     "observationDate": observed, "soldAt":sold_at.isoformat(), "observationDateBasis": "Publisher's reported sale time in UTC",
                     "publisherDataAsOf": snapshot.isoformat(), "evidenceMode": "publisher-api", "displayOnly": True, "useForCost": False,
                     "conditions": ("Published price for one copy. The public row gives a UTC sale date and omits buyer country, "
                                    "shipping, taxes, fees and any later returns." + printing + assumed)})
    return rows


def lookup_mana_pool_sales(subject, direction, *, as_of=None):
    result = {"rows": [], "attempts": []}
    scope = subject_scope(subject, direction)
    stamp = as_of or now()
    clock = boundary(stamp)
    if not scope or not clock or os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
        return result

    def checked(source, url, status, reason):
        result["attempts"].append({"sourceName": source, "url": url, "checkedAt": stamp, "status": status, "reason": reason})

    deadline = time.monotonic() + 7
    identity_url = (f"{SCRYFALL}/cards/{scope['set_code']}/{scope['number']}" if scope["set_code"] else
                    SCRYFALL + "/cards/named?" + urlencode({"exact": scope["name"]}))
    try:
        card = open_record(identity_url, SCRYFALL, deadline)
        if not identity_matches(card, scope):
            raise SourceError("Scryfall did not confirm this exact card and printing.")
    except READ_ERRORS as exc:
        if scope["explicit"] or isinstance(exc, SourceHTTPError) and exc.status != 404:
            checked("Scryfall", identity_url, "unavailable", str(exc) if isinstance(exc, SourceError) else "The catalog lookup was interrupted.")
        return result

    checked("Scryfall", identity_url, "confirmed", "Matched the card name and identified the printing.")
    if "finish" not in scope["selected"] and isinstance((finishes := card.get("finishes")), list):
        names = {"nonfoil": "NF", "foil": "FO", "etched": "ET"}
        scope["finish"] = next((code for name, code in names.items() if name in finishes), scope["finish"])
    url = API + "?" + urlencode({"scryfall_ids": card["id"], "languages": scope["language"]})
    try:
        result["rows"] = sale_figures(open_record(url, MANA_POOL, deadline), card, scope, url, stamp, clock)
    except READ_ERRORS as exc:
        checked(PUBLISHER, url, "unavailable", str(exc) if isinstance(exc, SourceError) else "The transaction lookup was interrupted.")
    else:
        reason = ("Found dated one-copy transactions for this exact card variant." if result["rows"] else
                  "The response contained no dated one-copy sales in the last 30 days for this printing, condition, finish and language.")
        checked(PUBLISHER, url, "confirmed" if result["rows"] else "opened", reason)
    return result

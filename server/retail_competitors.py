"""Read the separate US eBay sample from an on-demand OneFindMe response.

The published contract (https://onefindme.com/openapi.json) describes new
fixed-price listings. Its shipping scope is a country, never a ZIP, and it
does not report completed sales. No extra request, redirect or crawl here.
"""
from datetime import timedelta
from decimal import Decimal
from html import unescape
import re
from urllib.parse import parse_qs, urlsplit

from affiliate_price_search import RESTRICTED_PRICE
from ebay_listings import capture_url, instant
from evidence_prices import MODEL_CODE, catalog_phrase
from sources import now


_FAMILY = re.compile(r"([a-z]{1,10}-?\d{2,10})(?:[a-z](?:-[a-z0-9-]+)?|-[a-z0-9-]+)", re.I)
_NON_OFFER = re.compile(
    r"\b(?:pre[- ]?orders?|used|renewed|damaged|empty (?:box|case)|box only|no (?:item|product)|"
    r"parts? (?:only|or repair)|for repair|auction|choose (?:a|your)|pick (?:a|your)|"
    r"assorted sizes|various sizes|you (?:choose|pick)|deposit|down payment|starting at)\b", re.I)
_MODEL_PARTS = re.compile(
    r"\b(?:spare|replacement|compatible|only|insert(?:ion)?|nuts?|adapters?|chargers?|"
    r"toolboxes?|toolbox|tips?|bits?|cartridges?|cables?|batter(?:y|ies)|stands?|skins?|"
    r"accessories|parts?|screens?|heads?|shells?|manuals?|filters?|lids?|remote controls?)\b", re.I)
_REFERRAL_KEYS = {"mkevt", "mkcid", "mkrid", "campid", "customid", "toolid", "amdata",
                  "_skw", "hash", "var", "siteid", "mkgroupid", "itemid"}
_PICTURE = re.compile(r"https://i\.ebayimg\.com/images/g/[\w~-]+/s-l\d{2,4}\.(?:jpg|png|webp)", re.ASCII)


def _usd(value):
    return type(value) in (int, float) and 0 <= value <= 10_000_000 and round(value, 2) == value


def _family_term(term):
    """Only loosen a model suffix when a separate brand/product word remains."""
    found = list(MODEL_CODE.finditer(term))
    if len(found) != 1 or not (code := _FAMILY.fullmatch(found[0][0])):
        return ""
    # Keep the user's remaining constraints such as US plug, color and pack.
    if not re.search(r"[a-z]{2,}", term[:found[0].start()], re.I):
        return ""
    broad = term[:found[0].start()] + code[1] + term[found[0].end():]
    return re.sub(r"\s+(?:kit|bundle|set)$", "", broad, flags=re.I)


def _model_matches(term, title):
    """Require the full suffix on the item, with no sibling or accessory."""
    # eBay can put an accessory before the model or between the brand and
    # series, e.g. "Press storage stand Original". Allow an explicitly
    # requested part and included extras after the main product name.
    main = re.split(r"\s+(?:with|includes?|including|\+)\s+", title, maxsplit=1, flags=re.I)[0]
    if _MODEL_PARTS.search(main) and not _MODEL_PARTS.search(term):
        return False
    for code in MODEL_CODE.findall(term):
        suffix = _FAMILY.fullmatch(code)
        family = suffix[1] if suffix else code
        sequence = re.escape(family).replace(r"\-", r"[- ]?")
        options = re.findall(r"(?<![\w-])" + sequence + r"[a-z0-9-]*(?!\w)", title, re.I)
        compact = lambda value: re.sub(r"[- ]", "", value.casefold())
        if not options or {compact(value) for value in options} != {compact(code)}:
            return False
    return True


def _item(row):
    """Preserve eBay variation IDs. Never forward arbitrary search parameters."""
    link = row.get("url")
    if not isinstance(link, str) or len(link) > 2300 or not link.isascii() or not link.isprintable():
        return None
    if not re.fullmatch(r"https://(?:www\.)?ebay\.com/itm/(?:[\w.-]+/)?[1-9][0-9]{8,14}/?(?:\?[^#\\\s]*)?", link):
        return None
    target = capture_url(link)
    if not target or (row.get("item_id") and str(row["item_id"]) != target[0]):
        return None
    try:
        params = parse_qs(urlsplit(link).query, max_num_fields=16, keep_blank_values=True)
    except ValueError:
        return None
    if "itemid" in params and params["itemid"] != [target[0]]:
        return None
    result = {"listingId":target[0], "url":target[1]}
    if (set(params) <= _REFERRAL_KEYS and re.fullmatch(r"[0-9]{5,15}", params.get("campid", [""])[0])
            and all(len(v)==1 and v[0].isprintable() and not re.search(r"(?i)https?:|[<>@\\]", v[0])
                    for v in params.values())):
        result["referralUrl"] = link
    return result


def _rows(term, payload, checked_at, *, family):
    from product_prices import listings

    if (not isinstance(term, str) or not catalog_phrase(term)
            or not isinstance(payload, dict) or payload.get("country") != "US"
            or payload.get("currency") != "USD" or payload.get("query") != term
            or not isinstance(payload.get("ebay_results"), list) or len(payload["ebay_results"]) > 20):
        return []
    query = _family_term(term) if family else term
    checked = instant(checked_at) if isinstance(checked_at, str) else None
    if not query or not checked or not timedelta() <= instant(now()) - checked < timedelta(hours=1):
        return []
    records = {}
    for row in payload["ebay_results"]:
        if not isinstance(row, dict) or row.get("currency") != "USD" or not (item := _item(row)):
            continue
        price = row.get("price")
        if (not _usd(price) or not price or row.get("available") is False or row.get("condition", "new") != "new"
                or row.get("buying_option", "FIXED_PRICE") != "FIXED_PRICE"):
            continue
        label = row.get("title")
        if not isinstance(label, str) or not 2 <= len(label) <= 300 or not label.isprintable():
            continue
        title = " ".join(unescape(label).split())
        if (not title.isprintable() or re.search(r"[<>@]|https?:|www\.|\ufffd", title, re.I)
                or RESTRICTED_PRICE.search(title) or _NON_OFFER.search(title)):
            continue
        # A search filter is not a condition report for an individual ad.
        if row.get("condition") == "new":
            item["condition"] = "new"
        item.update(title=title, price=price, currency="USD", sourceMethod="OneFindMe",
                    priceBasis="asking", checkedAt=checked_at, expiresAt=(checked + timedelta(hours=1)).isoformat(),
                    recordLocator="OneFindMe · eBay US listing " + item["listingId"])
        if isinstance(row.get("image"), str) and _PICTURE.fullmatch(row["image"]):
            item["image"] = row["image"]
        if isinstance(row.get("ships_from"), str) and re.fullmatch(r"[A-Z]{2}", row["ships_from"]):
            item["shipsFrom"] = row["ships_from"]
        if isinstance(row.get("delivery_days"), str) and re.fullmatch(r"[1-9]\d{0,2}(?:-[1-9]\d{0,2})?", row["delivery_days"]):
            item["deliveryDays"] = row["delivery_days"]
        if _usd(freight := row.get("shipping_cost")):
            item["shippingUS"] = freight
            item["priceWithUSShipping"] = float(Decimal(str(price)) + Decimal(str(freight)))
        # Different tracking links do not establish separate offers. Drop
        # conflicting prices or variation selections instead of picking one.
        key = item["listingId"]
        previous = records.setdefault(key, item)
        if previous and any(item.get(k) != previous.get(k) for k in
                            ("title", "url", "price", "shippingUS", "shipsFrom")):
            records[key] = None
    candidates = {r["url"]:r for r in records.values() if r and _model_matches(query, r["title"])}
    matched = listings(query, candidates.values(), checked_at)
    for entry in matched:
        original = candidates[entry["url"]]
        entry.update({k:original[k] for k in ("listingId", "referralUrl", "currency", "shipsFrom",
                                            "shippingUS", "priceWithUSShipping", "deliveryDays") if k in original})
        if family:
            entry.update(matchScope="family", comparisonOnly=True)
    return matched


def ebay_rows(term, payload, checked_at):
    """US asking prices suitable for the existing competitor listings table."""
    return _rows(term, payload, checked_at, family=False)


def ebay_family_rows(term, payload, checked_at):
    """Optional context only. These rows must never enter pricing or profit calculations."""
    return _rows(term, payload, checked_at, family=True)

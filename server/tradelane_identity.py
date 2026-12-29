"""Keep related merchandise and unrelated editions out of product comparisons."""
import re

from pango_sales import isbn13, key


# Words describing the item being offered, not accessories included with it.
MERCH = re.compile(r"\b(?:enamel pin|lapel pin|bookmark|book sleeve|dust jacket|key[ -]?chain|keyring|"
                  r"book[ -]?nook|necklace|locket|bookend|reading journal|"
                  r"sticker|decal|poster|wall print|t[ -]?shirt|sweatshirt|replacement part|replacement lid|"
                  r"screen protector|carrying case|protective case|phone case|storage case|tip only|stand only)s?\b", re.I)
BOOK_COUNT = r"(?:[2-9]|[1-9]\d|two|three|four|five|six|seven|eight|nine|ten)"
BOOK_BUNDLE = re.compile(rf"\b(?:box(?:ed)?[ -]set|(?:books?|novels?|volumes?)\s+(?:set|bundle|collection)|"
                         rf"{BOOK_COUNT}[ -]?(?:books|novels|volumes?)(?:\s+set)?|"
                         rf"(?:set|bundle|lot|collection)\s+of\s+{BOOK_COUNT}\s+(?:books|novels|volumes?))\b", re.I)
BOOK_SERIES = re.compile(r"\b(?:series|trilogy|duology|tetralogy|saga)\b", re.I)
SINGLE_VOLUME = re.compile(r"\b(?:book|volume|vol\.?)\s*[# ]?(?:\d+|one|two|three|four|first|second|third)\s+"
                           r"(?:of|in|from)\b", re.I)
LIST_END = re.compile(r"\b\w[^,]*,\s*\w.*(?:\band\b|[&+])\s*\w", re.I)


def merchandise_type(value):
    primary = re.split(r"\b(?:comes with|complete with|including|includes|with)\b", str(value or ""), maxsplit=1, flags=re.I)[0]
    return {key(m[0]).rstrip("s") for m in MERCH.finditer(primary)}


def requests_book_bundle(name):
    return bool(BOOK_BUNDLE.search(name) or BOOK_SERIES.search(name) and not SINGLE_VOLUME.search(name)
                or re.search(r"\b(?:bundle|boxed set|box set)\b", name, re.I))


def book_bundle_mismatch(name, variant):
    if requests_book_bundle(name):
        return False
    if BOOK_BUNDLE.search(variant):
        return True
    # Series branding alone often appears on a standalone volume. A series
    # label and a list of additional titles describe the multi-book product.
    series = BOOK_SERIES.search(variant)
    if not series or SINGLE_VOLUME.search(variant) or not LIST_END.search(variant):
        return False
    first_title = variant[series.end():].split(",",1)[0]
    title_before_series = variant.split(",",1)[0]
    return key(name) in (key(first_title), key(title_before_series))


def different_item(name, variant):
    return bool(merchandise_type(variant) - merchandise_type(name) or book_bundle_mismatch(name, variant))


def filter_product_matches(dossier, name):
    records = [*dossier.get("observations", []), *dossier.get("facts", [])]
    book_codes = {r["isbn"] for r in records if r.get("marketplace") == "pangobooks-us" and
                  r.get("standardCopyConfirmed") and isbn13(r.get("isbn"))}

    def mismatch(row):
        variant = row.get("variant") or row.get("productTitle")
        if not variant:
            return False
        role = row.get("priceRole", "")
        if different_item(name, variant):
            return True
        # Once the publisher has identified a physical book, title words alone
        # cannot turn merchandise or a different publisher's edition into that copy.
        if book_codes and not requests_book_bundle(name) and (role.startswith(("merchant-", "china-seller-", "alternate-domestic-", "shop-catalog-")) or row.get("crossBorderOffer")):
            return (row.get("isbn") or row.get("gtin")) not in book_codes
        return False

    rejected = [r for r in records if mismatch(r)]
    if not rejected:
        return
    seen = set()
    for row in rejected:
        locator = (row.get("variant") or row.get("productTitle"), row.get("recordUrl"))
        if locator not in seen:
            dossier.setdefault("attempts", []).append({"sourceName": row.get("sourceName", "Merchant"), "url": locator[1],
                "status": "different product or edition", "checkedAt": row.get("checkedAt"),
                "reason": f"Excluded {locator[0]}. The item type or edition differs from the requested product."})
            seen.add(locator)
    for field in ("observations", "facts"):
        dossier[field] = [row for row in dossier[field] if not mismatch(row)]
    if dossier.get("summary"):
        variants = {variant.casefold() for variant, _ in seen if variant}
        dossier["summary"] = [line for line in dossier["summary"]
                              if not any(variant in str(line).casefold() for variant in variants)]


def possible_book_title(name):
    # Reserve a bounded title lookup before concurrent merchant work for short
    # natural-language names. Existing category routes handle structured model numbers.
    return (2 <= len(name.split()) <= 8 and re.fullmatch(r"[A-Za-z][A-Za-z '’:,.-]{2,95}", name) is not None and
            not merchandise_type(name) and not requests_book_bundle(name))

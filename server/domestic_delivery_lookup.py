"""Match one retail package across sellers and refresh its delivered price in Portland."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, wait
import json
import re
import time
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from checkout_merchants import fetch_record
from catalog_scope import option_conflict, storefront_product_path, storefront_variant, uncertain_new_condition
from delivery_scope import allows_portland
from domestic_checkout_records import oregon_tax_rule, verified_quote_rows
from domestic_ucp import quote_discovered_variant
from open_prices import sku_key
from shop_catalog import GUIDE, discover_sellers
from site_crawl import Robots
from sources import SourceError, SourceHTTPError, clipped, discover, now


TEXT = re.compile(r"[^\W_]+", re.UNICODE)
UNIT = re.compile(r"(?<=\d)(?=(?:fl|oz|ml|mm|g|kg|cm|in)\b)", re.I)
PACK = re.compile(r"\b(?:(?:pack|set|box|quantity)\s+of\s+([1-9]\d{0,2})|([1-9]\d{0,2})\s*(?:pack|pk|count|ct|pcs))\b", re.I)
EXTRA_CONDITION = re.compile(r"\b(?:secondhand|refurbished|reconditioned|open[ -]box|like new|pre[ -]owned|sample size|bundle|lot of|replacement)\b", re.I)
ALTERNATE_EDITION = re.compile(r"\b(?:rope|shorty|limited edition)\b", re.I)
SIZE = re.compile(r"\b(?:xxs|xs|small|medium|large|xl|xxl|2xl|3xl|extra large)\b")
COLOR = re.compile(r"\b(?:black|white|blue|red|pink|green|purple|yellow|orange|charcoal|grey|gray|brown|silver|gold|cream|navy|clear)\b")
MAX_PUBLISHERS = 12
MAX_QUOTES = 8


def normalized(value):
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = re.sub(r"['’]s\b", "s", UNIT.sub(" ", value))
    value = re.sub(r"\b(?:ounces?)\b", "oz", value)
    value = re.sub(r"\b(?:inch(?:es)?)\b", "in", value)
    value = re.sub(r'(?<=\d)"', " in", value)
    value = re.sub(r"\b(\d{2})[ -](\d{2})[ -](\d{3})\b", r"\1\2\3", value)
    return " ".join(TEXT.findall(value))


def name_words(value):
    # Package counts are checked separately. Keep sizes, colors, and model codes.
    words = set(PACK.sub(r"\1\2", normalized(value)).split())
    return {word.removesuffix("s") if len(word) > 4 and not word.endswith("ss") else word
            for word in words - {"the", "of", "for", "and", "by", "fl", "new"}}


def variant_label(*values):
    parts, words = [], set()
    for value in values:
        if value and normalized(value) not in {"default title", "regular", "one size"} and name_words(value) - words:
            parts.append(value)
            words.update(name_words(value))
    return clipped(" · ".join(parts), 220)


def package_count(title):
    counts = {int(a or b) for a, b in PACK.findall(normalized(title))}
    return next(iter(counts)) if len(counts) == 1 else 1 if not counts else None


def supported_name(subject, direction, quantity, order_text):
    from evidence_prices import catalog_phrase, subject_name
    from domestic_checkout_records import checkout_product

    name = subject_name(subject).strip()
    if (direction != "CN_US" or quantity != 1 or checkout_product(subject) or
            not allows_portland(order_text) or
            isinstance(subject, dict) and subject.get("kind") in {"photo category", "user-supplied listing link"}):
        return ""
    if sku_key(name) or (catalog_phrase(name, max_chars=125, max_words=16) and len(name_words(name)) >= 2):
        return name
    return ""


def shortlist(leads, name):
    requested = name_words(name)
    barcode = sku_key(name)
    scored = []
    for order, lead in enumerate(leads):
        title = variant_label(lead["title"], *lead["optionLabels"])
        if (EXTRA_CONDITION.search(title) or package_count(title) is None
                or option_conflict(name, title, " ".join(lead["optionLabels"]))):
            continue
        covered = len(requested & name_words(title))
        if barcode or covered >= max(2, len(requested) - 2):
            scored.append((-covered, lead.get("catalogPriceCents", float("inf")), order, lead))
    by_seller = defaultdict(list)
    for _, _, _, lead in sorted(scored, key=lambda value: value[:3]):
        choices = by_seller[lead["merchantDomain"]]
        if not any(old["variantId"] == lead["variantId"] for old in choices):
            choices.append(lead)
    # Prefer a different seller before revisiting variants at the same seller.
    return ([leads[0] for leads in by_seller.values()] +
            [leads[1] for leads in by_seller.values() if len(leads) > 1])[:MAX_PUBLISHERS]


def catalog_variant(document, lead, name):
    if not isinstance(document, dict) or not isinstance(document.get("variants"), list):
        return None
    variants = [row for row in document["variants"][:100] if isinstance(row, dict) and type(row.get("id")) is int
                and (not lead.get("variantId") or str(row["id"]) == lead["variantId"])]
    matched = [candidate for row in variants if (candidate := exact_variant(document, row, lead, name))]
    return matched[0] if len(matched) == 1 else None


def exact_variant(document, variant, lead, name):
    quantity = variant.get("quantity_rule") or {}
    if (variant.get("available") is not True or variant.get("requires_shipping") is not True or
            variant.get("requires_selling_plan") is True or not isinstance(quantity, dict) or quantity.get("min", 1) != 1):
        return None
    brand, sku = (clipped(value, 80) if isinstance(value, str) else "" for value in (document.get("vendor"), variant.get("sku")))
    barcode = sku_key(str(variant.get("barcode") or ""))
    title = variant_label(document.get("title"), variant.get("public_title") or variant.get("title"))
    if brand and not name_words(brand) <= (name_words(title) | name_words(name)):
        brand = ""
    label = title if name_words(brand) <= name_words(title) else variant_label(brand, title)
    if (option_conflict(name,label,variant.get("public_title") or variant.get("title"))
            or uncertain_new_condition(label,lead.get("seller"),document.get("description"))):
        return None
    if not title or EXTRA_CONDITION.search(title) or EXTRA_CONDITION.search(lead["title"]):
        return None
    wanted_barcode = sku_key(name)
    if wanted_barcode:
        if barcode != wanted_barcode:
            return None
    elif not name_words(name) <= name_words(f"{label} {sku}"):
        return None
    else:
        from product_prices import ACCESSORIES, main_object_matches, words

        wanted = words(name)
        main_title = re.split(r"\b(?:with|includes?|including)\b", title, maxsplit=1, flags=re.I)[0]
        if (not main_object_matches(name, title, wanted)
                or any(words(term) <= words(main_title) and not words(term) <= wanted for term in ACCESSORIES)):
            return None
    if not wanted_barcode and set(ALTERNATE_EDITION.findall(normalized(title))) - set(ALTERNATE_EDITION.findall(normalized(name))):
        return None
    requested_pack, actual_pack = package_count(name), package_count(title)
    if actual_pack is None or requested_pack is None or PACK.search(normalized(name)) and actual_pack != requested_pack:
        return None
    # A merchant's private SKU is only assessed as a model when the buyer actually
    # named that explicit code and the catalog also publishes a matching brand.
    catalog_model = (sku if brand and re.fullmatch(r"[\w.-]{4,36}", sku) and re.search(r"[A-Za-z]", sku)
                     and re.search(r"\d", sku) and normalized(sku) in normalized(name) and name_words(brand) <= name_words(name) else "")
    if not barcode and not catalog_model:
        return None
    traits = tuple(sorted(set(SIZE.findall(normalized(title))) | set(COLOR.findall(normalized(title)))))
    identifier = ("gtin", barcode) if barcode else ("model", normalized(brand), normalized(catalog_model))
    variant_id = str(variant["id"])
    listing = lead["listing"].partition("?")[0] + f"?variant={variant_id}"
    return {**lead, "variantId": variant_id, "listing": listing,
            "product": {"brand": brand, "variant": label, "mpn": catalog_model, "gtin": barcode},
            "identity": (identifier, actual_pack), "traits": traits, "packCount": actual_pack, "sku": sku}


def read_variant(lead, name, deadline):
    parts = urlsplit(lead["listing"])
    url = urlunsplit(("https", parts.netloc, parts.path.rstrip("/") + ".js", "", ""))
    attempt = {"sourceName": lead["seller"], "url": url, "checkedAt": now()}
    deadline = min(deadline, time.monotonic() + 5)
    try:
        rules = fetch_record(lead["origin"] + "/robots.txt", deadline)
        if rules.strip() and (not re.search(r"^\s*User-agent\s*:", rules, re.I | re.M) or "<html" in rules[:300].lower()):
            raise SourceError("The storefront did not return a recognizable public robots.txt.")
        matched = catalog_variant(json.loads(fetch_record(url, deadline, robots=Robots(rules))), lead, name)
    except (SourceError, ValueError, TypeError) as exc:
        code = exc.status if isinstance(exc, SourceHTTPError) else None
        status = "blocked" if code in {401, 403, 429, 451} else "unavailable"
        return None, {**attempt, "status": status, "reason": clipped(exc, 180),
                      **({"httpStatus": code} if code else {})}
    if matched:
        matched["identityProof"] = {"label": "Exact retail variant", "value": matched["product"]["gtin"] or matched["product"]["mpn"],
                                    "status": "sourced", "sourceName": lead["seller"], "recordUrl": url, "checkedAt": now(),
                                    "recordLocator": f"variants[id={matched['variantId']}] · barcode or published model, stock and options",
                                    "conditions": f"One retail package. {matched['packCount']} item(s) per package where declared in the title."}
    return matched, {**attempt, "status": "confirmed" if matched else "opened-no-match",
                     "reason": "Verified the exact variant in the merchant catalog." if matched else "The listing did not resolve the requested variant and a shared identifier."}


def groups_to_quote(verified):
    grouped = defaultdict(list)
    for candidate in verified:
        group = grouped[candidate["identity"]]
        if not any((old.get("merchantDomain") or old["origin"]) ==
                   (candidate.get("merchantDomain") or candidate["origin"]) for old in group):
            group.append(candidate)
    result = []
    for members in sorted(grouped.values(), key=len, reverse=True):
        # Explicitly conflicting options remain separate even if a merchant reused a UPC.
        traits = {row["traits"] for row in members if row["traits"]}
        if len(traits) > 1:
            scoped = defaultdict(list)
            for row in members:
                scoped[row["traits"]].append(row)
            result.extend(scoped.values())
        else:
            result.append(members)
    return result


def request_quote(candidate, product, tax_rule, deadline):
    settings = {"expected_gtin": product.get("gtin"), "expected_mpn": product.get("mpn"), "deadline": deadline}
    target = candidate["origin"], candidate["listing"], candidate["variantId"]
    if candidate.get("merchantDomain"):
        quote = quote_discovered_variant(*target, merchant_domain=candidate["merchantDomain"], **settings)
    else:
        from domestic_ucp import quote_verified_storefront_variant

        quote = quote_verified_storefront_variant(*target, **settings)
    rows, attempts = verified_quote_rows(product, (candidate["seller"], candidate["listing"], candidate["variantId"]), quote, tax_rule)
    for row in rows:
        row["catalogIdentityEvidence"] = [candidate["identityProof"]]
    if rows:
        rows[-1]["calculationInputs"].append(candidate["identityProof"])
    return rows, attempts


def web_sellers(name):
    from evidence_prices import merchant_url

    rows = []
    for url in discover(f'{name} buy in stock "products" -site:amazon.com -site:ebay.com', "en-US", limit=22):
        if not (listing := merchant_url(url, product_name=name)):
            continue
        parts = urlsplit(listing)
        if parts.port not in (None, 443) or not storefront_product_path(parts.path):
            continue
        selector = storefront_variant(listing)
        if parts.query and not selector:
            continue
        rows.append({"title": "", "optionLabels": [], "origin": f"https://{parts.hostname}", "variantId": selector or "",
                     "listing": urlunsplit(("https", parts.hostname, parts.path.rstrip("/"), f"variant={selector}" if selector else "", "")),
                     "seller": parts.hostname.removeprefix("www.")})
        if len(rows) >= 5:
            break
    return rows


def discover_checkout(name, deadline, *, reject_variant=None):
    attempts, rows = [], []
    source = {"sourceName": "Shop catalog", "url": GUIDE, "checkedAt": now()}
    with ThreadPoolExecutor(max_workers=5) as pool:
        alternative = pool.submit(web_sellers, name)
        tax_check = pool.submit(oregon_tax_rule, now(), min(deadline, time.monotonic() + 4))
        try:
            leads, notes = discover_sellers(name, deadline)
            attempts.append({**source, "status": "discovery-only", "reason": "Searched in-stock sellers offering delivery to the US benchmark."})
            attempts.extend({**source, "status": "unavailable", "reason": note} for note in notes if note)
        except SourceError as exc:
            leads = []
            attempts.append({**source, "status": "unavailable", "reason": clipped(exc, 180)})
        leads = shortlist(leads, name)
        claimed = {lead["listing"].partition("?")[0].replace("://www.", "://") for lead in leads}
        if wait([alternative], timeout=max(0, min(1.1, deadline - time.monotonic())))[0]:
            try:
                leads.extend(lead for lead in alternative.result() if lead["listing"].replace("://www.", "://") not in claimed)
            except (SourceError, ValueError) as exc:
                attempts.append({"sourceName": "Independent seller search", "url": None, "checkedAt": now(), "status": "unavailable", "reason": clipped(exc, 180)})
        verified, unavailable = [], []
        if not leads or time.monotonic() >= deadline:
            return rows, attempts
        results = pool.map(lambda lead: read_variant(lead, name, deadline), leads)
        for lead, (candidate, attempt) in zip(leads, results):
            if candidate and reject_variant and reject_variant(candidate["product"]["variant"]):
                attempts.append({**attempt, "status": "different product or edition",
                                 "reason": "The listing describes a different product, edition or bundle."})
                continue
            attempts.append(attempt)
            if candidate:
                verified.append(candidate)
            elif attempt.get("status") in {"blocked", "unavailable"} and lead.get("catalogPriceCents"):
                unavailable.append(lead)
        if unavailable:
            # A seller can block the VPS while Shop still publishes a dated
            # USD amount. No checkout, shipping, stock or origin is inferred.
            from product_prices import matches
            from shop_import_catalog import _catalog_reference
            seen = set()
            for lead in sorted(unavailable, key=lambda entry: entry["catalogPriceCents"]):
                if lead["origin"] in seen:
                    continue
                label = variant_label(lead["title"], *lead["optionLabels"])
                option = {"url":lead["listing"], "selectedOption":" ".join(lead["optionLabels"])}
                if not matches(name, label, option) or (reject_variant and reject_variant(label)):
                    continue
                if reference := _catalog_reference(lead, name, source["checkedAt"], {}):
                    rows.append(reference)
                    seen.add(lead["origin"])
                    if len(rows) == 3:
                        break
        tax, check = tax_check.result()
        attempts.append(check)
        remaining = MAX_QUOTES
        for group in groups_to_quote(verified):
            # Continue through independent sellers while complete totals are missing.
            product = group[0]["product"]
            exact_sellers = set()
            for offset in range(0, min(len(group), remaining), 3):
                if time.monotonic() + 0.75 >= deadline:
                    return rows, attempts
                batch = group[offset: offset + min(3, remaining)]
                for findings, checks in pool.map(lambda item: request_quote(item, product, tax, deadline), batch):
                    attempts.extend(checks)
                    if findings and findings[-1]["recordUrl"] not in exact_sellers:
                        rows.extend(findings)
                        exact_sellers.add(findings[-1]["recordUrl"])
                remaining -= len(batch)
                if len(exact_sellers) >= 3 or remaining <= 0:
                    break
            if remaining <= 0:
                break
    return rows, attempts

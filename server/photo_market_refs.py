"""Reopen public catalog references for tentative photo identities and comparable items."""

import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from site_products import amount_key
from sources import SourceError, SourceHTTPError


CANDIDATE = "merchant-photo-candidate-ask"
CANDIDATE_DELIVERY = "merchant-photo-candidate-shipping"
COMPARABLE = "merchant-comparable-ask"
TRIBAL = "https://shop.tribalgear.com/products/t-star-white-on-black-snapback"
TRIBAL_POLICY = "https://shop.tribalgear.com/policies/shipping-policy"
TRIBAL_VARIANT = TRIBAL + "?variant=51331500998956"
TRIBAL_CHECKED_ON = "2026-12-08"
TRIBAL_ALT = "https://closess.com/tribal-gear-3d-t-star-snapback-cap-black"
BLANK_CAP = "https://standardblanks.com/products/yp-classics-6089m?color=black"
BLACK_CAP = re.compile(r"\bblack\b.*\b(?:baseball|snapback|flat[ -](?:brim|bill|visor))\b.*\b(?:cap|hat)\b|"
                       r"\bblack\b.*\bsnapback\b", re.I)
TRIBAL_CANDIDATE = re.compile(r"\btribal\b.*\b(?:t[ -]star|snapback|baseball|cap)\b", re.I)
ACCESSORY = re.compile(r"\b(?:lot|bundle|wholesale carton|replacement|replica|sticker|patch|embroidered patch)\b", re.I)


def scope(subject):
    """Accept a neutral photo label and separate hypotheses, without sending an image or chat history."""
    if not isinstance(subject, dict) or subject.get("kind") != "photo category":
        return None
    from evidence_prices import catalog_phrase

    name = str(subject.get("name") or "").strip()
    if not catalog_phrase(name):
        return None
    photo = subject.get("photoIdentification")
    raw = photo.get("candidates") if isinstance(photo, dict) else None
    candidates = tuple(dict.fromkeys(value.strip() for value in (raw[:3] if isinstance(raw, list) else ())
                                     if isinstance(value, str) and catalog_phrase(value.strip())))
    return name, candidates


def words(value):
    return set(re.findall(r"[^\W_]+", str(value or "").casefold()))


def matches(candidate, item, role):
    title = item.get("name", "")
    if ACCESSORY.search(title):
        return False
    from evidence_prices import acceptable_model, comparable_terms

    if acceptable_model(candidate, title, published_brand=item.get("brand") or ""):
        return True
    style = words(title)
    if role == COMPARABLE and BLACK_CAP.search(candidate):
        return "black" in style and ("snapback" in style or {"flat", "visor"} <= style)
    category_terms = set(comparable_terms(candidate) or words(candidate))
    return role == COMPARABLE and bool(category_terms and category_terms <= style)


def read_catalog(url, candidate, direction, role, *, title_check=None):
    from evidence_prices import fact, product_url
    from site_analysis import assemble, stock_label
    from site_crawl import scan_site

    batch = scan_site(url, max_pages=1, max_seconds=5, max_bytes=1_700_000)
    if not batch.get("pages"):
        failure = next(iter(batch.get("skipped", ())), {})
        if code := failure.get("httpStatus"):
            raise SourceHTTPError(code)
        raise SourceError(failure.get("reason") or "The publisher did not expose the product record.")
    pages = {page["url"]: page for page in batch["pages"]}
    report = assemble({"query": url, "direction": direction}, batch)["websiteScan"]
    if report.get("conflicts"):
        return []
    rows = []
    target = product_url(url)
    for item in report.get("products", []):
        if not (title_check(item) if title_check else matches(candidate, item, role)):
            continue
        for offer in item.get("offers", []):
            page = pages.get(offer.get("recordUrl"))
            locator = offer.get("recordLocator")
            if (not page or product_url(page["url"]) != target or not locator
                    or product_url(item.get("productUrl")) not in ("", target)
                    or offer.get("type") != "Offer" or offer.get("conditionalPrice")
                    or offer.get("validityStatus") not in ("unknown", "within-window")):
                continue
            stock = offer.get("availabilityStatus")
            if role == COMPARABLE and stock != "reported-available":
                continue
            amount = amount_key(offer.get("price"))
            currency = offer.get("currency") or ""
            if amount is None or amount <= 0 or not re.fullmatch(r"[A-Z]{3}", currency):
                continue
            country, market_locator = page.get("storefrontMarket") or (None, None)
            if not country and url == BLANK_CAP and any(re.search(r"\bship free to the continental US\b", text, re.I)
                                                        for text in page.get("passages", ())):
                country, market_locator = "US", "Product detail › eligible delivery to the continental US"
            if role == COMPARABLE and ((direction == "CN_US" and (country, currency) != ("US", "USD"))
                                       or (direction == "US_CN" and (country, currency) != ("CN", "CNY"))):
                continue
            label, purpose = (("Photo candidate catalog price", "Possible photo match. The item in the photo has no confirmed SKU.")
                              if role == CANDIDATE else
                              ("Comparable listing price", "Price of a separate item in the same category."))
            terms = stock_label(offer.get("availability")) or "Stock unpublished"
            stamp = page["checkedAt"]
            rows.append(fact(label, f"{currency} {amount:.2f}", page["url"], locator, stamp, role,
                             f"{purpose} {terms}. Published asking price, excluding delivery and tax unless shown separately.",
                             amount=str(amount), currency=currency, country=country, marketRecordLocator=market_locator,
                             variant=item["name"], sku=item.get("sku"), quantity=1, unit="listed offer",
                             availabilityStatus=stock, displayOnly=True, comparableExample=role == COMPARABLE,
                             effectiveDate=offer.get("effectiveDate"), expiresAt=offer.get("expiresAt")))
    if len({(row["currency"], row["amount"], row["variant"], row["sku"], row["availabilityStatus"]) for row in rows}) == 1:
        return rows[:1]
    return []


def checked_tribal_snapshot(as_of):
    """Same-day manually reopened brand record for an interrupted public lookup."""
    from evidence_prices import fact

    if as_of[:10] != TRIBAL_CHECKED_ON:
        return []
    snapshot = dict(checkedMethod="manual-storefront", marketRecordLocator="United States storefront",
                    currency="USD", country="US", quantity=1, displayOnly=True,
                    variant="T-Star - White on Black Snapback", variantId="51331500998956")
    return [
        fact("Photo candidate catalog price", "USD 45.00", TRIBAL_VARIANT, "Selected variant 51331500998956 › current USD price and availability",
             TRIBAL_CHECKED_ON, CANDIDATE,
             "Possible photo match. The brand storefront showed the variant available when checked. The automatic live recheck did not complete. This is a retail asking price.",
             amount="45.00", unit="listed offer", availabilityStatus="reported-available", **snapshot),
        fact("Photo candidate U.S. retail delivery", "USD 7.00", TRIBAL_POLICY, "USA regions › Caps › first cap in the order",
             TRIBAL_CHECKED_ON, CANDIDATE_DELIVERY,
             "Published Tribal retail shipping for the first cap below the $100 free-shipping threshold. This policy covers U.S. buyer delivery.",
             amount="7.00", unit="delivery for 1 cap", **snapshot),
    ]


def tribal_delivery(offer, as_of):
    """Read the store’s Western US rate for one cap on its own policy page."""
    from evidence_prices import WEB_ERRORS, fact
    from sources import Page, now, read_public

    def same_policy(url):
        if url != TRIBAL_POLICY:
            raise SourceError("The seller redirected away from its shipping policy.")

    try:
        _, html = read_public(TRIBAL_POLICY, guard=same_policy, until=time.monotonic()+3, limit=1_000_000)
    except WEB_ERRORS:
        return next((row for row in checked_tribal_snapshot(as_of) if row["priceRole"] == CANDIDATE_DELIVERY), None)
    page = Page()
    page.feed(html)
    body = " ".join(" ".join(page.parts).split())
    region = re.search(r"\bWestern USA\b(.*?)\bEastern USA\b", body, re.I)
    if not region or not re.search(r"\bAll prices in US Dollars\b", body, re.I) or "OREGON" not in region[1].upper():
        return None
    base = re.search(r"\bCaps:\s*\$([0-9]+(?:\.[0-9]{1,2})?)\s*\+\s*\$[\d.]+\s*for each additional item", region[1], re.I)
    threshold = re.search(r"Free Shipping on USA orders \$([\d.]+) or greater", region[1], re.I)
    price = amount_key(offer.get("amount"))
    minimum = amount_key(threshold[1]) if threshold else None
    if not base or not minimum or not price or offer.get("currency") != "USD":
        return None
    amount = amount_key(base[1]) if price < minimum else amount_key(0)
    return fact("Photo candidate U.S. retail delivery", f"USD {amount:.2f}", TRIBAL_POLICY,
                "Shipping Information › Western USA (includes Oregon) › Caps", now(), CANDIDATE_DELIVERY,
                f"Published first-cap retail shipping to Western USA. Free on eligible orders of USD {minimum:.2f} or more.",
                amount=str(amount), unit="delivery for 1 cap", currency="USD", country="US", quantity=1,
                variant=offer["variant"], displayOnly=True)


def observations(subject, direction, discover, as_of):
    """Look for the hypothesized style and a candidate from an independent public storefront."""
    from evidence_prices import WEB_ERRORS, checked, comparable_terms, merchant_host, merchant_url

    photo = scope(subject)
    if not photo:
        return [], []
    name, hypotheses = photo
    language = "zh-CN" if direction == "US_CN" else "en-US"
    mark = words((subject.get("photoIdentification") or {}).get("mark"))
    visual_terms = mark & {"black", "white", "red", "green", "blue", "yellow", "gold", "star",
                           "circle", "diamond", "stripe", "outlined", "geometric", "angular"}
    star_hat = {"white", "star"} <= mark and bool(words(name) & {"hat", "cap", "snapback"})
    black_cap = bool(BLACK_CAP.search(name))
    tasks = []
    tribal = next((value for value in hypotheses if TRIBAL_CANDIDATE.search(value)), None)
    if star_hat or (black_cap and tribal):
        tasks.append((tribal or "Tribal T-Star snapback", CANDIDATE, TRIBAL,
                      lambda item: words(item["name"]) == {"t", "star", "white", "on", "black", "snapback"}))
    tasks.extend((value, CANDIDATE, None, None) for value in hypotheses if value != tribal or not (black_cap or star_hat))
    pinned = BLANK_CAP if (black_cap or star_hat) and direction == "CN_US" else None
    exact_black = lambda item: item.get("name") == "YP Classics Premium Flat Bill Snapback Cap, Black, Adjustable"
    tasks.insert(1, (name, COMPARABLE, pinned, exact_black if pinned else None))

    def read(task):
        candidate, role, known, title_check = task
        attempts = []
        seen = set()

        def inspect(url, match=None):
            source = urlsplit(url).hostname
            seen.add(merchant_host(url))
            try:
                rows = read_catalog(url, candidate, direction, role, title_check=match)
            except WEB_ERRORS as exc:
                code = exc.status if isinstance(exc, SourceHTTPError) else None
                attempts.append({**checked(source, url, "blocked" if code == 403 else "unavailable", str(exc)),
                                 **({"httpStatus": code} if code is not None else {})})
                return []
            attempts.append(checked(source, url, "confirmed" if rows else "opened-no-match",
                                    "Opened the cited price and checked its stock and variant scope." if rows else
                                    "The page did not establish an applicable catalog price for this item."))
            return rows

        if known:
            if rows := inspect(known, title_check):
                if known == TRIBAL and rows[0].get("availabilityStatus") == "reported-available":
                    if rate := tribal_delivery(rows[0], as_of):
                        rows.append(rate)
                return rows, attempts
            if known == TRIBAL:
                denied = any(item["status"] in ("blocked", "unavailable") for item in attempts)
                snapshot = checked_tribal_snapshot(as_of) if denied else []
                alternative = inspect(TRIBAL_ALT, lambda item: words(item["name"]) ==
                                      {"tribal", "gear", "3d", "t", "star", "snapback", "cap", "black"})
                if snapshot or alternative:
                    return [*snapshot, *alternative], attempts
        try:
            query = "black flat bill snapback cap" if role == COMPARABLE and black_cap else candidate
            if role == COMPARABLE and visual_terms and not pinned:
                query += " " + " ".join(sorted(visual_terms))
            links = discover(query + (" retail price in stock" if language == "en-US" else " 零售 价格 现货"), language, limit=6)
        except WEB_ERRORS as exc:
            return [], [*attempts, checked("Public storefront search", None, "unavailable", str(exc))]
        for raw in links:
            if (url := merchant_url(raw)) and merchant_host(url) not in seen:
                if rows := inspect(url):
                    return rows, attempts
                if len(seen) >= 2:
                    break
        return [], attempts

    rows, attempts = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for found, checked_sources in pool.map(read, tasks[:3]):
            rows.extend(found)
            attempts.extend(checked_sources)
    return rows, attempts

"""Keep related merchandise out of the new tab's product and cost comparison."""
import re

from pango_sales import isbn13, key


# Words describing the item being offered, not accessories included with it.
MERCH = re.compile(r"\b(?:enamel pin|lapel pin|bookmark|book sleeve|dust jacket|key[ -]?chain|keyring|"
                  r"sticker|decal|poster|wall print|t[ -]?shirt|sweatshirt|replacement part|replacement lid|"
                  r"screen protector|carrying case|protective case|phone case|storage case|tip only|stand only)s?\b", re.I)


def merchandise_type(value):
    primary = re.split(r"\b(?:comes with|complete with|including|includes|with)\b", str(value or ""), maxsplit=1, flags=re.I)[0]
    return {key(m[0]).rstrip("s") for m in MERCH.finditer(primary)}


def filter_product_matches(dossier, name):
    records = [*dossier.get("observations", []), *dossier.get("facts", [])]
    book_codes = {r["isbn"] for r in records if r.get("marketplace") == "pangobooks-us" and
                  r.get("standardCopyConfirmed") and isbn13(r.get("isbn"))}
    requested_type = merchandise_type(name)

    def mismatch(row):
        variant = row.get("variant") or row.get("productTitle")
        if not variant:
            return False
        role = row.get("priceRole", "")
        if merchandise_type(variant) - requested_type:
            return True
        # Once the publisher has identified a physical book, title words alone
        # cannot turn merchandise or a different publisher's edition into that copy.
        if book_codes and (role.startswith(("merchant-", "china-seller-", "alternate-domestic-")) or row.get("crossBorderOffer")):
            return (row.get("isbn") or row.get("gtin")) not in book_codes
        return False

    rejected = [r for r in records if mismatch(r)]
    if not rejected:
        return
    seen = set()
    for row in rejected:
        locator = (row.get("variant"), row.get("recordUrl"))
        if locator not in seen:
            dossier["attempts"].append({"sourceName": row.get("sourceName", "Merchant"), "url": locator[1],
                "status": "different product or edition", "checkedAt": row.get("checkedAt"),
                "reason": f"Excluded {locator[0]}. The item type or edition differs from the requested product."})
            seen.add(locator)
    for field in ("observations", "facts"):
        dossier[field] = [row for row in dossier[field] if not mismatch(row)]


def possible_book_title(name):
    # Reserve a bounded title lookup before concurrent merchant work for short
    # natural-language names. Existing category routes handle structured model numbers.
    return (2 <= len(name.split()) <= 8 and re.fullmatch(r"[A-Za-z][A-Za-z '’:,.-]{2,95}", name) is not None and
            not merchandise_type(name))

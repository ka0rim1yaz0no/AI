"""Resolve retail product families using the bilingual, versioned taxonomy shipped with the app."""
import re
from functools import lru_cache

from product_grounding import catalog_index, normalized


# Department labels used by shoppers can span several catalog branches.
FAMILIES = {
    "beauty": ("hb-3",), "home": ("hg-1","hg-3","hg-10","hg-11","hg-13","hg-15","fr"),
    "fashion": ("aa","lb"), "food": ("fb-1","fb-2"), "electronics": ("el","co"),
    "sports": ("sg",), "baby": ("bt",), "pets": ("ap-2",), "toys": ("tg-5",),
    "automotive": ("vp-1",), "appliances": ("hg-9","hg-11-7"), "tools": ("ha-15",),
    "stationery": ("os",), "books": ("me-1",), "garden": ("hg-12",),
}
# This word can identify the Vaseline brand on many kinds of cosmetics.
# A brand on the label cannot establish the product's formulation.
AMBIGUOUS_TRADE_NAMES = {"凡士林"}


def family_ids(label):
    if label in FAMILIES:
        return FAMILIES[label]
    entry = catalog_index().get(label)
    return (entry["id"],) if entry else ()


def belongs(product_id, families):
    return any(product_id == family or product_id.startswith(family + "-") for family in families)


def compatible_scope(terms, published_families):
    requested = {family for term in terms for family in family_ids(term)}
    return not requested or not published_families or any(
        belongs(family, published_families) or any(belongs(other,(family,)) for other in published_families)
        for family in requested)


@lru_cache(maxsize=1)
def title_index():
    # Index concrete leaf categories only. Words such as "food" and "pet supplies"
    # printed in a promotional headline cannot identify the item being offered.
    catalog = catalog_index()
    parents = {r["id"].rsplit("-", 1)[0] for r in catalog.values() if "-" in r["id"]}
    words = {word: row["id"] for word, row in catalog.items()
             if row["id"] not in parents and word not in AMBIGUOUS_TRADE_NAMES and 3 <= len(word) <= 64 and (" " in word or not word.isascii())}
    lengths = sorted({len(word) for word in words if re.fullmatch(r"[\u3400-\u9fff]+", word)})
    return words, lengths


@lru_cache(maxsize=1600)
def product_ids(title):
    words, lengths = title_index()
    title = normalized(title)[:600]
    found = set()
    for run in re.findall(r"[\u3400-\u9fff]+", title):
        for n in lengths:
            if n > len(run):
                break
            for start in range(len(run) - n + 1):
                key = words.get(run[start:start+n])
                if key:
                    found.add(key)
    for run in re.findall(r"[a-z0-9]+(?:[ -][a-z0-9]+)*", title):
        tokens = run.split()
        for start in range(len(tokens)):
            for end in range(start+1, min(start+8, len(tokens))+1):
                key = words.get(" ".join(tokens[start:end]))
                if key:
                    found.add(key)
    return frozenset(found)


def title_in_family(title, families):
    return bool(families) and any(belongs(key, families) for key in product_ids(title))


@lru_cache(maxsize=1)
def entries_by_id():
    return {entry["id"]:entry for entry in catalog_index().values()}


def english_item_type(title,families):
    matches=[entries_by_id()[key] for key in product_ids(title) if belongs(key,families)]
    explicit=[r for r in matches if len(r["zh"])>=3 and r["zh"] in title]
    if len(explicit)==1:
        entry=explicit[0]
        return {"label":entry["label"],"matchedText":entry["zh"],"url":entry["zhUrl"]}

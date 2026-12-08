"""Search the five supplied local directories. Results describe permitted research leads."""
import json
import re
from collections import Counter
from functools import lru_cache
from math import log1p
from pathlib import Path

from product_grounding import normalized

ROOT = Path(__file__).parent
STOP = set("a an and as at by for from i in is it me of on or the this to with what how my product products".split())


def document(name):
    return json.loads((ROOT / ("AISSISTLY_" + name + ".json")).read_text(encoding="utf-8-sig"))


def tokens(text):
    return {w.rstrip("s") if w.isascii() and len(w) > 4 else w for w in
            re.findall(r"[a-z0-9]+|[\u3400-\u9fff]{1,}", normalized(text)) if w not in STOP}


@lru_cache(maxsize=1)
def index():
    rows = []
    counts = {}

    def append(identity, title, url, topic, market, access, policy, limitation, role, date):
        rows.append(dict(id=identity, title=title, url=url, topic=topic, market=market, access=access,
                         policy=policy, limitation=limitation, role=role, reviewedOn=date))

    trade = document("Trade_Reference_Sources")
    for r in trade["sources"]:
        append(r["id"], r["name"], r["url"], r["topic"] + ". " + r["use_for"], r["market"], r["access"],
               trade["use_policy"]["free_access"], r["limitation"], "Trade reference", trade["reviewed_on"])
    counts["trade"] = len(trade["sources"])
    market = document("Marketplace_Reference_Directory")
    for r in market["sources"]:
        append(r["id"], r["platform"] + " · " + r["title"], r["url"], r["segment"] + ". " + r["can_support"],
               r["market"], r["access"], market["access_policy"][r["access"]], r["limitations"],
               "Marketplace reference", r["reviewed_on"])
    counts["marketplaces"] = len(market["sources"])
    training = document("Training_Sourcebook")
    for r in training["sources"]:
        append(r["id"], r["name"], r["dataset_url"], r["skill"], "", "Training reference",
               r["rights"], r["limit"], "Training methodology", training["reviewed_on"])
    counts["training"] = len(training["sources"])
    knowledge = document("Analyst_Knowledge")
    for r in knowledge["records"]:
        append(r["id"], r["title"][0], r["url"], " ".join(r["aliases"]) + ". " + r["text"][0],
               "", "Reference", r["locator"], "For terminology and method only.", "Analyst knowledge", knowledge["reviewedOn"])
    counts["knowledge"] = len(knowledge["records"])
    taxonomy = document("Product_Categories")
    categories = {}
    for key, en, zh, line, _ in taxonomy["categories"]:
        entry = (key, en, zh, line)
        for alias in (key, en, zh):
            categories.setdefault(normalized(alias), []).append(entry)
    for synonym in taxonomy.get("wikidata", []):
        for alias in synonym["terms"]:
            categories.setdefault(normalized(alias), categories[synonym["category"]])
    counts["categories"] = len(taxonomy["categories"])
    vectors = [(tokens(r["title"]), tokens(r["topic"]), tokens(r["market"])) for r in rows]
    df = Counter(w for v in vectors for w in set.union(*v))
    return rows, vectors, df, counts, categories, (taxonomy["tag"], taxonomy["checkedAt"])


def source_counts():
    return dict(index()[3])


@lru_cache(maxsize=1)
def source_audit():
    return document("TradeLane_Access")


def select_sources(query, direction="CN_US", limit=15, *, for_research=True):
    rows, vectors, df, _, categories, (tag, category_date) = index()
    words = tokens(query[:2000])
    dest = "us" if direction == "CN_US" else "china"
    def score(i):
        title, topic, markets = vectors[i]
        value = sum(log1p(len(rows) / df[w]) * ((3 if w in title else 0) + (1 if w in topic else 0))
                    for w in words if w in df)
        return value * (1.25 if dest in markets else 1)

    ranked = [(s, i) for i in range(len(rows)) if (s := score(i)) > 0]
    ranked.sort(key=lambda item: -item[0])
    selected = [rows[i] for _, i in ranked]
    # A model number rarely matches a directory title. Always include the directly
    # relevant cost and comparison routes for named items without keyword matches.
    defaults = (["us_sold", "us_hts", "us_additional", "freight_express", "fee_ebay"] if direction == "CN_US"
                else ["cn_asking", "cn_customs", "cn_schedule", "cn_vat", "freight_express"])
    lookup = {r["id"]: r for r in rows}
    if for_research and words & {"duty", "dutie", "tariff", "tax", "vat", "hts", "customs", "custom"}:
        selected[:0] = [lookup[k] for k in (("us_hts", "us_additional", "us_fees") if direction == "CN_US"
                                           else ("cn_customs", "cn_schedule", "cn_vat"))]
    if for_research and words & {"freight", "shipping", "carrier", "postage"}:
        selected[:0] = [lookup[k] for k in ("freight_express","freight_air_sea")]
    if for_research or not words:
        selected.extend(lookup[k] for k in defaults)
    # Bilingual categories and aliases retain their exact version and line in the shipped taxonomy.
    parts = normalized(query[:1500]).split()[:80]
    for length in range(min(8, len(parts)), 0, -1):
        matches = next((categories[key] for start in range(len(parts)-length+1)
                      if (key := " ".join(parts[start:start+length]).strip(".,!?")) in categories), None)
        if matches:
            for key, en, zh, line in matches[:2]:
                selected.insert(0, dict(id=key, title=en+" / "+zh,
                        url=f"https://github.com/Shopify/product-taxonomy/blob/{tag}/dist/en/categories.txt#L{line}",
                        topic="Product taxonomy", market="", access="Local licensed taxonomy", policy="MIT classification",
                        limitation="Does not establish customs classification, prices or sales.", role="Product category",
                        reviewedOn=category_date))
            break
    unique = {}
    for row in selected:
        unique.setdefault(row["url"], row)
    return list(unique.values())[:max(0, min(15, limit))]

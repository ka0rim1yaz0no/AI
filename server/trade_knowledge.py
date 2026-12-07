"""Retrieve reviewed bilingual method notes for explicit terminology questions."""
import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from sources import now

CATALOG = Path(__file__).with_name("AISSISTLY_Analyst_Knowledge.json")
DEFINITION = re.compile(
    r"^(?:(?:please\s+)?(?:what (?:is|are)(?: the meaning of)?|define|explain|compare|"
    r"what(?:'s| is) the difference between|what does)\s+|"
    r"(?:请|帮我)?(?:解释(?:一下)?|比较(?:一下)?|什么是|请问什么是)\s*)"
    r"(.+?)(?:\s+(?:mean|stand for|in simple terms))?$", re.I)
CHINESE_SUFFIX = re.compile(r"^(.+?)\s*(?:是什么意思|指的是什么|有什么区别|有何区别|是什么|的区别)$")
JOIN = re.compile(r"\s+(?:and|versus|vs\.?)\s+|\s*[和与]\s*", re.I)


@lru_cache(maxsize=1)
def catalog():
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    return data["reviewedOn"], {
        alias.casefold(): record for record in data["records"] for alias in record["aliases"]
    }


def knowledge_answer(payload):
    if payload.get("image") or payload.get("marketFocus"):
        return None
    query = payload.get("question") or payload.get("query", "")
    if not isinstance(query, str) or not 3 <= len(query) <= 240 or "\n" in query:
        return None
    normalized = unicodedata.normalize("NFKC", query).casefold().strip().rstrip("。!?？. ")
    matched = DEFINITION.fullmatch(normalized) or CHINESE_SUFFIX.fullmatch(normalized)
    if not matched:
        return None
    reviewed, aliases = catalog()
    terms = JOIN.split(matched[1])
    if len(terms) > 2:
        return None
    selected = {}
    for term in terms:
        record = aliases.get(re.sub(r"^(?:an?|the)\s+", "", term.strip()))
        if record is None:
            # An item, amount, dated observation or unknown term belongs to another handler.
            return None
        selected[record["id"]] = record
    zh = bool(re.search(r"[\u3400-\u9fff]", normalized))
    records = list(selected.values())
    sources = []
    for record in records:
        sources.append({"title": record["publisher"] + " · " + record["title"][zh],
                        "url": record["url"], "recordLocator": record["locator"],
                        "checkedAt": reviewed, "publicationDate": record.get("publishedOn"),
                        "evidenceRole": "guidance"})
    return {"kind": "general", "direction": payload["direction"], "query": query, "checkedAt": now(),
            "title": " / ".join(r["title"][zh] for r in records),
            "answer": "\n\n".join(r["text"][zh] for r in records), "sources": sources,
            "knowledgeRecords": list(selected), "warnings": [], "clarifications": []}

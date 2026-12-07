"""Regenerate the bilingual index from the two files in the same upstream release."""
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.request import Request, urlopen

TAG = "v2026-11"
ROOT = f"https://raw.githubusercontent.com/Shopify/product-taxonomy/{TAG}"


def read(path):
    with urlopen(ROOT+"/"+path, timeout=40) as response:
        return response.read().decode("utf-8-sig")


def categories(language):
    items = {}
    for index, line in enumerate(read(f"dist/{language}/categories.txt").splitlines(), 1):
        match = re.match(r"gid://shopify/TaxonomyCategory/([\w-]+)\s*:\s*(.+)", line)
        if match:
            items[match[1]] = (match[2].split(" > ")[-1], index)
    return items


if __name__ == "__main__":
    en, zh = categories("en"), categories("zh-CN")
    if en.keys()!=zh.keys() or len(en)<1000:
        raise ValueError("The language releases do not have matching category IDs")
    notice = read("LICENSE")
    if "Permission is hereby granted" not in notice:
        raise ValueError("Check the release's license before distributing the index")
    synonyms = []
    for entity, category in [("Q23664","hg-11-3-10"),("Q386215","hg-11-10-5-5")]:
        request = Request(f"https://www.wikidata.org/wiki/Special:EntityData/{entity}.json",
                          headers={"User-Agent":"AISSISTLY-research/1.0 (bilingual taxonomy snapshot)"})
        with urlopen(request,timeout=35) as response:
            item = json.load(response)["entities"][entity]
        languages = ("en","zh","zh-cn","zh-hans","zh-tw","zh-hant")
        terms = sorted({v["value"] for language in languages
                        for v in [item["labels"].get(language,{}), *item["aliases"].get(language,[])] if v.get("value")})
        synonyms.append({"entity":entity, "revision":item["lastrevid"], "category":category, "terms":terms})
    catalog = {"publisher":"Shopify", "tag":TAG, "checkedAt":datetime.now(timezone.utc).date().isoformat(),
               "wikidata":synonyms,"wikidataLicense":"CC0 1.0",
               "license":notice, "columns":["id","en","zh","enLine","zhLine"],
               "categories":[[key,en[key][0],zh[key][0],en[key][1],zh[key][1]] for key in en]}
    path = Path(__file__).resolve().parents[1]/"server"/"AISSISTLY_Product_Categories.json"
    path.write_text(json.dumps(catalog,ensure_ascii=False,separators=(",",":")),encoding="utf-8")
    print(len(en), "matched bilingual categories from", TAG)

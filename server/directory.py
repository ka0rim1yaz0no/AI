"""Use the owner's supplied JSON as the source of truth for research entry points."""
import json
from functools import lru_cache
from pathlib import Path

DIRECTORY_FILE = Path(__file__).with_name("AISSISTLY_Trade_Reference_Sources.json")
TOPIC_IDS = {
    "us-duty": {"us_hts", "us_additional", "us_trade_orders", "us_fees"},
    "cn-duty": {"cn_customs", "cn_schedule", "cn_notices", "cn_vat"},
    "selling-price": {"us_sold", "cn_asking"},
    "demand": {"us_bsr", "us_google", "cn_baidu", "cn_nbs", "trade_us", "trade_un"},
    "supplier": {"cn_enterprise", "cn_customs_firm", "us_entity", "supply_cn", "supply_us"},
    "shipping-fees": {"freight_express", "freight_air_sea", "fx_usd", "fee_amazon", "fee_ebay"},
    "compliance": {"us_export", "us_parties", "us_safety", "us_fda", "cn_standards", "cn_cert"},
    "ip": {"ip_us_mark", "ip_us_patent", "ip_cn", "ip_wipo_tm", "ip_wipo_pat"},
}
REVERSE_MARKETS = {"US export", "US supplier", "China import", "China market", "China retail"}


@lru_cache(maxsize=1)
def raw_directory():
    with DIRECTORY_FILE.open(encoding="utf-8-sig") as stream:
        return json.load(stream)


def directory_entries():
    document = raw_directory()
    entries = []
    for source in document["sources"]:
        scope = source["market"]
        topic = next((name for name, ids in TOPIC_IDS.items() if source["id"] in ids), source["topic"])
        entry = {
            **source,
            "sourceTopic": source["topic"], "sourceMarket": scope,
            "topic": topic, "market": "US" if scope.startswith("US") else "CN" if scope.startswith("China") else "both",
            "route": "both" if scope == "Both" else "US_CN" if scope in REVERSE_MARKETS else "CN_US",
            "checks": [source["use_for"], source["limitation"]],
            "directoryReviewedOn": document["reviewed_on"],
        }
        if source["id"] == "trade_us":
            entry["recordUrl"] = "https://www.census.gov/foreign-trade/balance/c5700.html"
        entries.append(entry)
    return entries

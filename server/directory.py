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

# Keep the supplied JSON intact. These links are additional carrier references.
# Each destination opens a price tool or the carrier's instructions for reaching it.
CARRIER_QUOTES = (
    ("freight_ups", "UPS Calculate Time and Cost", r"\bUPS\b|联合包裹", "both", ("parcel",),
     "https://wwwapps.ups.com/ctc/request?loc=en_US",
     "Public interactive parcel estimate. Log in for applicable account rates.",
     "Compare published parcel services, declared value, residential delivery and surcharge coverage."),
    ("freight_fedex", "FedEx Rates & Transit Times", r"\bfedex\b|联邦快递", "both", ("parcel",),
     "https://www.fedex.com/en-us/online/rating.html",
     "Interactive parcel estimate. Sign-in is needed for account-specific rates and may be required for import quotations.",
     "Use the origin market and compare the same box and service speed. Confirm fuel and other surcharges."),
    ("freight_sf", "SF Express Rates & Transit Time", r"\b(?:SF Express|SF International|S\.F\. Express)\b|顺丰", "CN_US", ("parcel",),
     "https://www.sf-express.com/chn/en/price-query",
     "Interactive mainland China rate and transit tool.",
     "Check chargeable weight, origin and destination coverage. The overseas rate note separates customs, remote-area, residential and special handling charges."),
    ("freight_ems", "China Post EMS rate query", r"\b(?:China Post|EMS)\b|中国邮政|邮政速递", "CN_US", ("parcel",),
     "https://my.ems.com.cn/pcp-web/f/pcp/indexController/toquoteindex",
     "Interactive China-origin rate tool in Chinese.",
     "Check available international services and the parcel limits. The calculator is indicative and acceptance determines the actual charge."),
    ("freight_usps", "USPS Retail Postage Price Calculator", r"\b(?:USPS|U\.S\. Postal Service)\b|美国邮政", "US_CN", ("parcel",),
     "https://postcalc.usps.com/",
     "Public interactive U.S.-origin retail postage estimate.",
     "Confirm the destination service, size and weight limits and extra services. Separate postage from customs or vendor charges."),
    ("freight_dsv", "DSV shipment quote", r"\b(?:DSV|myDSV|Schenker)\b", "both", ("air", "ocean"),
     "https://www.dsv.com/en-us/support/quote-request/spot-quote",
     "Interactive spot quote request. Route and mode availability varies.",
     "Compare matched freight quotes, minimum charges, origin and destination services, transit and validity."),
    ("freight_kn", "Kuehne+Nagel myKN", r"\b(?:myKN|Kuehne\s*[+&]\s*Nagel|Kuehne\s+Nagel)\b", "both", ("air", "ocean"),
     "https://www.kuehne-nagel.com/digital-services/mykn",
     "Carrier instructions link to an account-based quote tool.",
     "Compare air or ocean options for the same cargo, pickup and delivery scope, and itemized extra charges."),
    ("freight_maersk", "Maersk ocean rates", r"\bMaersk\b|马士基", "both", ("ocean",),
     "https://www.maersk.com/support/faqs/how-to-lookup-rates",
     "Published instructions for the signed-in route, date and rate lookup.",
     "Match equipment and dates. Separate ocean freight from origin and destination charges and check rate validity."),
    ("freight_msc", "MSC Instant Quote", r"\b(?:MSC|myMSC)\b|地中海航运", "both", ("ocean",),
     "https://www.msc.com/en/lp/blog/technology/instant-shipping-quotes-impact",
     "Carrier instructions for the signed-in myMSC Instant Quote tool.",
     "Match port pair and equipment. Record the quote ID, validity, free time and excluded charges."),
    ("freight_cma", "CMA CGM SpotOn", r"\b(?:CMA\s+CGM|SpotOn)\b|达飞", "both", ("ocean",),
     "https://www.cma-cgm.com/my-cma-cgm/prices/instant-quote-SpotOn",
     "Carrier instructions link to the signed-in SpotOn quote tool.",
     "Check the sailing, container, local charges, quote validity and any spot booking terms."),
    ("freight_hapag", "Hapag-Lloyd Quick Quotes", r"\bHapag[ -]Lloyd\b|赫伯罗特", "both", ("ocean",),
     "https://www.hapag-lloyd.com/en/online-business/quotation/quick-quotes.html",
     "Carrier instructions link to the Online Business Suite. Registration and sign-in required.",
     "Match origin, destination, commodity, container and quote validity. Review surcharges and services included."),
    ("freight_cosco", "COSCO SHIPPING Lines Rate Quotation", r"\b(?:COSCO|SynConHub)\b|中远海运", "both", ("ocean",),
     "https://elines.coscoshipping.com/ebusiness/",
     "Carrier eBusiness portal with Rate Quotation and a signed-in workflow.",
     "Keep the exact quote, lane, equipment, sailing dates, applicability and excluded charges."),
    ("freight_oocl", "OOCL FreightSmart", r"\b(?:OOCL|FreightSmart)\b|东方海外", "both", ("ocean",),
     "https://freightsmart.oocl.com/en/help-centre/get-a-quote-in-freightsmart/",
     "Carrier instructions for the signed-in FreightSmart quote tool.",
     "Compare E-Spot or E-Quote for the same terms. Review free time, surcharges and conditional charges."),
)


def carrier_quote_entries():
    return [{"id": key, "name": name, "topic": "shipping-fees", "route": route, "modes": modes, "aliases": aliases,
             "url": url, "access": access, "checks": [condition]}
            for key, name, aliases, route, modes, url, access, condition in CARRIER_QUOTES]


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

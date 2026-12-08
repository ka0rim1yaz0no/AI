"""Reviewed exact-model auction and delivered-offer evidence for equipment."""
import re

from delivery_scope import allows_portland
from delivered_offers import DELIVERED
from reviewed_offer_records import REVIEW_PERIOD, speedpak_offer
from site_products import boundary


TEKTRONIX_CHECK = "2026-12-08T17:19:15+00:00"
TEKTRONIX_MODEL = "Tektronix TDS2014B Digital Oscilloscope"
TEKTRONIX_NAMES = {"tektronix tds2014b", "tektronix tds2014b oscilloscope", "tektronix tds2014b digital oscilloscope",
                  "used tektronix tds2014b", "used tektronix tds2014b oscilloscope", "used tektronix tds2014b digital oscilloscope"}
GOVDEALS_LOT = "https://www.govdeals.com/en/asset/736/6259"
TEKTRONIX_CATALOG = "https://www.atecorp.com/products/tektronix/tds2014b"
TEKTRONIX_DATA = "https://www.testequipmenthq.com/datasheets/TEKTRONIX-TDS2014B-Datasheet.pdf#page=5"
PARCEL_REFERENCE = "https://www.radwell.de/en-DE/Buy/TEKTRONIX/TEKTRONIX/TDS2014B"


def reviewed_tool_records(subject, direction, *, as_of, order_text=""):
    result = {"rows": [], "attempts": []}
    product = subject if isinstance(subject, dict) else {"name":subject}
    name = " ".join(re.findall(r"[^\W_]+", str(product.get("name") or "").casefold()))
    checked, clock = boundary(TEKTRONIX_CHECK), boundary(as_of)
    if (direction != "CN_US" or name not in TEKTRONIX_NAMES or not clock or clock < checked
            or product.get("kind") in {"photo category", "photo candidate"}
            or str(product.get("condition") or "used").casefold() != "used"
            or product.get("packQuantity") not in (None, 1, "1")):
        return result
    sold = boundary("2026-12-04")
    if (clock.date() - sold.date()).days >= 90:
        return result
    auction = {"label":"GovDeals · single oscilloscope hammer price", "priceRole":"auction-archive-hammer",
               "value":"USD 140.00", "amount":"140.00", "currency":"USD", "unit":"USD per auctioned unit",
               "status":"sourced", "sourceName":"GovDeals", "market":"GovDeals · U.S. government surplus",
               "recordUrl":GOVDEALS_LOT, "recordLocator":"Asset 736/6259 · closed sale · Sold Amount · item description",
               "checkedAt":TEKTRONIX_CHECK, "observationDate":"2026-12-04", "country":"US", "quantity":1,
               "packQuantity":1, "variant":TEKTRONIX_MODEL, "brand":"Tektronix", "mpn":"TDS2014B",
               "condition":"used", "singleAuctionUnitConfirmed":True,
               "evidenceMode":"manually-reviewed-marketplace-record", "displayOnly":True, "useForCost":False,
               "conditions":("One used unit that powered on. Other operating conditions and included probes were unpublished. "
                             "The auction used buyer-arranged pickup. Buyer premium, tax and delivery are outside the hammer price.")}
    result["rows"].append(auction)
    result["attempts"].append({"sourceName":"GovDeals", "url":GOVDEALS_LOT, "checkedAt":TEKTRONIX_CHECK,
                               "status":"confirmed", "reason":"Opened the official closed lot and verified its sold amount and exact model."})
    if clock >= checked + REVIEW_PERIOD:
        return result
    offer = speedpak_offer("358156473850", "579.00", "0.00", TEKTRONIX_MODEL, "Tektronix", "TDS2014B",
                           "Guangdong, China", "good-instruments", (), catalog=TEKTRONIX_CATALOG,
                           checked_at=TEKTRONIX_CHECK, condition="used")
    if not allows_portland(order_text):
        offer_price = offer["rows"][0]
        offer_price.pop("postalCode", None)
        offer_price.pop("destinationRegion", None)
        result["rows"].append(offer_price)
        return result
    for row in offer["rows"]:
        if row["priceRole"] == DELIVERED:
            row.update(postageScenarioWeightLb="15", postageScenarioEvidence=[
                {"label":"Manufacturer's shipping carton dimensions", "value":"18.75 × 10.5 × 9 in", "unit":"inches",
                 "status":"sourced", "recordUrl":TEKTRONIX_DATA, "recordLocator":"Physical Characteristics · Instrument Shipping Package Dimensions",
                 "sourceName":"Tektronix datasheet", "checkedAt":TEKTRONIX_CHECK},
                {"label":"Independent equipment listing weight", "value":"6.80 kg", "unit":"kg", "status":"sourced",
                 "sourceName":"Radwell", "recordUrl":PARCEL_REFERENCE, "recordLocator":"TDS2014B · Weight",
                 "checkedAt":TEKTRONIX_CHECK,
                 "conditions":"One 15 lb billable parcel is a rate scenario. The selected seller’s actual outgoing package is unpublished."},
            ])
        result["rows"].append(row)
    result["attempts"].append({"sourceName":offer["sourceName"], "url":offer["recordUrl"], "checkedAt":TEKTRONIX_CHECK,
                               "status":"confirmed", "reason":"Checked one used TDS2014B, its delivery and the included import charges to ZIP 97201."})
    return result

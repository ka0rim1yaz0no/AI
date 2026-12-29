"""Reuse dated, individually reviewed U.S. completed-sale records by exact identity.

This adapter performs no requests to marketplace listings. A reported sold
item price is transaction evidence. Buyer tax, checkout postage, seller fees,
and any later refund require their own records.
"""
import re
from copy import deepcopy
from decimal import Decimal
from urllib.parse import urlsplit

from product_variants import same_variant_details
from site_products import boundary
from sources import now


PUBLISHER = "eBay"
MARKETPLACE = "ebay-us"
METHOD = "manually-reviewed-marketplace-record"
ROLE = "marketplace-completed-sale"
COMPARISON = "marketplace-comparable-sale"
COMPARABLE_BADGE = "marketplace-comparable-listing-sold"
SALE_WINDOW_DAYS = 90
CHECKED_AT = "2026-12-08T15:59:14+00:00"
MOTOR_CHECKED_AT = "2026-12-08T16:04:29+00:00"
RIGOL_CHECKED_AT = "2026-12-08T17:19:58+00:00"
SAMBA_CHECKED_AT = "2026-12-08T20:03:21+00:00"
RELATED_OFFER_CHECKS = {
    "206094248361": {"sourceName": "eBay · Sports604", "url": "https://www.ebay.com/itm/336805551962",
                     "status": "opened-no-match", "checkedAt": "2026-12-08T20:06:14+00:00",
                     "reason": "The seller ended the Shenzhen listing on Sep 27, 2026. The current page shows the item is no longer available."},
}
# This is the time the researcher viewed the public snapshot, not the date the
# platform recorded or updated its cumulative listing badge.
VIEWED_LISTING_BADGES = {"406322391866": (8, "2026-12-10T17:01:00+00:00")}
POLICY = "https://www.ebay.com/help/selling/selling-tools/terapeak-research-and-SEO?id=4853"


def sale(item, observed, amount, variant, brand, mpn, seller_location, category, aliases, *,
         identity_url=None, gtin=None, category_id=None, context="", context_url=None,
         packaged_weight_lb=None, package_record=None, checked_at=CHECKED_AT, condition="new"):
    url = "https://www.ebay.com/itm/" + item
    identity_inputs = [{"label": "Catalog variant", "value": f"{variant} · {mpn}", "recordUrl": identity_url,
                        "recordLocator": f"Product catalog · {mpn}", "checkedAt": checked_at,
                        "variant": variant, "unit": "one retail unit", "status": "sourced"}] if identity_url else []
    if packaged_weight_lb and identity_url:
        identity_inputs.append({"label": "Retail package weight", "value": f"{packaged_weight_lb} lb",
                                "recordUrl": identity_url, "recordLocator": "Packaging Info · Package Weight",
                                "checkedAt": checked_at, "variant": variant, "unit": "lb", "status": "sourced",
                                "conditions": "Catalog retail-box weight, excluding any additional outbound packing.",
                                **(package_record or {})})
    terms = (f"Manually reviewed sold item price from a U.S. listing in {seller_location}. "
             f"The price is for one {condition} unit. Buyer postcode, actual delivery charge, checkout tax, "
             "merchant selling fees and post-sale refunds are outside the public price record.")
    if context:
        terms += " " + context
    if context_url:
        identity_inputs.append({"label": "Resale price context", "recordUrl": context_url,
                                "recordLocator": "Current market context for this manufacturer's part number",
                                "checkedAt": checked_at, "variant": variant, "status": "sourced"})
    return {
        "label": "eBay US · completed sale item price", "value": f"USD {Decimal(amount):,.2f}",
        "amount": amount, "currency": "USD", "country": "US", "market": "eBay US · U.S.-located listing",
        "marketplace": MARKETPLACE, "transactionId": item, "condition": condition, "quantity": 1,
        "packQuantity": 1, "unit": "USD per retail unit", "variant": variant, "brand": brand, "mpn": mpn,
        "status": "sourced", "priceRole": ROLE, "saleState": "completed", "saleMarketType": "consumer-resale",
        "priceBasis": "item-only", "recordLocator": f"Item {item} · Sold price and date · Item specifics",
        "recordUrl": url, "source": url, "sourceName": PUBLISHER, "checkedAt": checked_at,
        "observationDate": observed, "observationDateBasis": "Marketplace’s published local sale date",
        "conditions": terms, "evidenceMode": METHOD, "displayOnly": True, "useForCost": False,
        "category": category, "calculationInputs": identity_inputs,
        **({"categoryId": category_id} if category_id else {}),
        **({"packagedWeightLb": packaged_weight_lb} if packaged_weight_lb else {}),
        **({"gtin": gtin} if gtin else {}), "_aliases": aliases,
    }


REVIEWED = (
    # Historical transaction, never a current supplier price. The item
    # specifics give the seller's MPN. The manufacturer has since used
    # a different code, so a title-only match cannot establish equivalence.
    {**sale("206548908994", "2026-11-11", "34.99",
            "Quince Eco Compression Packing Cubes, Blue, 6-pack", "Quince", "9059/3",
            "York, Pennsylvania", "Travel",
            ("Quince blue eco compression packing cubes 6 pack",),
            checked_at="2026-12-14T23:57:00+00:00",
            context="Sold banner Wed Nov 11, 8:46 PM, new blue six-piece set. The international delivery preview is unrelated to the sale."),
     "packQuantity": 6, "color":"Blue", "unit":"USD per six-piece set"},
    {**sale("206094248361", "2026-09-25", "72.00", "Adidas Samba OG B75806, men's US 6.5, new with box",
            "Adidas", "B75806", "Los Angeles, California", "Men's Athletic Shoes",
            ("Adidas Samba", "Adidas Samba OG", "Adidas Samba OG B75806", "Adidas Samba B75806",
             "Adidas Samba OG B75806 size 6.5", "Adidas Samba OG B75806 men's US 6.5",
             "Adidas Samba OG B75806 US men's 6.5", "Adidas Samba OG B75806 US 6.5", "Adidas Samba size 6.5"),
            identity_url="https://www.adidas.com/us/samba-og-shoes/B75806.html", category_id="15709",
            checked_at=SAMBA_CHECKED_AT, condition="new with box",
            context="eBay reports US men's 6.5, standard width, Cloud White/Black and the original box. The listing advertises free USPS delivery to the ZIP displayed when opened. It does not publish what the seller paid for postage. This is one sold pair in this size."),
     "size": "6.5", "sizeSystem": "US", "sizeAudience": "men", "width": "standard"},
    sale("157180769165", "2026-10-18", "75.00", "TTArtisan 50mm f/2 black lens for Fujifilm X",
         "TTArtisan", "F5020-B-X", "El Cajon, California", "Photography",
         ("TTArtisan 50mm f/2 Fujifilm X", "TTArtisan 50mm f/2 Fuji X", "TTArtisan 50mm f/2 Fuji X mount",
          "TTArtisan 50mm f/2 lens for Fujifilm X", "TTArtisan 50mm f/2 lens Fujifilm X",
          "TTArtisan 50mm f/2 Fujifilm X black", "TTArtisan 50mm f/2 black Fujifilm X",
          "TTArtisan 50mm f/2 black lens Fujifilm X", "TTArtisan 50mm F2 Fujifilm X mount",
          "TTartisan 50mm F2 Manual Focus Lens For Fuji X-mount Camera X-A1 X-A10 X-A2 X-T4"),
         identity_url="https://www.bhphotovideo.com/c/product/1718063-REG/ttartisan_f5020_b_x_50mm_f_2_full_frame.html",
         gtin="6973251731389", category_id="3323", packaged_weight_lb="0.725"),
    sale("406911819438", "2026-09-21", "5.99", "OXO Good Grips Swivel Peeler",
         "OXO", "20081", "Frankfort, Kentucky", "Kitchen",
         ("OXO Good Grips Swivel Peeler 20081", "OXO Swivel Peeler", "OXO Swivel Peeler 20081"),
         identity_url="https://www.oxo.com/swivel-peeler-349.html", gtin="719812200811",
         context="The seller used eBay's Cooking Thermometers category. That category is not a fee benchmark for this peeler."),
    sale("117490601674", "2026-11-19", "69.99", "Hiya Toys Energized Godzilla 7-inch figure",
         "Hiya Toys", "EBG0187", "Moody, Alabama", "Collectibles",
         ("Hiya Toys EBG0187", "Hiya Toys Energized Godzilla EBG0187", "Hiya EBG0187 Energized Godzilla",
          "Hiya Toys Energized Godzilla Godzilla x Kong New Empire EBG0187 7 NEW"),
         identity_url="https://www.hiyatoys.com/products/hiya-exquisite-basic-series-none-scale-7-inch-godzilla-x-kong-the-new-empire-energized-godzilla-action-figure"),
    sale("287709330780", "2026-11-06", "170.00", "xTool O1 Omni rigid white UV ink 290 mL",
         "xTool", "P0104001439", "Washington, District of Columbia", "Printing supplies",
         ("xTool O1 Rigid White UV Ink 290 mL", "xTool O1 Rigid White Ink 290 mL",
          "xTool O1 Omni Rigid White Ink 290 mL", "XTool OMNI 01 UV INK Rigid White 290ml",
          "xTool O1 Rigid White UV Ink P0104001439"),
         identity_url="https://www.nettiverstas.fi/en/product/xtool-o1-omni-uv-ink-rigid-white-290-ml/P0104001439",
         context="The sold listing's buyer reported limited availability. Another U.S. retailer currently asks less but posts an unconfirmed fulfillment timeline, so this one historical price should not be treated as a current price expectation.",
         context_url="https://gpisupplies.com/collections/all/products/xtool-uv-specialty-ink-cartridge-o1-omni-printer"),
    sale("377232569465", "2026-10-16", "99.99", "Motor Nuclear MNP-XH04 Ne Zha red unassembled model kit",
         "Motor Nuclear", "MNP-XH04", "Houston, Texas", "Model kits",
         ("Motor Nuclear MNP-XH04 Ne Zha Model Kit", "Motor Nuclear MNP-XH04 Ne Zha", "Motor Nuclear MNP-XH04 Nezha",
          "Motor Nuclear MNP-XH04", "Motor Nuclear MNP-XH04 Nezha Model Kit", "MNP-XH04 Ne Zha Model Kit",
          "Motor Nuclear MNP-XH04 Ne Zha Plastic Model Kit", "Motor Nuclear MNP-XH04 Nezha Plastic Model Kit",
          "Motor Nuclear MNP-XH04 Ne Zha standard red unassembled model kit"),
         identity_url="https://b2b.mile-stone.jp/en/products/00047740443", category_id="262324",
         context="The public record publishes a dated sold price. The listing's cumulative sold count is not a period count for the market.",
         packaged_weight_lb="6.173", package_record={"recordUrl": "https://www.1999.co.jp/11052048", "checkedAt": "2026-12-08T16:07:00+00:00",
                                                     "recordLocator": "商品説明 · パッケージサイズ/重さ", "value": "2,800 g · 51.2 × 37.9 × 15.6 cm", "unit": "g and cm"},
         checked_at=MOTOR_CHECKED_AT),
    {**sale("406322391866", "2026-09-25", "65.00", "FNIRSI HS-02A with six tips and stand shown",
            "FNIRSI", "HS-02A", "Lancaster, Texas", "Soldering tools",
            ("FNIRSI HS-02A", "FNIRSI HS02A", "FNIRSI HS-02A soldering iron", "FNIRSI HS-02A kit",
             "FNIRSI HS-02A soldering iron with KU tip, C2C cable and storage bag"),
            checked_at="2026-12-08T16:43:00+00:00"),
     "priceRole":COMPARISON, "label":"eBay US · completed sale of a different kit",
     "conditions":"The original listing photo shows six tips and a stand. The OpenELAB kit contains one KU tip, a USB-C-to-USB-C cable and a bag. This sale is excluded from the OpenELAB profit calculation.",
     "calculationInputs":[{"label":"Original eBay listing photo", "value":"Six tips and a stand shown",
                           "recordUrl":"https://i.ebayimg.com/images/g/cAMAAeSwO5do~ana/s-l1600.webp", "recordLocator":"Item 406322391866 · first gallery photo",
                           "sourceName":"eBay", "checkedAt":"2026-12-08T16:43:00+00:00", "status":"sourced"}]},
    {**sale("178564848266", "2026-11-19", "273.06", "Rigol DS1054Z 50 MHz four-channel oscilloscope (used)",
            "Rigol", "DS1054Z", "Morristown, Tennessee", "Electronic test equipment",
            ("Rigol DS1054Z", "Rigol DS1054Z oscilloscope", "Rigol DS1054Z digital oscilloscope",
             "Rigol DS1054Z 50 MHz oscilloscope", "Rigol DS1054Z Digital Oscilloscope 50 MHz DSO 4 Channels G1N"),
            checked_at=RIGOL_CHECKED_AT, condition="used"),
     "bundleKey": "ds1054z-used-with-probe-leads-and-power-cable",
     "conditions": ("The original listing records one used Rigol DS1054Z sold at 12:04:59 p.m. Pacific time. "
                    "The seller's photos show the labeled scope, probe leads, a power cable and foam packing. "
                    "The seller lists the unit as-is and the exact parcel dimensions and weight are unpublished. "
                    "The archived listing shows free buyer delivery to 97201. The final checkout and seller's postage are private. "
                    "The seller's Brand field says 3M, while the photographed faceplate and listing title identify Rigol DS1054Z."),
     "calculationInputs": [
         {"label": "Original used unit and accessories", "value": "Rigol DS1054Z, probe leads, cable and foam inserts",
          "recordUrl": "https://www.ebay.com/itm/178564848266", "recordLocator": "See original listing · gallery photos 3, 5 and 6",
          "sourceName": "eBay", "checkedAt": RIGOL_CHECKED_AT, "status": "sourced"},
         {"label": "Manufacturer's packaged weight reference", "value": "3.8 kg ± 0.5 kg",
          "recordUrl": "https://assets.testequity.com/te1/Documents/pdf/rigol/Rigol-DS1054Z-Specification.pdf#page=8",
          "recordLocator": "RIGOL MSO1000Z/DS1000Z User’s Guide · Chapter 18 · Weight with package",
          "sourceName": "RIGOL", "checkedAt": RIGOL_CHECKED_AT, "unit": "kg",
          "conditions": "Manufacturer package reference. The parcel used in the completed sale can differ.", "status": "sourced"},
     ]},
)


def identity(value):
    value = str(value or "").casefold()
    value = re.sub(r"\bf\s*/\s*(?=\d)", "f", value)
    value = re.sub(r"(?<=\d)\s+(?=mm\b|ml\b)", "", value)
    return " ".join(re.findall(r"[^\W_]+", value))


def ebay_item_url(value):
    try:
        url = urlsplit(str(value or ""))
        item = re.fullmatch(r"/itm/(?:[^/]+/)?(\d{9,15})/?", url.path)
        if url.scheme == "https" and url.hostname in {"www.ebay.com", "ebay.com"} and not url.username and not url.password and item:
            return "https://www.ebay.com/itm/" + item[1]
    except ValueError:
        pass
    return None


def exact_match(product, row, *, match_code=True):
    if not same_variant_details(product, row):
        return False
    for field in ("brand", "mpn", "gtin", "condition", "bundleKey"):
        if product.get(field) and row.get(field) and identity(product[field]) != identity(row[field]):
            return False
    if product.get("packQuantity") is not None and str(product["packQuantity"]) != str(row["packQuantity"]):
        return False
    raw_name = str(product.get("name") or "").strip()
    text_name = identity(raw_name)
    if re.search(r"\b(?:refurbished|open box|like new|not new|for parts)\b", text_name):
        return False
    used = r"(?:used|pre owned)"
    if re.search(rf"\b{used}\b", text_name):
        if row.get("condition") != "used":
            return False
        text_name = re.sub(rf"^{used}\s+|\s+{used}$", "", text_name)
    if row.get("condition") == "used" and re.search(r"^(?:brand )?new\b|\b(?:new|sealed)$", text_name):
        return False
    if any(ebay_item_url(link) == row["recordUrl"] for link in
           (raw_name, product.get("productUrl"), product.get("url"))):
        return True
    name = text_name.removeprefix("brand new ").removeprefix("new ")
    names = {re.sub(rf"\s+{used}$", "", identity(label)) for label in (row["variant"], *row["_aliases"])}
    if match_code:
        names.update(identity(row[key]) for key in ("mpn", "gtin") if row.get(key))
    if re.fullmatch(r"[0-9]+", name) and name != row.get("gtin"):
        names.discard(name)
    identified_by_code = match_code and any(
        product.get(key) and row.get(reference) and identity(product[key]) == identity(row[reference])
        for key, reference in (("mpn", "mpn"), ("gtin", "gtin"), ("sku", "mpn"))
    )
    return name in names or bool(identified_by_code)


def known_reviewed_product(name):
    return any(exact_match({"name": name}, row) for row in REVIEWED)


def saved_sale_reference(row):
    """Explain a saved listing without treating an earlier check as live sale data."""
    stamp, observed = row.get("checkedAt"), row.get("observationDate")
    comparable = row.get("priceRole") == COMPARISON
    scope = " · ".join(str(value) for value in (row.get("variant"), row.get("market") or row.get("country")) if value)
    dated = f"Published sale date {observed}. " if observed else ""
    if comparable:
        detail = row.get("conditions") or "The reviewed sale describes a different variant."
    else:
        detail = "The saved listing is a lead. A current transaction record must confirm the paid price for this report."
    return {"sourceName":row.get("sourceName") or PUBLISHER, "url":row["recordUrl"],
            "status":"different product or edition" if comparable else "needs transaction record",
            "reason":f"{dated}{detail}", "checkedAt":stamp, "observationDate":observed,
            "recordLocator":row.get("recordLocator"), "scope":scope}


def reviewed_comparable_badge(row, clock):
    item = row.get("transactionId")
    if row.get("priceRole") != COMPARISON or not (review := VIEWED_LISTING_BADGES.get(item)):
        return None
    count, viewed = review
    if boundary(viewed) > clock:
        return None
    return {"label":"Different listing’s cumulative sales badge", "value":f"{count:,} sold · cumulative eBay listing badge",
            "priceRole":COMPARABLE_BADGE, "status":"sourced", "comparisonOnly":True, "displayOnly":True, "useForCost":False,
            "sourceName":PUBLISHER, "source":row["recordUrl"], "recordUrl":row["recordUrl"],
            "recordLocator":f"Item {item} · listing quantity panel · sold badge", "checkedAt":viewed,
            "checkedAtBasis":"Public snapshot viewed, snapshot date unpublished", "variant":row["variant"],
            "market":row.get("market"), "country":row.get("country"),
            "conditions": ("The public snapshot lists sales for the whole listing. The reporting period and snapshot date are unpublished. "
                           "This is a different kit. The badge is excluded from the exact product’s count and profit.")}


def reviewed_completed_sales(subject, direction, *, as_of=None, marketplace=None):
    result = {"rows": [], "attempts": []}
    if direction != "CN_US" or identity(marketplace) not in {"", "ebay", "ebay com", "ebay us"}:
        return result
    product = subject if isinstance(subject, dict) else {"name": subject}
    if product.get("kind") in {"photo candidate", "photo category"}:
        return result
    clock = boundary(as_of or now())
    if not clock:
        return result
    for row in REVIEWED:
        checked, sold = boundary(row["checkedAt"]), boundary(row["observationDate"])
        if exact_match(product, row) and sold <= checked <= clock and 0 <= (clock.date() - sold.date()).days < SALE_WINDOW_DAYS:
            result["rows"].append(deepcopy({key: value for key, value in row.items() if key != "_aliases"}))
            exact = row["priceRole"] == ROLE
            result["attempts"].append({"sourceName": PUBLISHER, "url": row["recordUrl"],
                                       "status":"confirmed" if exact else "opened-no-match", "checkedAt": row["checkedAt"],
                                       "reason":"Matched an individually reviewed U.S. sold listing." if exact else row["conditions"]})
            linked = RELATED_OFFER_CHECKS.get(row["transactionId"])
            if linked and boundary(linked["checkedAt"]) <= clock:
                result["attempts"].append(dict(linked))
    return result

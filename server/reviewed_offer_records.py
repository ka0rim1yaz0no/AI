"""Preserve exact, short-lived offers reviewed on marketplaces without a free offer API."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

from completed_sale_records import exact_match
from delivery_scope import allows_portland
from delivered_offers import DELIVERED, FREIGHT, PREPAID, cash, components
from site_products import boundary
from sources import now


REVIEW_PERIOD = timedelta(hours=12)
CHECKED_AT = "2026-12-08T16:00:00+00:00"
COLLECTIBLES_CHECKED_AT = "2026-12-08T16:06:00+00:00"
NYKTHOS_CHECKED_AT = "2026-12-08T16:56:50+00:00"
SPEEDPAK = "https://export.ebay.com/en/resources/important-updates/us-tariffs/"
TAX = "https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx"
LENS_CATALOG = "https://www.bhphotovideo.com/c/product/1718063-REG/ttartisan_f5020_b_x_50mm_f_2_full_frame.html"


def speedpak_offer(item, price, freight, variant, brand, mpn, city, seller, aliases, *, catalog,
                   gtin=None, checked_at=CHECKED_AT, condition="new", bundle_key=None, listing_variant_record=None):
    cost, shipping = Decimal(price), Decimal(freight)
    expires = (boundary(checked_at) + REVIEW_PERIOD).isoformat()
    product = {"recordUrl": "https://www.ebay.com/itm/" + item, "sourceName": "eBay · " + seller,
               "checkedAt": checked_at, "expiresAt": expires, "observationDate": checked_at[:10],
               "observationDateBasis": "Date of listing review", "evidenceMode": "manually-reviewed-import-offer",
               "variant": variant, "brand": brand, "mpn": mpn, "packQuantity": 1, "quantity": 1,
               "condition": condition, "availabilityStatus": "reported-available", "country": "US", "currency": "USD",
               "shipsFromCountry": "CN", "shippingOrigin": city, "destinationRegion": "Portland, OR",
               "postalCode": "97201", "route": "CN_US", "seller": seller, "status": "sourced", "displayOnly": True,
               "useForCost": False, **({"gtin": gtin} if gtin else {}), **({"bundleKey": bundle_key} if bundle_key else {})}
    offer = {**product, "priceRole": "merchant-retail-ask", "label": "Mainland China seller’s item price",
             "crossBorderOffer": True, "recordLocator": "Selected variant · Item price",
             "amount": str(cost), "value": cash("USD", cost), "unit": "USD per retail unit",
             "conditions": f"One unit in {condition.lower()} condition from {city}. Stock and final checkout can change."}
    delivery = {**product, "priceRole": FREIGHT, "label": "eBay SpeedPAK delivery to Portland, OR",
                "recordLocator": "Shipping, returns, and payments · Shipping to ZIP 97201",
                "amount": str(shipping), "value": cash("USD", shipping), "unit": "USD per one-unit order",
                "conditions": "Published international shipping for one unit to ZIP 97201."}
    clearance = {**product, "priceRole": PREPAID, "label": "Import duties, taxes and clearance",
                 "recordLocator": "Shipping, returns, and payments · Import fees message",
                 "value": "Included in the offer", "unit": "one delivered order",
                 "conditions": "The selected listing to ZIP 97201 explicitly included applicable import fees and said nothing extra was due after checkout."}
    policy = {"recordUrl": SPEEDPAK, "recordLocator": "What is Delivered Duty Paid (DDP)? · SpeedPAK from China",
              "checkedAt": checked_at, "sourceName": "eBay seller export guidance", "status": "sourced",
              "label": "Scope of import fees", "value": "The channel includes tariffs, fees and customs processing"}
    catalog_record = {"recordUrl": catalog, "recordLocator": f"Product listing · {mpn}", "checkedAt": checked_at,
                      "status": "sourced", "label": "Catalog variant", "value": f"{variant} · {mpn}"}
    listing_proof = [listing_variant_record] if listing_variant_record else []
    if listing_proof:
        offer["calculationInputs"] = components(*listing_proof)
    tax = {"recordUrl": TAX, "recordLocator": "Sales Tax in Oregon · Sales tax", "checkedAt": checked_at,
           "status": "sourced", "country": "US", "label": "Oregon general sales tax", "value": "No general sales tax"}
    total = {**product, "priceRole": DELIVERED, "label": "Published one-unit landed cost to Portland, OR",
             "recordLocator": "Selected variant · Item price, shipping and included import fees", "status": "calculated",
             "amount": str(cost + shipping), "value": cash("USD", cost + shipping), "unit": "USD per delivered order",
             "formula": f"{cash('USD', cost)} item + {cash('USD', shipping)} freight = {cash('USD', cost + shipping)}",
             "taxTreatment": "Import charges included", "conditional": True,
             "conditions": (f"One unit in {condition.lower()} condition ships from {city} to ZIP 97201. "
                            "Import charges are included in the offer. Stock and final checkout can change."),
             "calculationInputs": components(offer, delivery, clearance, policy, catalog_record, *listing_proof, tax)}
    return {**product, "_aliases": aliases, "rows": (offer, delivery, clearance, total)}


def openelab_standard_kit():
    """Use the exact buyable kit and the Global Warehouse rate from the same seller."""
    url = "https://openelab.com/products/fnirsi-hs02-intelligent-temperature-controlled?country=US&currency=USD&variant=56751441576260"
    policy = "https://openelab.com/pages/shipping-order"
    stamp = "2026-12-08T16:25:00+00:00"
    variant = "FNIRSI HS-02A soldering iron with KU tip, C2C cable and storage bag"
    common = {"recordUrl": url, "sourceName": "OpenELAB", "checkedAt": stamp, "observationDate": stamp[:10],
              "expiresAt": (boundary(stamp) + REVIEW_PERIOD).isoformat(), "evidenceMode": "manually-reviewed-import-offer",
              "variant": variant, "brand": "FNIRSI", "mpn": "HS-02A", "sku": "FNIRSI-HS02A", "packQuantity": 1,
              "bundleKey": "fnirsi-hs02a-ku-c2c-storage-bag", "quantity": 1, "condition": "new",
              "availabilityStatus": "reported-available", "currency": "USD", "country": "US", "shipsFromCountry": "CN",
              "destinationRegion": "Portland, OR", "postalCode": "97201", "shippingOrigin": "Shenzhen, China",
              "route": "CN_US", "seller": "OpenELAB", "displayOnly": True, "useForCost": False, "status": "sourced"}
    goods = {**common, "priceRole": "merchant-retail-ask", "crossBorderOffer": True, "label": "OpenELAB China-warehouse item price",
             "amount": "57.79", "value": "USD 57.79", "unit": "USD per kit", "recordLocator": "Variant 56751441576260 · price, buy button and SKU",
             "conditions": "The selected US-store variant showed Add to cart. The kit includes a KU tip, USB-C cable and bag."}
    freight = {**common, "priceRole": FREIGHT, "recordUrl": policy, "label": "OpenELAB published YunExpress delivery",
               "offerRecordUrl": url, "offerRecordLocator": goods["recordLocator"],
               "amount": "0.00", "value": "USD 0.00", "unit": "USD per one-unit order",
               "recordLocator": "§ 2.3 · Global Warehouse · contiguous United States · over USD 55",
               "conditions": "The published Global Warehouse rate is free for a one-unit USD 57.79 order. Final delivery depends on checkout."}
    clearance = {**common, "priceRole": PREPAID, "recordUrl": policy, "label": "Published import duties and clearance",
                 "value": "Included in the price", "unit": "one delivered order", "recordLocator": "§ 4 · Customs & Taxes",
                 "conditions": "The product page and seller policy include import duties and customs clearance fees. Local sales tax is determined at checkout."}
    tax = {"label": "Oregon general sales tax", "value": "No general sales tax", "status": "sourced", "recordUrl": TAX,
           "recordLocator": "Sales Tax in Oregon · Sales tax", "checkedAt": stamp, "country": "US"}
    comparable_packages = [
        {"label":"Comparable HS-02 retail package", "value":"237 g · 20.7 × 8 × 5.7 cm", "unit":"g and cm",
         "sourceName":"Geekbuying", "recordUrl":"https://www.geekbuying.com/item/FNIRSI-HS-02-Electric-Soldering-Iron-Blue-524106.html",
         "recordLocator":"Specifications · Package weight and size", "checkedAt":"2026-12-08T16:44:00+00:00", "status":"sourced",
         "conditions":"Comparable model-family package. The OpenELAB parcel size and packed weight are unpublished."},
        {"label":"Comparable HS-02A B-round retail package", "value":"230 g · 22 × 10 × 6 cm", "unit":"g and cm",
         "sourceName":"MiOT Store", "recordUrl":"https://miot-store.com/en-gb/products/fnirsi-portable-constant-temperature-soldering-iron-set-model-hs-02a-standard-b-round-tip",
         "recordLocator":"Package contents and shipping specifications", "checkedAt":"2026-12-08T16:44:00+00:00", "status":"sourced",
         "conditions":"The B-round tip kit supplies a package-size reference for the one-pound postage scenario."},
    ]
    total = {**common, "priceRole": DELIVERED, "label": "Published one-unit landed cost to Portland, OR", "status": "calculated",
             "amount": "57.79", "value": "USD 57.79", "unit": "USD per delivered order", "conditional": True,
             "recordLocator": "Variant 56751441576260 · price and China warehouse · published YunExpress and customs terms",
             "formula": "USD 57.79 item + USD 0.00 published freight = USD 57.79",
             "conditions": "One new kit from Shenzhen to Portland under published rates. Duties and clearance are included. Checkout confirms availability and final delivery.",
             "calculationInputs": components(goods, freight, clearance, tax),
             "postageScenarioWeightLb":"1", "postageScenarioEvidence":comparable_packages}
    return {**common, "_aliases": ("FNIRSI HS-02A", "FNIRSI HS02A", "FNIRSI HS-02A soldering iron", "FNIRSI HS-02A soldering iron kit",
                                    "FNIRSI HS-02A kit", "FNIRSI HS02A kit", "FNIRSI HS02A soldering pen",
                                    "FNIRSI HS-02A 100W USB-C Soldering Iron with C2C Cable & Storage Bag"),
            "rows": (goods, freight, clearance, total)}


REVIEWED = (
    speedpak_offer("187012513038?var=695038782571", "79.00", "0.00",
                   "TTArtisan 50mm f/2 black lens for Fujifilm X", "TTArtisan", "F5020-B-X", "Shenzhen, China", "photo.video-xcj",
                   ("TTArtisan 50mm f/2 Fujifilm X", "TTArtisan 50mm f/2 Fuji X", "TTArtisan 50mm f/2 Fuji X mount",
                    "TTArtisan 50mm f/2 lens Fujifilm X", "TTArtisan 50mm f/2 Fujifilm X black", "TTArtisan 50mm f/2 black Fujifilm X",
                    "TTArtisan 50mm f/2 lens for Fujifilm X", "TTArtisan 50mm F2 Fujifilm X mount"),
                   catalog=LENS_CATALOG, gtin="6973251731389"),
    speedpak_offer("226705693634", "94.05", "85.00", "Motor Nuclear MNP-XH04 Ne Zha red unassembled model kit",
                   "Motor Nuclear", "MNP-XH04", "Suzhou, China", "Love Toys",
                   ("Motor Nuclear MNP-XH04 Ne Zha Model Kit", "Motor Nuclear MNP-XH04 Ne Zha",
                    "Motor Nuclear MNP-XH04", "Motor Nuclear MNP-XH04 Nezha", "Motor Nuclear MNP-XH04 Nezha Model Kit"),
                   catalog="https://www.1999.co.jp/11052048", checked_at=COLLECTIBLES_CHECKED_AT),
    speedpak_offer("317834802370", "80.99", "10.00", "Hiya Toys Energized Godzilla 7-inch figure", "Hiya Toys",
                   "EBG0187", "China", "zhangjinlong", ("Hiya Toys EBG0187", "Hiya Toys Energized Godzilla EBG0187"),
                   catalog="https://www.hiyatoys.com/products/hiya-exquisite-basic-series-none-scale-7-inch-godzilla-x-kong-the-new-empire-energized-godzilla-action-figure",
                   checked_at=COLLECTIBLES_CHECKED_AT),
    speedpak_offer("127136010546", "29.99", "10.00", "Nykthos, Shrine to Nyx · THS #223 · Simplified Chinese · Non-foil",
                   "Wizards of the Coast", "834b27a0-dfd7-4f96-8cde-cacac4b24acc", "Shanghai, China", "QuyanPlayer",
                   ("Nykthos, Shrine to Nyx THS #223 Simplified Chinese", "Nykthos, Shrine to Nyx THS #223 Simplified Chinese Near Mint",
                    "Nykthos Shrine to Nyx THS #223 Simplified Chinese Non-foil"),
                   catalog="https://scryfall.com/card/ths/223/zhs/nykthos-shrine-to-nyx", checked_at=NYKTHOS_CHECKED_AT,
                   condition="Near Mint", bundle_key="mtg-CS-NF",
                   listing_variant_record={"recordUrl":"https://i.ebayimg.com/thumbs/images/g/uGEAAOSwOatoNBCK/s-l500.jpg",
                                           "recordLocator":"Original listing · single gallery image", "sourceName":"eBay · QuyanPlayer",
                                           "checkedAt":NYKTHOS_CHECKED_AT, "status":"sourced", "label":"Card language and printing",
                                           "value":"Theros #223 · Simplified Chinese · regular finish"}),
    openelab_standard_kit(),
)


def known_reviewed_import_product(name):
    return any(exact_match({"name": name}, record, match_code=not record.get("bundleKey")) for record in REVIEWED)


def reviewed_postage_basis(offer, as_of):
    """Reuse recent package benchmarks for a reopened identical seller variant."""
    for record in REVIEWED:
        if not all(offer.get(key) and offer[key] == record.get(key) for key in ("recordUrl", "sku", "seller")):
            continue
        for row in record["rows"]:
            evidence = row.get("postageScenarioEvidence") or []
            if row.get("postageScenarioWeightLb") and evidence and all(
                (checked := boundary(source.get("checkedAt"))) and timedelta(0) <= as_of - checked < timedelta(days=90)
                for source in evidence
            ):
                return {"postageScenarioWeightLb":row["postageScenarioWeightLb"],
                        "postageScenarioEvidence":deepcopy(evidence)}
    return {}


def reviewed_import_offers(subject, direction, *, as_of=None, order_text=""):
    result = {"rows": [], "attempts": []}
    clock = boundary(as_of or now())
    if direction != "CN_US" or not clock:
        return result
    include_delivery = allows_portland(order_text)
    product = subject if isinstance(subject, dict) else {"name": subject}
    for offer in REVIEWED:
        checked = boundary(offer["checkedAt"])
        match_code = not offer.get("bundleKey") or product.get("bundleKey") == offer["bundleKey"]
        if not checked <= clock < checked + REVIEW_PERIOD or not exact_match(product, offer, match_code=match_code):
            continue
        for row in deepcopy(offer["rows"]):
            if include_delivery:
                result["rows"].append(row)
            elif row.get("priceRole") == "merchant-retail-ask":
                row.pop("postalCode", None)
                row.pop("destinationRegion", None)
                result["rows"].append(row)
        result["attempts"].append({"sourceName": offer["sourceName"], "url": offer["recordUrl"], "status": "confirmed",
                                   "checkedAt": offer["checkedAt"], "reason": ("Individually checked this variant’s price, shipping and included import fees to ZIP 97201."
                                                                             if include_delivery else "The item price is from the checked listing. Delivery terms for the requested area are separate.")})
    return result

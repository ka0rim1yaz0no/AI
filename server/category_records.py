"""Named sourcing candidates backed by a currently verified cross-border offer."""
import os

from checkout_merchants import lookup_public_merchant_offer
from delivered_offers import BEFORE_DUTIES, DELIVERED, FREIGHT, bind_delivery


def board_set(direction, as_of):
    from oshpark_shipping import NAME, PROJECT, observations

    rows, _ = observations(NAME, direction, as_of=as_of)
    by_role = {r["priceRole"]: r for r in rows if r.get("sku") == PROJECT and r.get("packQuantity") == 3}
    if not {"merchant-retail-ask", FREIGHT, BEFORE_DUTIES} <= by_role.keys():
        return []
    ask = by_role["merchant-retail-ask"]
    subtotal = by_role[BEFORE_DUTIES]
    return [{"name": "OSH Park " + NAME, "kind": "record", "sku": PROJECT, "productUrl": ask["recordUrl"],
             "recordUrl": ask["recordUrl"], "recordLocator": ask["recordLocator"], "checkedAt": ask["checkedAt"],
             "sourceName": ask["sourceName"], "observedPrice": {**ask, "value": ask["value"] + " per set of 3 bare boards"},
             "internationalDelivery": by_role[FREIGHT], "beforeDutySubtotal": subtotal,
             "reason": "For a retro-electronics test order, the fabricator publishes the exact design revision, three-board minimum and standard untracked delivery from Oregon to mainland China.",
             "caution": "The design fits NTSC ColecoVision consoles. The offer covers bare boards. Check component costs, assembly, China import charges, resale rights and demand before ordering."}]


def named_candidates(label, direction, *, as_of=None, order_text=""):
    """Return a named product only when the seller's exact offer and delivery terms are bound."""
    if label == "electronics" and direction == "US_CN":
        if os.getenv("AISSISTLY_OFFLINE", "").lower() in {"1", "true", "yes"}:
            return []
        return board_set(direction, as_of)
    if label not in {"home", "general"} or direction != "CN_US":
        return []

    name = "MoveArtly Wavecrest wooden whale automaton"
    offer = lookup_public_merchant_offer(name, direction, as_of=as_of, order_text=order_text)
    records = (offer or {}).get("rows", [])
    bound = bind_delivery(records, direction)
    landed = next((r for r in bound if r.get("priceRole") == DELIVERED), None)
    if not landed:
        return []
    price = next((r for r in records if r.get("priceRole") == "merchant-retail-ask"
                  and r.get("recordUrl") == landed.get("offerRecordUrl")
                  and r.get("variantId") == landed.get("variantId")), None)
    shipping = next((r for r in bound if r.get("priceRole") == FREIGHT
                     and r.get("offerRecordUrl") == landed.get("offerRecordUrl")
                     and r.get("variantId") == landed.get("variantId")), None)
    if not price or not shipping:
        return []

    return [{"name": name, "kind": "record", "recordUrl": price["recordUrl"], "productUrl": price["recordUrl"],
             "recordLocator": price["recordLocator"], "checkedAt": price["checkedAt"], "sourceName": price["sourceName"],
             "variantId": price["variantId"], "observedPrice": price, "internationalDelivery": shipping,
             "deliveredCost": landed,
             "reason": "This kinetic desk ornament has a published one-unit delivered price you can compare with US resale prices.",
             "caution": "Local sales tax depends on the address. A completed resale and selling expenses are still needed to assess profit."}]

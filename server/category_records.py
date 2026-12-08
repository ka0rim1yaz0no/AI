"""Named sourcing candidates backed by a currently verified cross-border offer."""
from checkout_merchants import lookup_public_merchant_offer
from delivered_offers import DELIVERED, FREIGHT, bind_delivery


def named_candidates(label, direction, *, as_of=None, order_text=""):
    """Return an exact product only when its seller, variant and one-item terms are bound."""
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

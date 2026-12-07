import json
import unittest

from site_products import extract_products


URL = "https://merchant.example/products/brass-knob"
STAMP = "2026-12-08T06:00:00+00:00"


def offers(*shipping):
    return {"@type":"Offer", "price":"12.50", "priceCurrency":"USD", "itemCondition":"https://schema.org/NewCondition",
            "availability":"https://schema.org/InStock", "shippingDetails":list(shipping)}


def shipping(amount="7.25", **overrides):
    return {"@type":"OfferShippingDetails", "shippingRate":{"@type":"MonetaryAmount","value":amount,"currency":"USD"},
            "shippingDestination":{"@type":"DefinedRegion","addressCountry":"US","addressRegion":"CA","postalCode":"94107"},
            "shippingOrigin":{"@type":"DefinedRegion","addressCountry":"US","addressRegion":"NY"},
            "eligibleQuantity":{"@type":"QuantitativeValue","value":1,"unitCode":"C62"},**overrides}


def sales(count=42, **overrides):
    return {"@type":"PropertyValue", "name":"Units sold", "value":count, "periodStart":"2026-11-01",
            "periodEnd":"2026-11-30", "country":"US", **overrides}


def product(**overrides):
    return {"@context":"https://schema.org", "@type":"Product", "sku":"BRASS-12", "name":"Brass knob 2-pack", "url":URL,
            "additionalProperty":[{"@type":"PropertyValue","name":"Pack size","value":2}], **overrides}


def extract(node):
    return extract_products('<script type="application/ld+json">'+json.dumps(node)+'</script>',URL,STAMP)[0]


def figures(record,field):
    return [row for row in [*record["fields"],*(r for offer in record["offers"] for r in offer["fields"])] if row["field"]==field]


class ExactMerchantOfferEvidence(unittest.TestCase):
    def test_shipping_keeps_stated_quantity_and_destination_from_exact_offer(self):
        row,=figures(extract(product(offers=offers(shipping("0")))),"buyerShipping")
        self.assertEqual((row["value"],row["amount"],row["currency"]),("USD 0","0","USD"))
        self.assertEqual((row["country"],row["destinationRegion"],row["postalCode"]),("US","CA","94107"))
        self.assertEqual((row["quantity"],row["packSize"],row["sku"],row["variant"]),(1,2,"BRASS-12","BRASS-12"))
        self.assertEqual(row["shippingOrigin"],"US, NY")
        self.assertTrue(row["condition"].endswith("NewCondition"))
        self.assertEqual((row["status"],row["recordUrl"],row["checkedAt"]),("sourced",URL,STAMP))
        self.assertIn("shippingRate.value",row["recordLocator"])
        self.assertTrue(row["displayOnly"])
        self.assertFalse(row["useForCost"])

    def test_suppresses_exact_shipping_figures_from_ranges_exclusions_and_conditions(self):
        for details in (shipping(freeShippingThreshold={"value":50,"currency":"USD"}),
                        shipping(doesNotShip=True),shipping(shippingDestination={"addressRegion":"CA"}),
                        shipping(weight={"maxValue":2,"unitCode":"LBR"}),
                        shipping(shippingRate={"minValue":0,"maxValue":9,"currency":"USD"}),
                        shipping(shippingRate={"value":0}),shipping(eligibleQuantity={"minValue":2,"unitText":"units"})):
            with self.subTest(details=details):
                record=extract(product(offers=offers(details)))
                self.assertFalse(figures(record,"buyerShipping"))
        unlabelled=shipping()
        unlabelled.pop("eligibleQuantity")
        row,=figures(extract(product(offers=offers(unlabelled))),"buyerShipping")
        self.assertNotIn("quantity",row)
        self.assertIn("does not specify a purchased quantity",row["conditions"])

    def test_conflicting_same_scope_preserves_both_records(self):
        record=extract(product(offers=offers(shipping("3"),shipping("6"))))
        rows=figures(record,"buyerShipping")
        self.assertEqual([row["amount"] for row in rows],["3","6"])
        self.assertEqual({row["status"] for row in rows},{"unverified"})
        self.assertTrue(all("Conflicting publisher figures" in row["conditions"] for row in rows))
        distinct=extract(product(offers=offers(shipping("3",shippingLabel="Standard"),shipping("6",shippingLabel="Express"))))
        self.assertEqual([row["status"] for row in figures(distinct,"buyerShipping")],["sourced","sourced"])

    def test_sold_count_requires_exact_units_and_bounded_observation_window(self):
        record=extract(product(additionalProperty=[sales(0),sales(name="Ratings count"),sales(name="Sold rank"),sales(value="50+"),
                                                  sales(periodStart=""),sales(periodEnd="2026-12-31"),sales(estimated=True)],
                               aggregateRating={"ratingCount":98,"reviewCount":27}, unitsSold=500,
                               interactionStatistic={"@type":"InteractionCounter","interactionType":"https://schema.org/BuyAction","userInteractionCount":88}))
        row,=figures(record,"soldQuantity")
        self.assertEqual((row["quantity"],row["value"],row["country"]),(0,"0","US"))
        self.assertEqual((row["periodStart"],row["periodEnd"],row["observationDate"]),("2026-11-01","2026-11-30","2026-11-30"))
        self.assertFalse(row["useForCost"])

    def test_group_sales_and_shipping_do_not_flow_into_variant(self):
        family=product(**{"@type":"ProductGroup", "additionalProperty":[sales(200)], "offers":offers(shipping("99")),
                           "hasVariant":[product(sku="BRASS-12-NARROW",offers=offers(shipping("5")),additionalProperty=[sales(4)])]})
        result=extract(family)
        self.assertFalse(figures(result,"soldQuantity"))
        self.assertFalse(figures(result,"buyerShipping"))
        variant,=result["variants"]
        self.assertEqual([row["quantity"] for row in figures(variant,"soldQuantity")],[4])
        self.assertEqual([row["amount"] for row in figures(variant,"buyerShipping")],["5"])

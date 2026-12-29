import json
import unittest

from factory_bundled_ddp import bundled_ddp_option
from manufacturer_public import _current
from site_products import Markup, Records, boundary, types


PAGE = "https://factory.example/products/packing-cubes"
CHECKED = "2026-12-12T06:00:00+08:00"
DESCRIPTION = ("Duty-paid delivered order total: USD 1,285.00. International shipping is included. "
               "All import duties, taxes and customs clearance fees are included. All applicable U.S. sales taxes are included.")
DETAILS = {"@type":"OfferShippingDetails", "shippingOrigin":{"addressCountry":"CN"},
           "shippingDestination":{"addressCountry":"US", "postalCode":"97201"},
           "orderQuantity":500, "shippingTerms":"DDP", "description":DESCRIPTION}


def quote(details, *, linked=True):
    offer = {"@type":"Offer", "shippingDetails":details if linked else {"@type":"OfferShippingDetails"}}
    encoded = json.dumps([offer] if linked else [offer, details])
    page = Markup()
    page.feed('<script type="application/ld+json">' + encoded + '</script>')
    page.close()
    graph = Records(page, PAGE, CHECKED)
    offer = next(node for node in graph.nodes if types(node) == {"Offer"})
    details = next(node for node in graph.nodes if node.get("description"))
    return bundled_ddp_option(graph, offer, details, boundary(CHECKED), _current)


class BundledFactoryDDPTests(unittest.TestCase):
    def test_single_wholesale_order_total_keeps_bundled_amount_unitemized(self):
        result = quote(DETAILS)
        self.assertEqual(result["bundledTotalAmount"], "1285.00")
        self.assertEqual((result["quantity"], result["destinationPostalCode"]), (500, "97201"))
        self.assertEqual(result["totalRecordUrl"], PAGE)
        self.assertTrue(result["totalLocator"].endswith(".shippingDetails.description"))
        self.assertTrue(all(result[key] for key in ("shippingIncluded", "importChargesIncluded", "purchaseTaxIncluded")))
        self.assertIsNone(result["shippingAmount"])
        self.assertNotIn("purchaseTaxAmount", result)

    def test_incomplete_ambiguous_or_conflicting_totals_stay_unranked(self):
        for description in (DESCRIPTION.replace("U.S. sales taxes are included", "sales taxes excluded"),
                            DESCRIPTION.replace("International shipping is included", "International shipping is calculated later"),
                            DESCRIPTION.replace("USD 1,285.00", "CAD 1,285.00"),
                            DESCRIPTION.replace("USD 1,285.00", "USD 1,285.00 per unit"),
                            DESCRIPTION.replace("USD 1,285.00", "USD 1,285.00 – 2,000.00"),
                            DESCRIPTION.replace("total:", "total starts at:"),
                            DESCRIPTION.replace("shipping is included", "shipping is included only outside the US"),
                            DESCRIPTION + " DDP total: USD 1,286.00.",
                            DESCRIPTION + " Additional charges apply."):
            with self.subTest(description=description):
                self.assertIsNone(quote({**DETAILS,"description":description}))

    def test_enforces_same_offer_current_zip_quantity_and_country(self):
        for bad in ({"shippingOrigin":{"addressCountry":"US"}},
                    {"shippingDestination":{"addressCountry":"US"}},
                    {"shippingDestination":{"addressCountry":"US","postalCode":"97201","postalCodeRange":{}}},
                    {"orderQuantity":0}, {"validThrough":"2026-12-01"}, {"shippingTerms":"FOB"},
                    {"shippingRate":{"currency":"USD","value":"0"}}):
            with self.subTest(bad=bad):
                self.assertIsNone(quote({**DETAILS,**bad}))
        self.assertIsNone(quote(DETAILS, linked=False))

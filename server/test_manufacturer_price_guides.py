import json
import unittest

from manufacturer_price_guides import price_guides


URL = "https://maker.example/products/ceramic-mugs"
STAMP = "2026-12-12T14:00:00+00:00"
ORG = {"@type":"Organization", "name":"Example Ceramics", "url":"https://maker.example/",
       "address":{"@type":"PostalAddress","addressCountry":"CN"}}


def marked(*nodes):
    return ("<h1>Custom Ceramic Mugs</h1><script type='application/ld+json'>"
            + json.dumps({"@graph":[ORG,*nodes]}) + "</script>")


class ManufacturerPriceGuideTests(unittest.TestCase):
    def test_dynamic_catalog_moq_with_terms_and_conflicting_floors(self):
        from site_crawl import path_kind
        self.assertEqual(path_kind("https://maker.example/product/wholesale-drinkware/"),"product")
        self.assertEqual(path_kind("https://maker.example/wholesale/"),"policy")
        self.assertEqual(path_kind("https://maker.example/product/wholesale-return-policy/"),"policy")
        product = {"@type":"Product","name":"Ceramic Mug",
                   "offers":{"@type":"Offer","seller":ORG,"url":URL,"price":"1.25","priceCurrency":"USD",
                             "availability":"https://schema.org/InStock"}}
        page={"url":URL, "kind":"product","checkedAt":STAMP, "passages":[
            "We operate our own factory. MOQ is 350 pieces per size."]}
        row,=price_guides("ceramic mugs",page,marked(product))
        self.assertEqual(row["minOrderQuantity"],350)
        page["passages"].append("MOQ is 700 pieces.")
        self.assertEqual(price_guides("ceramic mugs",page,marked(product)),[])
        page["passages"]=["Cup Manufacturer","Brand: Cup Manufacturer","Fujian Province, China",
                          "Unit Price: US $ 1.20-1.50 / piece","MOQ: 3,000 pieces (Flexible for trial orders)"]
        row,=price_guides("ceramic mugs",page,marked())
        self.assertEqual(row["minOrderQuantity"],3000)
        self.assertIn("trial orders",row["terms"])
        page["passages"][-1]="MOQ: 3,000 pieces (or 200 units)"
        self.assertEqual(price_guides("ceramic mugs",page,marked()),[])

    def test_binds_sample_quantity_to_each_published_price_without_inferring_currency(self):
        faq = {"@type":"FAQPage", "mainEntity":[{"@type":"Question",
               "name":"What order volume moves the rate from $2.50 to $2.20?",
               "acceptedAnswer":{"@type":"Answer",
                   "text":"3,000 pieces of a standard body with export packing, FOB Ningbo. "
                          "The 500-piece level is $2.50 and the rate steps to $2.00 at 10,000 pieces."}}]}
        page = {"url": URL, "checkedAt": STAMP, "kind":"product", "passages":["Our factory makes the product in house."]}
        rows = price_guides("ceramic mugs", page, marked(faq))
        self.assertEqual([(r["minOrderQuantity"],r["priceLow"]) for r in rows], [(500,2.50),(3000,2.20),(10000,2.00)])
        self.assertTrue(all(r["displayCurrency"] == "$" and "currency" not in r and "delivery" not in r for r in rows))
        self.assertTrue(all(r["manufacturerStatus"] == "factory-owner-declared" for r in rows))
        self.assertEqual(price_guides("packing cubes", page, marked(faq)), [])

    def test_accepts_explicit_indicative_table_and_rejects_conflicting_order_floor(self):
        rows = [["Indicative FOB Xiamen", "USD 2.20–6.80 per set", "Subject to materials and packaging."],
                ["Order floor", "500 units per design"]]
        page = {"url":URL, "checkedAt":STAMP, "kind":"product", "tables":[{"caption":"Planning only","rows":rows}]}
        row, = price_guides("ceramic mugs", page, marked())
        self.assertEqual((row["priceLow"],row["priceHigh"],row["currency"],row["unit"],row["minOrderQuantity"]),
                         (2.20,6.80,"USD","set",500))
        self.assertEqual(row["manufacturerStatus"], "factory-unconfirmed")
        rows.append(["Minimum order","1,000 sets"])
        self.assertEqual(price_guides("ceramic mugs", page, marked()), [])

    def test_uses_main_quoted_moq_and_current_offer_from_the_factory_publisher(self):
        product = {"@type":"Product","name":"11 oz Example Ceramic Mug",
                   "offers":{"@type":"Offer","seller":ORG,"url":URL,"price":"3.30","priceCurrency":"USD",
                             "priceValidUntil":"2027-01-01","availability":"https://schema.org/InStock"}}
        page = {"url":URL, "checkedAt":STAMP, "kind":"product",
                "passages":["Our factory manufactures this mug.", "For Pantone matching, minimum order is 1,000 pcs.",
                            "MOQ is 500 pcs per colour and capacity, or 1,000 pcs for Pantone matching."]}
        row, = price_guides("ceramic mugs", page, marked(product))
        self.assertEqual((row["minOrderQuantity"], row["priceLow"], row["currency"]), (500,3.30,"USD"))
        self.assertIn("1,000 pcs for Pantone matching", row["terms"])
        product["offers"]["priceValidUntil"] = "2026-01-01"
        self.assertEqual(price_guides("ceramic mugs", page, marked(product)), [])

    def test_public_unit_guide_rejects_reseller_and_keeps_unknown_minimum(self):
        page = {"url":URL, "checkedAt":STAMP, "kind":"product", "passages":[
                "Coastal Mug Manufacturer","Brand: Coastal Mug Manufacturer","Shanghai City, China",
                "Unit Price: US $ 0.30-0.55 / pack"]}
        details = "<p><strong>FOB port:</strong><br>Qingdao</p>"
        row, = price_guides("ceramic mugs",page,marked()+details)
        self.assertEqual((row["supplier"],row["priceLow"],row["priceHigh"],row["unit"],row["currency"]),
                         ("Coastal Mug Manufacturer",0.3,0.55,"pack","USD"))
        self.assertIn("FOB Qingdao",row["terms"])
        self.assertNotIn("minOrderQuantity",row)
        self.assertEqual(row["supplierRoleEvidence"]["recordUrl"],URL)
        row, = price_guides("ceramic mugs",page,marked()+"<p>MOQ: 50 packs</p>")
        self.assertEqual(row["minOrderQuantity"],50)
        self.assertEqual(price_guides("ceramic mugs",page,marked()+"<p>MOQ: 50 cartons</p>"),[])
        page["passages"].append("We are a trading company.")
        self.assertEqual(price_guides("ceramic mugs",page,marked()),[])

    def test_different_minimum_unit_or_different_json_product_is_not_a_rate(self):
        page = {"url":URL, "checkedAt":STAMP, "kind":"product", "passages":["Our factory produces ceramics.",
                 "MOQ is 200 packs."],"tables":[{"rows":[["Indicative FOB Xiamen","USD 1.50 per pack"],
                                                         ["Minimum order","200 cartons"]]}]}
        product = {"@type":"Product","name":"Cotton tote",
                   "offers":{"@type":"Offer","seller":ORG,"url":URL,"price":"3.30","priceCurrency":"USD",
                             "availability":"https://schema.org/InStock"}}
        self.assertEqual(price_guides("ceramic mugs",page,marked(product)),[])


if __name__ == "__main__":
    unittest.main()

from datetime import datetime, timezone
import unittest
from unittest.mock import patch
import json
import tempfile
import time
from pathlib import Path

import ali_variant_tables as options
import affiliate_export


TITLE="Example XY-22 Smart Electric Soldering Iron PD 100W"
URL="https://melovo.shop/3d-printers/example-xy-22-3256801234567890/"


def table(*rows, day="2 Dec 2026"):
    body = "".join(f"<tr><td>Color: {variant} / Plug Type: {plug} / Ships From: {country}</td>"
                   f"<td>{price}</td><td>$90.00</td><td>{stock}</td><td>Yes</td></tr>"
                   for variant,plug,country,price,stock in rows)
    return (f"<h1>{TITLE}</h1><h2>Product facts</h2><table>"
            "<tr><td>Product ID</td><td>3256801234567890</td></tr>"
            "<tr><td>Seller</td><td>Tools</td></tr><tr><td>Shipping cost</td><td>Free</td></tr>"
            "<tr><td>New-shopper deal</td><td>Yes</td></tr>"
            f"<tr><td>Data collected</td><td>{day}</td></tr></table>"
            "<h2>All options and prices</h2><table><tr><th>Option</th><th>Price</th>"
            f"<th>List price</th><th>Stock</th><th>Available</th></tr>{body}</table>")


class AliOptions(unittest.TestCase):
    base=("XY-22A-6 Tips","US","China Mainland","$24.20",20)

    def test_accessory_disguised_as_color_is_not_a_full_product(self):
        title="Compact Mechanical Gaming Keyboard with RGB Backlit Computer Hot Swappable"
        html=table(("Key Cap Puller","US","China Mainland","$1.00",7),
                   ("Blue Switch","US","China Mainland","$29.00",7)).replace(TITLE,title)
        row,=options.parse_options("mechanical keyboards",URL,html,"2026-12-16T12:00:00+00:00")
        self.assertEqual(row["price"],29)
        for name in ("Keycap Puller","Switch Tester","Key Cap Puller","Wrist Rest"):
            self.assertFalse(options.option_match("mechanical keyboards",title,name))
            self.assertTrue(options.option_match(name,name+" for Mechanical Keyboards",name))
        self.assertFalse(options.option_match("packing cubes","Packing Cubes","Organizer Bag only"))
        self.assertTrue(options.option_match("charging cable","USB charging cable","Cable only"))
        self.assertFalse(options.option_match("soldering iron","FNIRSI soldering iron","HS-02A only Toolbox"))

    def test_missing_eligibility_cannot_confirm_an_unrestricted_price(self):
        for value,expected in (("No","published"),("","unspecified"),("Not known","unspecified")):
            html=table(self.base).replace(">Yes</td></tr><tr><td>Data collected",">"+value+"</td></tr><tr><td>Data collected")
            row,=options.parse_options("Example XY-22A kit",URL,html,"2026-12-16T12:00:00+00:00")
            self.assertEqual(row["priceBasis"],expected)

    def parse(self,*rows,query="Example XY-22A kit",day="2 Dec 2026",url=URL):
        return options.parse_options(query,url,table(*rows,day=day),"2026-12-16T12:00:00+00:00")

    def test_option_must_be_bound_to_one_matching_row(self):
        row, = self.parse(self.base,("XY-22B-6 Tips","US","China Mainland","$2.00",4),
                          ("XY-22A-6 Tips","EU","China Mainland","$2.00",5),
                          ("XY-22A-6 Tips","US","United States","$2.00",6),
                          ("XY-22A-6 Tips","US","China Mainland","$2.00",0))
        self.assertEqual(row["price"],24.2)
        self.assertEqual(row["listPrice"],90)
        self.assertEqual(row["priceBasis"],"new-shopper")
        self.assertEqual(row["listingId"],"3256801234567890")
        self.assertEqual(row["optionValues"],{"Color":"XY-22A-6 Tips","Plug Type":"US","Ships From":"China Mainland"})
        self.assertNotIn("sku",row)
        self.assertTrue(row["newShopper"] and row["comparisonOnly"])
        self.assertEqual(row["shippingBanner"],"Free")
        self.assertEqual(row["shippingScope"],"listing")
        self.assertFalse({"shippingEstimate","salesTax","dutyTreatment","deliveredEstimate"} & row.keys())
        self.assertEqual(row["url"],"https://www.aliexpress.us/item/3256801234567890.html")

    def test_no_wrong_price_wrong_date_or_missing_option(self):
        for params in ({"day":"1 Jan 2024"},{"day":"17 Dec 2026"},{"url":URL.replace("7890","7899")},
                       {"query":"Example XY-22A 100W kit"},{"query":"Other XY-22A kit"},
                       {"query":"Example XY-22A 3 tips kit"}):
            self.assertEqual(self.parse(self.base,**params),[])
        self.assertEqual(self.parse(self.base,(*self.base[:3],"$31.00",1)),[])
        self.assertEqual(len(self.parse(self.base,query="Example XY-22A 6 tips kit")),1)

    def test_us_plug_aliases_require_one_explicit_selection(self):
        query="Example XY-22A-B US plug"
        def choice(plug):
            return ("XY-22A-B",plug,"China Mainland","$24.20",20)
        for plug in ("US","USA","US standard","USA Plug","US-Plug"):
            with self.subTest(plug=plug):
                row,=self.parse(choice(plug),query=query)
                self.assertEqual(row["optionValues"]["Plug Type"],plug)
                self.assertIn("Plug Type: "+plug,row["variant"])
                self.assertTrue(row["newShopper"] and row["comparisonOnly"])
        for plug in ("EU","US or EU","No US plug","USA / Plug: EU","USA / Plug: US"):
            self.assertEqual(self.parse(choice(plug),query=query),[])
        for field in ("Region","Warehouse","Plug case"):
            html=table(choice("USA")).replace("Plug Type",field)
            self.assertEqual(options.parse_options(query,URL,html,"2026-12-16T12:00:00+00:00"),[])

    def test_option_list_price_never_becomes_a_post_promo_offer(self):
        day="2026-12-16T12:00:00+00:00"
        for replacement in ("—","$0.00","$15.00","CA$82.00"):
            body=table(self.base).replace("$90.00",replacement)
            result,=options.parse_options("Example XY-22A kit",URL,body,day)
            self.assertNotIn("listPrice",result)
            self.assertEqual(result["price"],24.20)
        body=table(self.base).replace("Yes</td></tr><tr><td>Data collected","No</td></tr><tr><td>Data collected")
        row,=options.parse_options("Example XY-22A kit",URL,body,day)
        self.assertEqual(row["priceBasis"],"published")
        self.assertFalse(row["newShopper"])
        self.assertTrue(row["comparisonOnly"])
        self.assertEqual(options.parse_options("Example XY-22A kit",URL,body.replace("$24.20","—"),day),[])

    def test_family_lookups_preserve_the_exact_revision_and_adapter(self):
        rows=[self.base,("XY-22A-B","US","China Mainland","$18.65",9),
              ("XY-22A-B-100W","US","China Mainland","$42.80",12),
              ("XY-22B-K","US","China Mainland","$13.00",10),
              ("XY-22A-6 Tips-100W","US","China Mainland","$56.00",33)]
        for label,amount in (("XY-22A-B kit",18.65),("XY-22A-B-100W",42.80),
                             ("XY-22A-6 Tips-100W / US plug",56.00),("XY-22A 6 tips 100 watts",56.00)):
            term="Example "+label
            with self.subTest(term=term),patch.object(options,"search_catalog",side_effect=[[],[URL]]) as search, \
                 patch.object(options,"read_item",return_value=table(*rows)), \
                 patch.object(options,"now",return_value="2026-12-16T12:00:00+00:00"):
                row,=options.lookup(term,time.monotonic()+4,True)
                self.assertEqual(row["price"],amount)
                self.assertTrue(search.call_args.args[0].startswith("Example XY-22A"))
                self.assertEqual(search.call_args_list[0].args[0],term)
                self.assertNotEqual(search.call_args.args[0],term)

    def test_requested_color_pack_capacity_and_size_must_agree_with_selection(self):
        self.assertEqual(options.option_search_term("Blue cotton shirt XL"),"cotton shirt")
        for term,name,valid,invalid in (
                ("7 piece packing cubes","7-piece packing cubes","Seven-piece black","Six-piece black"),
                ("Seven-piece packing cubes","Packing cubes","7 pcs Black","6 pcs Black"),
                ("6 pcs blue packing cubes","Packing Cubes Travel Organizers","Blue 6pcs","Blue 3pcs"),
                ("6 pcs blue packing cubes","Packing Cubes Travel Organizers","Blue 6pcs","Red 6pcs"),
                ("cotton shirt XL","Cotton shirt XL XXL","XL","XXL"),
                ("64GB memory card","Memory Card 64 GB or 128 GB","64 GB","128 GB"),
                ("ceramic mug 350ml","Ceramic Mug 350ml","350 ml","300 ml")):
            with self.subTest(term=term):
                self.assertTrue(options.option_match(term,name,valid))
                self.assertFalse(options.option_match(term,name,invalid))

    def test_selected_option_resolves_shared_titles_without_borrowing_qualifiers(self):
        for query,title,valid,invalid in (
                ("Red ceramic mug","Red / Blue Ceramic Mug","Red",("Default","Red / Blue","Blue")),
                ("cotton shirt M","Cotton Shirt S/M/L","M",("L","S / M","Regular")),
                ("cotton shirt size S","Cotton Shirt S/M/L","S",("M","L","Regular")),
                ("running shoes US 8.5","Running shoes US 8.5 or US 9","US 8.5",
                 ("US 9","UK 8.5","US 8.5 / 9","9","Regular")),
                ("64 GB memory card","Memory Card 64 GB / 128 GB","64GB",("64GB or 128GB","128GB","Default")),
                ("7 piece packing cubes","Packing cubes 7 pcs or 12 pcs","7pcs",("7 / 12 pcs","12pcs","Default")),
                ("Example XY-22A","Example XY-22A / XY-22B Smart Tool","XY-22A",("Black","XY-22B","XY-22A / XY-22B"))):
            with self.subTest(query=query):
                self.assertTrue(options.option_match(query,title,valid))
                for selected in invalid:
                    self.assertFalse(options.option_match(query,title,selected),selected)
        self.assertTrue(options.option_match("grey mug","Gray Mug","Standard"))
        self.assertTrue(options.option_match("ceramic mug","Ceramic Mug","Red mug with lid"))
        self.assertFalse(options.option_match("ceramic mug","Ceramic Mug","Red / Charging cable"))
        self.assertFalse(options.option_match("Example XY-22A","Example XY-22A","XZ-66"))
        self.assertFalse(options.option_match("Example XY-22A","Example XY-22A","XY-22A / XY-22B"))
        self.assertEqual(options.option_search_term("7 piece blue packing cubes"),"packing cubes")
        self.assertEqual(options.option_search_term("Green tea 12 pack"),"Green tea")
        self.assertFalse(options.option_match("green tea","Black tea","Green"))

    def test_mixed_or_negated_plugs_and_short_sibling_options(self):
        query="Example XY-22A-B US plug"
        title="Example XY-22A-B Smart Tool"
        for selected in ("Kit C / Black / US plug","XY-22A-B / Kit C / Black / US plug",
                         "No US plug","EU / US plug","CN plug","Without US plug"):
            with self.subTest(selected=selected):
                self.assertFalse(options.option_match(query,title,selected))
        self.assertFalse(options.option_match("Example XY-22A-B",title,"CN plug"))

    def test_exact_model_in_shared_title_does_not_override_selected_suffix(self):
        title="Example XY-22A-B Smart Electric Kit"
        self.assertTrue(options.option_match("Example XY-22A-B",title,"XY-22A-B US plug"))
        self.assertFalse(options.option_match("Example XY-22A-B",title,"XY-22A-C US plug"))
        self.assertFalse(options.option_match("Example XY-22A-B",title,"XY-22A-B-100W US plug"))

    def test_shared_bundle_title_needs_an_explicit_matching_selection(self):
        query="FNIRSI HS-02A-B"
        for separator in (" ", " / ", " or "):
            title=query+separator+"HS-02A-C Soldering Iron"
            with self.subTest(title=title):
                self.assertTrue(options.option_match(query,title,"HS-02A-B / US plug"))
                for choice in ("Kit C","A","Black","US plug","HS-02A-C","HS-02A-B / Kit C"):
                    self.assertFalse(options.option_match(query,title,choice),choice)
        family="FNIRSI HS-02A / HS-02B Soldering Iron"
        self.assertTrue(options.option_match(query,family,"HS02A-B / US plug"))
        other="FNIRSI HS-02A-C / HS-02A-D Soldering Iron"
        self.assertFalse(options.option_match(query,other,"HS-02A-B / US plug"))
        self.assertFalse(options.option_match(query,family+" Replacement Tips","HS-02A-B"))

    def test_unambiguous_title_still_checks_short_options_and_pack_count(self):
        term="Example XY-22A-B"
        title=term+" Smart Electric Kit"
        for selected in ("Kit B","Black","US plug","XY-22A-B / 1pc"):
            self.assertTrue(options.option_match(term,title,selected),selected)
        for selected in ("Kit C","A / US plug","XY-22A-B / 2pcs","XY-22A-B / 1-3 pack"):
            self.assertFalse(options.option_match(term,title,selected),selected)
        self.assertFalse(options.option_match(term,title+" 2-pack","XY-22A-B"))
        self.assertTrue(options.option_match(term+" 2pcs",title,"XY-22A-B / 2pcs"))

    def test_bundle_family_hyphen_can_vary_but_not_plug_or_sibling(self):
        query="Example XY22A-B"
        self.assertTrue(options.option_match(query,TITLE,"XY-22A-B US plug"))
        self.assertTrue(options.option_match("Example XY-22A-B",TITLE,"XY22A-B US plug"))
        self.assertTrue(options.option_match(query+" EU plug",TITLE,"XY-22A-B EU plug"))
        for variant in ("XY-22A-C","XY-22A-B EU plug","XY-22A-B US plug / EU plug",
                        "XY-22A-B / XY-22A-C","XY-22A-B-100W"):
            with self.subTest(variant=variant):
                self.assertFalse(options.option_match(query,TITLE,variant))

    def test_other_stores_survive_many_low_promotional_options(self):
        other=URL.replace("3256801234567890","3256801234567891")
        one=table(*[(f"XY-22A-{n} Tips","US","China Mainland","$12.00",1) for n in range(1,15)])
        two=table(self.base).replace("Tools","Another store").replace("3256801234567890","3256801234567891")
        with patch.object(options,"search_catalog",return_value=[URL,other]), \
             patch.object(options,"read_items",return_value={URL:one,other:two}) as read, \
             patch.object(options,"now",return_value="2026-12-16T12:00:00+00:00"):
            rows=options.lookup("Example XY-22A kit",time.monotonic()+4)
        self.assertEqual(read.call_count,1)
        self.assertEqual(len(rows),10)
        self.assertEqual({r["store"] for r in rows},{"Tools","Another store"})
        self.assertEqual(rows[-1]["price"],24.20)
        self.assertTrue(all(r["comparisonOnly"] for r in rows))

    def test_selected_variants_do_not_overwrite_each_other(self):
        common=dict(title=TITLE+" kit",usId="3256801234567890",city="Portland, OR",currency="USD",
                    store="Example",shipping="0.00",quantity=1,pieces=1,eligibility="new shoppers",
                    onePerShopper=True,checkedAt=datetime.now(timezone.utc).isoformat())
        rows=[dict(common,variant=v,price=p) for v,p in
              [("XY-22A-6 Tips / US plug","32.00"),("XY-22A-B / US plug","26.00"),("XY-22B-K / US plug","11.00")]]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"storefront.json"
            path.write_text(json.dumps(rows))
            with patch.object(affiliate_export,"STORE_PAGE_FILE",path):
                offers=affiliate_export.store_pages("Example XY-22A kit","97201",1)
                self.assertEqual([r["price"] for r in offers],[26,32])

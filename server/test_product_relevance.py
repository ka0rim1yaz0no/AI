import unittest

from product_prices import matches


class ProductRelevanceTests(unittest.TestCase):
    def test_distinguish_whole_products_from_their_components(self):
        for query, direct, component in (
            ("mechanical keyboard", "Mechanical keyboard with PBT keycaps", "Mechanical keyboard keycaps"),
            ("ceramic mugs", "Ceramic mugs with lids", "Ceramic mug replacement lid"),
            ("wireless earbuds", "Wireless earbuds with charging case", "Wireless earbuds charging dock"),
            ("A1 drill", "A1 drill with battery", "A1 drill battery"),
            ("3D printer", "3D printer with filament", "3D printer filament"),
            ("3D printer", "3D printer, with filament", "3D printer, filament"),
            ("Adidas Samba", "Adidas Samba OG shoes", "Adidas Samba shoe laces"),
            ("iPhone 15", "iPhone 15 smartphone", "iPhone 15 LCD screen"),
            ("Galaxy S24", "Galaxy S24 smartphone", "Galaxy S24 tempered glass"),
            ("Galaxy S24", "Galaxy S24 smartphone", "Galaxy S24 protective case"),
            ("cotton makeup wipes", "Cotton makeup wipes for sensitive skin", "Cotton makeup wipes dispenser"),
        ):
            with self.subTest(query=query, component=component):
                self.assertTrue(matches(query, direct))
                self.assertFalse(matches(query, component))

    def test_components_can_be_the_search_target(self):
        for query, title in (
            ("mechanical keyboard keycaps", "PBT mechanical keyboard keycaps"),
            ("phone case for iPhone 15", "Silicone phone case for iPhone 15"),
            ("3D printer filament", "Blue 3D printer filament"),
            ("earbuds charging dock", "Wireless earbuds charging dock"),
            ("A1 drill bit", "A1 drill bits set"),
        ):
            with self.subTest(query=query):
                self.assertTrue(matches(query, title))

    def test_size_capacity_and_configuration_must_be_selected(self):
        for query, direct, other in (
            ("running shoes size 8", "Running shoes size 8", "Running shoes size 8.5"),
            ("Adidas Samba US 8", "Adidas Samba US 8 EU 40", "Adidas Samba US 8/9"),
            ("Galaxy S24 256GB", "Galaxy S24 256 GB", "Galaxy S24 128/256GB"),
            ("Galaxy S24 256GB", "Galaxy S24 256GB / 8GB RAM", "Galaxy S24 128GB expandable to 256GB"),
            ("iPhone 15 256GB", "iPhone 15, 256 GB", "iPhone 15 128GB"),
            ("iPhone 15 512GB", "iPhone 15 512GB", "iPhone 15 128GB/256GB/512GB"),
            ("1TB SSD", "SSD 1 TB", "SSD 1TB 2TB"),
            ("1TB SSD", "SSD 1 TB", "SSD 512GB / 1TB"),
            ("750ml water bottle", "Water bottle 750 ml", "Water bottle 500ml or 750ml"),
            ("4.5 inch display", "4.5-inch display", "5.4-inch display"),
            ("A1 drill", "A1 drill", "A1 Pro drill"),
            ("iPhone 15", "iPhone 15", "iPhone 15/16"),
            ("iPhone 15", "iPhone 15", "iPhone 15 (Pro Max)"),
            ("Galaxy S24", "Galaxy S-24", "Galaxy S24+"),
            ("Galaxy S24 Plus", "Galaxy S24+", "Galaxy S24"),
            ("Acme XY22A-B US plug", "Acme XY-22A-B US plug", "Acme XY-22A-C US plug"),
            ("Acme XY-22A-B US plug", "Acme XY-22A-B / US plug", "Acme XY-22A-B EU/US plug"),
            ("Acme XY-22A-B US plug", "Acme XY-22A-B with US plug", "Acme XY-22A-B without US plug"),
        ):
            with self.subTest(query=query, other=other):
                self.assertTrue(matches(query, direct))
                self.assertFalse(matches(query, other))

    def test_renewed_devices_do_not_undercut_regular_listings(self):
        for suffix in ("renewed", "gently used", "reconditioned", "second hand"):
            with self.subTest(suffix=suffix):
                self.assertFalse(matches("Galaxy S24", "Galaxy S24 " + suffix))
        self.assertTrue(matches("Galaxy S24 renewed", "Galaxy S24 renewed"))

    def test_color_variants_are_distinct_from_the_product_name(self):
        for query, direct, other in (
            ("black ceramic mug", "Black ceramic mug with white lid", "Black ceramic mug, white or green"),
            ("gray ceramic mug", "Grey ceramic mug", "Gray/blue ceramic mug"),
            ("green tea", "Green tea in a red tin", "Black tea in a green tin"),
            ("black pepper", "Black pepper in a green jar", "White pepper in a black jar"),
            ("white keyboard", "White keyboard with blue switches", "White or green keyboard"),
            ("black Galaxy S24 Plus", "Galaxy S24 Plus black", "Galaxy S24 Plus black or green"),
            ("black phone case", "Black phone case for white iPhone", "White phone case for black iPhone"),
            ("black mug", "Black coffee mug", "White mug with black lid"),
        ):
            with self.subTest(query=query):
                self.assertTrue(matches(query, direct))
                self.assertFalse(matches(query, other))

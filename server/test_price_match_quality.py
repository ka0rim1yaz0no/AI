import unittest

from product_prices import comparable, matches, pack_size


class PriceMatchQualityTests(unittest.TestCase):
    def test_compatibility_mentions_do_not_qualify_accessories(self):
        for query, title in (("yoga mat", "Cotton hand towel for yoga mat"),
                             ("yoga mat", "Yoga towel designed for yoga mats"),
                             ("phone case", "Magnetic ring compatible with any phone case"),
                             ("LED strip light", "Self adhesive tape for LED strip lights"),
                             ("FNIRSI HS-02A kit", "FNIRSI HS-02A kit without soldering iron, tips only")):
            with self.subTest(title=title):
                self.assertFalse(matches(query, title))

    def test_accessory_itself_can_be_requested(self):
        for query, title in (("phone case", "Silicone Case for iPhone 17"),
                             ("phone case", "Phone Case Back Cover for iPhone 17"),
                             ("yoga mat", "Yoga Mat for Beginners"),
                             ("yoga mat towel", "Cotton Yoga Mat Towel for Hot Yoga"),
                             ("tape for LED strip lights", "Self Adhesive Tape for LED Strip Lights")):
            with self.subTest(title=title):
                self.assertTrue(matches(query, title))

    def test_pack_count_has_to_identify_a_single_quantity(self):
        for label in ("Makeup Wipes 10/30 wipes", "Makeup wipes 10 to 30 wipes",
                      "Makeup wipes 10, 20 or 30 wipes", "Makeup Wipes 10–30 count",
                      "Makeup wipes 1 pc/3 pcs", "Makeup wipes 1pc / 3-pack",
                      "Makeup Wipes 2 packs of 25"):
            with self.subTest(label=label):
                self.assertIsNone(pack_size(label, query="makeup wipes"))
        self.assertEqual(pack_size("Makeup wipes (30 wipes)", query="makeup wipes"), 30)
        self.assertFalse(matches("makeup wipes 30-pack", "Makeup wipes 10/30 wipes"))

    def test_count_size_and_standard_are_insufficient_model_evidence(self):
        for label in ("Cotton Makeup Wipes 30pc", "Body Soap 12oz 1pc", "HDMI2 Cable 4K 2-pack",
                      "A4 Letter Paper 1 pack", "Power Bank 5000mAh 1pc"):
            row = {"title":label,"packQuantity":1}
            with self.subTest(label=label):
                self.assertFalse(comparable(row, row))
        named = {"title":"Fabrikam XP291 replacement cartridge 1pc","packQuantity":1}
        self.assertTrue(comparable(named, named))
        self.assertFalse(comparable(dict(named, mpn="ABC29"), dict(named, mpn="DEF29")))

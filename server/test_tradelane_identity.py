import unittest

from tradelane_identity import filter_product_matches, possible_book_title


class ProductMatchTests(unittest.TestCase):
    def test_related_merchandise_cannot_set_the_product_price_or_delivery(self):
        offer = {"variant": "Popular Title: Wingleader enamel pin", "recordUrl":"https://example.com/pin",
                 "priceRole":"merchant-retail-ask"}
        dossier = {"observations":[offer],"facts":[{**offer, "priceRole":"merchant-checkout-delivered-price"}],"attempts":[]}
        filter_product_matches(dossier, "Popular Title")
        self.assertEqual([dossier["observations"],dossier["facts"]],[[],[]])
        self.assertEqual(dossier["attempts"][0]["status"],"different product or edition")
        intended = {"observations":[offer],"facts":[],"attempts":[]}
        filter_product_matches(intended,"Popular Title enamel pin")
        self.assertEqual(intended["observations"],[offer])

    def test_exact_isbn_not_shared_words_and_included_accessories(self):
        sale = {"variant":"Example book · hardcover","marketplace":"pangobooks-us","isbn":"9781649376169",
                "standardCopyConfirmed":True,"priceRole":"marketplace-completed-sale"}
        paperback = {"variant":"Example book · paperback","gtin":"9780140327243","priceRole":"merchant-retail-ask"}
        hardcover = {**paperback, "variant":"Example book · hardcover","gtin":sale["isbn"]}
        dossier = {"facts":[sale],"observations":[paperback,hardcover],"attempts":[]}
        filter_product_matches(dossier,"Example book")
        self.assertEqual(dossier["observations"],[hardcover])
        box = {"variant":"Meter X3 with carrying case","priceRole":"merchant-retail-ask"}
        dossier = {"facts":[],"observations":[box],"attempts":[]}
        filter_product_matches(dossier,"Meter X3")
        self.assertEqual(dossier["observations"],[box])
        self.assertTrue(possible_book_title("An Example Title"))
        self.assertFalse(possible_book_title("Meter X3"))

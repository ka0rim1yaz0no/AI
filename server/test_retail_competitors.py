from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

from retail_competitors import ebay_rows, ebay_family_rows


STAMP = "2026-11-10T01:23:45+00:00"
URL = "https://www.ebay.com/itm/123456789123"
CAMPAIGN = "&mkevt=1&mkcid=1&mkrid=711-53200-19255-0&campid=1234567890&customid=mcp-US&toolid=10049"


def offer(title="Sample 6 Piece Packing Cube Set for travel", **values):
    return {"url":URL+"?_skw=packing+cubes&hash=item123"+CAMPAIGN, "price":11.09,
            "title":title, "currency":"USD", "ships_from":"US", "shipping_cost":0,
            "delivery_days":"2-4", **values}


def payload(*rows, term="packing cubes", **other):
    return {"country":"US", "currency":"USD", "query":term, "ebay_results":list(rows),
            "results":[offer(price=1.99)], **other}


class CompetitorOffers(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("retail_competitors.now", return_value=STAMP))

    def rows(self, *items, term="packing cubes", family=False):
        method = ebay_family_rows if family else ebay_rows
        return method(term, payload(*items, term=term), STAMP)

    def test_asking_price_shipping_pack_and_evidence_are_scoped(self):
        result, = self.rows(offer())
        self.assertEqual(result["url"], URL)
        self.assertEqual(result["referralUrl"], offer()["url"])
        self.assertEqual(result["checkedAt"], STAMP)
        self.assertEqual(result["priceBasis"], "asking")
        self.assertEqual(result["sourceMethod"], "OneFindMe")
        self.assertNotIn("condition", result)
        self.assertEqual(self.rows(offer(condition="new"))[0]["condition"], "new")
        self.assertEqual(result["packQuantity"], 6)
        self.assertEqual(result["countBasis"], "piece")
        self.assertEqual(result["price"], 11.09)
        self.assertEqual(result["shippingUS"], 0)
        self.assertEqual(result["priceWithUSShipping"], 11.09)
        self.assertEqual(result["shipsFrom"], "US")
        self.assertFalse(set(result) & {"seller","tax","duty","shippingEstimate","shippingPostalCode",
                                        "priceWithShipping","soldPrice","recentSales"})

    def test_country_only_freight_unknown_is_not_free(self):
        first, second = self.rows(offer(shipping_cost=None), offer(price=19.99, shipping_cost=5.65,
                                                                url=URL[:-1]+"4", ships_from="CN"))
        self.assertFalse(set(first) & {"shippingUS","priceWithUSShipping"})
        self.assertEqual(second["priceWithUSShipping"], 25.64)
        self.assertEqual(second["shipsFrom"], "CN")
        for value in (-2, True, "0", 0.008, float("inf"), float("nan")):
            row, = self.rows(offer(shipping_cost=value))
            self.assertNotIn("priceWithUSShipping", row)

    def test_wrong_market_currency_query_and_old_response_are_rejected(self):
        for changes in ({"query":"Travel"}, {"country":"CA"}, {"currency":"EUR"}, {"ebay_results":[offer()]*21},
                        {"ebay_results":None}, {"ebay_results":[]}, {"ebay_results":[None, 3, {}, False]}):
            self.assertFalse(ebay_rows("packing cubes", payload(offer(), **changes), STAMP))
        for delta in (-3600, 2):
            when = (datetime.fromisoformat(STAMP)+timedelta(seconds=delta)).isoformat()
            self.assertFalse(ebay_rows("packing cubes",payload(offer()),when))
        self.assertFalse(ebay_rows("packing cubes",payload(offer()),"n/a"))
        self.assertFalse(self.rows(offer(currency="AUD")))

    def test_direct_variation_link_and_unsafe_urls(self):
        var = URL+"?var=12345678909"
        result, = self.rows(offer(url=var+CAMPAIGN))
        self.assertEqual(result["url"], var)
        self.assertEqual(result["referralUrl"], var+CAMPAIGN)
        for url in ("http://www.ebay.com/itm/123456789123", "https://www.ebay.com/sch", None, 5,
                    "https://www.ebay.com.evil.example/itm/123456789123", "https://user@www.ebay.com"+URL[20:],
                    var+"&var=12345678909", URL+"?itemid=987654321098", URL+"?var=none"):
            self.assertFalse(self.rows(offer(url=url)))
        result, = self.rows(offer(url=var+CAMPAIGN+"&redirect=https://example.com"))
        self.assertNotIn("referralUrl", result)
        self.assertFalse(self.rows(offer(item_id="123456789199")))

    def test_tracking_duplicates_and_conflicts(self):
        self.assertEqual(len(self.rows(offer(),offer(url=URL))),1)
        for conflict in ({"price":11.19},{"shipping_cost":5.50},{"ships_from":"CN"},
                         {"url":URL+"?var=12345678909"}):
            self.assertFalse(self.rows(offer(), offer(**conflict), offer()))
        for amount in (0, True, -1, 0.003, "4.00", float("nan"), float("inf"), 10**80):
            self.assertFalse(self.rows(offer(price=amount)))

    def test_no_accessories_wrong_siblings_or_family_pricing(self):
        model = "Sample XY-02A-B"
        exact = offer("Sample XY-02A-B Electric soldering iron")
        family = offer("Sample XY-02 Smart soldering iron", url=URL[:-1]+"1")
        direct, = self.rows(exact,family,term=model)
        self.assertEqual(direct["title"], exact["title"])
        related, = self.rows(exact,family,term=model,family=True)
        self.assertEqual(related["title"], family["title"])
        self.assertEqual(related["matchScope"], "family")
        self.assertTrue(related["comparisonOnly"])
        for title in ("Sample XY-02B iron", "Sample XY-02A-B-100W iron", "Sample XY-02A-B spare heads",
                      "Sample XY-02A/B iron", "Sample XY-02A-B XY-02B soldering iron", "Sample XY-02 iron tips",
                      "Sample XY-02A-B Tips Only", "Sample XY-02A-B replacement adapter"):
            for context in (True, False):
                self.assertFalse(self.rows(offer(title),term=model,family=context), title)
        self.assertFalse(self.rows(family,term=model+" US plug",family=True))
        self.assertFalse(self.rows(family,term="XY-02A-B",family=True))

    def test_disallow_spam_price_conditions_and_ambiguous_offers(self):
        for title in ("Shipping boxes for moving, packing, storage", "New shoppers only packing cubes",
                      "Packing cubes choose your size", "Packing cubes example@example.com", "Used packing cubes",
                      "Damaged packing cubes", "Packing cubes case only", "Packing cubes with coupon required"):
            self.assertFalse(self.rows(offer(title)),title)
        for flags in ({"condition":"used"},{"available":False},{"buying_option":"AUCTION"}):
            self.assertFalse(self.rows(offer(**flags)))

    def test_separate_pack_and_categories(self):
        self.assertFalse(self.rows(offer(),term="packing cubes 5 pieces"))
        for term,title in (("makeup wipes","Peach Makeup Removing Wipes 30 Count"),
                           ("ceramic mugs","Blue ceramic mug"),
                           ("mechanical keyboard","Mechanical keyboard wired 104 keys")):
            result, = self.rows(offer(title),term=term)
            self.assertEqual(result["title"],title)
        self.assertFalse(self.rows(offer("Mechanical Keyboard Keycap Set"),term="mechanical keyboard"))
        self.assertFalse(self.rows(offer("AeroPress Stainless Steel Coffee Organizer Stand Premium Steel Clear Original"),
                                   term="AeroPress Original"))
        self.assertTrue(self.rows(offer("AeroPress Original Coffee Press with Paper Filters"), term="AeroPress Original"))
        self.assertTrue(self.rows(offer("AeroPress Paper Filters"), term="AeroPress paper filters"))

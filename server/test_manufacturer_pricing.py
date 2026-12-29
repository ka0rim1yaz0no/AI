from unittest import TestCase

from manufacturer_pricing import manufacturer_prices
from sources import now


def offer(**values):
    return dict({"supplier":"Factory A","title":"Hiking socks","url":"https://factory.example/socks",
                 "manufacturerStatus":"manufacturer-declared","manufacturerUrl":"https://factory.example/",
                 "manufacturerAddressCountry":"CN","country":"CN","currency":"USD","gtin":"0123456789012",
                 "recordLocator":"Product.manufacturer, offer 1","unit":"pair","tierMinQuantity":10,
                 "minOrderQuantity":10,"price":"1.25","incoterm":"FOB Ningbo","checkedAt":now()}, **values)


class ManufacturerPrices(TestCase):
    def test_dealer_never_outranks_factory(self):
        rows = [offer(manufacturerStatus=role, price="0.10") for role in
                ("reseller-declared","trading-company","factory-unconfirmed","factory-owner-declared")]
        rows.extend([offer(),offer(supplier="Factory B",url="https://maker.example/socks",
                                  manufacturerUrl="https://maker.example/",price="1.10")])
        result = manufacturer_prices(rows,[],None)
        lowest, = result["offers"]
        self.assertEqual((lowest["supplier"],lowest["quantity"],lowest["goodsLow"],lowest["supplierCount"]),
                         ("Factory B",10,"11.00",2))
        self.assertFalse(result["guides"])

    def test_exact_tier_only_and_no_disputed_or_stale_offer(self):
        rows = [offer(tierMaxQuantity=99),offer(tierMinQuantity=100,price=".75",appliesToQuantity=True)]
        self.assertEqual(manufacturer_prices(rows,[],None)["offers"][0]["goodsLow"],"12.50")
        self.assertEqual(manufacturer_prices(rows,[],100)["offers"][0]["goodsLow"],"75.00")
        self.assertFalse(manufacturer_prices(rows,[],1)["offers"])
        self.assertFalse(manufacturer_prices([offer(),offer(price=2)],[],None)["offers"])
        for rejected in (offer(publishedDate="2000-01-01"),offer(manufacturerUrl=None),
                         offer(manufacturerAddressCountry="GB"),offer(availabilityStatus="out-of-stock")):
            self.assertFalse(manufacturer_prices([rejected],[],None)["offers"])

    def test_separate_units_lots_terms_and_missing_identity(self):
        rows = [offer(),offer(unit="carton"),offer(minOrderQuantity=20),offer(gtin=None),
                offer(incoterm="EXW"),offer(currency="CNY")]
        result = manufacturer_prices([dict(r,url=r["url"]+str(i)) for i,r in enumerate(rows)],[],None)
        self.assertEqual(len(result["offers"]),len(rows))
        self.assertTrue(all(r["supplierCount"]==1 for r in result["offers"]))

    def test_guide_only_at_published_quantity_and_currency(self):
        guide = offer(manufacturerStatus="factory-owner-declared",priceLow="0.30",priceHigh="0.55")
        sample = manufacturer_prices([], [guide], None)
        self.assertFalse(sample["offers"])
        self.assertEqual((sample["guides"][0]["goodsLow"],sample["guides"][0]["goodsHigh"]),("3.00","5.50"))
        for bad in (dict(guide,currency=None),dict(guide,minOrderQuantity=None),
                    dict(guide,manufacturerStatus="factory-unconfirmed"),dict(guide,manufacturerStatus="reseller-declared")):
            self.assertFalse(manufacturer_prices([], [bad], None)["guides"])
        self.assertFalse(manufacturer_prices([], [guide], 50)["guides"])

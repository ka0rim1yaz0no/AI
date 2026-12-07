import unittest
from unittest.mock import patch

import china_retail
from sources import SourceError


ROOT = "https://m.shanghai9.com"
URL = ROOT + "/en_m/example-single-malt.html"
POLICY = """
Payment &amp; Delivery
<table>
<tr><td></td><td>Shipping Time</td><td>Shipping Fee</td></tr>
<tr><td>Shanghai Downtown Area<br>Order Value &ge; 500</td><td>Next day</td><td>FREE</td></tr>
<tr><td>Shanghai Downtown Area<br>Order Value &lt; 500</td><td>20</td></tr>
<tr><td>Shanghai Outer Districts</td><td>40</td></tr>
</table>
<p>We now accept cash on delivery for orders in most major cities China-wide.</p>
<p>Other payment methods are bank transfer (China bank accounts in RMB only).</p>
"""


def listing(price="130.00", size="700ml", stamp="In stock"):
    return f"""
    <link rel="canonical" href="{URL}" />
    <form method="post" id="product_addtocart_form">
      <input type="hidden" name="product" value="582" />
      <h1>Example Single Malt (700 mL)</h1>
      <p class="availability in-stock">Availability: <span>{stamp}</span></p>
      <span class="price" id="old-price-582">CN¥175.00</span>
      <span class="price" id="product-price-582">CN¥{price}</span>
    </form>
    <table id="product-attribute-specs-table"><tr><th class="label">Size</th><td>{size}</td></tr></table>
    <span class="price" id="product-price-583">CN¥8.00</span>
    """


class ChinaRetailTest(unittest.TestCase):
    def observations(self, name="Example Single Malt 700ml", product=None, policy=POLICY, rules="User-agent: *"):
        pages = {ROOT + "/robots.txt": rules, URL: product or listing(), china_retail.DELIVERY: policy}
        with patch("china_retail.read_public", side_effect=lambda url, **_: (url, pages[url])), patch("china_retail.pace"):
            return china_retail.observations(URL, name)

    def test_keeps_domestic_price_and_shipping_scope_separate(self):
        price, rate = self.observations()
        self.assertEqual((price["value"], price["country"], price["sku"], price["packSize"]), ("CNY 130.00", "CN", "582", "700ml"))
        self.assertEqual((rate["priceRole"], rate["value"], rate["recordUrl"]), ("china-domestic-shipping", "CNY 20.00", china_retail.DELIVERY))
        self.assertTrue(all(row["displayOnly"] and not row["useForCost"] for row in (price, rate)))
        self.assertIn("under CNY 500", rate["conditions"])

    def test_published_free_tier_covers_only_eligible_domestic_order(self):
        _, rate = self.observations(product=listing(price="520.00"))
        self.assertEqual(rate["value"], "CNY 0.00")
        self.assertIn("at least CNY 500", rate["conditions"])

    def test_rejects_variant_stock_and_price_conflicts(self):
        self.assertFalse(self.observations("Example Single Malt 750ml"))
        self.assertFalse(self.observations(product=listing(size="750ml")))
        self.assertFalse(self.observations(product=listing(stamp="Out of stock")))
        conflict = listing().replace("</form>", '<span id="product-price-582">CN¥129.00</span></form>')
        self.assertFalse(self.observations(product=conflict))

    def test_rejects_unverified_market_or_disallowed_page(self):
        with self.assertRaises(SourceError):
            self.observations(policy="<html>Unknown destination</html>")
        with self.assertRaises(SourceError):
            self.observations(rules="User-agent: *\nDisallow: /en_m/")
        for candidate in ("https://shanghai9.com.example/en_m/example-single-malt.html",
                          "http://m.shanghai9.com/en_m/example-single-malt.html",
                          "https://m.shanghai9.com/en_m/catalogsearch/result/?q=smirnoff",
                          "https://m.shanghai9.com/en_m/example-single-malt.html?token=x"):
            self.assertFalse(china_retail.accepts(candidate))


if __name__ == "__main__":
    unittest.main()

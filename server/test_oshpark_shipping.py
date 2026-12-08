import unittest
from unittest.mock import patch

from cn_market_charts import ChartPage
from sources import SourceHTTPError
import oshpark_shipping as osh


class PublishedBoardShipping(unittest.TestCase):
    checked = "2026-12-08T12:12:00+00:00"
    product = f"""<h3>{osh.NAME}</h3><p>2 layer board of 0.61 x 0.83 inches Total Price: $2.50</p>
        <p>This is only compatible with the NTSC model.</p><a href="/projects/{osh.PROJECT}/order">Order Board</a>"""
    services = f"""<p>US boards are {osh.WORLD}</p><h2>Two Layer Boards</h2><table><tr>
        <td>Prototype</td><td>$5 per square inch, per set of 3</td></tr></table>"""
    shipping = f"""<p>{osh.ORIGIN}</p><h3>International orders</h3><table><tr><th>Tracking</th></tr>
        <tr><td>International First Class</td><td>No</td><td>$0</td></tr></table>"""

    def observe(self, product=None, services=None, shipping=None, stamp=None):
        pages = {osh.PRODUCT:product or self.product, osh.FABRICATION:services or self.services,
                 osh.SHIPPING:shipping or self.shipping}
        def source(url):
            item = pages[url]
            if isinstance(item, Exception):
                raise item
            return ChartPage(item).root, stamp or self.checked
        with patch.object(osh, "fetch", side_effect=source):
            return osh.observations("OSH Park " + osh.NAME, "US_CN", as_of=self.checked)

    def test_exact_before_duties_set_and_evidence(self):
        rows, attempts = self.observe()
        self.assertEqual([(r["priceRole"], r["value"]) for r in rows],
                         [("merchant-retail-ask","USD 2.50"),(osh.FREIGHT,"USD 0.00"),(osh.BEFORE_DUTIES,"USD 2.50")])
        self.assertTrue(all(r["quantity"] == 1 and r["packQuantity"] == 3 for r in rows))
        self.assertEqual({x["recordUrl"] for x in rows[-1]["calculationInputs"]}, set((osh.PRODUCT,osh.FABRICATION,osh.SHIPPING)))
        self.assertEqual({r["status"] for r in attempts},{"confirmed"})

    def test_requires_current_exact_product_and_pack(self):
        self.assertFalse(osh.eligible("OSH Park ColecoVision Composite Video Board v1", "US_CN"))
        self.assertFalse(osh.eligible(osh.NAME, "CN_US"))
        for inputs in ({"product":self.product.replace(osh.PROJECT, "ANOTHER")},
                       {"services":self.services.replace("set of 3", "set of 10")},
                       {"stamp":"2026-12-06T20:00:00Z"}):
            self.assertEqual(self.observe(**inputs)[0], [])

    def test_freight_requires_international_zero_and_no_country_exception(self):
        rows, _ = self.observe(services=self.services + "<p>Mainland China orders have a surcharge.</p>")
        self.assertEqual([r["priceRole"] for r in rows], ["merchant-retail-ask"])
        for terms in [self.shipping.replace("International orders", "Domestic orders"),
                      self.shipping.replace("$0","$2"), self.shipping + "<p>China shipments are suspended.</p>",
                      SourceHTTPError(403)]:
            rows, attempts = self.observe(shipping=terms)
            self.assertEqual([r["priceRole"] for r in rows], ["merchant-retail-ask"])
            self.assertTrue(any(r["status"] != "confirmed" for r in attempts))

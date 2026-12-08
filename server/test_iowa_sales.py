import os
import unittest
from datetime import date
from unittest.mock import patch

import iowa_sales as ia


class IowaWholesaleRecords(unittest.TestCase):
    name = "Tito's Handmade Vodka 750 mL"
    stamp = "2026-12-08T11:00:00+00:00"
    catalog = """<h3>January 2027</h3><a href="/assets/media/future.csv">CSV Price File</a>
        <h3>December 2026</h3><a href="/assets/media/current.csv">CSV Price File</a>
        <h3>November 2026</h3><a href="/assets/media/older.csv">CSV Price File</a>"""
    columns = "Item number,Barcode,Description,Bottle size (ml),Case quantity,Bottle price,Case price,Proof\n"
    row = "38176,619947000020,Titos Handmade Vodka,750,12,15.00,180.00,80\n"
    cells = ["38176","Titos Handmade Vodka","750 mL","14,432","19,891","American Vodkas","Permanent","Recent Deliveries"]

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))

    def snapshot(self, cells=None, day="December 8, 2026"):
        return (f"<strong>Data is current as of {day}</strong><p>Spirits delivered to Iowa Class “E” liquor licensees in the last 14 days.</p>"
                + "<table><tr>" + "".join(f"<th>{c}</th>" for c in ia.DELIVERY_HEAD) + "</tr><tr>"
                + "".join(f"<td>{c}</td>" for c in (cells or self.cells)) + "</tr></table>")

    def reports(self, csv=None, snapshot=None):
        pages = {ia.HOST+"/robots.txt":"", ia.CATALOG:self.catalog, ia.HOST+"/assets/media/current.csv":csv or (self.columns+self.row),
                 ia.INVENTORY+"?search=Titos+Handmade+Vodka":snapshot or self.snapshot()}
        with patch.object(ia, "fetch", side_effect=lambda url, *args, **kwargs:pages[url]), patch.object(ia,"now",return_value=self.stamp):
            return ia.observations(self.name, "CN_US", self.stamp)

    def test_exact_schedule_and_independent_wholesale_count(self):
        price, count = self.reports()
        self.assertEqual((price["value"], price["unit"], price["expiresAt"]), ("USD 15.00", "USD per bottle", "2026-12-31"))
        self.assertEqual((count["quantity"],count["periodStart"],count["periodEnd"]), (19891,"2026-11-25","2026-12-08"))
        self.assertFalse(price["useForCost"])
        self.assertNotEqual(price["recordUrl"], count["recordUrl"])
        self.assertEqual(len(self.reports(snapshot=self.snapshot(day="January 1, 2027"))), 1)

    def test_ambiguity_wrong_measure_and_conflicting_rows(self):
        self.assertFalse(ia.eligible("my supplier vodka 750 mL"))
        self.assertFalse(ia.eligible("Titos Handmade Vodka 6-pack"))
        for lines in (self.row.replace(",750,", ",375,"), self.row + self.row.replace("38176","88888")):
            with self.subTest(lines=lines):
                self.assertEqual(self.reports(csv=self.columns+lines), [])
        self.assertEqual(len(self.reports(snapshot=self.snapshot(cells=["99999",*self.cells[1:]]))), 1)

    def test_fails_closed_on_wrong_month_origin_or_noncanonical_amount(self):
        self.assertIsNone(ia.price_file(self.catalog, date(2027, 3, 1)))
        self.assertIsNone(ia.price_file(self.catalog.replace("/assets/media/current.csv", "https://external.com/rates.csv"), date(2026,12,1)))
        self.assertEqual(self.reports(csv=self.columns + self.row.replace("15.00","1e2")), [])

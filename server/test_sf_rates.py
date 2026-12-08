import hashlib
import os
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import sf_rates
from sources import SourceError


STAMP = "2026-12-08T11:54:00+00:00"
PDF = b"%PDF-1.4\nreviewed test tariff\n"
REVISED = sf_rates.TARIFF.replace("d47b68236d174adea90e2ba383d072001488926341242949632","a"*48)


def index(url=sf_rates.TARIFF, year=2026):
    return (f'<a href="{url}?downloadName=Mainland+rates">'
            f'<div class="title">{year}年中国内陆出口</div>'
            '<div class="sub_title">国际标快&amp;国际特惠公布价格表</div></a>')


FUEL = """<table>
<tr><td rowspan="3">生效期</td><td colspan="4">燃油附加费费率</td></tr>
<tr><td colspan="2">欧美以外国家和地区付款的进出口业务</td><td rowspan="2">欧美国家付款的进出口业务</td><td rowspan="2">适用产品</td></tr>
<tr><td>中国内地</td><td>中国香港，澳门，台湾地区及亚洲等地区付款的进出口业务</td></tr>
<tr><td rowspan="2">2026年12月7日-12月13日</td><td>39.00%</td><td>31.75%</td><td>16.00%</td><td>国际标快+</td></tr>
<tr><td>31.75%</td><td>26.75%</td><td>16.00%</td><td>国际标快、国际特惠</td></tr>
<tr><td rowspan="2">2026年11月30日-12月6日</td><td>40.00%</td><td>35.50%</td><td>17.25%</td><td>国际标快+</td></tr>
<tr><td>35.50%</td><td>35.50%</td><td>17.25%</td><td>国际标快、国际特惠</td></tr>
</table>"""


class SFRateReferences(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}))
        self.enterContext(patch.object(sf_rates,"now",return_value=STAMP))
        self.enterContext(patch.object(sf_rates,"TARIFF_DIGEST",hashlib.sha256(PDF).hexdigest()))
        self.docs = {sf_rates.INDEX:index(), sf_rates.FUEL:FUEL, sf_rates.TARIFF:PDF}
        self.read = self.enterContext(patch.object(sf_rates,"fetch_record",side_effect=lambda url, deadline, **kwargs: self.docs[url]))

    def lookup(self):
        return sf_rates.lookup_sf_benchmark("CN_US", "Ceramic cup", "Ship from China to the USA")

    def test_published_pdf_pin_payer_shipping_service_and_decimal_subtotal(self):
        base, fuel, total = self.lookup()["rows"]
        self.assertEqual(base["recordUrl"], sf_rates.TARIFF+"#page=4")
        self.assertEqual(base["amount"],"299.00")
        self.assertIn("0.5 kg > Zone 6", base["recordLocator"])
        self.assertEqual((fuel["value"],fuel["effectiveDate"],fuel["expiresAt"]),
                         ("31.75%","2026-12-07T00:00:00+08:00","2026-12-13T23:59:59+08:00"))
        self.assertEqual(total["amount"], "393.93")
        self.assertEqual(total["shippingRole"], "carrier-shipping-benchmark")
        self.assertEqual(total["status"], "calculated")
        self.assertTrue(all(r["displayOnly"] and r["useForCost"] is False for r in (base, fuel, total)))
        self.assertTrue(any(c.args[0] == sf_rates.TARIFF and c.kwargs.get("pdf") is True for c in self.read.call_args_list))

    def test_current_index_revision_or_changed_bytes_leave_no_monetary_quote(self):
        self.docs[sf_rates.INDEX]=index(REVISED)
        report=self.lookup()
        self.assertEqual([r["value"] for r in report["rows"]], ["31.75%"])
        self.assertIn("base freight is pending verification",report["reason"])
        self.assertTrue(any(a["url"]==REVISED and a["status"]=="unavailable" for a in report["attempts"]))
        self.assertFalse(any(c.args[0]==sf_rates.TARIFF for c in self.read.call_args_list))
        self.docs.update({sf_rates.INDEX:index(),sf_rates.TARIFF:b"%PDF-1.4\nchanged rate"})
        self.assertEqual([r["value"] for r in self.lookup()["rows"]],["31.75%"])

    def test_fuel_requires_the_matching_china_calendar_window_and_column(self):
        self.assertEqual(sf_rates.mainland_paid_fuel(FUEL,date(2026,12,8)),
                         (date(2026,12,7),date(2026,12,13),Decimal("31.75")))
        for document, day in ((FUEL,date(2026,12,14)),(FUEL.replace("中国内地","Asia"),date(2026,12,8)),
                              (FUEL.replace("国际标快、国际特惠","国际标快"),date(2026,12,8))):
            with self.assertRaises(SourceError):
                sf_rates.mainland_paid_fuel(document,day)
        with patch.object(sf_rates,"now",return_value="2026-12-13T16:03:00+00:00"):
            report=self.lookup()
        self.assertEqual([r["shippingRole"] for r in report["rows"]],["carrier-base-tariff"])
        self.assertIn("fuel surcharge remains pending",report["reason"])
        with patch.object(sf_rates,"now",return_value="2026-12-06T16:03:00+00:00"):
            fuel=self.lookup()["rows"][1]
        self.assertEqual(fuel["observationDate"],"2026-12-06")
        self.assertEqual(fuel["effectiveDate"],"2026-12-07T00:00:00+08:00")

    def test_wrong_lane_ineligible_contents_and_other_modes_stay_offline(self):
        for direction, variant, query in (("US_CN","Cup","Find shipping"), ("CN_US","Wine","Find shipping"),
                                           ("CN_US","Single malt Scotch whisky","Find shipping"),
                                           ("CN_US","Camera batteries","Find shipping"), ("CN_US","Cup","Ship from Macau"),
                                           ("CN_US","Cup","Ship by ocean freight"), ("CN_US","Cup","Ship with FedEx"),
                                           ("CN_US","Cup","Ship 3 cartons")):
            with self.subTest(query=query,variant=variant):
                self.assertIsNone(sf_rates.lookup_sf_benchmark(direction,variant,query))
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            self.assertIsNone(self.lookup())
        self.read.assert_not_called()

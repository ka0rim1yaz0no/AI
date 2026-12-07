import unittest
from unittest.mock import patch

import conversation
import freight_worksheet as fw


STAMP = "2026-12-08T08:00:00+00:00"
RECORD = """Freight worksheet
service: Fixture Express
mode: Express
direction: CN_US
origin: Shenzhen
destination: Chicago
source: Operator's authorized test quote X-1
date: 2026-11-29
expiry: 2026-12-15
scope: door-to-door
units: 20
cartons: 2
dimensions: 40.1 x 30 x 25 cm
weight: 4.1 kg
divisor: 5000 cm3/kg
dimension rounding: up 1 cm
weight rounding: up 0.5 kg
billing: per carton
rate: USD 3.50/kg
minimum charge: 0
coverage: base only
conditions: Fixture rate for the indicated lane, exclusive of insurance and import charges."""


class FreightWorksheetTests(unittest.TestCase):
    def test_per_carton_dimensional_and_actual_dominate_independently(self):
        _, q=fw.calculate(RECORD,"CN_US",STAMP)
        self.assertFalse(q["completeTransport"])
        self.assertEqual((q["cost"],dict(q["observations"])["Billable quantity"]),("45.50","13 kg"))
        actual=RECORD.replace("4.1 kg","9.01 kg")
        self.assertEqual(fw.calculate(actual,"CN_US",STAMP)[1]["cost"],"66.50")
        shipment=RECORD.replace("per carton","per shipment").replace("USD 3.50/kg","USD 1/kg")
        self.assertEqual(fw.calculate(shipment,"CN_US",STAMP)[1]["cost"],"12.50")

    def test_minimum_and_documented_surcharges_no_defaults(self):
        minimum=RECORD.replace("minimum charge: 0","minimum charge: 50")
        _, q=fw.calculate(minimum+"\nfuel surcharge: 10% of base\norigin handling: USD 3.25","CN_US",STAMP)
        self.assertEqual(q["cost"],"58.25")
        all_in=RECORD.replace("base only","all-in freight")
        self.assertFalse(fw.calculate(all_in,"CN_US",STAMP)[1]["completeTransport"])
        self.assertTrue(fw.calculate(all_in+"\nincluded nonfreight: none","CN_US",STAMP)[1]["completeTransport"])
        self.assertFalse(fw.calculate(all_in.replace("door-to-door","port-to-port")+"\nincluded nonfreight: none","CN_US",STAMP)[1]["completeTransport"])
        with self.assertRaises(fw.Incomplete):
            fw.calculate(minimum+"\nfuel surcharge: 10%","CN_US",STAMP)

    def test_expired_direction_mixed_units_tier_incomplete_and_conflicts(self):
        for bad in (RECORD.replace("2026-12-15","2026-12-07"), RECORD.replace("2026-11-29","2027-11-29"),
                    RECORD.replace("CN_US","US_CN"), RECORD+"\nship date: 2026-12-22",
                    RECORD.replace("4.1 kg","4.1 lb"), RECORD.replace("divisor: 5000 cm3/kg",""),
                    RECORD+"\nsource: different fixture", RECORD+"\nmax billable: 12",
                    RECORD.replace("minimum charge: 0",""),RECORD.replace("up 0.5 kg","unspecified"),
                    RECORD.replace("2026-12-15","2026-02-31")):
            with self.subTest(case=bad),self.assertRaises(fw.Incomplete):
                fw.calculate(bad,"CN_US",STAMP)

    def test_lcl_volume_or_weight_minimum_and_fcl_per_container(self):
        lcl=RECORD.replace("mode: Express","mode: LCL").replace("USD 3.50/kg","CNY 60/wm").replace("up 0.5 kg","up 0.1 wm")
        lcl+="\nkg per cbm: 1000\nminimum wm: 1"
        self.assertEqual(fw.calculate(lcl,"CN_US",STAMP)[1]["cost"],"60.00")
        self.assertEqual(fw.calculate(lcl.replace("4.1 kg","700 kg"),"CN_US",STAMP)[1]["cost"],"84.00")
        self.assertEqual(fw.calculate(lcl.replace("40.1 x 30 x 25","100 x 100 x 100"),"CN_US",STAMP)[1]["cost"],"120.00")
        fcl=RECORD.replace("mode: Express","mode: FCL").replace("USD 3.50/kg","USD 250/container")
        fcl+="\ncontainers: 2\nequipment: 20 ft dry container"
        self.assertEqual(fw.calculate(fcl,"CN_US",STAMP)[1]["cost"],"500.00")

    def test_normal_chat_entry_has_derivation_and_the_supplied_evidence(self):
        with patch("freight_worksheet.now",return_value=STAMP):
            result=conversation.respond({"direction":"CN_US","query":RECORD})
        self.assertIn("USD 45.50",result["answer"])
        self.assertEqual(result["freightQuotes"]["Express"]["source"],"Operator's authorized test quote X-1")
        self.assertNotIn("freight",result["economicInputs"])
        self.assertTrue(any(item["label"]=="Divisor" and item["status"]=="user-provided"
                            for section in result["sections"] for item in section["items"]))
        with patch("freight_worksheet.now",return_value=STAMP):
            bad=conversation.respond({"direction":"US_CN","query":RECORD})
        self.assertIn("direction",bad["answer"])

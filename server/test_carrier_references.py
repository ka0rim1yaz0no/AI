import os
import unittest
from unittest.mock import patch

import conversation
from directory import carrier_quote_entries, directory_entries
from reference_checks import reference_calls, reference_plan


class CarrierReferences(unittest.TestCase):
    def test_quote_tools_extend_the_supplied_directory(self):
        supplied_ids={entry["id"] for entry in directory_entries()}
        carriers=carrier_quote_entries()
        self.assertEqual(len({entry["id"] for entry in carriers}),len(carriers))
        self.assertFalse(supplied_ids & {entry["id"] for entry in carriers})
        self.assertTrue(all(entry["url"].startswith("https://") for entry in carriers))

    def test_parcel_quote_scope_and_origin(self):
        for direction, local in (("CN_US", {"freight_sf","freight_ems"}), ("US_CN", {"freight_usps"})):
            with self.subTest(direction=direction):
                checks=reference_plan(direction,["shipping-fees"],"Compare UPS parcel shipping quotes")
                self.assertEqual(checks[0]["id"],"freight_ups")
                carriers=[c for c in checks if c.get("shippingModes")]
                self.assertEqual({c["id"] for c in carriers},{"freight_ups","freight_fedex","freight_express"}|local)
                self.assertTrue(all(c["status"]=="Manual check" and c["shippingModes"]==["parcel"] for c in carriers))

    def test_air_and_ocean_quote_shortlists_stay_in_scope(self):
        air=reference_plan("CN_US",["shipping-fees"],"Air freight on DSV")
        self.assertEqual(air[0]["id"],"freight_dsv")
        self.assertEqual({c["id"] for c in air if c.get("shippingModes")},{"freight_dsv","freight_kn","freight_air_sea"})
        ocean=reference_plan("US_CN",["shipping-fees"],"Maersk ocean freight for FCL")
        self.assertEqual(ocean[0]["id"],"freight_maersk")
        self.assertIn("freight_cosco",{c["id"] for c in ocean})
        self.assertTrue(all("ocean" in c["shippingModes"] for c in ocean if c.get("shippingModes")))
        calls=reference_calls(ocean,["shipping-fees"],"shipping container","Maersk ocean freight for FCL","US_CN",fresh=True)
        self.assertFalse(any(key.startswith("reference:freight_") for key,*_ in calls))

    def test_missing_freight_suggests_route_appropriate_sources_for_a_named_product(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            r=conversation.respond({"query":"What would it cost to import 10 units of a steel mug into China?", "direction":"US_CN"})
        self.assertEqual(r["decision"]["verdict"],"Pending verification")
        self.assertNotIn("freight",r["economicInputs"])
        self.assertEqual(r["referenceTopics"],["shipping-fees"])
        ids={c["id"] for c in r["referenceChecks"]}
        self.assertIn("freight_usps",ids)
        self.assertNotIn("freight_ems",ids)

    def test_chat_routes_named_carriers_and_keeps_ocean_answers_in_scope(self):
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"1"}):
            parcel=conversation.respond({"query":"Compare UPS parcel shipping quotes.","direction":"CN_US"})
            ocean=conversation.respond({"query":"Which carrier do you recommend for ocean freight from China to USA?","direction":"CN_US"})
        self.assertEqual(parcel["referenceChecks"][0]["id"],"freight_ups")
        self.assertIn("DHL Express, UPS and FedEx",parcel["answer"])
        self.assertIn("Maersk, MSC, CMA CGM and COSCO",ocean["answer"])
        self.assertNotIn("For air freight",ocean["answer"])

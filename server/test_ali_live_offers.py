from copy import deepcopy
from datetime import datetime, timedelta
import unittest

from ali_live_offers import parse_product, selection_key


ITEM = "3256801234567890"
GLOBAL = "1005001234567890"
TERM = "Example XY-22A-B"
CHECKED = "2026-01-04T10:20:30+00:00"


def detail():
    return {
        "id": GLOBAL, "canonical_id": GLOBAL, "link": f"https://www.aliexpress.com/item/{GLOBAL}.html",
        "title": "Example XY-22 Electric Soldering Iron Kit",
        "pricing": {"sale_price": 1.25, "is_new_shopper_price": True},
        "store": {"name": "Example Tools", "country": "China"},
        "specifications": [{"name": "Origin", "value": "Mainland China"}],
        "skus": [{
            "id": "12000011122233344", "label": "XY-22A-B", "attributes": "14:122#XY-22A-B",
            "is_available": True, "stock": 3, "max_per_buyer": 3,
            "pricing": {"currency": "USD", "sale_price": 24.75, "original_price": 33,
                        "discount_percent": 25, "is_new_shopper_price": False},
        }],
        "shipping": {"ship_to": "US", "options": [{
            "name": "Standard", "price": 4.25, "currency": "USD", "is_free": False,
            "ship_from": "Mainland China", "is_selected": True,
        }]},
    }


def parse(data, term=TERM, item_id=ITEM, checked=CHECKED):
    return parse_product(term, item_id, data, checked)


def selected_detail():
    data = detail()
    sku = data["skus"][0]
    data["skus"].append(dict(deepcopy(sku), id="12000011122233345", label="XY-22A-C",
                             attributes="14:123#XY-22A-C"))
    data["pricing"] = dict(sku["pricing"], sku_id=sku["id"])
    return data


class DirectProductTests(unittest.TestCase):
    def test_displayed_regular_sku_binds_shared_terms_only_to_that_option(self):
        for source in ("Listing", "US shipment", "Selected US shipping", "Matched listing price"):
            with self.subTest(source=source):
                data = selected_detail()
                shipment = data["shipping"]
                record = {"Listing": data, "US shipment": shipment, "Selected US shipping": shipment["options"][0],
                          "Matched listing price": data["pricing"]}[source]
                record["delivery_terms"] = "Import charges included"
                row, = parse(data)
                self.assertTrue(row["dutyIncluded"])
                self.assertIn(source + " · delivery_terms", row["dutyBasis"])
                self.assertNotIn("dutyBasis", parse(data, "Example XY-22A-C")[0])
                self.assertFalse({"duty", "tax", "postalCode", "total"} & row.keys())
        data["shipping"]["incoterm"] = "DAP"
        row, = parse(data)
        self.assertTrue(row["dutyConflict"])
        self.assertNotIn("dutyIncluded", row)
        del data["pricing"]["delivery_terms"]
        self.assertTrue(parse(data)[0]["dutyExcluded"])

    def test_displayed_sku_needs_consistent_price_identity_and_us_service(self):
        data = selected_detail()
        other = data["skus"][1]["id"]
        for scope, changes in (
                ("listing", [{"sku_id": other}, {"sku_id": None}, {"currency": "CAD"}]),
                ("price", [{"sku_id": other}, {"sku_id": None}, {"currency": "CAD"}, {"sale_price": 24.74},
                           {"ship_to": "CA"}, {"postal_code": "10001"}, {"requires_coupon": True},
                           {"is_new_shopper_price": True}, {"is_new_shopper_price": None},
                           {"is_selected": False}, {"is_available": False}]),
                ("shipping", [{"sku_id": other}, {"ship_to": "CA"}, {"is_selected": False}]),
                ("route", [{"sku_id": other}, {"currency": "CAD"}, {"is_selected": False}, {"price": None}])):
            for change in changes:
                with self.subTest(scope=scope, change=change):
                    case = deepcopy(data)
                    shipment = case["shipping"]
                    records = {"listing": case, "price": case["pricing"], "shipping": shipment,
                               "route": shipment["options"][0]}
                    for record in records.values():
                        record["ddp"] = True
                    records[scope].update(change)
                    self.assertNotIn("dutyBasis", parse(case)[0])
        data["shipping"]["ddp"] = True
        del data["pricing"]["sku_id"]
        self.assertNotIn("dutyBasis", parse(data)[0])
        data["sku_id"] = data["skus"][0]["id"]
        data["pricing"]["sku_id"] = other
        data["incoterm"] = "DDP"
        self.assertNotIn("dutyBasis", parse(data)[0])

    def test_explicit_import_statements_on_the_selected_us_offer(self):
        for field, text, included in (
                ("delivery_terms", "Import charges included", True),
                ("shipping_terms", "Customs duties are included in the price.", True),
                ("import_charges", "Included", True),
                ("import_charges_text", "Import charges: Included", True),
                ("import_charges_label", "Included import charges", True),
                ("shipping_terms", "Prepaid customs duties", True),
                ("duty_status", "Prepaid by seller", True),
                ("import_duties_prepaid", True, True),
                ("delivery_terms", "Buyer pays import charges", False),
                ("import_charges_excluded", True, False),
                ("buyer_pays_import_duties", True, False),
                ("import_terms", "Import duty is not included", False),
                ("customs_duties", "Excluded", False)):
            with self.subTest(field=field, text=text):
                data=detail()
                data["shipping"]["options"][0][field]=text
                row,=parse(data)
                self.assertTrue(row["dutyIncluded" if included else "dutyExcluded"])
                self.assertIn("Selected US shipping · "+field,row["dutyBasis"])
                self.assertNotIn("duty",row)
                self.assertNotIn("total",row)

    def test_ambiguous_or_conditional_terms_do_not_establish_duty(self):
        for change in ({"ddp":False},{"duty_included":False},{"is_import_charges_included":False},
                       {"buyer_pays_duty":False},{"delivery_terms":"Included"},{"shipping_terms":"Tax included"},
                       {"import_charges":"Estimated $0.00"},{"import_charges":0},
                       {"delivery_terms":"Import charges included for new shoppers"},
                       {"import_charges_label":"Included import charges for new shoppers"},
                       {"import_terms":"No additional fees expected"},
                       {"delivery_terms":"Import charges included in Canada"},
                       {"delivery_terms":"Duties may be excluded"},
                       {"name":"Import charges included"},{"description":"Import charges included"},
                       {"delivery_terms":"Import charges included","postal_code":"10001"},
                       {"delivery_terms":"Import charges included","destination_country":"CA"},
                       {"delivery_terms":"Import charges included","is_first_order_only":True}):
            with self.subTest(change=change):
                data=detail()
                data["shipping"]["options"][0].update(change)
                row,=parse(data)
                self.assertFalse({"dutyIncluded","dutyExcluded","dutyBasis"} & row.keys())

    def test_shared_terms_need_a_selected_variant_and_must_agree(self):
        data=detail()
        sku=data["skus"][0]
        other=dict(sku,id="12000011122233345",label="XY-22A-C",attributes="14:122#XY-22A-C")
        data["skus"].append(other)
        data["delivery_terms"]="Import charges included"
        route=data["shipping"]["options"][0]
        route["import_charges"]="Included"
        self.assertNotIn("dutyIncluded",parse(data)[0])
        route["sku_id"]=other["id"]
        self.assertNotIn("dutyIncluded",parse(data)[0])
        route["sku_id"]=sku["id"]
        self.assertTrue(parse(data)[0]["dutyIncluded"])
        sku["pricing"]["duty_terms"]="Duties not included"
        row,=parse(data)
        self.assertTrue(row["dutyConflict"])
        self.assertNotIn("dutyIncluded",row)
        self.assertNotIn("dutyExcluded",row)

    def test_duty_for_an_exact_regular_listing_price_only(self):
        data=detail()
        sku=data["skus"][0]
        pricing=dict(sku["pricing"],sku_id=sku["id"],import_charges_included=True)
        row,=parse(dict(data,pricing=pricing))
        self.assertTrue(row["dutyIncluded"])
        self.assertIn("Matched listing price",row["dutyBasis"])
        for change in (dict(sku_id="12000011122233345"),dict(currency="CAD"),dict(ship_to="GB"),
                       dict(sale_price=23.99),dict(is_new_shopper_price=True),dict(requires_coupon=True)):
            row,=parse(dict(data,pricing={**pricing,**change}))
            self.assertNotIn("dutyIncluded",row)
        data["shipping"]["options"][0]["incoterm"]="DAP"
        row,=parse(data)
        self.assertTrue(row["dutyExcluded"])
        self.assertIn("DAP",row["dutyBasis"])
        row,=parse(dict(data,pricing=pricing))
        self.assertTrue(row["dutyConflict"])
        self.assertNotIn("dutyIncluded",row)

    def test_affirmative_duty_flags_are_evidence_not_checkout_amounts(self):
        for source,field,value in [("Listing","import_charges_included",True),
                                   ("Selected SKU","is_ddp",True),
                                   ("Selected SKU pricing","duty_included",True),
                                   ("US shipment","import_charges_included",True),
                                   ("US shipment","shipping_terms","DDP"),
                                   ("Selected US shipping","incoterm","DDP"),
                                   ("Selected US shipping","delivery_terms","Delivered Duty Paid")]:
            data=detail()
            sku=data["skus"][0]
            scope={"Listing":data,"Selected SKU":sku,"Selected SKU pricing":sku["pricing"],
                   "US shipment":data["shipping"],
                   "Selected US shipping":data["shipping"]["options"][0]}[source]
            scope[field]=value
            row,=parse(data)
            self.assertIs(row["dutyIncluded"],True)
            self.assertIn(source+" · "+field,row["dutyBasis"])
            self.assertFalse({"postalCode","shippingPostalCode","tax","duty","total","checkout"} & row.keys())

    def test_shipment_coverage_requires_matching_selected_us_service(self):
        data = detail()
        shipping = data["shipping"]
        shipping.update(duty_included=True, sku_id=data["skus"][0]["id"])
        route = shipping["options"][0]
        sibling = "12000011122233345"
        for bad in ({"ship_to":"CA"}, {"ship_to":None}, {"currency":"CAD"}, {"sku_id":sibling},
                    {"is_available":None}, {"is_selected":False}, {"ship_from":"Hong Kong"},
                    {"minimum_spend":20}, {"options":[]}, {"options":[route,route]}):
            with self.subTest(shipment=bad):
                row, = parse({**data, "shipping":{**shipping, **bad}})
                self.assertNotIn("dutyIncluded", row)
        for bad in ({"sku_id":sibling}, {"ship_to":"CA"}, {"currency":"CAD"}, {"price":None},
                    {"is_selected":False}, {"is_selected":None}, {"requires_coupon":True}):
            with self.subTest(route=bad):
                changed = dict(shipping, options=[dict(route, **bad)])
                self.assertNotIn("dutyIncluded", parse({**data, "shipping":changed})[0])
        del route["is_selected"]
        self.assertNotIn("dutyIncluded", parse(data)[0])
        route["is_selected"] = True
        shipping["options"].append(dict(route, is_selected=False, incoterm="DAP"))
        self.assertTrue(parse(data)[0]["dutyIncluded"])
        data["sku_properties"] = [{"id":12,"name":"Ships From","values":[{"id":1,"name":"China"}]}]
        data["skus"][0]["attributes"] += ";12:1"
        del route["ship_from"]
        shipping["ship_from"] = "United States"
        self.assertNotIn("dutyIncluded", parse(data)[0])
        self.assertNotIn("countryShipping", parse(data)[0])

    def test_shipment_duty_conflicts_are_detected_in_each_direction(self):
        for field in ("route","sku","sku_price","listing"):
            for paid in (True,False):
                with self.subTest(field=field, paid=paid):
                    data = detail()
                    shipment = data["shipping"]
                    shipment["ddp"] = paid
                    sku = data["skus"][0]
                    other = {"route":shipment["options"][0], "sku":sku,
                             "sku_price":sku["pricing"], "listing":data}[field]
                    other["incoterm"] = "DAP" if paid else "DDP"
                    row, = parse(data)
                    self.assertTrue(row["dutyConflict"])
                    self.assertIn("US shipment · ddp", row["dutyBasis"])
                    self.assertIn("incoterm", row["dutyBasis"])
                    self.assertNotIn("dutyIncluded", row)

    def test_no_duty_inference_from_ambiguous_sibling_tax_or_route(self):
        data=detail()
        data["pricing"]["duty_included"]=True  # listing teaser for another SKU
        data["skus"][0]["pricing"]["estimated_tax"]=0
        data["skus"].append(dict(data["skus"][0],id="12000011122233345",duty_included=True,
                                  label="XY-22A-C",attributes="14:123#XY-22A-C"))
        route=data["shipping"]["options"][0]
        data["shipping"]["options"].append(dict(route,is_selected=False,ddp=True))
        route["name"]="Standard delivery DDP"
        row,=parse(data)
        self.assertNotIn("dutyIncluded",row)
        for change in ({"is_selected":False},{"ship_to":"CA"},{"currency":"CAD"},{"sku_id":"12000011122233345"},
                       {"price":None},{"minimum_spend":50},{"requires_coupon":True}):
            data["shipping"]["options"]=[{**route,"duty_included":True,**change}]
            self.assertNotIn("dutyIncluded",parse(data)[0])
        for change in ({"duty_included":"yes"},{"duty_included":1},{"is_ddp":"false"},
                       {"incoterm":"DDP possible"},{"incoterm":"DAP"},{"tax_included":True}):
            data["shipping"]["options"]=[dict(route,**change)]
            self.assertNotIn("dutyIncluded",parse(data)[0])

    def test_conflicting_duty_terms_do_not_claim_coverage(self):
        data=detail()
        data["is_ddp"]=True
        data["shipping"]["options"][0]["incoterm"]="DAP"
        row,=parse(data)
        self.assertNotIn("dutyIncluded",row)
        self.assertTrue(row["dutyConflict"])
        self.assertIn("DAP",row["dutyBasis"])
        self.assertIn("is_ddp",row["dutyBasis"])

    def test_regular_sku_not_listing_teaser_and_no_checkout_inference(self):
        data = detail()
        original = deepcopy(data)
        row, = parse(data)
        self.assertEqual(data, original)
        self.assertEqual(row, {
            "url": f"https://www.aliexpress.us/item/{ITEM}.html",
            "globalUrl": f"https://www.aliexpress.com/item/{GLOBAL}.html",
            "price": 24.75, "currency": "USD", "newShopper": False, "priceBasis": "standard-sale",
            "title": data["title"], "sku": "12000011122233344", "variant": "XY-22A-B",
            "store": "Example Tools", "sellerCountry": "CN", "originCountry": "CN", "shipsFrom": "China",
            "shippingMethod": "Standard", "countryShipping": 4.25, "shippingCountry": "US",
            "checkedAt": CHECKED, "expiresAt": "2026-01-04T11:20:30+00:00", "sourceMethod": "Omkar",
        })
        data["skus"][0]["pricing"].update(original_price=24.75, discount_percent=0)
        row, = parse(data, item_id=GLOBAL, checked=datetime.fromisoformat(CHECKED))
        self.assertEqual(row["priceBasis"], "regular")
        self.assertEqual(row["url"], row["globalUrl"])
        self.assertEqual(datetime.fromisoformat(row["expiresAt"]) - datetime.fromisoformat(row["checkedAt"]),
                         timedelta(hours=1))

    def test_reject_unrelated_response_or_invalid_time(self):
        for bad in ({"id": ITEM}, {"canonical_id": None}, {"store": None}, {"title": "Other XY-22 Kit"},
                    {"link": "https://other.example/item/" + GLOBAL + ".html"},
                    {"link": "https://www.aliexpress.com/item/1005001234567891.html"},
                    {"skus": None}, {"skus": [None, "search"]}):
            with self.subTest(bad=bad):
                self.assertEqual(parse({**detail(), **bad}), [])
        for item in ("abc", "1005001234567891", "../" + ITEM):
            self.assertEqual(parse(detail(), item_id=item), [])
        for when in (None, "2026-01-05", "2026-01-05T03:02:00", "invalid"):
            self.assertEqual(parse(detail(), checked=when), [])

    def test_unavailable_accessory_sibling_and_welcome_never_become_regular(self):
        data = detail()
        sku = data["skus"][0]
        for bad in ({"is_available": False}, {"stock": 0}, {"stock": True}, {"max_per_buyer": 1},
                    {"min_quantity": 3}, {"pricing": {}}, {"label": "XY-22B-B"},
                    {"label": "XY-22A-B welcome deal"}, {"label": "XY-22A-B Case only"},
                    {"attributes": "14:122#XY-22A-B;14:212#XY-22A-B"},
                    {"attributes": "14:122#XY-22A-C"}, {"attributes": "14:122#XY-22A-B;9:1#Case only"},
                    {"label": "XY-22A-C", "attributes": "14:122#XY-22A-C"}):
            with self.subTest(bad=bad):
                self.assertEqual(parse({**data, "skus": [{**sku, **bad}]}), [])
        for bad in ({"currency": "CAD"}, {"sale_price": None}, {"sale_price": 0},
                    {"sale_price": True}, {"sale_price": float("nan")}, {"sale_price": 24.123},
                    {"original_price": 3.45}, {"discount_percent": 100}, {"is_new_shopper_price": True},
                    {"is_new_shopper_price": None}, {"requires_coupon": True}):
            with self.subTest(bad=bad):
                changed = {**sku, "pricing": {**sku["pricing"], **bad}}
                self.assertEqual(parse({**data, "skus": [changed]}), [])
        self.assertEqual(parse({**data, "skus": [sku, sku]}), [])

    def test_exact_plug_in_decoded_properties(self):
        data = detail()
        data["sku_properties"] = [{"id": 12, "name": "Plug Type", "values": [
            {"id": 1, "name": "EU"}, {"id": 2, "name": "US"}]}]
        sku = data["skus"][0]
        other = deepcopy(sku)
        other["id"] = "12000011122233345"
        other["attributes"] += ";12:1"
        other["pricing"]["sale_price"] = 2
        sku["attributes"] += ";12:2"
        data["skus"].append(other)
        row, = parse(data, term=TERM + " US plug")
        self.assertEqual(row["variant"], "XY-22A-B / US plug")
        self.assertEqual(row["price"], 24.75)
        self.assertEqual(parse(data, term=TERM + " 100W"), [])
        self.assertEqual(parse(data, term=TERM + " 6 tips"), [])

    def test_merged_label_requires_this_skus_matching_model_plug_and_dispatch(self):
        data=detail()
        data["sku_properties"]=[
            {"id":12,"name":"Plug Type","values":[{"id":1,"name":"EU"},{"id":2,"name":"USA"}]},
            {"id":19,"name":"Ships From","values":[{"id":1,"name":"China Mainland"}]}]
        sku=data["skus"][0]
        sku["attributes"]+=";12:2;19:1"
        for label in ("XY-22A-B,US,China Mainland","XY22A-B / USA / China",
                      "XY-22A-B US","XY22A-B / Plug Type: US","XY-22A-B / US-Plug",
                      "XY-22A-B","XY-22A-B,USA plug,China Mainland","US plug / XY-22A-B"):
            with self.subTest(label=label):
                sku["label"]=label
                row,=parse(data,TERM+" US plug")
                self.assertEqual(row["variant"],"XY-22A-B / US plug")
                self.assertEqual(row["shipsFrom"],"China")
                self.assertEqual(parse(data,TERM+" Plug Type: USA"),[row])
        for label in ("XY-22A-C,US,China Mainland","XY-22A-B,EU,China Mainland",
                      "XY-22A-B,US,Hong Kong","XY-22A-B,US,China Mainland,Accessory",
                      "XY-22A-B EU/US plug","XY-22A-B USA case only","XY-22A-B + US charger",
                      "XY-22A-B 100W US plug","B","B,US,China Mainland","XY-22A-B no US plug"):
            with self.subTest(label=label):
                sku["label"]=label
                self.assertFalse(parse(data,TERM+" US plug"))
        sku["label"]="XY-22A-B,US,China Mainland"
        sku["attributes"]=sku["attributes"].replace(";19:1","")
        self.assertFalse(parse(data,TERM+" US plug"))

    def test_selected_plug_property_variants_fail_closed_on_missing_or_conflicting_terms(self):
        data=detail()
        value={"id":2,"name":"US"}
        dimension={"id":12,"name":"Plug Type","values":[value]}
        data["sku_properties"]=[dimension]
        sku=data["skus"][0]
        sku["attributes"]+=";12:2"
        for spelling in ("US","USA","US plug","US-Plug","Plug Type: US","USA Plug","plug: USA"):
            value["name"]=spelling
            row,=parse(data,TERM+" US plug")
            self.assertEqual(row["variant"],"XY-22A-B / US plug")
        for spelling in ("US/EU","not US plug","UK","no US plug","US plug only if selected","US cable"):
            value["name"]=spelling
            self.assertFalse(parse(data,TERM+" US plug"))
        value["name"]="USA"
        dimension["name"]="Size"
        self.assertFalse(parse(data,TERM+" US plug"))
        dimension["name"]="Plug Type"
        dimension["values"].append({"id":2,"name":"EU"})
        self.assertFalse(parse(data,TERM+" US plug"))
        dimension["values"].pop()
        sku["attributes"]+="#EU"
        self.assertFalse(parse(data,TERM+" US plug"))
        sku.update(label="B",attributes="14:122#B;12:2")
        data["title"]="Example XY-22A-B Electric Soldering Iron"
        self.assertFalse(parse(data,TERM+" US plug"))

    def test_voltage_is_preserved_for_a_selected_soldering_iron_and_required_when_requested(self):
        # Layout from a multi-model listing. All monetary values are synthetic.
        data=detail()
        data["title"]="FNIRSI HS-02A HS-02B Smart Soldering Iron"
        data["store"]["name"]="FNI ProTest Gear Store"
        rated="100V-240V US Plug"
        data["sku_properties"]=[{"id":12,"name":"Plug Type","values":[{"id":1,"name":rated}]}]
        sku=data["skus"][0]
        sku.update(label="HS-02A-B",attributes="14:122#HS-02A-B;12:1")
        term="FNIRSI HS-02A-B"
        row,=parse(data,term+" US plug")
        self.assertEqual(row["variant"],"HS-02A-B / "+rated)
        self.assertIn("100v-240v",selection_key(row)[0])
        self.assertEqual(parse(data,term+" "+rated),[row])
        self.assertEqual(parse(data,term),[row])
        self.assertFalse(parse(data,term+" 110V US Plug"))
        self.assertFalse(parse(data,term+" 100V-240V EU Plug"))
        self.assertFalse(parse(data,term+" 100V-240V US plug 100W"))
        sku["attributes"]+="#US"
        self.assertEqual(parse(data,term+" US plug"),[row])
        sku["attributes"]="14:122#HS-02A-B;12:1#110V US Plug"
        self.assertFalse(parse(data,term+" US plug"))
        data["sku_properties"][0]["values"][0]["name"]="US"
        sku["attributes"]="14:122#HS-02A-B;12:1"
        plain,=parse(data,term+" US plug")
        self.assertNotEqual(selection_key(plain),selection_key(row))
        self.assertFalse(parse(data,term+" "+rated))

    def test_selection_identity_matches_only_equivalent_full_variants_and_pack(self):
        key=lambda label,**extra:selection_key({"variant":label,**extra})
        base=key("XY-22A-B / US plug")
        self.assertTrue(base)
        for label in ("XY22A-B USA plug","XY-22A-B / Plug Type: US","xy‑22a-b,US-Plug","US plug / XY-22A-B"):
            self.assertEqual(key(label),base)
        for label in ("XY-22A","XY-22A-B","XY-22A-C US plug","XY-22A-B EU plug",
                      "XY-22A-B / 6 tips / US plug","XY-22A-B / US plug / charger"):
            self.assertNotEqual(key(label),base)
        self.assertNotEqual(key("XY-22A-B / US plug",packQuantity=2),base)
        self.assertEqual(key("Black 3 pcs"),key("Black",packQuantity=3))
        self.assertNotEqual(key("Black 3 pcs"),key("Black 3 pack"))
        self.assertIsNone(key("Black 3 pcs",packQuantity=5))
        for label in ("","SKU 765432109876","B","B / US plug","XY-22A-B / EU/US plug","Black 3-6 pieces"):
            self.assertIsNone(key(label))

    def test_other_products_and_variants(self):
        data = detail()
        data["title"] = "Compact Mechanical Gaming Keyboard"
        sku = data["skus"][0]
        sku.update(label="Blue Switch", attributes="14:1#Blue Switch")
        row, = parse(data, "mechanical keyboards")
        self.assertEqual(row["variant"], "Blue Switch")
        self.assertEqual(parse(data, "red mechanical keyboard"), [])
        sku.update(label="Key Cap Puller", attributes="14:2#Key Cap Puller")
        self.assertEqual(parse(data, "mechanical keyboards"), [])

    def test_conflicting_attribute_and_option_names_are_rejected(self):
        data = detail()
        value = {"id":122, "name":"XY-22A-C"}
        data["sku_properties"] = [{"id":14,"name":"Color","values":[value]}]
        self.assertEqual(parse(data), [])
        for label in ("Black", "XY22A-B"):
            value["name"] = label
            self.assertEqual(parse(data)[0]["variant"],"XY-22A-B")
        data["sku_properties"].append({"id":12,"name":"Plug Type","values":[{"id":2,"name":"EU"}]})
        data["skus"][0]["attributes"] += ";12:2#US"
        self.assertEqual(parse(data),[])

    def test_same_attribute_cannot_claim_contradictory_sizes_colors_or_counts(self):
        data=detail()
        data["title"]="Cotton Shirt"
        option={"id":1,"name":"Red"}
        data["sku_properties"]=[{"id":14,"name":"Color","values":[option]}]
        for label,other in (("Red","Blue"),("XL","XXL"),("3pcs","5pcs")):
            with self.subTest(label=label):
                sku=data["skus"][0]
                sku.update(label=label,attributes="14:1#"+label)
                option["name"]=other
                self.assertEqual(parse(data,"Cotton Shirt "+label),[])
                option["name"]=label
                self.assertEqual(len(parse(data,"Cotton Shirt "+label)),1)

    def test_shipment_origin_applies_only_when_consistent_with_other_fields(self):
        data = detail()
        shipment = data["shipping"]
        del shipment["options"][0]["ship_from"]
        shipment["ship_from"] = "Mainland China"
        self.assertEqual(parse(data)[0]["shipsFrom"],"China")
        shipment["options"][0]["ship_from"] = "Hong Kong"
        row, = parse(data)
        self.assertNotIn("shipsFrom",row)
        self.assertNotIn("countryShipping",row)
        del shipment["options"][0]["ship_from"]
        data["sku_properties"] = [{"id":12,"name":"Ships From","values":[{"id":1,"name":"China"}]}]
        sku = data["skus"][0]
        sku["attributes"] += ";12:1#CN"
        self.assertEqual(parse(data)[0]["shipsFrom"],"China")
        sku["attributes"] = sku["attributes"].replace("#CN","#United States")
        self.assertEqual(parse(data),[])

    def test_disabled_selected_option_is_diagnostic_only_and_has_no_shipping_or_duty(self):
        for updates,reason in (({"stock":0,"is_available":False},"out-of-stock"),
                               ({"stock":0},"out-of-stock"),({"is_available":False},"not-orderable")):
            with self.subTest(status=updates):
                data=selected_detail()
                sku=data["skus"][0]
                sku.update(**updates,duty_included=True)
                sku["attributes"]+=";19:1"
                data["sku_properties"]=[{"id":19,"name":"Ships From","values":[{"id":1,"name":"China"}]}]
                unavailable,promotions=[],[]
                self.assertFalse(parse_product(TERM,ITEM,data,CHECKED,unavailable=unavailable,variant_checks=promotions))
                self.assertFalse(promotions)
                row,=unavailable
                self.assertEqual((row["sku"],row["variant"],row["store"]),(sku["id"],"XY-22A-B","Example Tools"))
                self.assertEqual((row["availabilityReason"],row["price"],row["shipsFrom"]),(reason,24.75,"China"))
                self.assertIs(row["available"],False)
                self.assertIs(row["comparisonOnly"],True)
                self.assertFalse({"shippingMethod","shippingCountry","countryShipping","priceBasis","dutyIncluded",
                                  "dutyBasis","shippingPostalCode","duty","total","tax","checkout"} & row.keys())

    def test_unavailable_option_cannot_reuse_a_promo_or_conditional_price(self):
        for invalid in ({"currency":"CNY"},{"requires_coupon":True},{"is_new_shopper_price":True},
                        {"sale_price":None},{"sale_price":False},{"sale_price":0}):
            data=detail()
            sku=data["skus"][0]
            sku["stock"]=0
            sku["pricing"].update(invalid)
            refused=[]
            self.assertEqual(parse_product(TERM,ITEM,data,CHECKED,unavailable=refused),[])
            row,=refused
            self.assertNotIn("price",row)
        for invalid in ({"stock":False},{"stock":"0"},{"stock":0,"requires_coupon":True},
                        {"stock":0,"label":"XY-22A-C","attributes":"14:123#XY-22A-C"}):
            data=detail()
            data["skus"][0].update(invalid)
            refused=[]
            self.assertEqual(parse_product(TERM,ITEM,data,CHECKED,unavailable=refused),[])
            self.assertEqual(refused,[])

    def test_only_a_specific_denied_us_shipment_or_all_denied_us_routes_block_ordering(self):
        data=detail()
        sku=data["skus"][0]["id"]
        route=dict(data["shipping"]["options"][0],is_available=False,sku_id=sku,ship_to="US")
        blocked=dict(route,is_available=True,can_ship=False,is_free=True,price=None,currency="CNY")
        for denial in ({"can_ship":False},{"is_available":False},{"options":[route]},{"options":[blocked]},
                       {"options":[route,dict(blocked,name="Express",is_selected=False)]},
                       {"options":[route,dict(route,name="Express",is_selected=False)]}):
            with self.subTest(denial=denial):
                data["shipping"]={"ship_to":"US","sku_id":sku,"duty_included":True,**denial}
                refused=[]
                self.assertEqual(parse_product(TERM,ITEM,data,CHECKED,unavailable=refused),[])
                row,=refused
                self.assertEqual((row["availabilityReason"],row["sku"],row["price"]),("no-us-shipping",sku,24.75))
                self.assertTrue(row["comparisonOnly"])
                self.assertFalse(row["available"])
                self.assertFalse({"countryShipping","shippingMethod","dutyIncluded","total","shipsFrom"} & row.keys())
        sibling="12000011122233345"
        for unrelated in ({"ship_to":"CA","can_ship":False},{"sku_id":sibling,"is_available":False},
                          {"options":[]},{"options":[None]},{"options":[dict(route,ship_to="CA")]},
                          {"options":[dict(route,sku_id=sibling)]},{"options":[dict(route,requires_coupon=True)]},
                          {"options":[route,dict(route,sku_id=sibling)]},{"options":[dict(route,is_available=None)]}):
            with self.subTest(unrelated=unrelated):
                data["shipping"]={"ship_to":"US",**unrelated}
                refused=[]
                row,=parse_product(TERM,ITEM,data,CHECKED,unavailable=refused)
                self.assertFalse(refused)
                self.assertNotIn("countryShipping",row)
        data["shipping"]={"ship_to":"US","options":[dict(route,is_selected=False),
                          dict(route,name="Express",price=8.90,is_available=True)]}
        refused=[]
        row,=parse_product(TERM,ITEM,data,CHECKED,unavailable=refused)
        self.assertFalse(refused)
        self.assertEqual((row["shippingMethod"],row["countryShipping"]),("Express",8.90))
        # A blocked selection cannot borrow the other route's shipping or
        # prevent the item from being shown when another service can ship.
        data["shipping"]["options"]=[blocked,dict(route,is_selected=False,is_available=True)]
        row,=parse_product(TERM,ITEM,data,CHECKED,unavailable=refused)
        self.assertFalse(refused)
        self.assertNotIn("countryShipping",row)

    def test_selected_free_us_service_with_cny_null_amount_is_freight_only(self):
        data=detail()
        service=data["shipping"]["options"][0]
        service.update(currency="CNY",price=None,is_selected=True,is_free=True,is_available=True)
        row,=parse(data)
        self.assertEqual((row["price"],row["currency"],row["shippingCountry"],row["countryShipping"]),
                         (24.75,"USD","US",0))
        self.assertIn("CNY",row["shippingBasis"])
        self.assertFalse({"dutyIncluded","shippingPostalCode","tax","duty","total"} & row.keys())
        for change in ({"is_selected":False},{"is_selected":None},{"can_ship":None}):
            parent={**data["shipping"],**change}
            row,=parse({**data,"shipping":parent})
            self.assertFalse({"countryShipping","shippingBasis","dutyIncluded","total"} & row.keys())
        for changes in ({"is_free":False},{"is_selected":False},{"is_selected":None},
                        {"can_ship":None},{"price":12,"is_free":False},{"currency":"EUR"},{"ship_to":"CA"},
                        {"sku_id":"12000011122233345"},{"free_shipping_threshold":40}):
            with self.subTest(route=changes):
                data["shipping"]["options"]=[dict(service,**changes)]
                row,=parse(data)
                self.assertFalse({"countryShipping","shippingBasis","dutyIncluded","total"} & row.keys())
        data["shipping"]["options"]=[{key:value for key,value in service.items() if key!="price"}]
        self.assertNotIn("countryShipping",parse(data)[0])

    def test_explicit_duty_terms_on_selected_free_cny_route(self):
        data = selected_detail()
        service = data["shipping"]["options"][0]
        service.update(currency="CNY", price=None, is_free=True, import_charges_text="Import charges included")
        row, = parse(data)
        self.assertTrue(row["dutyIncluded"])
        self.assertIn("Selected US shipping · import_charges_text", row["dutyBasis"])
        self.assertEqual((row["currency"], row["countryShipping"]), ("USD", 0))
        self.assertFalse({"tax", "duty", "total", "shippingPostalCode"} & row.keys())
        self.assertNotIn("dutyBasis", parse(data, "Example XY-22A-C")[0])
        for changes in ({"price": 0}, {"price": 5}, {"currency": "CAD"}, {"is_free": False},
                        {"is_selected": False}, {"sku_id": data["skus"][1]["id"]},
                        {"minimum_spend": 25}, {"ship_to": "GB"}, {"requires_coupon": True}):
            with self.subTest(changes=changes):
                case = deepcopy(data)
                case["shipping"]["options"][0].update(changes)
                self.assertNotIn("dutyBasis", parse(case)[0])
        data["shipping"]["incoterm"] = "DAP"
        row, = parse(data)
        self.assertTrue(row["dutyConflict"])
        self.assertNotIn("dutyIncluded", row)
        service["import_charges_text"] = "Buyer pays import charges"
        row, = parse(data)
        self.assertTrue(row["dutyExcluded"])
        self.assertIn("Selected US shipping", row["dutyBasis"])
        data["skus"][0]["pricing"]["ddp"] = True
        self.assertTrue(parse(data)[0]["dutyConflict"])

    def test_welcome_terms_are_bound_to_the_exact_promo_price_only(self):
        data = selected_detail()
        sku = data["skus"][0]
        sku["max_per_buyer"] = 1
        sku["pricing"]["is_new_shopper_price"] = True
        data["pricing"] = dict(sku["pricing"], sku_id=sku["id"])
        service = data["shipping"]["options"][0]
        service.update(currency="CNY", price=None, is_free=True)

        def promo(case):
            observed = []
            original = deepcopy(case)
            self.assertEqual(parse_product(TERM, ITEM, case, CHECKED, variant_checks=observed), [])
            self.assertEqual(case, original)
            row, = observed
            self.assertTrue(row["comparisonOnly"] and row["onePerShopper"] and row["newShopper"])
            self.assertFalse({"tax", "duty", "total", "checkout", "shippingPostalCode"} & row.keys())
            return row

        for generic in (data, sku, data["shipping"], service):
            generic["ddp"] = True
            self.assertNotIn("dutyBasis", promo(data))
            del generic["ddp"]
        for price in (sku["pricing"], data["pricing"]):
            price["import_charges_included"] = True
            row = promo(data)
            self.assertTrue(row["dutyIncluded"])
            self.assertIn("new-shopper", row["dutyBasis"].lower())
            service["incoterm"] = "DAP"
            row = promo(data)
            self.assertTrue(row["dutyConflict"])
            self.assertNotIn("dutyIncluded", row)
            del service["incoterm"], price["import_charges_included"]
        sku["pricing"]["duty_terms"] = "Buyer pays import charges"
        self.assertTrue(promo(data)["dutyExcluded"])
        data["pricing"]["ddp"] = True
        self.assertTrue(promo(data)["dutyConflict"])
        for change in ({"sku_id": data["skus"][1]["id"]}, {"sale_price": 22.11},
                       {"is_new_shopper_price": False}, {"requires_coupon": True}, {"ship_to": "CA"},
                       {"currency": "CNY"}, {"is_available": False}, {"is_selected": False}):
            with self.subTest(change=change):
                case = dict(data, pricing={**data["pricing"], **change})
                self.assertNotIn("dutyBasis", promo(case))
        case = dict(data, shipping={"ship_to": "CA", "options": [service]})
        self.assertNotIn("dutyBasis", promo(case))
        self.assertNotIn("dutyBasis", parse(data, "Example XY-22A-C")[0])
        del sku["pricing"]["duty_terms"]
        sku["pricing"]["is_new_shopper_price"] = False
        sku["max_per_buyer"] = 3
        self.assertNotIn("dutyBasis", parse(data)[0])

    def test_ambiguous_or_conditional_shipping_keeps_only_price(self):
        data = detail()
        route = data["shipping"]["options"][0]
        for bad in ({"price": None}, {"price": 0}, {"currency": "CAD"}, {"min_order_value": 55},
                    {"is_available": None}, {"sku_id": "12000011122233345"}, {"minimum_spend": 25},
                    {"is_free": True}, {"requires_coupon": True}, {"ship_to": "CA"}):
            data["shipping"]["options"] = [{**route, **bad}]
            row, = parse(data)
            self.assertNotIn("countryShipping", row)
            self.assertNotIn("shippingCountry", row)
        for bad in (None, {"ship_to": "CA", "options": [route]},
                    {"ship_to": "US", "options": [route, route]},
                    {"ship_to": "US", "options": [{**route, "is_selected": False}] * 2}):
            row, = parse({**data, "shipping": bad})
            self.assertNotIn("countryShipping", row)
        cheap = {**route, "is_selected": False, "is_free": True, "price": 0}
        data["shipping"]["options"] = [cheap, route]
        row, = parse(data)
        self.assertEqual(row["countryShipping"], 4.25)
        data["shipping"]["options"] = [cheap]
        row, = parse(data)
        self.assertEqual(row["countryShipping"], 0)
        data["shipping"]["options"] = [dict(cheap,price=None,is_selected=True)]
        row, = parse(data)
        self.assertEqual(row["countryShipping"], 0)
        data["shipping"]["options"][0]["free_shipping_threshold"] = 50
        self.assertNotIn("countryShipping",parse(data)[0])

    def test_seller_dispatch_and_origin_are_separate(self):
        data = detail()
        data["store"]["country"] = "Hong Kong, China"
        del data["shipping"]["options"][0]["ship_from"]
        row, = parse(data)
        self.assertEqual(row["originCountry"], "CN")
        self.assertEqual(row["sellerCountry"], "HK")
        self.assertNotIn("shipsFrom", row)
        data["store"]["country"] = None
        data["shipping"]["options"][0]["ship_from"] = "United States"
        row, = parse(data)
        self.assertEqual(row["shipsFrom"], "United States")
        self.assertNotIn("sellerCountry", row)
        data["sku_properties"] = [{"id": 12, "name": "Ships From", "values": [{"id": 1, "name": "China"}]}]
        data["skus"][0]["attributes"] += ";12:1"
        row, = parse(data)
        self.assertEqual(row["shipsFrom"], "China")
        self.assertNotIn("countryShipping", row)

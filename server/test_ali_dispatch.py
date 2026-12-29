import copy
import unittest

from ali_store_country import lookup
from manufacturer_public import _page_offers
from test_manufacturer_public import MAKER, NAME, PAGE, PRODUCT, STAMP, markup


ITEM = "https://www.aliexpress.com/item/1005041234567890.html?sku_id=12345"
SHIP = {"@type":"OfferShippingDetails", "shippingOrigin":{"@type":"DefinedRegion","addressCountry":"CN"},
        "shippingDestination":{"addressCountry":"US"}}
DDP = {**SHIP, "orderQuantity":500, "shippingDestination":{"addressCountry":"US","postalCode":"97201"},
       "shippingRate":{"currency":"USD","value":"12.50"},"shippingTerms":"DDP",
       "description":"All import duties, taxes and customs clearance fees are included.",
       "purchaseTax":{"currency":"USD","value":"0"}}
SELECTED = ITEM.replace("=12345","=12345678901234567")
TERMS = {**DDP, "@type":"ShippingConditions"}
SERVICE = {"@type":"ShippingService", "name":"Tracked parcel", "shippingConditions":TERMS}
NESTED = {"@type":"OfferShippingDetails", "hasShippingService":SERVICE}


def refs(details=SHIP, *, store=False, address=None, product_changes=None, offer_changes=None, extras=()):
    product = copy.deepcopy(PRODUCT)
    company = {**MAKER, "address":address or {"addressCountry":"CN"},
               "sameAs":"https://www.aliexpress.com/store/7654321"}
    if store:
        product.pop("manufacturer")
    product.update(product_changes or {})
    product["offers"].update(url=ITEM, sku=product["sku"], shippingDetails=details)
    product["offers"].update(offer_changes or {})
    results = []
    _page_offers(NAME,PAGE,markup(product,company,extras),STAMP,ali_references=results)
    return results


class AliDispatchTests(unittest.TestCase):
    def test_selected_nested_service_preserves_evidence_and_never_adds_duty_twice(self):
        from ali_sourcing import classify
        service = {**SERVICE,"validThrough":"2026-12-12T06:48:00Z",
                   "shippingConditions":{**TERMS,"shippingRate":{**TERMS["shippingRate"],
                       "validThrough":"2026-12-12T06:25:00Z"}}}
        for store in (True,False):
            records = refs({**NESTED,"hasShippingService":service},store=store,offer_changes={"url":SELECTED})
            record, = records
            self.assertEqual(record["shipsFromCountry"],"CN")
            self.assertIn("shippingConditions.shippingOrigin",record["dispatchEvidence"]["recordLocator"])
            price, = record["publishedOffers"]
            self.assertEqual(price["expiresAt"],"2026-12-12T06:25:00+00:00")
            route, = price["deliveryOptions"]
            self.assertEqual(route["shippingName"],"Tracked parcel")
            self.assertIn("shippingConditions.shippingRate.value",route["freightLocator"])
            self.assertIn("shippingConditions.description",route["importLocator"])
            matched, = classify({},records,"97201",500,STAMP)["offers"]
            self.assertTrue(matched["dutyIncluded"])
            self.assertEqual(matched["total"],937.50)
            self.assertEqual(matched["shippingEstimate"],12.50)
            self.assertEqual(matched["salesTax"],0)
            for zip_code,quantity in (("97202",500),("97201",499),("97201",501)):
                self.assertFalse(classify({},records,zip_code,quantity,STAMP)["offers"])

    def test_service_reference_and_bounded_range_use_only_published_scope(self):
        from ali_sourcing import classify
        condition = {**TERMS,"@id":"#rate","description":TERMS["description"]+" U.S. sales tax is included.",
                     "shippingDestination":[{"addressCountry":"US","postalCodeRange":{
                         "postalCodeBegin":"97200","postalCodeEnd":"97202","validUntil":"2026-12-12T06:10:00Z"}}]}
        del condition["purchaseTax"],condition["shippingOrigin"],condition["orderQuantity"]
        service = {**SERVICE,"@id":"#service","shippingConditions":{"@id":"#rate"}}
        parent = {**NESTED,"shippingOrigin":SHIP["shippingOrigin"],"hasShippingService":{"@id":"#service"},
                  "numItems":{"minValue":500,"maxValue":500,"unitCode":"H87"}}
        records = refs(parent,offer_changes={"url":SELECTED},extras=[service,condition])
        price, = records[0]["publishedOffers"]
        self.assertEqual(price["expiresAt"],"2026-12-12T06:10:00+00:00")
        match, = classify({},records,"97201",500,STAMP)["offers"]
        self.assertTrue(match["taxIncluded"])
        self.assertEqual(match["total"],937.50)
        self.assertFalse(classify({},records,"97203",500,STAMP)["offers"])
        self.assertNotIn("publishedOffers",refs(parent,extras=[service,condition,condition])[0])

    def test_nested_service_rejects_ambiguous_terms_quantity_fees_and_expiry(self):
        def reject(detail=NESTED,**offer):
            with self.subTest(detail=detail,offer=offer):
                for record in refs(detail,offer_changes={"url":SELECTED,**offer}):
                    self.assertNotIn("publishedOffers",record)
        reject(url=SELECTED.partition("?")[0])
        reject(url=SELECTED+"&size=L")
        reject(description="Buyer pays duties on delivery")
        reject(dutyIncluded=False)
        reject(purchaseTax={"currency":"USD","value":"4.99"})
        reject([NESTED,{**SHIP,"doesNotShip":True}])
        reject({**NESTED,"hasShippingService":[SERVICE,SERVICE]})
        reject({**NESTED,"shippingDestination":{"addressCountry":"US","postalCode":"10001"}})
        reject({**NESTED,"shippingRate":TERMS["shippingRate"]})
        reject({**NESTED,"shippingOrigin":{"addressCountry":"HK"}})
        reject({**NESTED,"numItems":501})
        for changes in ({"validFrom":"2027-01-01"},{"name":"Members only"},{"freeShippingThreshold":25},
                        {"validForMemberTier":"Prime"},{"seller":"Another store"},{"shippingTerms":"DAP"},
                        {"shippingConditions":[TERMS,{"@id":"#unknown"}]},{"shippingConditions":[TERMS,TERMS]},
                        {"shippingConditions":{"@id":"#unknown"}},{"sku":"12345678901234568"}):
            reject({**NESTED,"hasShippingService":{**SERVICE,**changes}})
        for changes in ({"orderValue":12},{"orderQuantity":0},{"orderQuantity":501,"numItems":500},
                        {"eligibleQuantity":{"minValue":1,"maxValue":500}},{"validThrough":"2026-01-01"},
                        {"shippingDestination":{"addressCountry":"US"}},{"doesNotShip":True},
                        {"shippingOrigin":{"addressCountry":"China","addressRegion":"Hong Kong"}},
                        {"shippingDestination":{"addressCountry":"US","postalCode":"97201","postalCodePrefix":"97"}},
                        {"shippingRate":{"currency":"USD","value":"1.005"}},
                        {"shippingRate":{"currency":"EUR","value":"10"}},
                        {"purchaseTax":{"currency":"USD","value":"1","minValue":"0"}},
                        {"purchaseTax":{"currency":"USD","value":"0","validUntil":"2025-01-01"}},
                        {"description":TERMS["description"]+" Sales tax is included."},
                        {"description":TERMS["description"]+" Other charges due on delivery."},
                        {"importChargesIncluded":False},{"handlingFee":2},{"shippingLabel":"Other service"}):
            reject({**NESTED,"hasShippingService":{**SERVICE,"shippingConditions":{**TERMS,**changes}}})

    def test_bound_first_party_price_tier_and_dispatch(self):
        for store in (False,True):
            offer = {"minOrderQuantity":500,"validThrough":"2026-12-12T06:32:00Z"}
            ref, = refs(DDP,store=store,offer_changes=offer)
            row, = ref["publishedOffers"]
            self.assertEqual((row["marketplaceUrl"],row["url"],row["supplier"]),(ITEM,PAGE,MAKER["name"]))
            self.assertEqual((row["price"],row["unit"],row["currency"]),(1.85,"piece","USD"))
            self.assertEqual((row["minOrderQuantity"],row["tierMinQuantity"],row["tierMaxQuantity"]),(500,500,999))
            self.assertEqual(row["expiresAt"],"2026-12-12T06:32:00+00:00")
            self.assertIn(".price",row["recordLocator"])
            delivery, = row["deliveryOptions"]
            self.assertEqual((delivery["quantity"],delivery["destinationPostalCode"]),(500,"97201"))
            self.assertEqual((delivery["shippingAmount"],delivery["purchaseTaxAmount"]),("12.50","0"))
            self.assertTrue(delivery["importChargesIncluded"])
            self.assertNotIn("totalAmount",row)
            self.assertNotIn("totalAmount",delivery)

    def test_no_quote_for_unbound_variant_non_usd_promos_or_missing_rate(self):
        for updates in ({"priceCurrency":"CNY"},{"description":"Welcome deal"},{"validForMemberTier":"Gold"},
                        {"promotion":True},{"url":ITEM.split("?")[0]},{"availability":None},
                        {"minOrderQuantity":600},{"price":None}):
            ref, = refs(DDP,offer_changes=updates)
            self.assertNotIn("publishedOffers",ref)
        for updates in ({"orderQuantity":499},{"orderQuantity":1000},{"shippingRate":None},
                        {"shippingRate":{"currency":"USD","value":"7.25","validThrough":"2025-01-01"}},
                        {"shippingDestination":{"addressCountry":"US"}},{"shippingOrigin":{"addressCountry":"HK"}}):
            ref, = refs({**DDP,**updates})
            self.assertNotIn("publishedOffers",ref)

    def test_current_exact_offer_on_store_and_manufacturer_page(self):
        for store in (True,False):
            row, = refs(store=store)
            self.assertEqual(row["shipsFromCountry"],"CN")
            self.assertEqual(row["url"],ITEM)
            proof = row["dispatchEvidence"]
            self.assertEqual((proof["recordUrl"],proof["checkedAt"]),(PAGE,STAMP))
            self.assertIn("shippingOrigin",proof["recordLocator"])
            self.assertIn("addressCountry",proof["recordLocator"])
            other = lookup({"url":ITEM.replace("12345","20000"),"shopId":"7654321"}, [row])
            self.assertNotIn("shipsFromCountry",other)
            self.assertNotIn("dispatchEvidence",other)

    def test_reference_nodes_and_different_variant_selector(self):
        shipping = {**SHIP,"@id":"#service","shippingOrigin":{"@id":"#warehouse"}}
        china = {"@id":"#warehouse","@type":"DefinedRegion","addressCountry":"China"}
        row, = refs({"@id":"#service"},extras=[china,shipping],offer_changes={"url":ITEM.replace("sku_id","skuId")})
        self.assertEqual(row["shipsFromCountry"],"CN")
        self.assertIn("?skuId=12345",row["url"])
        self.assertEqual(refs(offer_changes={"url":ITEM+"&skuId=33"}),[])
        row, = refs(offer_changes={"url":ITEM+"&size=large"})
        self.assertNotIn("dispatchEvidence",row)

    def test_mixed_origins_block_only_the_conflicting_selection(self):
        first = {**PRODUCT["offers"],"url":ITEM,"shippingDetails":SHIP}
        second = {**first,"url":ITEM.replace("sku_id","skuId"),
                  "shippingDetails":{**SHIP,"shippingOrigin":{"addressCountry":"CA"}}}
        third = {**first,"url":ITEM.replace("12345","12455")}
        output = []
        company = {**MAKER, "address":{"addressCountry":"CN"}}
        _page_offers(NAME,PAGE,markup({**PRODUCT,"offers":[first,second,third]},company),STAMP,ali_references=output)
        self.assertEqual([r["shipsFromCountry"] for r in output],["other","other","CN"])
        self.assertEqual(["dispatchEvidence" in r for r in output],[False,False,True])

    def test_destination_name_country_and_same_as_are_insufficient(self):
        for details in (None,{"@type":"OfferShippingDetails","shippingDestination":{"addressCountry":"CN"}},
                        {**SHIP,"shippingDestination":{"addressCountry":"CA"}},
                        {**SHIP,"doesNotShip":True},{**SHIP,"validThrough":"2026-01-01"},
                        {**SHIP,"shippingOrigin":{"addressCountry":"CN","validThrough":"2026-01-01"}},
                        [SHIP,{"@type":"OfferShippingDetails"}]):
            row, = refs(details)
            self.assertNotIn("dispatchEvidence",row)
        row, = refs(product_changes={"sameAs":ITEM},offer_changes={"seller":{"name":"Different store"}})
        self.assertFalse(row["sellerDeclared"])
        self.assertNotIn("dispatchEvidence",row)

    def test_conflicts_and_non_mainland_are_never_proof_of_china_dispatch(self):
        for origin in ({"addressCountry":"US"},{"addressCountry":"HK"},
                       {"addressCountry":"China","addressRegion":"Hong Kong"},
                       {"addressCountry":"CN","addressLocality":"澳門"}):
            foreign = {**SHIP,"shippingOrigin":origin}
            for details in (foreign,[SHIP,foreign]):
                row, = refs(details)
                self.assertEqual(row["shipsFromCountry"],"other")
                self.assertNotIn("dispatchEvidence",row)
            for store in (False, True):
                self.assertFalse(refs(address=origin,store=store))

    def test_mismatched_sku_pack_and_expiry(self):
        for store in (False,True):
            self.assertFalse(refs(offer_changes={"sku":"wrong"},store=store))
            self.assertFalse(refs(product_changes={"validUntil":"2025-01-01"},store=store))
            for extra in ({"sku":"wrong"},{"packQuantity":4}):
                row, = refs({**SHIP,**extra},store=store)
                self.assertNotIn("dispatchEvidence",row)
            row, = refs(product_changes={"additionalProperty":{"name":"pieces per pack","value":6}},
                        offer_changes={"packQuantity":6},store=store)
            self.assertEqual((row["packQuantity"],row["shipsFromCountry"]),(6,"CN"))

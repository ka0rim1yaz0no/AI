"""AliExpress sourcing decisions using isolated, dated catalog and checkout records."""
import copy
import unittest

from ali_sourcing import classify
from concurrent.futures import Future
from unittest.mock import patch


NOW = "2026-12-15T11:00:00+00:00"
CHECK = "2026-12-15T10:52:00+00:00"
END = "2026-12-15T11:52:00+00:00"
STALE = "2026-12-15T09:59:59+00:00"
FUTURE = "2026-12-15T11:01:00+00:00"


def offer(n=1, price=12, shipping=3, duty=2, tax=0, **overrides):
    return {"url":f"https://www.aliexpress.us/item/32568012345678{n:02d}.html",
            "store":f"Precision {n} Store", "title":"Acme AX-35 tool kit",
            "variant":"AX-35A-B / US plug", "sku":f"12000012345678{n:02d}",
            "priceBasis":"regular", "price":price, "currency":"USD", "pieces":1,
            "checkedAt":CHECK, "expiresAt":END, "shipsFrom":"China", "shipping":shipping,
            "city":"Portland, OR", "checkout":{"postalCode":"97201", "duty":duty, "tax":tax,
                                             "total":round(price+shipping+duty+tax,2)}, **overrides}


def record(row, maker=False, **overrides):
    identity = ({"manufacturer":row["store"], "manufacturerAddressCountry":"CN",
                 "countryOfOrigin":"CN", "sellerDeclared":True} if maker else
                {"seller":row["store"], "sellerAddressCountry":"CN", "storeDeclared":True})
    return {"url":row["url"], "recordUrl":"https://example.org/catalog/tool",
            "checkedAt":CHECK, "recordLocator":"Offer.seller.address", **identity, **overrides}


def origin(row, **overrides):
    return record(row, url=row["url"]+"?sku_id="+row["sku"], shipsFromCountry="CN",
                  dispatchEvidence={"recordUrl":"https://example.org/catalog/tool",
                                    "recordLocator":"Offer.shippingDetails.shippingOrigin", "checkedAt":CHECK},
                  **overrides)


def option(n=1, **overrides):
    item = offer(n)
    num = item["url"].split("/")[-1].split(".")[0]
    return {**{k:item[k] for k in ("url","store","title","variant","checkedAt","price","shipsFrom")},
            "sellerCountry":"China Mainland", "comparisonOnly":True, "sourceMethod":"Melovo",
            "priceDate":"2026-12-14", "referenceUrl":f"https://melovo.shop/tools/acme-tool-{num}/",
            **overrides}


class SourcingTests(unittest.TestCase):
    def test_comparison_shop_has_its_own_exact_service_declaration_and_is_never_mainland(self):
        import os
        import time
        from ali_sourcing import expand_delivery
        from test_ali_dispatch import DDP, ITEM, NAME, PAGE, STAMP, refs

        sku="1200000123456789"
        url=ITEM.split("?")[0]
        live={"sourceMethod":"Omkar","sellerCountry":"HK","store":"Lumen Ceramics",
              "url":"https://www.aliexpress.us/item/3256801234567801.html","globalUrl":url,
              "variant":"Blue","title":"Lumen Ceramic Mug","sku":sku,"currency":"USD",
              "price":1.85,"priceBasis":"standard-sale","newShopper":False,
              "originCountry":"CN","shipsFrom":"China","shippingCountry":"US",
              "countryShipping":12.50,"shippingMethod":"Ground","checkedAt":STAMP,
              "expiresAt":"2026-12-12T07:00:00+00:00"}
        def check(offer=live,postal="97201",country="HK",origin="China",second=None,**service):
            details={**DDP,"orderQuantity":1,"name":"Ground",**service}
            if details.get("purchaseTax") is None:
                details.pop("purchaseTax",None)
            records=refs([details,{**details,**second}] if second else details,store=True,
                         address={"addressCountry":country},product_changes={"countryOfOrigin":origin},
                         offer_changes={"url":url+"?sku_id="+sku,"validThrough":"2026-12-12T06:32:00Z",
                             "eligibleQuantity":{"@type":"QuantitativeValue","minValue":1,"maxValue":9,"unitCode":"H87"}})
            source={"liveOptions":[offer],"chinaSourcing":{"offers":[]}}
            with patch.dict(os.environ,AISSISTLY_OFFLINE="0"),patch("ali_sourcing.now",return_value=STAMP), \
                 patch("sources.now",return_value=STAMP), \
                 patch("manufacturer_search.linked_ali_pages",return_value=(records,{})) as lookup:
                expand_delivery({"supplier":source},NAME,postal,1,[],[],None,None,time.monotonic()+4)
                if offer is live:
                    self.assertEqual([r["skus"] for r in lookup.call_args.args[1]],[[sku],[sku]])
            self.assertFalse(source["chinaSourcing"]["offers"])
            return source["liveOptions"][0]
        row=check()
        self.assertTrue(row["dutyIncluded"])
        self.assertEqual(row["dutyEvidence"]["recordUrl"],PAGE)
        self.assertEqual(row["shippingPostalCode"],"97201")
        self.assertEqual(row["sellerDeclaration"]["total"],14.35)
        self.assertEqual(row["expiresAt"],"2026-12-12T06:32:00+00:00")
        self.assertNotIn("dutyIncluded",live)
        covered={**live,"dutyIncluded":True,"dutyBasis":"Selected service · DDP"}
        self.assertEqual(check(covered)["sellerDeclaration"]["total"],14.35)
        self.assertNotIn("sellerDeclaration",check(covered,postal="97202"))
        self.assertNotIn("sellerDeclaration",check({**covered,"duty":1.55}))
        self.assertEqual(check(second={"name":"Express","shippingRate":{"currency":"USD","value":22}})[
            "sellerDeclaration"]["total"],14.35)
        bundled=DDP["description"]+" Sales tax is included."
        result=check(description=bundled,purchaseTax=None)["sellerDeclaration"]
        self.assertTrue(result["taxIncluded"])
        self.assertNotIn("salesTax",result)
        self.assertEqual(result["total"],14.35)
        self.assertNotIn("dutyIncluded",check(description=bundled))
        self.assertNotIn("dutyIncluded",check({**live,"salesTax":2},description=bundled,purchaseTax=None))
        for change in ({"sku":"1200000123456788"},{"store":"Other Store"},{"price":3},
                       {"countryShipping":10},{"sellerCountry":"US"},{"dutyExcluded":True},
                       {"originCountry":None},{"shipsFrom":"United States"},{"newShopper":True}):
            with self.subTest(change=change):
                self.assertNotIn("dutyIncluded",check({**live,**change}))
        for change in ({"postal":"97202"},{"country":"CA"},{"origin":"Canada"},{"name":"Express"},
                       {"orderQuantity":2},{"shippingTerms":"DAP"},{"description":"Usually prepaid."}):
            with self.subTest(change=change):
                self.assertNotIn("dutyIncluded",check(**change))

    def test_lower_eligible_sku_gets_a_second_look_after_initial_complete_quote(self):
        import os
        import time
        from ali_sourcing import expand_delivery
        first,second=offer(),offer(2,price=8,shipping=2,duty=1)
        live={**second,"sourceMethod":"Omkar","sellerCountry":"CN","newShopper":False,
              "shippingCountry":"US","countryShipping":1.99,
              "globalUrl":"https://www.aliexpress.com/item/1005002345678901.html"}
        live.pop("checkout")
        source={"storefrontOffers":[first,second],"liveOptions":[live]}
        source["chinaSourcing"]=classify(source,[record(first)],"97201",1,NOW)
        self.assertEqual([r["total"] for r in source["chinaSourcing"]["offers"]],[17])
        def check():
            expand_delivery({"supplier":source},"Acme AX-35A-B","97201",1,[],[record(first)],
                            None,None,time.monotonic()+3)
            return [r["total"] for r in source["chinaSourcing"]["offers"]]
        with patch.dict(os.environ,AISSISTLY_OFFLINE="0"),patch("ali_sourcing.now",return_value=NOW), \
             patch("sources.now",return_value=NOW),patch("ali_live_lookup._detail") as api, \
             patch("manufacturer_search.linked_ali_pages",return_value=([],{})) as pages:
            self.assertEqual(check(),[17])
            self.assertEqual([r["skus"] for r in pages.call_args.args[1]],[[second["sku"]]]*2)
            pages.side_effect=TimeoutError()
            self.assertEqual(check(),[17])
            self.assertTrue(source["deliverySearch"]["optionSearchInterrupted"])
            pages.side_effect=None
            pages.return_value=([record(second)],{})
            self.assertEqual(check(),[11,17])
            self.assertEqual(check(),[11,17])
            self.assertEqual(pages.call_count,3)
            api.assert_not_called()

    def test_additional_seller_page_supplies_complete_ali_quote_without_affiliate(self):
        from ali_sourcing import expand_delivery
        from test_ali_dispatch import DDP, refs, STAMP
        source={"status":"key missing","listings":[],"chinaSourcing":{"offers":[]}}
        output={"supplier":source}
        extra=Future()
        extra.set_result({"delivery":{"postalCode":"97201"},"orderQuantity":500,"searchesCompleted":2,
                          "aliexpressReferences":refs(DDP)})
        ads={"options":[],"candidates":[],"summary":{"matchedSellers":0}}
        with patch("ali_reference_prices.more_sellers",return_value=ads) as search, patch("ali_sourcing.now",return_value=STAMP):
            expand_delivery(output,"ceramic mugs","97201",500,[],[],None,extra,999999999)
            row,=source["chinaSourcing"]["offers"]
            self.assertEqual(row["total"],937.50)
            self.assertEqual(source["deliverySearch"]["aliRecords"],1)
            self.assertEqual(output["additionalManufacturers"]["orderQuantity"],500)
            expand_delivery(output,"ceramic mugs","97201",500,[],[],None,extra,999999999)
            search.assert_called_once()

    def test_state_rule_is_only_for_missing_general_tax_on_covered_oregon_delivery(self):
        from tradelane_shipping import TAX
        from test_ali_dispatch import DDP, refs, STAMP
        rule={"recordUrl":TAX,"recordLocator":"State general tax","amount":0,"checkedAt":STAMP,
              "sourceName":"Oregon Department of Revenue"}
        terms={k:v for k,v in DDP.items() if k!="purchaseTax"}
        def search(proof,**changes):
            return classify({"generalTax":proof},refs({**terms,**changes}),"97201",500,STAMP)["offers"]
        row,=search(rule)
        self.assertEqual((row["salesTax"],row["total"],row["taxBasis"]),(0,937.5,"state-rule"))
        for change in ({"amount":1},{"recordUrl":"https://example.com"},{"checkedAt":"2025-03-04T00:00:00Z"}):
            self.assertFalse(search({**rule,**change}))
        self.assertFalse(search(rule,shippingTerms="DAP"))
        self.assertFalse(search(rule,purchaseTax={"currency":"USD","value":"unknown"}))
        self.assertFalse(search(rule,shippingDestination={"addressCountry":"US","postalCode":"97202"}))
        self.assertFalse(search(None))

    def test_slow_catalog_cannot_consume_the_sku_lookup_budget(self):
        from ali_sourcing import expand_delivery
        from test_ali_dispatch import DDP, refs, STAMP
        import os
        import time
        extra=Future()
        output={"supplier":{"chinaSourcing":{"offers":[]}}}
        ads={"options":[],"candidates":[{"sourceMethod":"Omkar","url":"https://example.org",
             "skus":["1234567890123"],"discoveryOnly":True}],"summary":{}}
        late={"delivery":{"postalCode":"97201"},"searchesCompleted":1,"aliexpressReferences":refs(DDP)}
        with patch.dict(os.environ,AISSISTLY_SEARXNG_URL="https://example.org"), \
             patch.object(extra,"result",side_effect=[TimeoutError(),late]) as job, \
             patch("ali_reference_prices.more_sellers",return_value=ads), \
             patch("manufacturer_search.linked_ali_pages",return_value=([],{})) as lookup, \
             patch("ali_sourcing.now",return_value=STAMP):
            expand_delivery(output,"Ceramic mugs","97201",500,[],[],None,extra,time.monotonic()+4)
        self.assertLess(job.call_args_list[0].kwargs["timeout"],1.5)
        lookup.assert_called_once()
        self.assertEqual(output["additionalManufacturers"],late)
        self.assertEqual(output["supplier"]["deliverySearch"]["aliRecords"],1)
        self.assertEqual(output["supplier"]["chinaSourcing"]["offers"][0]["total"],937.5)

    def test_interrupted_extra_sources_never_invent_coverage(self):
        from ali_sourcing import expand_delivery
        extra=Future()
        extra.set_exception(TimeoutError())
        source={"chinaSourcing":{"offers":[]},"optionRecords":[option(shippingBanner="Free")]}
        with patch("ali_reference_prices.more_sellers",side_effect=TimeoutError()),patch("ali_sourcing.now",return_value=NOW):
            expand_delivery({"supplier":source},"tools","97201",1,[],[],None,extra,999999999)
        self.assertTrue(source["deliverySearch"]["optionSearchInterrupted"])
        self.assertTrue(source["deliverySearch"]["catalogInterrupted"])
        self.assertEqual(source["chinaSourcing"]["leads"][0]["shippingBanner"],"Free")
        self.assertFalse(source["chinaSourcing"]["offers"])

    def test_public_ali_total_requires_the_same_stock_order_postal_and_duty_paid_route(self):
        from test_ali_dispatch import DDP, refs, STAMP
        for store in (True,False):
            def search(terms,qty=500,zip_code='97201'):
                return classify({},refs(terms,store=store),zip_code,qty,STAMP)["offers"]
            row,=search(DDP)
            self.assertEqual(row["role"],"store" if store else "manufacturer")
            self.assertEqual((row["total"],row["shippingEstimate"],row["dutyIncluded"]),(937.5,12.5,True))
            self.assertEqual(row["sku"],"12345")
            self.assertEqual(search(DDP,1),[])
            self.assertEqual(search(DDP,zip_code='98101'),[])
            for changes in ({"shippingTerms":"DAP"},{"purchaseTax":None},{"orderQuantity":499}):
                self.assertEqual(search({**DDP,**changes}),[])

    @staticmethod
    def partial_listing(*, seller=False, postal="97201", qty=1, source=None, extra=None, **changes):
        from test_ali_dispatch import DDP, refs, STAMP
        details={k:v for k,v in DDP.items() if k not in ("purchaseTax","shippingTerms","description")}
        details.update(orderQuantity=1)
        details.update(changes)
        item={"eligibleQuantity":{"@type":"QuantitativeValue","value":1,"unitCode":"H87"},**(extra or {})}
        return classify(source or {},refs(details,store=seller,offer_changes=item),postal,qty,STAMP)["offers"]

    def test_public_partial_zip_quote_can_support_customs_but_is_not_delivered(self):
        from test_ali_dispatch import STAMP, PAGE, ITEM
        from test_us_customs import TAX, schedule
        from us_customs import assess
        rule={**TAX,"checkedAt":STAMP}
        for seller in (False,True):
            row,=self.partial_listing(seller=seller,source={"generalTax":rule})
            self.assertEqual((row["price"],row["priceBasis"],row["url"],row["sku"]),(1.85,"regular",ITEM,"12345"))
            self.assertEqual((row["shippingEstimate"],row["shippingPostalCode"],row["quantity"]),(12.5,"97201",1))
            self.assertEqual(row["role"],"store" if seller else "manufacturer")
            self.assertEqual(row["goodsEvidence"]["recordUrl"],PAGE)
            self.assertEqual(row["freightEvidence"]["recordUrl"],PAGE)
            self.assertIn("shippingRate.value",row["shippingLocator"])
            self.assertFalse({"total","taxEvidence","salesTax","duty","dutyEvidence","dutyIncluded"} & row.keys())
            board={"supplier":{"chinaSourcing":{"offers":[row]},"generalTax":rule},"translatedQuery":"ceramic mugs"}
            projected=assess(board,"97201",1,schedule(),STAMP)["quote"]
            self.assertEqual((projected["platform"],projected["shipping"],projected["duty"],projected["withDuty"]),
                             ("AliExpress",12.50,0.45,14.80))
            self.assertNotIn("total",row)

    def test_public_partial_quote_keeps_explicit_amounts_including_free_shipping(self):
        for tax in ("0","1.99"):
            row,=self.partial_listing(purchaseTax={"currency":"USD","value":tax},
                                      shippingRate={"currency":"USD","value":"0"},shippingTerms="DAP")
            self.assertEqual((row["salesTax"],row["shippingEstimate"]),(float(tax),0))
            self.assertIn("purchaseTax.value",row["taxEvidence"]["recordLocator"])
            self.assertFalse({"total","duty","dutyIncluded"} & row.keys())

    def test_reject_ambiguous_partial_shipping_coverage_or_inconsistent_charges(self):
        for changed in ({"qty":2},{"postal":"10001"},{"shippingTerms":"DDP"},
                        {"description":"Import duties included."},{"shippingLabel":"Tariffs paid"},
                        {"extra":{"description":"Seller prepaid customs charges"}},
                        {"extra":{"description":"New shopper promo"}},{"extra":{"promotion":True}},
                        {"extra":{"url":"https://www.aliexpress.com/item/1005041234567890.html"}},
                        {"purchaseTax":{"currency":"USD","value":"bad"}},
                        {"purchaseTax":{"currency":"CAD","value":"0"}},
                        {"purchaseTax":{"currency":"USD","value":"0.009"}},
                        {"shippingRate":{"currency":"USD","value":"0.001"}},
                        {"shippingRate":{"currency":"USD","value":"0","validThrough":"2025-01-01"}},
                        {"shippingDestination":{"addressCountry":"US"}}):
            with self.subTest(changed=changed):
                self.assertFalse(self.partial_listing(**changed))

    def rank(self, rows, refs, *, quantity=1, postal="97201", **extra):
        return classify({"storefrontOffers":rows, **extra},refs,postal,quantity,NOW)["offers"]

    def test_manufacturer_then_store_within_each_rank_by_delivered_cost(self):
        rows = [offer(1,12,1), offer(2,10,20), offer(3,8,1), offer(4,3,10), offer(5,1,checkout=None)]
        refs = [record(r,maker=i<2) for i,r in enumerate(rows)]
        before = copy.deepcopy((rows,refs))
        ranked = self.rank(rows,refs)
        self.assertEqual([(r["role"],r.get("total")) for r in ranked], [
            ("manufacturer",15),("manufacturer",32),("store",11),("store",15),("store",None)])
        self.assertEqual(ranked[0]["manufacturerEvidence"],refs[0])
        self.assertNotIn("manufacturerEvidence",ranked[2])
        self.assertEqual(ranked[2]["storeLocation"]["country"],"CN")
        self.assertEqual(ranked[0]["shipsFromCountry"],"CN")
        self.assertEqual((rows,refs),before)

    def test_seller_and_route_both_required(self):
        row = offer(store="Acme Official China Factory Store")
        proof = record(row)
        for refs in ([], [record(row,storeDeclared=False)], [record(row,sellerAddressCountry="HK")],
                     [record(row,seller="Someone else")], [record(row,packQuantity=3)],
                     [proof,record(row,seller="Other")], [proof,record(row,shipsFromCountry="other")],
                     [record(row,maker=True,sellerDeclared=False)]):
            with self.subTest(refs=refs):
                self.assertFalse(self.rank([row],refs))
        for change in ({"sellerCountry":"Hong Kong, China"}, {"sellerCountry":"Taiwan"},
                       {"shipsFrom":"Hong Kong"}, {"shipsFrom":"US"}, {"shipsFromCountry":"US"},
                       {"shipsFrom":None}, {"shipsFrom":"Macao"}):
            with self.subTest(change=change):
                self.assertFalse(self.rank([{**row,**change}],[proof]))
        self.assertEqual(self.rank([row],[proof])[0]["role"],"store")
        aliases = [record(row,shopIds=["2345"]),record(row,seller="Other",shopIds=["2345"])]
        self.assertFalse(self.rank([{**row,"shopId":"2345"}],aliases))

    def test_sku_bound_dispatch_and_explicit_global_alias(self):
        row = offer(shipsFrom=None)
        ref = origin(row)
        matched, = self.rank([row],[ref])
        self.assertEqual(matched["dispatchEvidence"],ref["dispatchEvidence"])
        alias = "https://www.aliexpress.com/item/1005001234567801.html"
        global_ref = {**ref,"url":alias+"?sku_id="+row["sku"]}
        self.assertEqual(self.rank([{**row,"globalUrl":alias}],[global_ref])[0]["total"],17)
        for invalid in (global_ref,{**ref,"url":row["url"]},{**ref,"url":row["url"]+"?sku_id=123"},
                        {**ref,"dispatchEvidence":None},
                        {**ref,"dispatchEvidence":{**ref["dispatchEvidence"],"checkedAt":STALE}},
                        {**ref,"url":offer(2)["url"]+"?sku_id="+row["sku"],"shopIds":["42"]}):
            with self.subTest(invalid=invalid):
                self.assertFalse(self.rank([{**row,"shopId":"42"}],[invalid]))

    def test_affiliate_listing_needs_its_own_dispatch_and_cannot_inherit_checkout(self):
        row = offer()
        listing = {"seller":row["store"],"url":row["url"],"price":9,"currency":"USD",
                   "title":row["title"],"checkedAt":CHECK,"sourceMethod":"aliexpress.affiliate.product.query"}
        proof = record(row, maker=True)
        self.assertFalse(self.rank([],[proof],listings=[listing]))
        route = origin(row)["dispatchEvidence"]
        rooted = {**proof,"shipsFromCountry":"CN","dispatchEvidence":route}
        ranked, = self.rank([],[rooted],listings=[listing])
        self.assertEqual((ranked["role"],ranked["price"]),("manufacturer",9))
        self.assertNotIn("total",ranked)
        self.assertFalse(self.rank([],[rooted],listings=[{**listing,"sku":row["sku"]}]))
        self.assertFalse(self.rank([],[rooted],marketListings=[listing]))

    def test_expiry_links_promotion_and_quantity(self):
        row = offer()
        proof = record(row)
        for changes in ({"newShopper":True},{"onePerShopper":True},{"priceBasis":"displayed"},
                        {"couponCode":"NEW"},{"promotion":True},{"conditionalPrice":True},
                        {"conflict":True},{"comparisonOnly":True},{"currency":"CAD"},{"price":0},
                        {"available":False},{"checkedAt":STALE},{"checkedAt":FUTURE},{"expiresAt":NOW}):
            with self.subTest(changes=changes):
                self.assertFalse(self.rank([{**row,**changes}],[proof]))
        for status in ("dead","invalid","blocked"):
            self.assertFalse(self.rank([row],[proof],linkChecks={row["url"]:{"linkStatus":status}}))
        for stamp in ("2026-12-14T11:00:00Z",FUTURE):
            self.assertFalse(self.rank([row],[{**proof,"checkedAt":stamp}]))
        self.assertFalse(self.rank([row],[proof],quantity=2))
        self.assertEqual(self.rank([row],[proof],quantity=None)[0]["quantity"],1)
        self.assertFalse(self.rank([],[proof],feed="export",listings=[row]))

    def test_checkout_requires_full_reconciled_tax_duty_freight_and_destination(self):
        row = offer(price=10.01,shipping=2.10,tax=.32,duty=1.19)
        proof = record(row)
        result, = self.rank([row],[proof])
        self.assertEqual((result["total"],result["shippingEstimate"],result["salesTax"],result["duty"]),
                         (13.62,2.1,.32,1.19))
        self.assertIn(row["sku"],result["dutyEvidence"]["recordLocator"])
        for change in ({"total":13.61},{"tax":None},{"duty":None},{"duty":True},
                       {"postalCode":"97202"},{"sku":"99999999999999"}):
            updated = {**row,"checkout":{**row["checkout"],**change}}
            with self.subTest(change=change):
                self.assertNotIn("total",self.rank([updated],[proof])[0])
        for change in ({"shipping":None},{"sku":None},{"checkout":None}):
            self.assertNotIn("total",self.rank([{**row,**change}],[proof])[0])
        self.assertNotIn("total",self.rank([row],[proof],postal="10001")[0])
        self.assertEqual(self.rank([offer(shipping=0,duty=0,tax=0)],[proof])[0]["total"],12)

    def test_partial_regular_checkout_binds_freight_without_implying_duty_or_tax(self):
        row=offer(checkout=None,shipping=2.10)
        proof=record(row)
        partial={"sku":row["sku"],"shipping":2.10,"postalCode":"97201"}
        for charges in ({},{"tax":0},{"duty":1.55}):
            selected={**row,"partialCheckout":{**partial,**charges}}
            result,=self.rank([selected],[proof])
            self.assertEqual((result["priceBasis"],result["shippingEstimate"],result["shippingPostalCode"]),
                             ("regular",2.10,"97201"))
            self.assertIn(row["sku"],result["freightEvidence"]["recordLocator"])
            self.assertNotIn("total",result)
            self.assertNotIn("dutyIncluded",result)
            for key,field in (("tax","salesTax"),("duty","duty")):
                if key in charges:
                    self.assertEqual(result[field],charges[key])
                    self.assertEqual(result[key+"Evidence"]["recordUrl"],row["url"])
                else:
                    self.assertNotIn(field,result)
                    self.assertNotIn(key+"Evidence",result)
        for changes in ({"sku":None},{"sku":offer(2)["sku"]},{"shipping":0},{"postalCode":"97202"},
                        {"tax":False},{"duty":-1},{"total":14.1}):
            candidate={**row,"partialCheckout":{**partial,**changes}}
            self.assertNotIn("shippingEstimate",self.rank([candidate],[proof])[0])
        self.assertNotIn("shippingEstimate",self.rank([row],[proof])[0])
        self.assertNotIn("shippingEstimate",self.rank([selected],[proof],postal="10001")[0])
        for flags in ({"newShopper":True},{"checkedAt":STALE},{"comparisonOnly":True}):
            self.assertFalse(self.rank([{**selected,**flags}],[proof]))

    def test_conflicting_selection_or_out_of_stock_offer_cannot_win(self):
        row = offer()
        proof = record(row)
        for change in ({"url":row["url"]+"?sku_id=54321"},{"quantity":10},
                       {"stock":0},{"inStock":False}):
            with self.subTest(change=change):
                self.assertFalse(self.rank([{**row,**change}],[proof]))
        selected = {**row,"url":row["url"]+"?sku_id="+row["sku"]}
        self.assertEqual(self.rank([selected],[proof])[0]["total"],17)

    def test_competing_price_observations_do_not_win(self):
        first = offer(1,12)
        second = offer(1,9)
        self.assertFalse(self.rank([first,second],[record(first)]))
        newer = {**first,"checkedAt":"2026-12-15T10:58:00Z"}
        self.assertEqual(self.rank([second,newer],[record(first)])[0]["price"],12)
        for history in ([first,second,newer],[newer,first,second]):
            self.assertEqual(self.rank(history,[record(first)])[0]["price"],12)

    def test_independent_country_leads_never_supply_checkout_or_verified_roles(self):
        opt = option()
        ad = {"url":opt["url"],"price":5,"store":opt["store"],"checkedAt":CHECK,
              "sourceMethod":"OneFindMe","currency":"USD","comparisonOnly":True,
              "priceBasis":"advertised","expiresAt":"2026-12-15T11:07:00Z"}
        source = {"optionRecords":[opt],"marketListings":[ad]}
        result = classify(source,[],"97201",1,NOW)
        self.assertFalse(result["offers"])
        lead, = result["leads"]
        self.assertEqual(lead["askingPrice"],5)
        self.assertTrue(lead["comparisonOnly"])
        self.assertFalse({"price","total","salesTax","duty","shippingEstimate","role"} & lead.keys())
        for ad_change in ({"store":"Other merchant"},{"url":offer(2)["url"]}):
            changed = {**source,"marketListings":[{**ad,**ad_change}]}
            self.assertNotIn("askingPrice",classify(changed,[],"97201",1,NOW)["leads"][0])
        self.assertFalse(classify({**source,"storefrontOffers":[offer()]},[record(offer())],
                                  "97201",1,NOW)["leads"])
        for changes in ({"priceDate":"2026-09-01"},{"priceDate":"2026-12-16"},{"sellerCountry":"HK"},
                        {"shipsFrom":"US"},{"url":offer(2)["url"]},{"checkedAt":STALE}):
            changed = {**source,"optionRecords":[{**opt,**changes}]}
            self.assertFalse(classify(changed,[],"97201",1,NOW)["leads"])
        conflicting = [opt,option(sellerCountry="US")]
        self.assertFalse(self.rank([offer()],[record(offer())],optionRecords=conflicting))
        self.assertFalse(classify({"optionRecords":conflicting},[],"97201",1,NOW)["leads"])

    def test_expired_or_restricted_ads_cannot_price_an_independent_lead(self):
        opt = option()
        ad = {"url":opt["url"],"price":5,"store":opt["store"],"checkedAt":CHECK,
              "sourceMethod":"OneFindMe","currency":"USD","comparisonOnly":True}
        for change in ({"checkedAt":STALE},{"checkedAt":FUTURE},{"expiresAt":NOW},
                       {"newShopper":True},{"conditionalPrice":True},{"couponCode":"SAVE"}):
            with self.subTest(change=change):
                source = {"optionRecords":[opt],"marketListings":[{**ad,**change}]}
                lead, = classify(source,[],"97201",1,NOW)["leads"]
                self.assertNotIn("askingPrice",lead)
        promo = {**opt,"newShopper":True,"price":ad["price"]}
        lead, = classify({"optionRecords":[promo],"marketListings":[ad]},[],"97201",1,NOW)["leads"]
        self.assertNotIn("askingPrice",lead)

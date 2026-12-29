import unittest
from concurrent.futures import Future
from unittest.mock import patch
import time
from china_stores import compare, _duty_round, _expanded, _scoped, _recent_tax, _general_tax
from competitor_price_search import _price_confirmation
from store_location import _terms
from product_prices import matches

STAMP="2026-12-14T23:23:10Z"
TAX={"recordUrl":"https://www.oregon.gov/dor","recordLocator":"Sales tax","checkedAt":STAMP}


def address(seller, country="CN"):
    return {"country":country,"seller":seller,"checkedAt":STAMP,"recordUrl":"https://shop.example/contact","recordLocator":"Business address"}


def listing(name, price, freight):
    return {"seller":name,"price":price,"title":"Test mug","checkedAt":STAMP,
            "url":"https://"+name+".example/products/cup","shippingEstimate":freight,
            "shippingPostalCode":"97201","priceWithShipping":price+freight,"shippingLocator":"Variant 123"}


def search(rows, *, ali=None, qty=1, tax=TAX, postal="97201"):
    sellers={r["seller"]+".example":address(r["seller"],r.get("country","CN")) for r in rows}
    result={"analysis":{"postalCode":postal},"supplier":{"chinaListings":[ali] if ali else []},
            "competitors":[{"name":"Shopify","status":"results","listings":rows}]}
    return compare(result,sellers,tax,qty,STAMP)["listings"]


class ChinaStores(unittest.TestCase):
    def test_repeat_uses_only_public_identity_and_new_price_for_correct_route(self):
        from collections import OrderedDict
        from china_stores import _remember_variants,_variant_leads,_reopen_variants
        row=dict(listing("origin",12,3),url="https://origin.example/products/cup?variant=455",
                 title="Ceramic mugs",currency="USD",condition="new",variantId="455")
        with patch("china_stores._VARIANTS",OrderedDict()) as saved, \
             patch("competitor_price_search.lookup_cn_variants") as lookup:
            _remember_variants("ceramic mugs",[row])
            leads=_variant_leads("Ceramic mugs")
            self.assertEqual(len(leads),1)
            self.assertFalse(_variant_leads("hiking boots"))
            self.assertNotIn("ceramic mugs",str(saved))
            self.assertNotIn("price",str(saved))
            def check(**changes):
                lookup.return_value=[dict(row,**changes)]
                return _reopen_variants("ceramic mugs","97201",time.monotonic()+3,leads)
            current,=check(price=10,shippingEstimate=1,priceWithShipping=11)
            self.assertEqual(current["priceWithShipping"],11)
            self.assertFalse(check(title="Replacement straw for ceramic mugs"))
            self.assertFalse(check(url=row["url"].replace("origin.example","other.example")))
            self.assertFalse(check(shippingPostalCode="10001"))
            self.assertFalse(check(variantId="234"))
            self.assertFalse(check(condition="used"))
            with patch("china_stores.time.monotonic",return_value=time.monotonic()+86401):
                self.assertFalse(_variant_leads("ceramic mugs"))

    def test_ali_only_result_keeps_the_independent_local_tax_rule(self):
        from china_stores import _read
        catalog=Future()
        catalog.set_result({"listings":[]})
        with patch("china_stores._general_tax",return_value=TAX):
            self.assertEqual(_read(catalog,"97201",time.monotonic()+3),({},TAX,0,[]))

    def _paired(self):
        from tradelane_shipping import STORE, POLICY, TAX as RULE
        url = STORE+"/products/driver-kit"
        seller = "OpenELAB Inc."
        row = dict(listing(seller,60,0), title="Example VR-100 electronics kit",
                   url=url+"?variant=123&_gsid=abc&utm_source=shopify",
                   shippingService="USPS Ground Advantage", condition="new",shipsFromCountry="CN")
        exact=url+"?country=US&currency=USD&variant=123"
        offer = {"title":row["title"],"url":exact,"variantId":"123","manufacturerStatus":"reseller-declared",
                 "supplier":"OpenELAB","checkedAt":STAMP,"expiresAt":"2026-12-15T01:23:10Z",
                 "route":"CN_US","shipsFromCountry":"CN","postalCode":"97201","orderQuantity":1,
                 "currency":"USD","goodsAmount":60,"shippingAmount":0,"shippingName":"YunExpress",
                 "importTreatment":"Included in the item price",
                 "goodsEvidence":{"url":exact,"locator":"Variant 123 · sku · price, availability and warehouse location","checkedAt":STAMP},
                 "freightEvidence":{"url":POLICY,"locator":"§ 2.3 · Global Warehouse · contiguous US · YunExpress","checkedAt":STAMP},
                 "importEvidence":{"url":POLICY,"locator":"§ 4 · Customs & Taxes","checkedAt":STAMP}}
        location={"openelab.com":dict(address(seller),recordUrl=STORE+"/pages/contact",shippingPolicy=POLICY)}
        result={"analysis":{"postalCode":"97201"},"supplier":{},"manufacturers":{"resellerOffers":[offer]},
                "competitors":[{"name":"Shopify","status":"results","listings":[row]}]}
        return result,location,dict(TAX,recordUrl=RULE,sourceName="Oregon Department of Revenue")

    def test_same_seller_independent_shipping_terms_and_state_rule(self):
        result,locations,tax=self._paired()
        shown=compare(result,locations,tax,1,STAMP)
        self.assertEqual(shown["generalTaxEvidence"],tax)
        row,=shown["listings"]
        self.assertEqual(row["deliveredEstimate"],60)
        self.assertEqual(row["shippingService"],"YunExpress")
        self.assertEqual(row["dispatchEvidence"]["basis"],"seller-warehouse")
        self.assertEqual(result["competitors"][0]["listings"][0]["shippingService"],"USPS Ground Advantage")
        self.assertEqual(row["dutyEvidence"]["recordUrl"],locations["openelab.com"]["shippingPolicy"])
        self.assertTrue(row["conditional"])
        offer=result["manufacturers"]["resellerOffers"][0]
        offer.update(purchaseTaxAmount=0,totalAmount=60,conditional=True,
                     taxEvidence={"url":tax["recordUrl"],"locator":"State rule","checkedAt":STAMP},
                     totalEvidence=offer["goodsEvidence"])
        self.assertEqual(compare(result,locations,None,1,STAMP)["dutyIncludedCount"],1)
        offer["totalAmount"]=50
        self.assertEqual(compare(result,locations,tax,1,STAMP)["dutyIncludedCount"],0)

    def test_retailer_policy_cannot_move_to_other_listings_or_disputed_terms(self):
        for changes in ({"supplier":"Another shop"},{"postalCode":"10001"},{"orderQuantity":2},
                        {"shippingName":"USPS"},{"shippingAmount":2},{"goodsAmount":3},
                        {"title":"A different kit"},{"variantId":"999"},{"shipsFromCountry":"US"},
                        {"importTreatment":"Buyer pays"},{"importEvidence":{}},{"route":"US_CN"},
                        {"freightEvidence":None},{"checkedAt":"2026-12-13T23:23:10Z"},
                        {"expiresAt":STAMP},{"url":"https://another.example/products/driver-kit?variant=123"}):
            with self.subTest(changes=changes):
                result,locations,tax=self._paired()
                result["manufacturers"]["resellerOffers"][0].update(changes)
                self.assertEqual(compare(result,locations,tax,1,STAMP)["dutyIncludedCount"],0)
        result,locations,tax=self._paired()
        self.assertEqual(compare(result,locations,tax,2,STAMP)["dutyIncludedCount"],0)
        locations["openelab.com"]["coverage"]="buyer"
        self.assertEqual(compare(result,locations,tax,1,STAMP)["dutyIncludedCount"],0)
        del locations["openelab.com"]["coverage"]
        result["supplier"]["chinaListings"]=[dict(result["competitors"].pop()["listings"][0],
                                                 storeLocation=locations["openelab.com"])]
        self.assertEqual(compare(result,locations,tax,1,STAMP)["dutyIncludedCount"],0)

    def test_reject_stale_or_unrelated_state_tax_evidence(self):
        result,locations,tax=self._paired()
        for proof in (None, TAX, dict(tax,value="USD 1.00"),dict(tax,recordUrl="https://other.example"),
                      dict(tax,checkedAt="2026-12-13T23:23:10Z"),dict(tax,checkedAt="2026-12-15T23:23:10Z")):
            shown=compare(result,locations,proof,1,STAMP)
            self.assertNotIn("generalTaxEvidence",shown)
            self.assertEqual(shown["dutyIncludedCount"],0)
        result["analysis"]["postalCode"]="10001"
        self.assertNotIn("generalTaxEvidence",compare(result,locations,tax,1,STAMP))

    def test_limit_route_requests_to_ten_ids_and_keep_other_batches_on_error(self):
        from china_stores import _read
        rows=[dict(listing("maker",10,2), url=f"https://maker.example/products/item?variant={i}")
              for i in range(1,25)]
        catalog=Future()
        catalog.set_result({"listings":rows})
        def quotes(ids,postal,deadline):
            if "11" in ids:
                raise TimeoutError()
            return [{"variantId":v} for v in ids]
        with patch("store_location.lookup", return_value=None), patch("china_stores._general_tax",return_value=TAX), \
             patch("competitor_price_search.lookup_cn_variants",side_effect=quotes) as call:
            *_,result=_read(catalog,"97201",time.monotonic()+3)
        self.assertEqual(sorted(len(c.args[0]) for c in call.call_args_list),[4,10,10])
        self.assertEqual(len(result),14)

    def test_recheck_fills_missing_checkout_and_uses_exact_duty_service_only(self):
        row = dict(listing("shop",10,0),url="https://shop.example/products/toaster?variant=455")
        for key in ("shippingEstimate","shippingLocator","shippingPostalCode","priceWithShipping"):
            row.pop(key)
        quoted = dict(row, priceWithShipping=11, shippingEstimate=1, shippingPostalCode="97201",
                      currency="USD", variantId="455", condition="new", shippingLocator="quote", shippingService="Air",
                      sku="E1", dutyOption={"shippingEstimate":3,"priceWithShipping":13,"shippingService":"Fast DDP",
                      "shippingLocator":"quote number 2", "shippingPostalCode":"97201"})
        seller = address("shop")
        def check(quote=quoted, proof=seller, qty=1):
            data = {"analysis":{"postalCode":"97201"},"supplier":{},"competitors":[{"name":"Shopify",
                "status":"results","listings":[row]}]}
            return compare(data,{"shop.example":proof},TAX,qty,STAMP,quotes=[quote])["listings"]
        entry, = check()
        self.assertEqual((entry["price"],entry["shippingEstimate"],entry["salesTax"],entry["deliveredEstimate"]),(10,3,0,13))
        self.assertEqual((entry["shipsFromCountry"],entry["sku"]),("CN","E1"))
        self.assertIn("455",entry["dispatchEvidence"]["recordLocator"])
        self.assertNotIn("shippingService",row)
        for change in ({"seller":"other"},{"variantId":"999"},{"shippingPostalCode":"10001"},
                       {"url":"https://other.example/products/toaster?variant=455"},{"condition":"used"},
                       {"checkedAt":"2026-12-13T23:23:10Z"}):
            self.assertNotIn("deliveredEstimate",check(dict(quoted,**change))[0])
        self.assertNotIn("deliveredEstimate",check(qty=2)[0])
        self.assertEqual(check(dict(quoted, price=11)),[])
        terms = dict(seller, shippingPolicy="https://shop.example/pages/shipping",policyNote="All orders included")
        self.assertEqual(check(proof=dict(terms,coverage="included"))[0]["deliveredEstimate"],11)
        self.assertNotIn("deliveredEstimate",check(proof=dict(terms,coverage="buyer"))[0])

    def test_oregon_outage_preserves_observation_time_but_never_an_expired_or_changed_rule(self):
        with patch("china_stores._LAST_TAX",TAX),patch("china_stores._TAX",None),patch("china_stores.now",return_value=STAMP):
            self.assertIsNone(_recent_tax("2026-12-15T23:23:10Z"))
            self.assertIsNone(_recent_tax("2026-12-13T23:23:10Z"))
            with patch("domestic_checkout_records.oregon_tax_rule",return_value=(None,{"status":"unavailable"})):
                rule=_general_tax(time.monotonic()+3)
                self.assertEqual(rule["checkedAt"],STAMP)
                self.assertEqual(rule["basis"],"recent-state-rule")
            with patch("china_stores._TAX",None),patch("domestic_checkout_records.oregon_tax_rule",
                                                      return_value=(None,{"status":"opened-no-match"})):
                self.assertIsNone(_general_tax(time.monotonic()+3))
                self.assertIsNone(_recent_tax(STAMP))

    def test_offer_delivery_terms_must_explicitly_cover_duty(self):
        item = listing("shop",21.45,6)
        for service in ("Standard DDP","Dedicated Line(5-10 Business Day) -Tax & Duty Fee Included",
                        "Standard delivery, import duties prepaid"):
            rows = search([dict(item,shippingService=service),listing("other",2,1)])
            self.assertEqual(rows[0]["deliveredEstimate"],27.45)
            self.assertIn(service,rows[0]["dutyEvidence"]["recordLocator"])
        for service in ("Duty not included","No duty included","DDP only over $100","Free shipping",
                        "Delivery, duties may apply","Taxes included","DDP / DAP","DDP Canada"):
            self.assertNotIn("deliveredEstimate",search([dict(item,shippingService=service)])[0],service)
        for change in ({"qty":5},{"tax":None},{"postal":"02446"}):
            self.assertNotIn("deliveredEstimate",search([dict(item,shippingService="DDP")],**change)[0])

    def test_incomplete_price_leads_to_another_merchant_and_a_cheaper_variant(self):
        def done(value):
            f=Future()
            f.set_result(value)
            return f
        base={"name":"Shopify","status":"results","listings":[listing("cheap",5,0)],"reason":""}
        observed=[]
        def lookup(q,postal,deadline,**scope):
            observed.append((q,postal,scope))
            if scope.get("discovery"):
                return []
            order=listing("shop",13 if scope.get("max_cents") else 15,2)
            return [dict(order,url=order["url"]+"?variant="+str(order["price"]),shippingService="DDP")]
        with patch("china_stores._scoped",side_effect=lookup),patch("store_location.recent",return_value=address("shop")):
            result=_duty_round(done(base),[done(base["listings"])],"mug","97201",["shop.example"],time.monotonic()+5)
        self.assertEqual(result["dutySearch"],{"requested":3,"completed":3,"lowerPriceLimitCents":1699})
        self.assertEqual([r["price"] for r in result["listings"]],[5,13,15])
        self.assertTrue(all(q=="mug" and zip_code=="97201" for q,zip_code,_ in observed))

    def test_price_filter_only_accepts_confirmed_native_usd_limit(self):
        info={"type":"info","code":"price_filter_applied","data":{"request_currency":"USD",
              "conversion":{"max":"native_usd"},"applied_usd":{"max":99.99}}}
        self.assertTrue(_price_confirmation(info,9999))
        self.assertFalse(_price_confirmation(info,9900))
        self.assertFalse(_price_confirmation(dict(info,type="warning"),9999))
        self.assertFalse(_price_confirmation(dict(info,code="shop_filter_unresolved"),9999))

    def test_keyboard_enclosure_color_never_promotes_a_case_or_barebones(self):
        q="mechanical keyboards"
        self.assertTrue(matches(q,"Model NJ81 MAX Mechanical Keyboard · Polar Wind, Lux Trace(smoky Black Case)"))
        for title in ("Mechanical Keyboard Case · Matte black","75% Mechanical Keyboard Barebone Kit",
                      "Mechanical Keyboard · Case only","Mechanical Keyboard without switches"):
            self.assertFalse(matches(q,title),title)

    def test_selected_submodel_must_be_in_the_bundle_not_an_accessory(self):
        title="FNIRSI® HS-02 Intelligent Soldering Iron · 1 Tip With Bag, Hs-02a (Blue), None Adapter"
        self.assertTrue(matches("FNIRSI HS-02A kit",title))
        self.assertTrue(matches("FNIRSI HS-02A kit","FNIRSI HS-02A 100W USB-C Soldering Iron with C2C Cable & Storage Bag"))
        self.assertFalse(matches("FNIRSI HS-02A kit","Case for FNIRSI HS-02A Soldering Iron with C2C Cable & Storage Bag"))
        self.assertTrue(matches("ABC T-380B kit","ABC T-380 Drill · 4 Bits With Case, T-380B"))
        for other in (title.replace("02a","02b"), title.replace("02a","02a/B"),
                      title.replace("Iron","Iron Replacement Tips"), title.replace("1 Tip With Bag","Tool Only"),
                      "FNIRSI® HS-02A Soldering Iron Internal Heat Nut Kit for 3D Printer"):
            self.assertFalse(matches("FNIRSI HS-02A kit",other),other)
        self.assertTrue(matches("mechanical keyboards","ZH870 80% Zornher Mechanical Keyboard · Blackberry"))

    def test_catalog_retries_independent_and_conflicting_variants_excluded(self):
        def done(value):
            task=Future()
            task.set_result(value)
            return task
        fail=Future()
        fail.set_exception(TimeoutError())
        base=done({"name":"Shopify","status":"results","reason":"","listings":[listing("one",10,1)]})
        good=done([dict(listing("one",12,1),url="https://one.example/products/cup?utm_source=shopify"),
                   listing("two",20,0)])
        result=_expanded(base,[fail,good],"mug",time.monotonic()+2)
        self.assertEqual(result["excludedConflicts"],1)
        self.assertEqual([r["seller"] for r in result["listings"]],["two"])

    def test_catalog_scope_only_uses_address_filtered_delivery(self):
        with patch("competitor_price_search.request_json",return_value={"result":{"structuredContent":{"products":[]}}}) as call:
            _scoped("fan","97201",time.monotonic()+5,shops=["abc.example"])
            filters=call.call_args.kwargs["body"]["params"]["arguments"]["catalog"]["filters"]
            self.assertEqual(filters["ships_to"]["postal_code"],"97201")
            self.assertEqual(filters["shops"],["abc.example"])
            _scoped("fan","97201",time.monotonic()+5,dispatch_cn=True)
            self.assertEqual(call.call_args.kwargs["body"]["params"]["arguments"]["catalog"]["filters"]["ships_from"],[{"country":"CN"}])

    def test_unconditional_merchant_duties_rank_ahead_of_unresolved_cheaper_subtotal(self):
        policy="https://shop.example/pages/shipping-policy"
        line="For all US orders, import duties are included in the product price."
        page={"url":policy,"checkedAt":STAMP,"passages":[line]}
        terms=_terms("https://shop.example",[page])
        self.assertEqual(terms["coverage"],"included")
        conflicting = dict(page,passages=["Buyer is responsible for customs duties"])
        self.assertEqual(_terms("https://shop.example",[page,conflicting])["coverage"],"buyer")
        for text in ["Except for orders under $100",
                     "Import duties are included at checkout","For all EU orders, import duties are included in the product price."]:
            self.assertFalse(_terms("https://shop.example",[dict(page,passages=[text])]))
        self.assertFalse(_terms("https://different.example",[page]))
        result={"analysis":{"postalCode":"97201"},"supplier":{},"competitors":[{"name":"Shopify",
            "status":"results","listings":[listing("cheap",1,1),listing("shop",15,5)]}]}
        proof={"shop.example":dict(address("shop"),**terms),"cheap.example":address("cheap")}
        rows=compare(result,proof,TAX,1,STAMP)["listings"]
        self.assertEqual(rows[0]["deliveredEstimate"],20)
        self.assertNotIn("deliveredEstimate",rows[1])
        for change in ({"coverage":"checkout"},{"coverage":"domestic-conditional"},
                       {"policyCheckedAt":"2025-01-01"},{"shippingPolicy":"https://other.example/policy"}):
            edited={**proof,"shop.example":dict(proof["shop.example"],**change)}
            self.assertEqual(compare(result,edited,TAX,1,STAMP)["dutyIncludedCount"],0)

    def test_total_wins_over_sticker_price_and_ali_wins_ties(self):
        ali=dict(listing("ali",8,2),storeLocation=address("ali"),url="https://www.aliexpress.com/item/10050123456789.html")
        result=search([listing("low",1,20),listing("cheapest",9,0),listing("tie",9,1)],ali=ali)
        self.assertEqual([(r["seller"],r["priceWithTax"]) for r in result],[("cheapest",9),("ali",10),("tie",10)])
        self.assertEqual(result[0]["salesTax"],0)
        self.assertNotIn("duty",result[0])

    def test_never_infer_merchant_location_or_promote_expired_offer(self):
        low=listing("low",1,0)
        for change in [{"country":"HK","shipsFromCountry":"CN"},{"sellerCountry":"HK"},
                       {"retailLinkStatus":"blocked"},{"checkedAt":"2025-02-02"}]:
            self.assertEqual(search([dict(low,**change)]),[])

    def test_no_tax_or_shipping_default_for_incomplete_or_wrong_order(self):
        good=listing("good",12,3)
        for changes in [{"qty":2},{"tax":None},{"postal":"10001"}]:
            self.assertNotIn("priceWithTax",search([good],**changes)[0])
        for changes in [{"shippingLocator":None},{"priceWithShipping":12},{"title":"Wine"},{"shippingEstimate":None}]:
            self.assertNotIn("priceWithTax",search([dict(good,**changes)])[0])

    def test_accessory_is_only_eligible_for_its_own_query(self):
        self.assertFalse(matches("MOONDROP CHU II","MOONDROP CHU II Nozzle Replaceable"))
        self.assertTrue(matches("MOONDROP CHU II nozzle","MOONDROP CHU II Nozzle Replaceable"))

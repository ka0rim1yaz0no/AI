from concurrent.futures import Future
from datetime import date
import unittest
from unittest.mock import patch
import us_customs as c
from test_ali_sourcing import offer, record
from ali_sourcing import classify

AT="2026-12-15T11:00:00+00:00"
PRODUCT="Example AX-35A-B"
TITLE="Example AX-35A-B electric soldering iron"
TAX={"amount":0,"region":"Oregon","sourceName":"Oregon Department of Revenue","recordLocator":"General sales tax",
     "recordUrl":"https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx","checkedAt":AT}


def schedule():
    lines=[("8515.11.00.00","Soldering irons and guns","2.5%"),
           ("9903.88.01","China","The duty provided in the applicable subheading plus 25%"),
           ("9903.05.31","China","The duty provided in the applicable subheading + 12.5%"),
           ("8471.60.20.00","Keyboards","Free"),
           ("6912.00.44.00","Mugs and other steins","10%"),
           ("1234.56.78.90","Sample widgets","Free")]
    rows=[{"htsno":code,"description":name,"general":rate} for code,name,rate in lines]
    actions=[{"HTS_id":85151100,"action_description":"List 1 (Action) – 25% duties"},
             *[{"HTS_id":code,"action_description":"List 4 (Modification) - 0.0% duties"}
               for code in (84716020,69120044,12345678)]]
    return {**c._index(rows,actions,{"9903.05.86":["84716020"]}),"checkedAt":AT,"edition":"fixture",
            "effective":"2026-12-07","file":"https://www.usitc.gov"}


def board(**kw):
    row=offer(title=TITLE,price=29.99,shipping=18.99,checkout=None,**kw)
    row["partialCheckout"]={"sku":row["sku"],"postalCode":"97201","shipping":row["shipping"]}
    supplier={"storefrontOffers":[row],"generalTax":TAX}
    supplier["chinaSourcing"]=classify(supplier,[record(row)],"97201",1,AT)
    return {"translatedQuery":PRODUCT,"supplier":supplier}


def review(b,zip="97201",qty=1):
    return c.assess(b,zip,qty,schedule(),AT)


def dispatch_offer(**changes):
    return {"title":"Example AX-35 Electric soldering iron", "variant":"AX-35A-B / US plug",
            "sku":"12000012345678901","url":"https://www.aliexpress.us/item/3256801234567890.html",
            "store":"Cross-border shop","sellerCountry":"HK","shipsFrom":"China","originCountry":"CN",
            "shippingCountry":"US","shippingMethod":"Standard","countryShipping":0,"currency":"USD",
            "price":29.99,"priceBasis":"standard-sale","newShopper":False,"sourceMethod":"Omkar",
            "checkedAt":AT,"expiresAt":"2026-12-15T12:00:00+00:00",**changes}


class CustomsTests(unittest.TestCase):
    def test_review_all_visible_sellers_and_do_not_charge_duty_twice(self):
        rows=[dispatch_offer(store="Seller "+str(i),sku="1200001234567890"+str(i),
            url="https://www.aliexpress.us/item/325680123456789"+str(i)+".html",
            variant="AX-35A-B / "+("100V-240V US plug" if i in (2,3) else "US plug"),
            sellerCountry="CN" if i%2 else "HK",price=10+i) for i in range(5)]
        rows[1].update(dutyIncluded=True,dutyBasis="US SKU · DDP")
        rows[2].update(dutyExcluded=True,dutyBasis="US SKU · DAP")
        rows[3].update(publicCheck="Image-only seller description")
        rows[4].update(newShopper=True,priceBasis="new-shopper",comparisonOnly=True,onePerShopper=True)
        supplier={"liveOptions":rows[:4],"variantChecks":rows[4:],"generalTax":TAX}
        task=Future()
        task.set_result(schedule())
        result={"translatedQuery":PRODUCT,"supplier":supplier}
        with patch.object(c,"now",return_value=AT):
            c.finish(result,task,"97201",1)
        checks=[r["dutyReview"] for r in supplier["liveOptions"]+supplier["variantChecks"]]
        self.assertEqual([r["status"] for r in checks],["unknown","included","separate","unknown","unknown"])
        self.assertEqual([r["withDuty"] for r in checks],[14,11,16.8,18.21,19.6])
        self.assertEqual(checks[1]["duty"],0)
        self.assertEqual(checks[3]["publicCheck"],"Image-only seller description")
        self.assertEqual(checks[4]["priceBasis"],"new-shopper")
        self.assertNotIn(rows[4]["sku"],str(result["customs"]))
        self.assertTrue(all(r["taxSource"]==TAX["recordUrl"] and r["shipping"]==0 and
                            r["sourceUrl"].endswith("?sku_id="+r["sku"]) for r in checks))
        self.assertFalse(any("dutyReview" in row for row in rows))
        # A quote for one offer must not short-circuit checks for the rest.
        supplier["chinaSourcing"]={"offers":[{"total":11}]}
        with patch.object(c,"now",return_value=AT):
            c.finish(result,task,"10001",1)
        self.assertTrue(all(r["dutyReview"]["postalCode"]=="10001" and "withDuty" not in r["dutyReview"]
                        for r in supplier["liveOptions"]+supplier["variantChecks"]))

    def test_reviews_reject_stale_wrong_and_conflicting_offers(self):
        rows=[dispatch_offer(**kw) for kw in (dict(expiresAt=AT),dict(variant="AX-35A-C"),
              dict(shippingPostalCode="10001"),dict(shipsFrom="United States"),dict(newShopper=True),
              dict(dutyIncluded=True,dutyExcluded=True,dutyBasis="contradiction"),dict(countryShipping=None))]
        data={"translatedQuery":PRODUCT,"supplier":{"liveOptions":rows,"generalTax":TAX}}
        c._state_rule(data,"97201",AT)
        c._review_duties(data,"97201",1,schedule(),AT)
        actual=data["supplier"]["liveOptions"]
        self.assertTrue(all("dutyReview" not in row for row in actual[:5]))
        self.assertEqual(actual[5]["dutyReview"]["status"],"conflict")
        self.assertTrue(all("withDuty" not in r["dutyReview"] for r in actual[5:]))
        c._review_duties(data,"97201",2,schedule(),AT)
        self.assertTrue(all("dutyReview" not in row for row in actual))

    def test_seller_tax_survives_unknown_or_unavailable_tariff_without_a_total(self):
        for tariff in (None,schedule()):
            task=Future()
            if tariff:
                task.set_result(tariff)
            else:
                task.set_exception(TimeoutError())
            source=dispatch_offer()
            data={"translatedQuery":PRODUCT,"supplier":{"liveOptions":[source],"generalTax":TAX}}
            with patch.object(c,"now",return_value=AT),patch.object(c,"_line",return_value=(None,None)):
                c.finish(data,task,"97201",1)
            row,=data["supplier"]["liveOptions"]
            trace=row["dutyReview"]
            self.assertEqual((trace["status"],trace["tax"],trace["taxSource"],trace["shipping"]),
                             ("unknown",0,TAX["recordUrl"],0))
            self.assertTrue({"duty","withDuty","total","hts"}.isdisjoint(trace))
            self.assertNotIn("dutyReview",source)

    def test_seller_tax_requires_current_oregon_evidence_for_this_order(self):
        for rule,changes in [(None,{}),({**TAX,"checkedAt":"2026-12-14T11:00:00+00:00"},{}),
                             ({**TAX,"recordUrl":"https://example.org/"},{}),({**TAX,"amount":False},{}),
                             ({**TAX,"postalCode":"10001"},{}),(TAX,{"shippingPostalCode":"10001"}),
                             (TAX,{"taxConflict":True}),(TAX,{"dutyConflict":True}),
                             (TAX,{"originCountry":"MX"}),(TAX,{"countryOfOrigin":"CA"}),
                             (TAX,{"taxIncluded":True}),(TAX,{"salesTax":1})]:
            with self.subTest(rule=rule,changes=changes):
                data={"translatedQuery":PRODUCT,"supplier":{"generalTax":rule,"liveOptions":[dispatch_offer(**changes)]}}
                c._state_rule(data,"97201",AT)
                c._review_duties(data,"97201",1,None,AT)
                trace=data["supplier"]["liveOptions"][0].get("dutyReview",{})
                self.assertTrue({"tax","taxSource","withDuty"}.isdisjoint(trace))

    def test_nonmainland_regular_dispatch_gets_a_separate_conditional_estimate(self):
        row=dispatch_offer()
        mainland=dispatch_offer(sellerCountry="CN",store="Mainland store",price=55,
                                variant="AX-35A-B",sku="12000012345678902",
                                url="https://www.aliexpress.us/item/3256801234567891.html")
        data={"translatedQuery":PRODUCT,"supplier":{"liveOptions":[row,mainland],"generalTax":TAX}}
        task=Future()
        task.set_result(schedule())
        with patch.object(c,"now",return_value=AT):
            c.finish(data,task,"97201",1)
        result=data["customs"]
        self.assertEqual(result["quote"]["seller"],mainland["store"])
        self.assertNotIn("otherOffers",result)
        q,=result["comparisonOffers"]
        self.assertTrue(q["comparisonOnly"])
        self.assertFalse(q["originAssumed"])
        self.assertFalse(q["dutyIncluded"])
        self.assertEqual((q["scope"],q["role"],q["sellerCountry"]),("country","comparison-store","HK"))
        self.assertEqual((q["option"],q["sku"],q["service"]),(row["variant"],row["sku"],row["shippingMethod"]))
        self.assertEqual((q["shipping"],q["tax"],q["beforeSeparateDuty"],q["duty"],q["withDuty"]),(0,0,29.99,12,41.99))
        self.assertEqual((q["dutyStatus"],q["comparisonAmount"]),("unknown",29.99))
        self.assertEqual(q["ifDutyExtra"],{"duty":12,"total":41.99})
        self.assertNotIn("total",q)
        self.assertEqual(data["supplier"]["liveOptions"][0]["stateTaxRule"]["recordUrl"],q["taxSource"])
        self.assertNotIn("stateTaxRule",row)

    def test_comparison_duty_prepaid_and_conditional_prices(self):
        def result(**changes):
            return {"translatedQuery":PRODUCT,"supplier":{"generalTax":TAX,"liveOptions":[dispatch_offer(**changes)]}}
        prepaid=review(result(dutyIncluded=True,dutyBasis="Selected US shipping DDP",countryShipping=2))
        self.assertNotIn("quote",prepaid)
        q,=prepaid["comparisonOffers"]
        self.assertEqual((q["withDuty"],q["duty"]),(31.99,0))
        self.assertEqual((q["dutyStatus"],q["comparisonAmount"]),("included",31.99))
        self.assertNotIn("ifDutyExtra",q)
        separate,=review(result(dutyExcluded=True,dutyBasis="Selected delivery DAP"))["comparisonOffers"]
        self.assertEqual((separate["dutyStatus"],separate["comparisonAmount"]),("separate",41.99))
        self.assertNotIn("ifDutyExtra",separate)
        self.assertNotIn("informalTotal",q)
        for extra in (dict(shippingPostalCode="10001"),dict(dutyExcluded=True)):
            self.assertNotIn("comparisonOffers",review(result(dutyIncluded=True,dutyBasis="DDP",**extra)))
        self.assertTrue(review(result(originCountry=None))["comparisonOffers"][0]["originAssumed"])
        for change in (dict(dutyIncluded=True),dict(dutyConflict=True),dict(taxConflict=True),dict(expiresAt=AT),
                       dict(countryShipping=None),dict(shippingCountry="CA"),dict(shipsFrom="HK"),
                       dict(originCountry="HK"),dict(newShopper=True),dict(couponCode="WIN"),
                       dict(variant="AX-35A-C"),dict(variant="AX-35A-B / EU plug"),dict(available=False)):
            with self.subTest(change=change):
                self.assertNotIn("comparisonOffers",review(result(**change)))
        self.assertNotIn("comparisonOffers",review(result(),"10001"))
        self.assertNotIn("comparisonOffers",review(result(),qty=2))

    def test_comparison_uses_the_product_classification(self):
        row=dispatch_offer(title="Blue ceramic mugs",variant="Blue",price=20,countryShipping=1)
        data={"translatedQuery":"ceramic mugs","supplier":{"generalTax":TAX,"liveOptions":[row]}}
        q,=review(data)["comparisonOffers"]
        self.assertEqual((q["hts"],q["duty"],q["withDuty"]),("6912.00.44.00",4.5,25.5))

    def test_state_rule_does_not_depend_on_tariff_or_other_seller(self):
        product={"title":"Cotton bag","shippingCountry":"US"}
        special={**product,"variant":"includes wine"}
        rows=[product,special,{**product,"salesTax":1},{**product,"shippingCountry":"CA"}]
        data={"translatedQuery":"bag","supplier":{"generalTax":TAX,"liveOptions":rows}}
        c._state_rule(data,"97201",AT)
        checked=data["supplier"]["liveOptions"]
        self.assertEqual(checked[0]["stateTaxRule"]["amount"],0)
        self.assertNotIn("stateTaxRule",product)
        self.assertTrue(all("stateTaxRule" not in row for row in checked[1:]))
        for postal,when in [("97202",AT),("97201","2026-12-16T12:00:00+00:00")]:
            c._state_rule(data,postal,when)
            self.assertNotIn("stateTaxRule",data["supplier"]["liveOptions"][0])

    def test_state_rule_available_before_ranking_on_headless_refresh(self):
        from test_ali_dispatch import DDP, STAMP, refs
        records=refs({k:v for k,v in DDP.items() if k!="purchaseTax"})
        data={"translatedQuery":"travel bags","supplier":{}}
        with patch("us_customs.now",return_value=STAMP),patch("china_stores._general_tax",return_value={**TAX,"checkedAt":STAMP}) as fetch:
            c.prepare_state_rule(data,"97201",records)
            offers=classify(data["supplier"],records,"97201",500,STAMP)["offers"]
            self.assertEqual(offers[0]["total"],937.5)
            self.assertEqual(offers[0]["taxBasis"],"state-rule")
            for term,postal in [("wine","97201"),("bags","97202")]:
                other={"translatedQuery":term,"supplier":{}}
                c.prepare_state_rule(other,postal,records)
                self.assertNotIn("generalTax",other["supplier"])
            fetch.assert_called_once()

    def test_delivery_is_separate_from_possible_duty(self):
        q=review(board())["quote"]
        self.assertEqual(q["itemAndShipping"],48.98)
        self.assertEqual(q["beforeSeparateDuty"],48.98)
        self.assertFalse(q["dutyIncluded"])
        self.assertNotIn("beforeSeparateDuty",c._cost(10,1,None,[],"2026-12-16"))
        self.assertNotIn("itemAndShipping",c._cost(10,None,0,[],"2026-12-16"))

    def test_explicit_prepaid_buyer_duty_never_recharged(self):
        row=dict(title=TITLE,url="https://www.aliexpress.us/item/3256801234567890.html",
                 sku="12000012345678901",variant="AX-35A-B",price=29.99,store="Example",
                 shipsFrom="China",sellerCountry="CN",originCountry="CN",checkedAt=AT,
                 priceBasis="regular",sourceMethod="Omkar",countryShipping=18.99,
                 shippingCountry="US",dutyIncluded=True,dutyBasis="Selected route DDP")
        data={"translatedQuery":PRODUCT,"supplier":{"liveOptions":[row],"generalTax":TAX}}
        q=review(data)["quote"]
        self.assertEqual((q["scope"],q["withDuty"],q["duty"]),("country",48.98,0))
        self.assertTrue(q["dutyIncluded"])
        self.assertNotIn("informalTotal",q)
        self.assertTrue(all("amount" not in v for v in q["components"]))
        row["dutyConflict"]=True
        self.assertNotIn("quote",review(data))
        row.pop("dutyConflict")
        row.pop("dutyBasis")
        self.assertNotIn("quote",review(data))

    def test_partial_zip_to_estimate_not_ddp(self):
        b=board()
        q=review(b)["quote"]
        self.assertEqual((q["rate"],q["duty"],q["withDuty"],q["informalTotal"]),(40,12,60.98,63.75))
        self.assertEqual(q["customsValue"],30)
        self.assertEqual(q["tax"],0)
        self.assertEqual(q["role"],"store")
        self.assertNotIn("total",b["supplier"]["chinaSourcing"]["offers"][0])

    def test_no_cross_store_shipping(self):
        b=board()
        b["supplier"]["chinaSourcing"]["offers"][0].pop("shippingEstimate")
        self.assertNotIn("withDuty",review(b)["quote"])
        self.assertNotIn("withDuty",review(board(),"99999")["quote"])
        self.assertNotIn("quote",review(board(),qty=2))

    def test_invalid_and_expired(self):
        for args in (dict(priceBasis="published"),dict(priceBasis="advertised"),dict(newShopper=True),
                     dict(onePerShopper=True),dict(expiresAt=AT),dict(couponCode="WIN"),dict(available=False),
                     dict(shipsFrom="United States"),dict(variant="AX-35A-C"),
                     dict(usedPrice=True),dict(condition="used"),dict(dutyIncluded=True),
                     dict(originCountry="US"),dict(countryOfOrigin="HK")):
            with self.subTest(args=args):
                self.assertNotIn("quote",review(board(**args)))

    def test_missing_tax_and_stale_rule(self):
        for proof in (None, {**TAX,"checkedAt":"2026-10-01"},{**TAX,"amount":1}):
            b=board()
            b["supplier"]["generalTax"]=proof
            self.assertNotIn("withDuty",review(b)["quote"])

    def test_known_duty_never_stacked(self):
        for k,v in (("total",35),("duty",0),("dutyIncluded",True)):
            b=board()
            b["supplier"]["chinaSourcing"]["offers"][0][k]=v
            self.assertNotIn("quote",review(b))

    def test_retail_estimate_separate(self):
        b=board(newShopper=True)
        row={"title":TITLE,"url":"https://example.org/products/ax","price":30.49,"checkedAt":AT,
             "shippingEstimate":3.22,"shippingPostalCode":"97201","shippingLocator":"SKU 1","seller":"Example Tools"}
        b["competitors"]=[{"name":"Shopify","listings":[row]}]
        self.assertNotIn("quote",review(b))
        for extra in ({"title":"AX-35A-C electric soldering iron"},{"dutyIncluded":True},{"promotion":True},
                      {"currency":"CAD"},{"shippingPostalCode":"10001"},{"title":TITLE+" replacement tips"}):
            b["competitors"][0]["listings"]=[{**row,**extra}]
            self.assertNotIn("quote",review(b))

    def test_rates_and_generic(self):
        for query,pct in [("mechanical keyboards",0),("ceramic mugs",22.5),("sample widgets",12.5),
                          ("electric soldering iron",40),("HTS 8515.11.00.00",40)]:
            b={"translatedQuery":query,"supplier":{}}
            self.assertEqual(review(b)["rate"],pct)
        for q in ("porcelain ceramic mugs","mechanical keyboard switches","gas soldering iron","unknown product"):
            self.assertNotIn("rate",review({"translatedQuery":q,"supplier":{}}))

    def test_blocked_storefront_never_uses_shopify_shipping(self):
        b=board(newShopper=True)
        row={"title":TITLE,"url":"https://example.org/products/ax?variant=33","price":18,"checkedAt":AT,
             "shippingEstimate":4,"shippingPostalCode":"97201","retailLinkStatus":"blocked",
             "shippingLocator":"Shopify search_catalog · variant 33 · fulfillment.methods[0]","seller":"Example"}
        b["competitors"]=[{"name":"Shopify","listings":[row]}]
        self.assertNotIn("quote",review(b))
        row["url"]="https://example.org/products/ax?variant=34"
        self.assertNotIn("quote",review(b))
        self.assertEqual(review(b)["rate"],40)

    def test_ali_public_and_regular_are_distinct(self):
        row={"title":TITLE,"variant":"AX-35A-B","store":"Store A","price":20,"shipping":5,
             "checkedAt":AT,"city":"Portland, OR","sellerCountry":"CN","originCountry":"CN",
             "url":"https://www.aliexpress.us/item/3256801234567801.html",
             "priceBasis":"public-sale","promotionEndsAt":"2026-12-18T15:00:00Z"}
        b={"translatedQuery":PRODUCT,"supplier":{"generalTax":TAX,"storefrontOffers":[row]}}
        q=review(b)["quote"]
        self.assertEqual((q["scope"],q["role"],q["withDuty"]),("city","store-location-only",33))
        self.assertNotIn("withDuty",review(b,"99999")["quote"])
        for change in ({"sellerCountry":"HK"},{"promotionEndsAt":AT},{"newShopper":True},
                       {"onePerShopper":True},{"priceBasis":"displayed"},{"shipsFrom":"US"},
                       {"variant":"AX-35A-C","title":"Example electric soldering iron"}):
            b["supplier"]["storefrontOffers"]=[dict(row,**change)]
            with self.subTest(change=change):
                self.assertNotIn("quote",review(b))
        regular={**row,"store":"Store B","priceBasis":"regular","price":25,"shipping":12,
                 "url":"https://www.aliexpress.us/item/3256801234567802.html"}
        cheaper={**regular,"store":"Store C","price":27,"shipping":4,
                 "url":"https://www.aliexpress.us/item/3256801234567803.html"}
        b["supplier"]["storefrontOffers"]=[row,regular,cheaper]
        result=review(b)
        self.assertEqual(result["quote"]["seller"],"Store C")
        self.assertEqual([r["seller"] for r in result["otherOffers"]],["Store B","Store A"])
        b["supplier"]["storefrontOffers"]=[row,dict(row,store="Different Store",price=1)]
        self.assertNotIn("quote",review(b))
        b["supplier"]["storefrontOffers"]=[dict(row,url=row["url"]+"?sku_id=1200001234567801",sku="1200001234567802")]
        self.assertNotIn("quote",review(b))

    def test_dated_tracker_is_a_separate_country_comparison(self):
        b=board()
        row={"title":TITLE,"variant":"AX-35A-B","store":"Example","price":12.50,
             "url":"https://www.aliexpress.us/item/3256801234567802.html",
             "listingId":"1005001234567800","sku":"1200001234567802","comparisonOnly":True,
             "referenceUrl":"https://www.chartbuy.com/products/example-1005001234567800-1200001234567802",
             "checkedAt":AT,"trackedAt":"2026-12-08T11:02:00Z","trackedUntil":"2026-12-25",
             "countryShipping":0,"shippingCountry":"US","sourceMethod":"ChartBuy","trackedRegular":True}
        b["supplier"]["skuChecks"]=[row]
        actual=review(b)
        self.assertEqual(actual["quote"]["withDuty"],60.98)
        self.assertEqual(actual["tracked"]["withDuty"],17.71)  # $12.50 + $0.33 + $3.25 + $1.63
        self.assertEqual(c.boundary(actual["tracked"]["expiresAt"]),c.boundary("2026-12-15T11:02:00Z"))
        for change in ({"trackedRegular":False},{"trackedUntil":"2026-12-12"},{"newShopper":True},
                       {"trackedAt":"2026-12-08T10:00:00Z"},{"sku":"1200001234567803"}):
            b["supplier"]["skuChecks"]=[dict(row,**change)]
            self.assertNotIn("tracked",review(b))
        variant="AX-35A-B / 100V-240V US plug"
        result=review({"translatedQuery":PRODUCT+" US plug","supplier":{"generalTax":TAX,
                      "skuChecks":[dict(row,variant=variant)]}})
        self.assertEqual(result["tracked"]["option"],variant)
        self.assertEqual(result["tracked"]["withDuty"],17.71)
        self.assertNotIn("quote",result)

    def test_selected_us_plug_allows_unrequested_universal_range_only(self):
        query=PRODUCT+" US plug"
        def check(option,term=query):
            row=dispatch_offer(variant=option,sellerCountry="CN")
            return review({"translatedQuery":term,"supplier":{"generalTax":TAX,"liveOptions":[row]}})
        for rating in ("100V-240V","100–240V","100 V - 240 V"):
            option="AX-35A-B / "+rating+" US plug"
            with self.subTest(option=option):
                quote=check(option)["quote"]
                self.assertEqual((quote["option"],quote["scope"]),(option,"country"))
                self.assertEqual(quote["dutyStatus"],"unknown")
                self.assertNotIn("total",quote)
        for option in ("AX-35A-C / 100V-240V US plug","AX-35A-B / 100V-240V EU plug",
                       "AX-35A-B / 220V US plug","AX-35A-B / 100V-240V EU / US plug",
                       "AX-35A-B / 110V / 100V-240V US plug"):
            self.assertNotIn("quote",check(option))
        self.assertNotIn("quote",check("AX-35A-B / 100V-240V US plug",query+" 110V"))

    def test_mixed_or_conditional_rates_require_review(self):
        for reason in ("action","conditional","compound","different"):
            s=schedule()
            if reason=="action":
                s["actions"]["85151100"].append({})
            if reason=="conditional":
                s["exemptions"]["9903.05.87"]={"8515110000"}
            if reason=="compound":
                s["lines"]["8515110000"]=("Soldering irons","3.5¢/kg + 2%")
            if reason=="different":
                s["parents"]["99038801"]="New duty"
            self.assertIsNone(c._rates(s,"8515110000",AT[:10]))

    def test_single_noun_needs_two_sources_and_no_accessory_match(self):
        rows=[{"htsno":"8513.10.20.00","description":"Flashlights","general":"12.5%"},
              {"htsno":"8513.90.20.00","description":"Of flashlights","general":"5%"}]
        actions=[{"HTS_id":85131020,"description":"Flashlights"}]
        self.assertIsNone(c._line(c._index(rows,[],{}),"flashlights","")[0])
        s=c._index(rows,actions,{})
        self.assertEqual(c._line(s,"flashlight","")[0],"8513102000")
        self.assertIsNone(c._line(s,"flashlight covers","")[0])
        self.assertIsNone(c._line(s,"flashlights","Replacement body for flashlights")[0])

    def test_separate_accessory_never_becomes_import_item(self):
        from product_prices import matches
        self.assertFalse(matches("hair dryers","Soft Bonnet Hood Hair Dryer Attachment for Deep Conditioning"))
        self.assertTrue(matches("hair dryers","1800W Hair Dryer with Diffuser Attachment"))
        self.assertFalse(matches("flashlights","Flashlight Unit"))
        self.assertFalse(matches("flashlights","LED Flashlight Lighting Module"))
        self.assertTrue(matches("flashlights","Mini EDC Flashlight"))
        self.assertTrue(matches("flashlight module","LED Flashlight Module"))

    def test_fee_period_and_value_rounding(self):
        rates=c._rates(schedule(),"8515110000",AT[:10])
        for value,rounded in ((100.49,100),(100.50,101),(2510,2510)):
            quote=c._cost(value,0,0,rates,"2027-10-01")
            self.assertEqual(quote["customsValue"],rounded)
            self.assertNotIn("informalTotal",quote)
        self.assertNotIn("informalTotal",c._cost(3000,0,0,rates,AT[:10]))

    def test_one_retry_for_agency_timeout_but_never_for_denial(self):
        with patch.object(c,"_read_once",side_effect=[c.URLError(TimeoutError()),b"schedule"]) as read:
            self.assertEqual(c._read(c.ARCHIVE,1000),b"schedule")
            self.assertEqual(read.call_count,2)
        with patch.object(c,"_read_once",side_effect=c.URLError("Forbidden")) as read:
            with self.assertRaises(c.URLError):
                c._read(c.ARCHIVE,1000)
            read.assert_called_once()

    def test_refresh_once_and_fail_closed(self):
        task=Future()
        task.set_exception(ValueError("test"))
        b=board()
        with patch.object(c,"_CACHE",None), patch.object(c.POOL,"submit",return_value=task) as submit:
            c.start()
            c.finish(b,c.start(),"97201",1)
            self.assertEqual(submit.call_count,1)
            self.assertEqual(b["customs"]["status"],"retry")

    def test_untrusted_edition(self):
        for page in ('>2026 HTS Revision 3 (December 1, 2026)<a href="https://other.test/file.json"',
                     '>2026 HTS Revision 3 (February 1, 2026)<a href="/sites/default/files/tata/hts/hts_old_json.json"'):
            with self.assertRaises(ValueError):
                c._edition(page,date(2026,12,15))

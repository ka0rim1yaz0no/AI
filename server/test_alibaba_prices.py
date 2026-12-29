from concurrent.futures import Future
from datetime import timedelta
from threading import Event
import time
import unittest
from unittest.mock import patch

import alibaba_prices as bb
from tradelane_shipping import TAX


ITEM="1601234567890"
URL="https://www.alibaba.com/product-detail/Ceramic-mugs_"+ITEM+".html"
TERM="ceramic mugs"


def listing():
    return dict(id=ITEM,link=URL,title="Stoneware ceramic mugs",supplier={"name":"A supplier","country_code":"CN"},
                currency_requested="USD",ships_from_country="CN",is_available=True,is_tariff_included=True,
                moq=dict(quantity=100,unit="pieces"),
                price=dict(min=.86,max=1.57,unit="piece",sale_type="normal",currency="USD",
                           ladder=[dict(min_quantity=100,max_quantity=9999,price=1.57),
                                   dict(min_quantity=10000,max_quantity=None,price=.86)]),
                shipping=dict(deliver_to="US",options=[
                    dict(price="$9.11 $29.11 for 100 pieces",original_price="$29.11",method="Economy")]))


def parsed(record=None,q=1,term=TERM):
    return bb.parse_offer(term,ITEM,URL,record or listing(),q,bb.now())


def named_listing(index,name=None):
    item=str(int(ITEM)+index)
    return dict(listing(),id=item,link=URL.replace(ITEM,item),
                supplier={"name":name or "Company "+str(index),"country_code":"CN"},
                variants={"attributes":[dict(id=11,name="Color",values=[dict(id=1,name="White")])],
                          "skus":[dict(id=700+index,stock=125,attribute_values=[dict(attribute_id=11,value_id=1)])]})


def enriched(row,postal="97201",quote=None,term=TERM,schedule=None):
    out={"alibaba":{},"chinaStores":{"generalTaxEvidence":dict(recordUrl=TAX,recordLocator="Oregon",
        sourceName="Oregon Department of Revenue",checkedAt=bb.now())},
        "manufacturers":{"delivery":{"postalCode":"97201","matches":[quote] if quote else []}}}
    handle=({"offers":[row]},None,time.monotonic())
    with patch("china_stores._general_tax",return_value=None):
        task=Future()
        task.set_result(schedule)
        bb.finish(handle,out,term,postal,1,task)
    return out["alibaba"]["offers"][0]


class WholesaleTests(unittest.TestCase):
    def test_mouse_shell_cannot_supply_the_whole_mouse_price(self):
        term = "Logitech M185 wireless mouse"
        title = "Logitech M185 Wireless Office Mouse"
        row = dict(named_listing(0),title=title+" Shell")
        choice = row["variants"]["attributes"][0]["values"][0]
        choice["name"] = "Grey"
        self.assertIsNone(parsed(row,term=term))
        self.assertIsNotNone(parsed(row,term=term+" shell"))
        row["title"] = title
        self.assertIsNotNone(parsed(row,term=term))
        choice["name"] = "Grey / Shell only"
        self.assertIsNone(parsed(row,term=term))

    def test_capacity_option_does_not_remove_memory_card_edition(self):
        term = "SanDisk Extreme 256GB microSDXC"
        row = dict(named_listing(0),title="SanDisk Extreme Pro MicroSDXC UHS-I Memory Card")
        row["variants"]["attributes"][0]["values"][0]["name"] = "256 GB"
        self.assertIsNone(parsed(row,term=term))
        self.assertIsNotNone(parsed(row,term="SanDisk Extreme Pro 256GB microSDXC"))
        row["title"] = "SanDisk Extreme MicroSDXC UHS-I Memory Card"
        self.assertIsNotNone(parsed(row,term=term))

    def test_generic_vacuum_flask_never_supplies_a_hydro_flask_price(self):
        from alibaba_search import _append
        term = "Hydro Flask 32 oz Wide Mouth"
        generic = ("32 oz 304 Stainless Steel Wide Mouth Hydro Insulated Vacuum Flask "
                   "Travel Water Bottle with Flex Cap for Giveaways")
        for stock in (False, True):
            row = dict(named_listing(0), title=generic, is_available=stock)
            row["variants"]["attributes"][0]["values"][0]["name"] = "32oz / Black"
            self.assertIsNone(parsed(row,term=term))
            self.assertFalse(bb._candidates(term,{"currency":"USD","results":[row]},1))
            self.assertIsNotNone(parsed(row,term="32 oz wide mouth flask"))
        links = {}
        _append(links,term,[{"url":URL,"title":generic}])
        self.assertFalse(links)
        for brand in ("Hydro Flask","HYDRO-FLASK","HydroFlask"):
            title = generic.replace("Hydro Insulated Vacuum Flask",brand)
            row = dict(named_listing(0),title=title)
            row["variants"]["attributes"][0]["values"][0]["name"] = "32oz / Black"
            self.assertEqual(parsed(row,term=term)["title"],title)
            self.assertTrue(bb._candidates(term,{"currency":"USD","results":[row]},1))
            links = {}
            _append(links,term,[{"url":URL,"title":title}])
            self.assertEqual(links[ITEM]["title"],title)

    def test_duty_badges_order_discovery_only(self):
        self.assertTrue(bb._ddp_hint({"badges":[{"label":"Tariffs included"}]}))
        self.assertTrue(bb._ddp_hint({"selling_points":["Delivered Duty Paid"]}))
        self.assertFalse(bb._ddp_hint({"is_alibaba_guaranteed":True,"title":"No DDP available"}))
        self.assertFalse(bb._ddp_hint({"badges":["Free delivery","Tax included"]}))

    def test_targeted_search_opens_new_shops_but_keyword_alone_never_sets_a_total(self):
        standard=[named_listing(i) for i in range(14)]
        added=named_listing(16,"Terms seller")
        added["price"]["price_type"]="DDP"
        freight=dict(named_listing(17),title="Ceramic mugs DDP freight forwarding service")
        detail_open=Event()
        targeted=Event()
        def read(path,deadline):
            if "DDP+USA" in path:
                self.assertIn("query=ceramic+mugs+DDP+USA",path)
                self.assertTrue(detail_open.wait(2))
                targeted.set()
                return dict(currency="USD",results=[freight,*standard[:5],added])
            if "/search?" in path:
                return dict(currency="USD",results=standard)
            detail_open.set()
            self.assertTrue(targeted.wait(2))
            return next(r for r in [*standard,added,freight] if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read) as seen:
            data=bb._lookup(TERM,100,time.monotonic()+22)
        self.assertEqual(dict(status="completed",candidates=6,extraListings=1,extraRead=1),data["ddpSearch"])
        self.assertEqual(12,data["detailChecks"])
        self.assertEqual(12,data["sellersChecked"])
        self.assertEqual(14,len(set(c.args[0] for c in seen.call_args_list)))
        self.assertFalse(any(freight["id"] in c.args[0] for c in seen.call_args_list))
        candidate,=[r for r in data["offers"] if r.get("ddpLead")]
        self.assertEqual("Terms seller",candidate["seller"])
        self.assertNotIn("total",enriched(candidate))
        self.assertNotIn("dutyIncluded",candidate)

    def test_ddp_search_checks_bundle_and_plug_after_broadened_discovery(self):
        records=[named_listing(i) for i in range(4)]
        for i,row in enumerate(records):
            row["title"]="Example XY-22 Soldering Iron"
            row["variants"]["attributes"][0].update(name="Model",values=[dict(id=1,name="XY-22A-C" if i==2 else "XY-22A-B")])
            if i!=3:
                row["variants"]["attributes"].append(dict(id=12,name="Plug type",values=[dict(id=2,name="EU" if i else "US")]))
                row["variants"]["skus"][0]["attribute_values"].append(dict(attribute_id=12,value_id=2))
        def read(path,deadline):
            if "/search?" in path:
                rows=records if "query=Example+XY-22+DDP+USA" in path else []
                return dict(currency="USD",results=rows)
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read):
            data=bb._lookup("Example XY-22A-B US plug",100,time.monotonic()+22)
        self.assertEqual(4,data["ddpSearch"]["extraRead"])
        self.assertEqual(["Company 0"],[r["seller"] for r in data["offers"] if r["scope"]=="tier"])
        self.assertEqual(["Company 3"],[r["seller"] for r in data["offers"] if r["scope"]=="reference"])
        self.assertFalse(any("total" in r for r in data["offers"]))

    def test_ddp_unavailable_preserves_primary_records_and_only_public_terms_leave(self):
        self.assertEqual("",bb._ddp_query("John Smith, 123 Main St 97201"))
        self.assertEqual("",bb._ddp_query("mugs for alice@example.net"))
        fake=named_listing(0)
        def read(path,deadline):
            if "DDP+USA" in path:
                raise TimeoutError
            return dict(currency="USD",results=[fake]) if "/search?" in path else fake
        with patch.object(bb,"_read",side_effect=read):
            data=bb._lookup(TERM,100,time.monotonic()+22)
            brief=bb._lookup(TERM,100,time.monotonic()+4)
        self.assertEqual("results",data["pricingStatus"])
        self.assertEqual("interrupted",data["ddpSearch"]["status"])
        self.assertNotIn("ddpSearch",brief)
        self.assertEqual(ITEM,data["offers"][0]["listingId"])

    def test_keep_searching_after_five_item_prices_and_rank_late_checkouts(self):
        records=[named_listing(i) for i in range(25)]
        def read(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=records)
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read) as calls:
            data=bb._lookup(TERM,100,time.monotonic()+22)
        self.assertEqual((2,12,12,12),(data["searchAttempts"],data["detailAttempts"],
                                             data["detailChecks"],data["sellersChecked"]))
        self.assertEqual(14,len({r.args[0] for r in calls.call_args_list}))
        self.assertEqual(0,data["ddpSearch"]["extraRead"])
        self.assertEqual(12,len(data["offers"]))
        receipts=[]
        for index,ship in ((0,42),(1,41),(2,40),(3,39),(4,38),(5,37),(11,1)):
            row=data["offers"][index]
            receipt={k:row[k] for k in ("listingId","sku","seller","variant","quantity","unit","currency","shipsFrom")}
            receipts.append(dict(receipt,postalCode="97201",destination="US",priceBasis="regular",
                                 publicTerms=True,marketplace="Alibaba.com",packQuantity=1,goodsTotal="157.00",
                                 checkedAt=bb.now(),url=row["url"],shipping=f"{ship}.00",tax="0.00",
                                 duty="0.00",dutyIncluded=True,total=f"{157+ship}.00",service="Standard"))
        output={"alibaba":{}}
        handle=(data,None,time.monotonic())
        with patch.object(bb,"_receipts",return_value=receipts),patch.object(bb,"_tax",return_value=None):
            bb.finish(handle,output,TERM,"97201",100)
            result=output["alibaba"]
            self.assertEqual(7,result["deliveredSellers"])
            self.assertEqual(12,len(result["offers"]))
            self.assertEqual((158,receipts[-1]["seller"]),(result["offers"][0]["total"],result["offers"][0]["seller"]))
            self.assertFalse(any("total" in r for r in data["offers"]))
            bb.finish(handle,output,TERM,"10001",100)
            self.assertFalse(any("total" in r for r in output["alibaba"]["offers"]))
            self.assertEqual(0,output["alibaba"]["deliveredSellers"])

    def test_alternate_directory_checks_original_bundle_plug_and_new_sellers(self):
        query="Example XY-22A-B US plug"
        records=[named_listing(i) for i in range(5)]
        for i,row in enumerate(records):
            row["title"]="Example XY-22A Electric Soldering Iron"
            fields=row["variants"]["attributes"]
            fields[0].update(name="Model",values=[dict(id=1,name="XY-22A-C" if i==2 else "XY-22A-B")])
            if i!=4:
                fields.append(dict(id=12,name="Plug type",values=[dict(id=2,name="EU" if i==3 else "US")]))
                row["variants"]["skus"][0]["attribute_values"].append(dict(attribute_id=12,value_id=2))
        def read(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=records[:1] if "plug" in path else records)
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read) as calls:
            data=bb._lookup(query,100,time.monotonic()+22)
        self.assertEqual(8,calls.call_count)
        self.assertEqual((3,"Example XY-22A",5),(data["searchAttempts"],data["discoveryTerm"],data["sellersChecked"]))
        self.assertEqual(["Company 0","Company 1"],[r["seller"] for r in data["offers"] if r["scope"]=="tier"])
        self.assertEqual(["Company 4"],[r["seller"] for r in data["offers"] if r["scope"]=="reference"])

    def test_more_sellers_use_only_matching_index_ids_and_deduplicate(self):
        records=[named_listing(i) for i in range(4)]
        def link(row):
            return dict(kind="listing",url=row["link"],listingId=row["id"],title=row["title"])
        indexed=Future()
        indexed.set_result(dict(links=[link(records[0]),link(records[1]),dict(link(records[2]),kind="supplier"),
                                       dict(link(records[2]),title="Ceramic mug replacement lids"),
                                       dict(link(records[3]),url="https://example.org/"+records[3]["id"])]))
        def read(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=records[:1])
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read) as calls:
            data=bb._lookup(TERM,100,time.monotonic()+22,({},indexed))
        self.assertEqual(4,calls.call_count)
        self.assertEqual(["Company 0","Company 1"],[r["seller"] for r in data["offers"]])
        with patch.object(bb,"_read",side_effect=[bb.Unavailable("interrupted"),records[1]]):
            data=bb._lookup(TERM,100,time.monotonic()+22,({"links":[link(records[1])]},None))
        self.assertEqual(1,data["detailChecks"])
        self.assertEqual("Company 1",data["offers"][0]["seller"])

    def test_distinct_suppliers_get_priority_over_repeated_listings(self):
        records=[named_listing(i,"Company A" if i<9 else "Company B"+str(i)) for i in range(20)]
        def read(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=records[:9] if "white" in path else records[9:])
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=read):
            data=bb._lookup("white ceramic mugs",100,time.monotonic()+22)
        self.assertEqual(12,data["detailChecks"])
        self.assertEqual(12,data["sellersChecked"])
        self.assertEqual(12,len(data["offers"]))

    def test_limited_balance_bounds_expansion_even_when_more_sellers_exist(self):
        records=[named_listing(i) for i in range(19)]
        remaining=3
        def request(path,key,deadline):
            nonlocal remaining
            if path=="/account/usage":
                return dict(api="alibaba-scraper",plan="Free",status="active",requests_limit=1000,
                            requests_used=1000-remaining,requests_remaining=remaining)
            self.assertGreater(remaining,0)
            remaining-=1
            if "/search?" in path:
                return dict(currency="USD",results=records)
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_get",side_effect=request),patch("ali_live_lookup._key",return_value="test"),\
                patch.object(bb,"NEXT",0),patch.object(bb,"PAUSED",0),patch.object(bb,"FREE_SLOTS",None),\
                patch("alibaba_prices.time.sleep"):
            data=bb._lookup(TERM,100,time.monotonic()+22)
        self.assertEqual(0,remaining)
        self.assertNotIn("ddpSearch",data)
        self.assertEqual(2,data["detailChecks"])
        self.assertEqual("results",data["pricingStatus"])
        self.assertEqual("limit",data["pricingIncomplete"])

    def test_selector_search_opens_options_and_never_changes_requested_color(self):
        query="black ceramic mugs"
        data=listing()
        data.update(variants={
            "attributes":[dict(id=10,name="Color",values=[dict(id=1,name="White"),dict(id=2,name="Black")])],
            "skus":[dict(id=700+i,stock=101,attribute_values=[dict(attribute_id=10,value_id=i)]) for i in (1,2)]})
        def provider(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=[] if "black" in path else [data])
            return data
        with patch.object(bb,"_read",side_effect=provider) as requests:
            result=bb._lookup(query,1,time.monotonic()+10)
            self.assertEqual(4,requests.call_count)
            self.assertEqual("ceramic mugs",result["discoveryTerm"])
            self.assertEqual(["Black"],[r["variant"] for r in result["offers"]])
            data["variants"]["skus"].pop()
            self.assertFalse(bb._lookup(query,1,time.monotonic()+10)["offers"])

    def test_rank_requested_order_before_bulk_ranges_and_references(self):
        active=dict(parsed(),quantity=1,moq=1,goodsTotal=1.6)
        rows=[dict(active,available=False,scope="reference"),
              dict(active,scope="reference",matchIssue="Plug not specified"),
              dict(active,quantity=100,moq=100,scope="delivered",total=100),
              dict(active,scope="range"),active,dict(active,scope="delivered",total=8.99)]
        self.assertEqual(rows[::-1],sorted(rows,key=lambda r:bb._order_rank(r,1)))
        self.assertEqual("Stock unconfirmed",parsed(dict(listing(),is_available=None))["referenceReason"])

    def test_reserve_detail_slots_for_orderable_suppliers(self):
        records=[dict(listing(),id=str(int(ITEM)+i),link=URL.replace(ITEM,str(int(ITEM)+i)),
                      moq={"quantity":1 if i==10 else 100},
                      supplier=dict(name="Store "+str(i),country_code="CN")) for i in range(11)]
        choices=bb._candidates(TERM,dict(currency="USD",results=records),1)
        self.assertEqual(records[-1]["id"],choices[0][0])
        self.assertLessEqual(len(choices),bb.MAX_ITEMS+bb.EXTRA_ITEMS)

    def test_plug_filter_and_unknown_plug_cannot_win(self):
        title="Example XY-22A Soldering Iron"
        data=listing()
        data.update(title=title,variants={
            "attributes":[dict(id=10,name="Model",values=[dict(id=1,name="XY-22A-B")])],
            "skus":[dict(id=777,stock=111,attribute_values=[dict(attribute_id=10,value_id=1)])]})
        query="Example XY-22A-B US plug"
        unknown=parsed(data,term=query)
        self.assertEqual("reference",unknown["scope"])
        self.assertEqual("US",unknown["requestedPlug"])
        self.assertNotIn("total",enriched(unknown))
        self.assertNotIn("countryFreight",unknown)
        data["variants"]["attributes"].append(dict(id=11,name="Plug type",values=[dict(id=2,name="EU")]))
        data["variants"]["skus"][0]["attribute_values"].append(dict(attribute_id=11,value_id=2))
        self.assertIsNone(parsed(data,term=query))
        data["variants"]["attributes"][-1]["values"][0]["name"]="US"
        exact=parsed(data,term=query)
        self.assertEqual("tier",exact["scope"])
        self.assertIn("US plug",exact["variant"])

    def test_confirmed_bundled_cost_requires_four_matching_records(self):
        row={**parsed(),"variant":"White"}
        ev=dict(url=URL,checkedAt=bb.now(),locator="All-inclusive order")
        quote=dict(url=URL,currency="USD",quantity=100,variant="White",supplier="A supplier",checkedAt=bb.now(),
                   unit="piece",goodsAmount="157",shippingAmount=None,purchaseTaxAmount=0,shippingIncluded=True,
                   purchaseTaxIncluded=True,totalAmount="180",freightEvidence=ev,importEvidence=ev,
                   taxEvidence=ev,totalEvidence=ev)
        self.assertEqual(180,enriched(row,quote=quote)["total"])
        self.assertFalse(enriched(row,quote=quote)["checkoutVerified"])
        for change in (dict(purchaseTaxIncluded=False),dict(shippingAmount="0"),dict(totalEvidence=None),
                       dict(totalAmount="156.99"),dict(importEvidence={**ev,"url":URL.replace(ITEM,"11112222")})):
            self.assertNotIn("total",enriched(row,quote={**quote,**change}))

    def test_automatically_bind_freshest_exact_checkout_per_service(self):
        row={**parsed(),"variant":"White","sku":"99999"}
        at=bb.now()
        receipt={k:row[k] for k in ("listingId","sku","seller","variant","quantity","unit","currency","shipsFrom")}
        receipt.update(postalCode="97201",destination="US",priceBasis="regular",publicTerms=True,
                       marketplace="Alibaba.com",packQuantity=1,goodsTotal="157.00",checkedAt=at,url=URL,
                       shipping="9.00",tax="0.00",duty="0.00",dutyIncluded=True,total="166.00",service="Standard")
        def resolve(*receipts):
            with patch.object(bb,"_receipts",return_value=receipts):
                return enriched(row)
        older={**receipt,"checkedAt":(bb.boundary(at)-timedelta(minutes=1)).isoformat(),
               "shipping":"0.00","total":"157.00"}
        faster={**receipt,"service":"Air","shipping":"20.00","total":"177.00"}
        result=resolve(older,faster,receipt)
        self.assertTrue(result["checkoutVerified"])
        self.assertEqual(166,result["total"])
        self.assertNotIn("countryFreight",result)
        self.assertNotIn("checkoutVerified",row)
        self.assertNotIn("total",resolve(receipt,dict(older,checkedAt=at)))
        for change in [dict(sku="88888"),dict(quantity=2),dict(variant="Red"),dict(shipping=None),
                       dict(publicTerms=False),dict(service=""),dict(postalCode="10001"),dict(extraFee="1"),
                       dict(total="1.00"),dict(duty="1.00",total="167.00"),dict(priceBasis="promo"),
                       dict(checkedAt=(bb.boundary(at)-timedelta(minutes=16)).isoformat())]:
            self.assertNotIn("total",resolve({**receipt,**change}),change)

    def test_try_more_suppliers_if_early_offers_are_unavailable(self):
        records=[dict(listing(),id=str(int(ITEM)+i),link=URL.replace(ITEM,str(int(ITEM)+i)),
                      supplier=dict(name="Supplier "+str(i),country_code="CN"),is_available=i==6)
                 for i in range(12)]
        def provider(path,deadline):
            if "/search?" in path:
                return dict(currency="USD",results=records)
            return next(r for r in records if r["id"] in path)
        with patch.object(bb,"_read",side_effect=provider) as requests:
            data=bb._lookup(TERM,1,time.monotonic()+10)
        self.assertEqual(10,requests.call_count)
        self.assertTrue(any(r["available"] for r in data["offers"]))

    def test_iron_shape_does_not_block_an_explicit_duty_scenario(self):
        from test_us_customs import schedule
        rates={**schedule(),"checkedAt":bb.now()}
        row={**parsed(),"tariffFlag":False,"title":"Electric soldering iron",
             "sku":"1111","variant":"AX22-B Round pointed tip / 100W"}
        example=enriched(row,term="AX22-B",schedule=rates)
        self.assertEqual("8515.11.00.00",example["dutyScenario"]["hts"])
        self.assertNotIn("total",example)
        self.assertNotIn("dutyScenario",enriched({**row,"title":"Electric soldering iron tips"},term="AX22-B",schedule=rates))

    def test_original_shipping_is_conditional_and_outliers_never_rank(self):
        data=listing()
        options=data["shipping"]["options"]
        options[:]=[dict(price="FREE shipping",original_price="$19",method="Standard")]
        row=enriched(parsed(data))
        self.assertEqual((19,176),(row["freightReference"],row["scenarioTotal"]))
        self.assertNotIn("countryFreight",row)
        self.assertNotIn("estimatedTotal",row)
        self.assertNotIn("total",row)
        self.assertNotIn("scenarioTotal",enriched(parsed(data,101)))
        options.append(dict(price="$7,001 for 100 pieces",original_price="$7,001"))
        conflict=enriched(parsed(data))
        self.assertEqual(7001,conflict["conflictingFreight"])
        self.assertNotIn("countryFreight",conflict)
        self.assertNotIn("scenarioTotal",conflict)

    def test_scenario_requires_current_schedule_and_no_double_duty(self):
        from test_us_customs import schedule
        rates={**schedule(),"checkedAt":bb.now()}
        data=listing()
        self.assertNotIn("dutyScenario",enriched(parsed(data),schedule=rates))
        data["is_tariff_included"]=False
        quote=enriched(parsed(data),schedule=rates)
        self.assertEqual(186.11,quote["beforeDuty"])
        self.assertNotIn("total",quote)
        self.assertGreater(quote["dutyScenario"]["total"],quote["beforeDuty"])
        self.assertNotIn("dutyScenario",enriched(parsed(data),schedule={**rates,"checkedAt":"2021-01-01"}))

    def test_apply_moq_then_ladder_and_only_regular_rate(self):
        row=parsed()
        self.assertEqual((100,1.57,157,29.11),(row["quantity"],row["unitPrice"],row["goodsTotal"],row["countryFreight"]))
        self.assertEqual(186.11,enriched(row)["estimatedTotal"])
        self.assertNotIn("total",enriched(row))
        self.assertNotIn("estimatedTotal",enriched(row,"98101"))
        self.assertNotIn("postalCode",row)
        order=parsed(q=10000)
        self.assertEqual(8600,order["goodsTotal"])
        self.assertNotIn("countryFreight",order)
        self.assertEqual(1.57,parsed(q=9999)["unitPrice"])

    def test_uncertain_rates_do_not_count_as_zero(self):
        for field,value in [("price","FREE shipping"),("price","$10 for 100 sets"),
                            ("original_price",None),("original_price","$41")]:
            data=listing()
            data["shipping"]["options"][0][field]=value
            self.assertNotIn("countryFreight",parsed(data))
        data=listing()
        data["is_tariff_included"]=False
        self.assertNotIn("estimatedTotal",enriched(parsed(data)))
        self.assertNotIn("tax",enriched(parsed(),term="vodka"))
        data["price"]["ladder"]=[]
        self.assertEqual("range",parsed(data)["scope"])
        self.assertNotIn("goodsTotal",parsed(data))

    def test_false_match_and_invalid_terms(self):
        data=listing()
        for field,value in [("link","https://example.org/"),("id",456789),("title","Ceramic mugs printing machine"),
                            ("title","Ceramic mugs packaging boxes"),("title","Desk lamps"),("ships_from_country","FR"),
                            ("moq",dict(quantity=-1,unit="pieces")),("moq",dict(quantity=2,unit="sets"))]:
            self.assertIsNone(parsed({**data,field:value}),field)
        for field,value in [("is_available",False),("ships_from_country",None)]:
            self.assertEqual("reference",parsed({**data,field:value})["scope"])
        data["price"]["ladder"][0]["max_quantity"]=10000
        self.assertIsNone(parsed(data))
        self.assertEqual([],bb._candidates(TERM,{"currency":"USD","results":[dict(listing(),supplier={"country_code":"JP"})]},1))

    def test_pack_options_and_exact_sku(self):
        data=listing()
        data.update(title="Travel 7pcs Set Packaging Cubes Travel Organizer Luggage Packing Cubes Cloth Packaging")
        self.assertEqual(7,parsed(data,term="packing cubes")["packQuantity"])
        data.update(title="FNIRSI HS-02 DC 24V Soldering Iron",variants={
            "attributes":[dict(id=10,name="Tip Type",values=[dict(id=-4,name="HS02A-B Round pointed tip")]),
                          dict(id=11,name="Wattage",values=[dict(id=-3,name="9W-100W")])],
            "skus":[dict(id=777,stock=111,attribute_values=[dict(attribute_id=10,value_id=-4),
                                                         dict(attribute_id=11,value_id=-3)])]})
        self.assertEqual("777",parsed(data,term="FNIRSI HS-02A-B")["sku"])
        self.assertIsNone(parsed(data,term="FNIRSI HS-02A-C"))
        self.assertIsNone(parsed(data,term="FNIRSI HS-02A-B",q=120))
        data["title"]="Replacement tips for FNIRSI HS-02 soldering iron"
        self.assertIsNone(parsed(data,term="FNIRSI HS-02A-B"))

    def test_zip_checkout_requires_all_evidence_and_same_order(self):
        row={**parsed(),"variant":"White"}
        evidence={"url":URL,"checkedAt":bb.now(),"locator":"Published terms"}
        quote=dict(url=URL,currency="USD",quantity=100,variant="White",supplier="A supplier",
                   checkedAt=bb.now(),unit="piece",goodsAmount="157",shippingAmount="23",purchaseTaxAmount=0,
                   totalAmount="180",freightEvidence=evidence,taxEvidence=evidence,importEvidence=evidence)
        self.assertEqual(180,enriched(row,quote=quote)["total"])
        self.assertNotIn("total",enriched(row,postal="90210",quote=quote))
        selected=dict(row,sku="502")
        self.assertNotIn("total",enriched(selected,quote=quote))
        exact=dict(quote,sku="502",shippingTerms="DDP")
        self.assertEqual(180,enriched(selected,quote=exact)["total"])
        for change in (dict(sku="503"),dict(postalCode="10001"),dict(dutyIncluded=False),
                       dict(shippingTerms="DDU"),dict(incoterms="DAP"),dict(shippingPostalCode="10001")):
            self.assertNotIn("total",enriched(selected,quote={**exact,**change}),change)
        for key,value in [("totalAmount",178),("variant","Black"),("quantity",1),("taxEvidence",None),
                          ("importEvidence",None),("url",URL.replace(ITEM,"1601111111111")),
                          ("checkedAt",(bb.boundary(bb.now())-timedelta(hours=2)).isoformat())]:
            self.assertNotIn("total",enriched(row,quote={**quote,key:value}),key)

    def test_only_active_free_and_no_personal_terms(self):
        usage=dict(api="alibaba-scraper",plan="Free",status="active",requests_limit=1000,requests_used=8,
                   requests_remaining=992)
        self.assertEqual(992,bb.free_remaining(usage))
        for key,value in [("plan","paid"),("requests_limit",2000),("requests_remaining",0),("status","expired"),
                          ("requests_remaining",993),("api","other")]:
            self.assertEqual(0,bb.free_remaining({**usage,key:value}))
        with patch("ali_live_lookup._key",return_value="test"),patch.object(bb,"_read") as request:
            self.assertIsNone(bb.start("search for mugs, my address 123 Main St",1))
            self.assertIsNone(bb.start("alice@example.net",1))
            self.assertIsNone(bb.start(TERM,0))
            request.assert_not_called()

    def test_details_required_and_cache_is_shared(self):
        with patch.object(bb,"CACHE",bb.OrderedDict()),patch.object(bb,"ACTIVE",{}),patch.object(bb,"PAUSED",0),\
                patch("ali_live_lookup._key",return_value="test"),patch.object(bb,"_read") as request:
            request.side_effect=lambda path,deadline: dict(currency="USD",results=[listing()]) if "/search?" in path else listing()
            h=bb.start(TERM,1)
            data=h[1].result(timeout=5)
            self.assertEqual(157,data["offers"][0]["goodsTotal"])
            again=bb.start(TERM,1,refresh=True)
            self.assertTrue(again[0].get("pricingCached") or again[1] is h[1])
            self.assertEqual(3,request.call_count)
            self.assertEqual(1,sum("product="+ITEM in c.args[0] for c in request.call_args_list))
            self.assertEqual(1,sum("DDP+USA" in c.args[0] for c in request.call_args_list))
            request.side_effect=[dict(currency="USD",results=[listing()]),bb.Unavailable("limit")]
            self.assertEqual("limit",bb._lookup(TERM,1,time.monotonic()+2)["pricingStatus"])

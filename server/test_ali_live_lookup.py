from concurrent.futures import Future,ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

import affiliate_export as directory
import ali_live_lookup as api
import ali_reference_prices as refs
from sources import now
from test_ali_live_offers import ITEM,GLOBAL,TERM,detail
from test_us_customs import AT,review,TAX


class ProviderOptIn(unittest.TestCase):
    def test_credentials_alone_do_not_enable_either_marketplace(self):
        import alibaba_prices
        token="unit-test-key-only"
        with patch.dict(os.environ,AISSISTLY_OFFLINE="0",AISSISTLY_OMKAR_FREE_KEY=token),\
                patch.object(api,"_get") as read,patch.object(alibaba_prices,"_read") as wholesale:
            os.environ.pop("AISSISTLY_ENABLE_OMKAR",None)
            self.assertEqual(api._key(),"")
            self.assertEqual(api.lookup(TERM,[],None,time.monotonic()+1),{})
            self.assertIsNone(api.start_others(TERM,{"ddpSearch":{"status":"empty"}},Future(),1,time.monotonic()+1))
            self.assertIsNone(alibaba_prices.start(TERM,1))
            read.assert_not_called()
            wholesale.assert_not_called()
            os.environ["AISSISTLY_ENABLE_OMKAR"]="1"
            self.assertEqual(api._key(),token)
            os.environ["AISSISTLY_OFFLINE"]="1"
            self.assertEqual(api._key(),"")

    def test_disabled_provider_skips_task_and_reopens_public_skus(self):
        with patch.dict(os.environ,AISSISTLY_OFFLINE="0",AISSISTLY_ENABLE_OMKAR="0"),\
                patch.object(refs,"previous_leads",return_value=((),())),\
                patch.object(refs,"_previous_skus",return_value=()),patch.object(refs,"_catalog_search",return_value=[]),\
                patch.object(refs,"_supplement",return_value={}),patch("ali_regular.alternatives",return_value={}),\
                patch("ali_chart_catalog.lookup_regular",return_value=[]) as tracker,patch.object(api,"lookup") as lookup:
            for task in refs.start(TERM,time.monotonic()+4,True):
                task.result(timeout=4)
            tracker.assert_called_once()
            lookup.assert_not_called()


class AutomaticOffers(unittest.TestCase):
    def setUp(self):
        self.seller=detail()["store"]["name"]
        self.identity={"url":"https://www.aliexpress.us/item/"+ITEM+".html",
                       "globalUrl":detail()["link"],"title":detail()["title"],"store":self.seller,
                       "variant":"XY-22A-B","sku":detail()["skus"][0]["id"],"checkedAt":now(),"sellerCountry":"CN"}
        self.market=Future()
        self.market.set_result({"items":[{"listingId":ITEM,"currency":"USD","title":detail()["title"],
                       "url":self.identity["url"],"price":1,"store":self.seller}]})
        self.usage={"plan":"Free","api":"aliexpress-scraper-api","status":"active","requests_limit":100,
                    "requests_remaining":15}
        self.enterContext(patch.object(api,"CACHE",api.OrderedDict()))
        self.enterContext(patch.object(api,"VERIFIED_IDS",api.OrderedDict()))
        self.enterContext(patch.object(api,"SEARCH_HINTS",api.OrderedDict()))
        self.enterContext(patch.object(api,"PAUSED",0))
        self.enterContext(patch.object(api,"FREE_LIMIT_UNTIL",0))
        self.enterContext(patch.object(api,"NEXT",0))
        self.enterContext(patch.object(api,"_key",return_value="fake-test-only"))
        self.enterContext(patch.object(api,"now",return_value=AT))

    def test_automatic_name_only_and_cost(self):
        def ask():
            return api.lookup(TERM,[],self.market,time.monotonic()+5)
        with patch.object(api,"_get",side_effect=[self.usage,detail()]) as get,ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(ask) for _ in range(2)]
            output=jobs[0].result()
            self.assertEqual(output,jobs[1].result())
            self.assertEqual(get.call_count,2)
            self.assertEqual(get.call_args_list[0].args[0],"/account/usage")
            self.assertEqual(get.call_args_list[1].args[0],"/aliexpress/v2/product?product="+ITEM+"&country_code=US")
        q=review({"translatedQuery":TERM,"supplier":{**output,"generalTax":TAX}})["quote"]
        self.assertEqual((q["scope"],q["shipping"],q["price"],q["duty"],q["withDuty"]),("country",4.25,24.75,10.01,39.01))
        for changed in ({"newShopper":True},{"shipsFrom":"US"},{"sellerCountry":"HK"},{"originCountry":"DE"}):
            rejects={**output,"liveOptions":[dict(output["liveOptions"][0],**changed)]}
            self.assertNotIn("quote",review({"translatedQuery":TERM,"supplier":rejects}))

    def test_discovery_overlaps_price_reads_and_reuses_named_sellers(self):
        discovered=Event()
        overlap=[]
        def search(*args,**kwargs):
            discovered.set()
            return []
        def read(*args):
            overlap.append(discovered.wait(1))
            return detail(),AT
        with patch.object(api,"_product_search",side_effect=search),patch.object(api,"_detail",side_effect=read):
            result=api.lookup(TERM,[self.identity],self.market,time.monotonic()+10)
        self.assertEqual(overlap,[True])
        ident=api._identity(TERM,api._key())
        new_id=GLOBAL[:-2]+"78"
        api.SEARCH_HINTS[(*ident,"stem")]=(time.monotonic()+60,((new_id,"newshop"),))
        with patch.object(api,"_product_search") as search,patch.object(api,"_detail",return_value=None) as reader:
            api._other_sellers(TERM,result["liveOptions"],self.market,api._key(),time.monotonic()+6,1)
        search.assert_not_called()
        self.assertEqual(reader.call_args.args[0],new_id)

    def test_duty_query_only_supplies_leads_and_reuses_the_original_selection(self):
        from urllib.parse import parse_qs, urlsplit
        ids=[GLOBAL[:-2]+str(i) for i in range(41,44)]
        queries=[]
        def fetch(path,key,deadline):
            params=parse_qs(urlsplit(path).query)
            query=params["query"][0]
            queries.append(query)
            if not query.endswith(" DDP"):
                return {"currency":"USD","results":[]}
            return {"currency":"USD","results":[
                {"id":n,"title":detail()["title"],"store_name":"Other "+n[-2:],
                 "tags":["DDP"],"pricing":{"sale_price":1}} for n in ids]}
        def read(n,*args):
            data=detail()
            if n!=ITEM:
                data.update(id=n,canonical_id=n,link="https://www.aliexpress.com/item/"+n+".html")
                data["store"]["name"]="Other "+n[-2:]
                if n!=ids[0]:
                    data["shipping"]["options"][0]["incoterm"]="DDP"
                if n==ids[1]:
                    data["skus"][0].update(label="XY-22A-C",attributes="14:122#XY-22A-C")
            return data,AT
        with patch.object(api,"_free_lookup",side_effect=fetch),patch.object(api,"_detail",side_effect=read):
            result=api.lookup(TERM,[],self.market,time.monotonic()+11,duty_search=True)
            self.assertEqual(result["ddpSearch"],dict(candidates=3,opened=3,status="completed"))
            self.assertEqual([r["store"] for r in result["liveOptions"] if r.get("dutyIncluded")],["Other 43"])
            self.assertTrue(all(r["price"]==24.75 and r.get("total") is None for r in result["liveOptions"]))
            self.assertFalse(any(r["store"]=="Other 42" for r in result["liveOptions"]))
            api.lookup(TERM,[],self.market,time.monotonic()+11,duty_search=True)
            self.assertEqual(len([q for q in queries if q.endswith(" DDP")]),1)
            self.assertNotIn("97201",str(queries))
            queries.clear()
            api.lookup(TERM,[],None,time.monotonic()+11,duty_search=True)
            api.lookup("email me at a@example.org",[],self.market,time.monotonic()+11,duty_search=True)
            self.assertFalse(queries)

    def test_duty_words_in_tags_prioritize_only_relevant_product_ids(self):
        new=GLOBAL[:-2]+"88"
        results=[{"title":detail()["title"],"id":GLOBAL},
                 {"title":detail()["title"],"id":new,"tags":["Import charges included"]},
                 {"title":"Shipping Service DDP China freight broker to US","id":ITEM}]
        with patch.object(api,"_free_lookup",return_value={"results":results,"currency":"USD"}):
            self.assertEqual(api._product_search(TERM,"key",time.monotonic()+5,ddp=True),
                             [(new,""),(GLOBAL,"")])

    def test_choice_fallback_recovers_an_exact_sku_even_with_an_empty_first_pass(self):
        from urllib.parse import parse_qs,urlsplit
        def search(path,key,deadline):
            p=parse_qs(urlsplit(path).query)
            self.assertEqual(p["country_code"],["US"])
            self.assertNotIn("97201",path)
            if p.get("choice")!=["true"]:
                return {"currency":"USD","results":[]}
            return {"currency":"USD","results":[
                {"id":GLOBAL,"title":"Example XY-22A/B Soldering Iron","is_choice":True,"tags":["Free Shipping"]},
                {"id":GLOBAL[:-1]+"7","title":detail()["title"],"is_choice":False}]}
        d=detail()
        d["title"]="Example XY-22A/B Soldering Iron"
        sku=d["skus"][0]
        sku.update(label="XY-22A-B US plug",attributes="14:122#XY-22A-B US plug")
        d["shipping"]["options"][0]["code"]="EXAMPLE_STANDARD"
        empty=Future()
        empty.set_result({"items":[]})
        with patch.object(api,"_free_lookup",side_effect=search),patch.object(api,"_detail",return_value=(d,AT)) as reader:
            job=api.start_others(TERM+" US plug",{"ddpSearch":{"status":"no-results"}},empty,1,
                                 time.monotonic()+7,attempted=api.MAX_DETAILS-1)
            rows,stats=job.result(timeout=3)
        self.assertEqual(stats["choiceAdditionalRead"],1)
        self.assertEqual(reader.call_count,1)
        self.assertEqual(rows[0]["shippingCode"],"EXAMPLE_STANDARD")
        self.assertFalse({"total","dutyIncluded","duty"} & rows[0].keys())
        from ali_live_offers import parse_product
        for bad in ("XY-22A-B EU plug","XY-22B-B US plug","US plug","XY-22A-B replacement US plug"):
            sku.update(label=bad,attributes="14:122#"+bad)
            self.assertFalse(parse_product(TERM+" US plug",GLOBAL,d,AT),bad)

    def test_late_duty_response_is_reused_before_remaining_slots_are_allocated(self):
        ident=api._identity(TERM,api._key())
        late=GLOBAL[:-2]+"49"
        def finish(*args,**kwargs):
            api.SEARCH_HINTS[(*ident,"ddp")]=(time.monotonic()+60,((late,""),))
            return [(GLOBAL[:-2]+"50","")]
        market=Future()
        market.set_result({"items":[]})
        with patch.object(api,"_product_search",side_effect=finish),patch.object(api,"_detail",return_value=None) as read:
            _,stats=api._other_sellers(TERM,[],market,api._key(),time.monotonic()+6,1,targeted=True)
        self.assertEqual(read.call_args.args[0],late)
        self.assertEqual(stats["_ddpCount"],1)

    def test_timed_out_duty_search_is_not_reported_as_a_completed_empty_catalog(self):
        with patch.object(api,"_free_lookup",side_effect=TimeoutError()),patch.object(api,"_detail",return_value=None):
            result=api.lookup(TERM,[],self.market,time.monotonic()+9,duty_search=True)
            self.assertEqual(result["ddpSearch"]["status"],"interrupted")

    def test_new_listings_displace_only_previously_inspected_nonmatches(self):
        ident=api._identity(TERM,api._key())
        until=time.monotonic()+35
        ids=[GLOBAL[:-1]+str(i) for i in range(3)]
        hints=[(s,"") for s in ids]
        for s in ids[:2]:
            api.CACHE[(ident[0],s)]=(until,(detail(),AT))
        api._remember_matches(ident,{ids[1]:"exampletools"})
        self.assertEqual(api._discovery_order(ident,hints),[hints[1],hints[2],hints[0]])

    def test_targeted_search_does_not_stop_at_country_flags_and_prioritizes_fresh_sellers(self):
        from ali_live_offers import parse_product
        source=parse_product(TERM,ITEM,detail(),AT)[0]
        records=[dict(source,store="Shop "+str(i),dutyIncluded=True,dutyBasis="US terms") for i in range(5)]
        for r in records:
            r["variant"]+=" Tip"
        supplier={"liveOptions":records,"ddpSearch":{"status":"completed"}}
        n=GLOBAL[:-2]+"59"
        data=dict(detail(),id=n,canonical_id=n,link="https://www.aliexpress.com/item/"+n+".html")
        data["store"]["name"]="Sixth store"
        data["shipping"]["options"][0]["incoterm"]="DDP"
        with patch.object(api,"_product_search",return_value=[(n,"")]),patch.object(api,"_detail",return_value=(data,AT)):
            job=api.start_others(TERM,supplier,self.market,1,time.monotonic()+6,attempted=api.MAX_DETAILS-1)
            extra,stats=job.result(timeout=3)
        self.assertEqual([r["store"] for r in extra],["Sixth store"])
        self.assertTrue(extra[0]["dutyIncluded"])
        self.assertNotIn("total",extra[0])
        self.assertEqual(stats["alternativeListings"],1)

    def test_secondary_keywords_do_not_delay_known_duty_leads(self):
        from ali_live_offers import parse_product
        item,=parse_product(TERM,ITEM,detail(),AT)
        new_id=GLOBAL[:-2]+"98"
        opened=Event()
        def read(number,key,deadline):
            if number==new_id:
                opened.set()
        def search(*a,**kw):
            self.assertTrue(opened.wait(1))
            return []
        ident=api._identity(TERM,api._key())
        api.SEARCH_HINTS[(*ident,"ddp")]=(time.monotonic()+60,((new_id,"secondstore"),))
        with patch.object(api,"_detail",side_effect=read) as reads,patch.object(api,"_product_search",side_effect=search):
            api._other_sellers(TERM,[item],self.market,api._key(),time.monotonic()+6,2)
        self.assertTrue(opened.is_set())
        self.assertEqual(reads.call_count,1)

    def test_primary_and_delivery_search_share_budget_ids_and_real_store_count(self):
        ids=[GLOBAL[:-2]+str(i) for i in range(11,31)]
        def read(number,key,deadline):
            if number==ITEM:
                return detail(),AT
            if number==ids[1]:
                return None  # a dead ID must not consume another slot in the delivery pass
            data=detail()
            data.update(id=number,canonical_id=number,link="https://www.aliexpress.com/item/"+number+".html")
            data["store"]["name"]="Shop "+number[-2:]
            if number==ids[8]:
                data["shipping"]["options"][0]["incoterm"]="DDP"
            if number==ids[7]:
                data["skus"][0].update(label="XY-22A-C",attributes="14:122#XY-22A-C")
            return data,AT
        hints=[(ITEM,""),(GLOBAL,""),*((n,"") for n in ids)]
        with patch.object(api,"_product_search",return_value=hints) as search, \
                patch.object(api,"_detail",side_effect=read) as reader:
            result=api.lookup(TERM,[],self.market,time.monotonic()+11)
            self.assertEqual(result["detailAttempts"],6)
            self.assertEqual(result["detailRead"],5)
            self.assertEqual(result["detailStores"],5)
            self.assertIn(GLOBAL,result["_detailVisited"])
            extra,stats=api.start_others(TERM,result,self.market,1,time.monotonic()+8).result(timeout=4)
        self.assertEqual(stats["alternativeListings"]+result["detailAttempts"],api.MAX_DETAILS)
        self.assertGreater(stats["alternativeListings"],3)
        self.assertEqual(stats["allDetailStores"],api.MAX_DETAILS-1)
        self.assertEqual(stats["alternativeSellers"],5)
        self.assertEqual(search.call_count,1)
        self.assertEqual(reader.call_count,api.MAX_DETAILS)
        self.assertEqual({c.args[0] for c in reader.call_args_list},{ITEM,*ids[:api.MAX_DETAILS-1]})
        self.assertEqual([r["store"] for r in extra if r.get("dutyIncluded")],["Shop 19"])
        self.assertFalse(any(r.get("total") or r["variant"]!="XY-22A-B" for r in extra))

    def test_promo_or_unavailable_does_not_end_relevance_search_for_generic_name(self):
        for inactive in ("promo","out-of-stock"):
            name="red ceramic mug"
            primary=dict(self.market.result()["items"][0],title="Red ceramic mug")
            market=Future()
            market.set_result({"items":[primary]})
            alt=GLOBAL[:-1]+"9"
            def read(number,key,deadline):
                data=detail()
                data["title"]="Ceramic coffee mug"
                data["skus"][0].update(label="Red",attributes="14:122#Red")
                if number==ITEM:
                    if inactive=="promo":
                        data["skus"][0]["pricing"]["is_new_shopper_price"]=True
                    else:
                        data["skus"][0]["stock"]=0
                else:
                    data.update(id=number,canonical_id=number,link="https://www.aliexpress.com/item/"+number+".html")
                    data["store"]["name"]="Other shop"
                    data["shipping"]["options"][0]["incoterm"]="DDP"
                return data,AT
            api.SEARCH_HINTS.clear()
            api.VERIFIED_IDS.clear()
            with patch.object(api,"_detail",side_effect=read) as reader,patch.object(api,"_free_lookup",
                    side_effect=[dict(currency="USD",results=[]),dict(currency="USD",results=[
                        dict(id=alt,title="Ceramic coffee mug",store_name="Other shop")])]) as search:
                result=api.lookup(name,[],market,time.monotonic()+11)
            self.assertEqual(reader.call_count,2)
            self.assertEqual(search.call_count,2)
            self.assertIn("query=ceramic+mug&",search.call_args.args[0])
            self.assertEqual(result["detailStores"],2)
            self.assertTrue(result["variantChecks" if inactive=="promo" else "unavailableOptions"])
            row,=result["liveOptions"]
            self.assertEqual((row["store"],row["variant"],row["dutyIncluded"]),("Other shop","Red",True))
            self.assertNotIn("total",row)

    def test_unresolved_duty_uses_more_sellers_and_checks_each_option_before_ranking(self):
        from ali_live_offers import parse_product
        from ali_sourcing import expand_delivery
        original,=parse_product(TERM,ITEM,detail(),AT)
        source={"liveOptions":[original],"chinaSourcing":{"offers":[]}}
        ids=["325681234567890"+str(i) for i in range(5)]
        def inspect(number,key,deadline):
            pos=ids.index(number)
            data=detail()
            data["id"]=data["canonical_id"]="100500223456789"+str(pos)
            data["link"]="https://www.aliexpress.com/item/"+data["id"]+".html"
            data["store"]["name"]="Tools "+str(pos)
            data["shipping"]["options"][0]["incoterm"]="DDP"
            sku=data["skus"][0]
            sku["id"]="1200001112223334"+str(pos)
            if pos==1:
                sku.update(label="XY-22A-C",attributes="14:122#XY-22A-C")
            if pos==2:
                sku["pricing"]["is_new_shopper_price"]=True
            return data,AT
        # Two aliases and an extra ad for the original store cannot
        # consume the three additional detail slots.
        hints=[(GLOBAL,""),(ITEM,""),(ids[4],"exampletools"),*((n,"") for n in ids)]
        with patch.object(api,"_product_search",return_value=hints) as search, \
             patch.object(api,"_detail",side_effect=inspect) as reader, \
             patch("ali_sourcing.now",return_value=AT),patch("sources.now",return_value=AT), \
             patch.dict("os.environ",AISSISTLY_OFFLINE="0"), \
             patch("manufacturer_search.linked_ali_pages",return_value=([],{})) as linked:
            until=time.monotonic()+6
            job=api.start_others(TERM,source,self.market,1,until,attempted=api.MAX_DETAILS-3)
            offers,stats=job.result(timeout=4)
            self.assertEqual(stats["alternativeSellers"],1)
            self.assertEqual(stats["alternativeRead"],3)
            self.assertEqual({c.args[0] for c in reader.call_args_list},set(ids[:3]))
            self.assertEqual(search.call_count,1)
            self.assertEqual(offers[0]["store"],"Tools 0")
            self.assertTrue(offers[0]["dutyIncluded"])
            self.assertNotIn("total",offers[0])
            self.assertNotIn("dutyIncluded",original)
            expand_delivery({"supplier":source},TERM,"97201",1,[],[],None,None,until,competing=job)
            self.assertEqual(len(source["liveOptions"]),2)
            self.assertEqual(source["deliverySearch"]["alternativeRead"],3)
            self.assertTrue(any(ids[0]==r["listingId"] for r in linked.call_args.args[1]))
            self.assertFalse(source["chinaSourcing"]["offers"])

    def test_unavailable_sku_is_refreshable_and_triggers_another_seller_search(self):
        data=detail()
        data["skus"][0]["stock"]=0
        with patch.object(api,"_detail",return_value=(data,AT)):
            supplier=api.lookup(TERM,[],self.market,time.monotonic()+6)
        self.assertFalse(supplier["liveOptions"])
        disabled,=supplier["unavailableOptions"]
        self.assertEqual(disabled["availabilityReason"],"out-of-stock")
        self.assertEqual(disabled["price"],24.75)
        with patch.object(refs,"_SKU_LEADS",api.OrderedDict()),patch.object(refs,"_IDENTITY_DB",None):
            refs._remember_skus(TERM,supplier)
            identity,=refs._previous_skus(TERM)
            self.assertNotIn("price",identity)
            self.assertNotIn("availabilityReason",identity)
        item="3256812345678901"
        alt=detail()
        alt["id"]=alt["canonical_id"]="1005002234567891"
        alt["link"]="https://www.aliexpress.com/item/"+alt["id"]+".html"
        alt["store"]["name"]="Second store"
        with patch.object(api,"_product_search",return_value=[(item,"secondstore")]), \
             patch.object(api,"_detail",return_value=(alt,AT)):
            extra,_=api.start_others(TERM,supplier,self.market,1,time.monotonic()+5).result(timeout=4)
        self.assertEqual([r["store"] for r in extra],["Second store"])

    def test_background_or_already_covered_lookup_skips_additional_keyword_search(self):
        from ali_live_offers import parse_product
        row,=parse_product(TERM,ITEM,detail(),AT)
        for market,qty,changes in ((None,1,{}),(self.market,2,{}),
              (self.market,1,{"dutyIncluded":True,"dutyBasis":"DDP"})):
            offers=[{**row,**changes,"store":f"Store {i}"} for i in range(5 if changes else 1)]
            self.assertIsNone(api.start_others(TERM,{"liveOptions":offers},
                                                market,qty,time.monotonic()+3))

    def test_checked_promos_and_unavailable_aliases_save_slots_for_same_shop_new_item(self):
        from ali_live_offers import parse_product
        def product(i):
            body=detail()
            body["id"]=body["canonical_id"]=GLOBAL[:-1]+str(i)
            body["link"]="https://www.aliexpress.com/item/"+body["id"]+".html"
            body["store"]["name"]="Shop "+str(i%2)
            body["skus"][0]["id"]="1200001112223334"+str(i)
            return body
        regular=parse_product(TERM,ITEM,detail(),AT)
        promo,disabled=[],[]
        data=product(1)
        data["skus"][0]["pricing"]["is_new_shopper_price"]=True
        parse_product(TERM,ITEM[:-1]+"1",data,AT,variant_checks=promo)
        data=product(2)
        data["skus"][0]["stock"]=0
        parse_product(TERM,ITEM[:-1]+"2",data,AT,unavailable=disabled)
        source={"liveOptions":regular,"variantChecks":promo,"unavailableOptions":disabled}
        def lookup(i,key,deadline):
            return product(int(i[-1])),AT
        def check(market,limit):
            return api.start_others(TERM,source,market,1,time.monotonic()+5,
                                    attempted=api.MAX_DETAILS-limit).result(timeout=4)
        hints=[(number[:-1]+str(i),"shop"+str(i%2)) for i in (1,2,3,4) for number in (GLOBAL,ITEM)]
        with patch.object(api,"_product_search",return_value=hints), \
             patch.object(api,"_detail",side_effect=lookup) as reader:
            offers,stats=check(self.market,2)
            self.assertEqual({r["store"] for r in offers},{"Shop 0","Shop 1"})
            self.assertEqual(stats["alternativeRead"],2)
            self.assertEqual({c.args[0] for c in reader.call_args_list},{GLOBAL[:-1]+n for n in "34"})
            self.assertEqual((len(promo),len(disabled)),(1,1))
            # A low promo card should not crowd out a second regular ad
            # from the same shop, even with no prior regular merchant.
            source["liveOptions"]=[]
            ads=Future()
            ads.set_result({"items":[dict(self.market.result()["items"][0],store="Shop 1",
                        listingId=ITEM[:-1]+n,price=int(n),url=self.identity["url"].replace(ITEM,ITEM[:-1]+n))
                        for n in "13"]})
            offers,_=check(ads,1)
            self.assertEqual(offers[0]["store"],"Shop 1")
            self.assertEqual(reader.call_args.args[0],ITEM[:-1]+"3")
            # An expired or non-provider observation cannot suppress a fresh check.
            source["liveOptions"]=regular
            source["variantChecks"]=[dict(promo[0],expiresAt=AT)]
            source["unavailableOptions"]=[dict(disabled[0],sourceMethod="OneFindMe")]
            reader.reset_mock()
            check(self.market,2)
            self.assertEqual({c.args[0] for c in reader.call_args_list},{GLOBAL[:-1]+n for n in "12"})

    def test_remaining_slot_reopens_cheaper_same_store_listing_without_counting_a_new_shop(self):
        from ali_live_offers import parse_product
        original,=parse_product(TERM,ITEM,detail(),AT)
        second=ITEM[:-1]+"7"
        ad=dict(self.market.result()["items"][0],listingId=second,price=2,
                url=self.identity["url"].replace(ITEM,second))
        market=Future()
        market.set_result({"items":[self.market.result()["items"][0],ad]})
        alternate=detail()
        alternate["id"]=alternate["canonical_id"]=GLOBAL[:-1]+"7"
        alternate["link"]=alternate["link"].replace(GLOBAL,alternate["id"])
        sku=alternate["skus"][0]
        sku["id"]="12000011122233347"
        sku["pricing"]["sale_price"]=12.95
        with patch.object(api,"_product_search",return_value=[]), \
                patch.object(api,"_detail",return_value=(alternate,AT)) as read:
            extra,stats=api._other_sellers(TERM,[original],market,api._key(),time.monotonic()+6,1)
        self.assertEqual([c.args[0] for c in read.call_args_list],[second])
        self.assertEqual((stats["allDetailStores"],stats["alternativeSellers"]),(1,0))
        best,prior=api._keep_options([original,*extra])
        self.assertEqual((best["price"],best["url"],best["sku"]),(12.95,ad["url"],sku["id"]))
        self.assertEqual(prior["price"],24.75)

    def test_same_store_does_not_displace_new_seller_or_reintroduce_global_alias(self):
        from ali_live_offers import parse_product
        original,=parse_product(TERM,ITEM,detail(),AT)
        first,other=ITEM[:-1]+"7",ITEM[:-1]+"8"
        def body(number,*args):
            # The first ad turns out to be an alias of the original item.
            data=detail()
            if number==other:
                data["store"]["name"]="Other shop"
                data["id"]=data["canonical_id"]=GLOBAL[:-1]+"8"
                data["link"]=data["link"].replace(GLOBAL,data["id"])
            return data,AT
        for limit in (1,2):
            with self.subTest(limit=limit),patch.object(api,"_detail",side_effect=body) as read, \
                    patch.object(api,"_product_search",return_value=[(first,"exampletools"),(other,"othershop")]):
                rows,stats=api._other_sellers(TERM,[original],self.market,api._key(),time.monotonic()+6,limit)
            self.assertEqual([r["store"] for r in rows],["Other shop"])
            self.assertEqual((stats["allDetailStores"],stats["alternativeSellers"]),(2,1))
            self.assertEqual(read.call_count,limit)

    def test_generic_query_keeps_alternate_color_separate_and_explicit_selection_rejects_it(self):
        from ali_live_offers import parse_product, selection_key
        def mug(color):
            data=detail()
            data["title"]="Ceramic coffee mug"
            data["skus"][0].update(label=color,attributes="14:122#"+color)
            return data
        original,=parse_product("ceramic mug",ITEM,mug("Red"),AT)
        blue=mug("Blue")
        blue["store"]["name"]="Other shop"
        blue["id"]=blue["canonical_id"]=GLOBAL[:-1]+"9"
        blue["link"]=blue["link"].replace(GLOBAL,blue["id"])
        blue["skus"][0]["pricing"]["sale_price"]=12.95
        with patch.object(api,"_product_search",return_value=[(blue["id"],"othershop")]), \
                patch.object(api,"_detail",return_value=(blue,AT)):
            def check(term):
                return api._other_sellers(term,[original],self.market,api._key(),time.monotonic()+6,1)[0]
            other,=check("ceramic mug")
            self.assertEqual((other["price"],other["variant"]),(12.95,"Blue"))
            self.assertNotEqual(selection_key(original),selection_key(other))
            self.assertFalse(check("red ceramic mug"))

    def test_partial_interactive_result_does_not_forget_additions_during_refresh(self):
        ids=[ITEM[:-1]+str(i) for i in range(3)]
        changed=set()
        def inspect(number,key,deadline):
            pos=ids.index(number)
            if pos in changed:
                return None
            data=detail()
            data["id"]=data["canonical_id"]=GLOBAL[:-1]+str(pos)
            data["link"]="https://www.aliexpress.com/item/"+data["id"]+".html"
            if pos:
                data["store"]["name"]="Other "+str(pos)
                data["skus"][0]["id"]="1200001112223335"+str(pos)
            data["skus"][0]["pricing"]["sale_price"]=20+pos
            return data,AT
        with patch.object(api,"_detail",side_effect=inspect), \
             patch.object(api,"_product_search",return_value=[(n,"") for n in ids]) as search:
            supplier=api.lookup(TERM,[],self.market,time.monotonic()+4)
            self.assertEqual(len(supplier["liveOptions"]),1)
            extra,_=api.start_others(TERM,supplier,self.market,1,time.monotonic()+4).result(timeout=4)
            self.assertEqual(len(extra),2)
            # A manual refresh sees one ad. A timed-out seller is not
            # represented by its old price or forgotten for the next pass.
            changed.add(1)
            def prices(market):
                return [row["price"] for row in api.lookup(TERM,[],market,time.monotonic()+4)["liveOptions"]]
            self.assertEqual(prices(self.market),[20,22])
            changed.clear()
            self.assertEqual(prices(None),[20,21,22])
            self.assertEqual(prices(self.market),[20,21,22])
            self.assertEqual([c.kwargs for c in search.call_args_list],
                             [{"relevance":False},{"relevance":True},{"stem":True}])

    def test_cold_exact_ids_start_before_ads_and_one_store_cannot_fill_memory(self):
        saved=[]
        for pos in range(6):
            number=ITEM[:-1]+str(pos)
            row=dict(self.identity,store=self.seller if not pos else f"Shop {pos}",
                     url="https://www.aliexpress.us/item/"+number+".html",
                     globalUrl="https://www.aliexpress.com/item/"+GLOBAL[:-1]+str(pos)+".html",
                     sourceMethod="Omkar",newShopper=False,price=50+pos,sku="1200001112223335"+str(pos))
            if not pos:
                saved.extend(dict(row,sku=f"120000111222334{i:02d}") for i in range(18))
            saved.append(row)
        with tempfile.TemporaryDirectory() as folder,patch.object(refs,"_SKU_LEADS",refs.OrderedDict()),\
                patch.object(refs,"_IDENTITY_DB",Path(folder)/"identity.sqlite3"):
            refs.remember_leads(TERM,{"liveOptions":saved})
            refs._SKU_LEADS.clear()
            identities=refs._previous_skus(TERM)
        self.assertEqual(len(identities),8)
        self.assertEqual(len({r["store"] for r in identities}),6)
        self.assertTrue(all("price" not in row for row in identities))
        started=[Event() for _ in range(5)]
        def inspect(number,key,deadline):
            pos=int(number[-1])
            if pos<5:
                started[pos].set()
            return None
        ads=[dict(self.market.result()["items"][0],listingId=ITEM[:-1]+str(i),
                  url="https://www.aliexpress.us/item/"+ITEM[:-1]+str(i)+".html",
                  store="New "+str(i)) for i in (6,7,8)]
        def late_market(timeout):
            self.assertTrue(all(event.wait(1) for event in started))
            return {"items":ads}
        with patch.object(api,"_detail",side_effect=inspect) as reader,\
             patch.object(self.market,"result",side_effect=late_market),\
             patch.object(api,"_product_search") as search:
            found=api.lookup(TERM,identities,self.market,time.monotonic()+4,remembered=identities)
            self.assertFalse(found["liveOptions"])
            self.assertEqual(found["detailAttempts"],8)
            self.assertEqual({c.args[0] for c in reader.call_args_list},
                             {ITEM[:-1]+str(i) for i in range(8)})
            self.assertIsNone(api.start_others(TERM,{"liveOptions":saved},self.market,1,
                                                time.monotonic()+4,attempted=found["detailAttempts"]))
            search.assert_not_called()

    def test_saved_alias_cannot_exchange_the_seller_or_add_a_repeated_detail(self):
        saved=[self.identity]
        leads=[(GLOBAL,"anotherstore"),(ITEM,"anotherstore")]
        self.assertEqual(api._recheck_leads(TERM,leads,[],saved),[(ITEM,"exampletools")])
        with patch.object(api,"_detail",return_value=(dict(detail(),store={"name":"Another Store"}),AT)):
            self.assertFalse(api.lookup(TERM,[],None,time.monotonic()+3,remembered=saved)["liveOptions"])

    def test_seller_with_duty_survives_many_lower_unconfirmed_options(self):
        rows=[{"price":i,"sku":str(i),"store":"Store","url":ITEM} for i in range(1,30)]
        other=dict(rows[-1],store="Alternative",url=GLOBAL,dutyIncluded=True)
        self.assertIn(other,api._keep_options(rows+[other]))
        self.assertEqual(len(api._keep_options(rows+[other])),24)

    def test_free_only(self):
        for change in ({"status":"inactive"},{"plan":"Pay as you go"},{"plan":"Starter"},
                       {"requests_remaining":0},{"requests_remaining":None},{"requests_limit":20000},
                       {"api":"other"}):
            with patch.object(api,"_get",return_value=dict(self.usage,**change)) as get,\
                    patch.object(api,"CACHE",api.OrderedDict()),patch.object(api,"PAUSED",0):
                self.assertIsNone(api._detail(ITEM,"fake",time.monotonic()+3))
                self.assertEqual(get.call_count,1)
        with patch.object(api,"_key",return_value=""),patch.object(api,"_get") as get:
            self.assertEqual(api.lookup(TERM,[],self.market,time.monotonic()+3),{})
            get.assert_not_called()

    def test_free_recheck_survives_restart_with_public_sku_ids_only(self):
        import sqlite3
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder,patch.object(refs,"_SKU_LEADS",refs.OrderedDict()),\
                patch.object(refs,"_IDENTITY_DB",Path(folder)/"test.sqlite3"):
            row=dict(self.identity,sourceMethod="Omkar",newShopper=False,price=23.98,
                     shippingPostalCode="97201",countryShipping=5,dutyIncluded=True)
            refs.remember_leads(TERM,{"liveOptions":[row]})
            refs._SKU_LEADS.clear()
            refs.remember_leads(TERM,{"liveOptions":[dict(row,newShopper=True,sku="12000044455566677")]})
            self.assertEqual(refs._previous_skus("unrelated product"),())
            saved,=refs._previous_skus(TERM.lower())
            self.assertEqual(set(saved),{"url","globalUrl","sku","store","variant","title"})
            self.assertEqual(saved["sku"],row["sku"])
            with closing(sqlite3.connect(refs._IDENTITY_DB)) as db:
                key,body=db.execute("SELECT product,bindings FROM ali_public_skus").fetchone()
            self.assertEqual(len(key),32)
            stored,=json.loads(body)
            self.assertIsInstance(stored.pop("seenAt"),float)
            self.assertEqual(stored,saved)
            other=dict(row,sku="12000044455566677",store="Second Store",
                    url="https://www.aliexpress.us/item/3256801234567891.html",
                    globalUrl="https://www.aliexpress.com/item/1005001234567891.html")
            with patch.object(time,"time",return_value=time.time()+3600):
                refs.remember_leads(TERM,{"liveOptions":[other]})
                refs._SKU_LEADS.clear()
                self.assertEqual([r["sku"] for r in refs._previous_skus(TERM)],[other["sku"],saved["sku"]])
            with patch.object(time,"time",return_value=time.time()+7*86400+1):
                self.assertEqual([r["sku"] for r in refs._previous_skus(TERM)],[other["sku"]])
            with patch.object(time,"time",return_value=time.time()+7*86400+3601):
                self.assertEqual(refs._previous_skus(TERM),())
                with patch("ali_chart_catalog.lookup_regular",return_value=[]) as lookup:
                    self.assertEqual(refs._regular_options(TERM,time.monotonic()+3,False,()),{"skuChecks":[]})
                    self.assertEqual(list(lookup.call_args.kwargs["options"]),[refs._identities([other])[0],saved])
            with patch.object(time,"time",return_value=time.time()+30*86400+3601):
                with patch("ali_chart_catalog.lookup_regular",return_value=[]) as lookup:
                    refs._regular_options(TERM,time.monotonic()+3,False,())
                    self.assertFalse(lookup.call_args.kwargs["options"])

    def test_public_sku_recheck_survives_empty_quota_and_other_export_anchors(self):
        row=dict(self.identity,sourceMethod="Omkar",newShopper=False,price=24.75)
        other=dict(self.identity,sku="12000044455566677")
        with patch.object(refs,"_SKU_LEADS",refs.OrderedDict()),patch.object(refs,"_IDENTITY_DB",None),\
                patch.dict("os.environ",AISSISTLY_OFFLINE="0"),patch.object(refs,"_catalog_search",return_value=[]),\
                patch.object(refs,"_supplement",return_value={}),patch.object(refs,"_listing_checks",return_value={}),\
                patch("ali_regular.alternatives",return_value={}),patch("ali_chart_catalog.lookup_regular",return_value=[]) as reopen,\
                patch.object(api,"_get",return_value=dict(self.usage,requests_remaining=0,requests_used=100)) as get:
            refs.remember_leads(TERM,{"liveOptions":[row]})
            tasks=refs.start(TERM,time.monotonic()+4,True,anchors=[other])
            for task in tasks:
                task.result(timeout=4)
            bindings=reopen.call_args.kwargs["options"]
            self.assertEqual([x["sku"] for x in bindings],[other["sku"],row["sku"]])
            self.assertNotIn("price",bindings[1])
            self.assertEqual([c.args[0] for c in get.call_args_list],["/account/usage"])

    def test_prior_option_link_never_promotes_an_ad_or_crosses_a_seller(self):
        from price_comparison import merge_market
        ad=dict(self.market.result()["items"][0],checkedAt=now(),sourceMethod="OneFindMe",comparisonOnly=True)
        def check(previous):
            output={"linkChecks":{ad["url"]:{"linkStatus":"responded"}}}
            with patch.object(refs,"_previous_skus",return_value=previous):
                merge_market(TERM,output,[],{"items":[ad]},[self.identity],time.monotonic()+1,False)
            return output["marketListings"][0]
        row=check([self.identity])
        self.assertEqual(row["previousOption"],{k:self.identity[k] for k in ("sku","variant")})
        self.assertEqual(row["priceBasis"],"advertised")
        self.assertNotIn("sku",row)
        self.assertNotIn("variant",row)
        duplicate=check([self.identity,dict(self.identity,sku="12000011122233345")])
        self.assertEqual({v["sku"] for v in duplicate["previousOptions"]},{self.identity["sku"],"12000011122233345"})
        self.assertTrue(all(set(v)=={"sku","variant"} for v in duplicate["previousOptions"]))
        for previous in ([dict(self.identity,store="Other")],[dict(self.identity,title="Other")],
                         [self.identity,dict(self.identity,sku="12000011122233345")]):
            self.assertNotIn("previousOption",check(previous))

    def test_review_cheapest_ads_even_when_three_known_stores_are_available(self):
        # Cheap listing prices may apply to a sibling option or a first order.
        anchors = [dict(self.identity, store=f"Known {i}",
                        url=f"https://www.aliexpress.us/item/325681234567890{i}.html") for i in range(3)]
        template = self.market.result()["items"][0]
        ads = [dict(template, listingId=f"325680123456789{i}", store=f"Store {i}",
                    price=cost, url=f"https://www.aliexpress.us/item/325680123456789{i}.html")
               for i,cost in enumerate([7, 2, 9, 2, 4])]
        leads = api._detail_leads(TERM, anchors, ads)
        self.assertEqual([name for _,name in leads], ["known0","known1","known2","store1","store3"])
        self.assertEqual(api._detail_leads(TERM, anchors, ads[::-1]), leads)

    def test_new_shopper_check_never_becomes_an_order_or_duty_quote(self):
        self.enterContext(patch.object(api,"_product_search",return_value=[]))
        data = detail()
        sku = data["skus"][0]
        sku.update(max_per_buyer=1)
        sku["pricing"].update(is_new_shopper_price=True)
        with patch.object(api,"_get",side_effect=[self.usage,data]):
            result = api.lookup(TERM, [], self.market, time.monotonic()+5)
        self.assertEqual(result["liveOptions"], [])
        promo, = result["variantChecks"]
        self.assertEqual((promo["price"],promo["variant"],promo["sku"]), (24.75,"XY-22A-B",sku["id"]))
        self.assertTrue(promo["comparisonOnly"] and promo["newShopper"] and promo["onePerShopper"])
        self.assertNotIn("quote",review({"translatedQuery":TERM,"supplier":{**result,"generalTax":TAX}}))
        for change in ({"stock":0},{"label":"XY-22A-C","attributes":"14:122#XY-22A-C"},
                       {"pricing":dict(sku["pricing"],currency="EUR")},
                       {"pricing":dict(sku["pricing"],requires_coupon=True)}):
            other = dict(data,skus=[dict(sku,**change)])
            with patch.object(api,"_detail",return_value=(other,AT)):
                result=api.lookup(TERM,[],self.market,time.monotonic()+4)
            self.assertFalse(result.get("variantChecks"))

    def test_first_lookup_requests_product_names_only_and_never_ranks_the_search_price(self):
        search={"currency":"USD","results":[{"id":GLOBAL,"title":TERM+" Soldering Iron Kit",
                "sale_price":1,"store_name":self.seller}]}
        with patch.object(api,"_get",side_effect=[self.usage,search]) as get:
            found=api._product_search(TERM,"fake",time.monotonic()+5)
            self.assertEqual([number for number,seller in found],[GLOBAL])
            self.assertIn("country_code=US",get.call_args_list[-1].args[0])
            self.assertEqual(api._product_search("email me at a@example.org","fake",time.monotonic()+5),[])
            self.assertEqual(get.call_count,2)

    def test_model_title_with_missing_plug_and_shared_siblings_are_only_detail_hints(self):
        names=["Example XY-22A-B Soldering Iron","Example XY-22A XY-22B Soldering Iron",
               "Example XY-22A/XY-22B 100W Soldering Iron","Other XY-22A XY-22B Soldering Iron",
               "Example XY-22A XY-22B Soldering Iron Tips","Example XY-22B Soldering Iron"]
        ids=[GLOBAL[:-1]+str(i) for i in range(len(names))]
        catalog={"currency":"USD","results":[dict(id=number,title=t) for number,t in zip(ids,names)]}
        def inspect(number,key,deadline):
            i=ids.index(number)
            data=dict(detail(),id=number,canonical_id=number,title=names[i],
                      link="https://www.aliexpress.com/item/"+number+".html")
            label=["XY-22A-B EU plug","XY-22B-B US plug","XY-22A-B US plug"][i]
            data["skus"][0].update(label=label,attributes="14:122#"+label)
            return data,AT
        market=Future()
        market.set_result({"items":[]})
        with patch.object(api,"_free_lookup",return_value=catalog),patch.object(api,"_detail",side_effect=inspect) as fetch:
            result=api.lookup(TERM+" US plug",[],market,time.monotonic()+5)
        self.assertEqual({call.args[0] for call in fetch.call_args_list},set(ids[:3]))
        self.assertEqual([r["variant"] for r in result["liveOptions"]],["XY-22A-B US plug"])
        self.assertEqual(result["detailStores"],1)
        self.assertEqual(result["detailRead"],3)

    def test_failed_ad_tries_other_listings_across_categories_without_reusing_its_price(self):
        for name,title,variant in (
                ("packing cubes","6pcs Packing Cubes for Travel Luggage Organizer Bags Set","6pcs Black"),
                ("make up wipes","Makeup Remover Wipes","20pcs"),
                ("ceramic mugs","Ceramic Coffee Mug for Home Office","350ml"),
                ("mechanical keyboards","Mechanical Keyboard 87 Keys Wired USB Gaming Keyboard","Blue Switch")):
            with self.subTest(name=name):
                first = dict(self.market.result()["items"][0],title=title,price=.25)
                market = Future()
                market.set_result({"items":[first]})
                number = GLOBAL[:-1]+"2"
                data = dict(detail(),id=number,canonical_id=number,title=title,
                            link="https://www.aliexpress.com/item/"+number+".html",
                            store={"name":"Another Shop","country":"China"})
                data["skus"][0].update(label=variant,attributes="14:122#"+variant)
                def read(n,key,until):
                    # The first ad no longer has a usable detail page.
                    return None if n==ITEM else (data,AT)
                listings = {"currency":"USD","results":[
                    {"id":ITEM,"title":title,"store_name":self.seller},
                    {"id":number,"title":title,"sale_price":.11,"store_name":"Another Shop"}]}
                with patch.object(api,"_detail",side_effect=read) as fetch, \
                        patch.object(api,"_free_lookup",return_value=listings) as search:
                    result = api.lookup(name,[],market,time.monotonic()+6)
                self.assertEqual(result["detailAttempts"],2)
                self.assertEqual([c.args[0] for c in fetch.call_args_list],[ITEM,number])
                search.assert_called_once()
                row,=result["liveOptions"]
                self.assertEqual((row["variant"],row["store"],row["price"]),(variant,"Another Shop",24.75))

    def test_missing_selector_in_title_requires_original_selector_on_sku(self):
        market=Future()
        market.set_result({"items":[]})
        title="Ceramic Coffee Mug"
        def read(n,key,until):
            data=dict(detail(),id=n,canonical_id=n,title=title,
                      link="https://www.aliexpress.com/item/"+n+".html")
            variant="Blue" if n==GLOBAL else "Red"
            data["skus"][0].update(label=variant,attributes="14:122#"+variant)
            return data,AT
        responses=[{"currency":"USD","results":[{"id":number,"title":title}]}
                   for number in (GLOBAL,GLOBAL[:-1]+"1")]
        with patch.object(api,"_free_lookup",side_effect=responses) as search, \
                patch.object(api,"_detail",side_effect=read):
            result=api.lookup("red ceramic mugs",[],market,time.monotonic()+5)
        self.assertEqual(result["detailAttempts"],2)
        row,=result["liveOptions"]
        self.assertEqual(row["variant"],"Red")
        first, second = [call.args[0] for call in search.call_args_list]
        self.assertIn("query=red+ceramic+mugs",first)
        self.assertIn("query=ceramic+mugs",second)
        self.assertNotIn("sort_by=",second)

    def test_no_reopening_alias_or_overspending_when_every_detail_is_wrong(self):
        numbers=[GLOBAL[:-2]+str(i) for i in range(11,31)]
        # The existing ad's global alias cannot give a changed seller
        # a second chance to pass the seller check.
        ads=[(GLOBAL,"wrongshop"),(ITEM,"wrongshop")]
        def read(n,key,until):
            return (dict(detail(),store={"name":"Wrong Shop"}),AT) if n==ITEM else None
        with patch.object(api,"_product_search",side_effect=[
                [*ads,*[(n,"") for n in numbers[:5]]],[(n,"") for n in numbers]]) as search, \
                patch.object(api,"_detail",side_effect=read) as fetch:
            result=api.lookup(TERM,[],self.market,time.monotonic()+6)
        self.assertFalse(result["liveOptions"])
        self.assertEqual(search.call_count,2)
        self.assertEqual(result["detailAttempts"],api.MAX_DETAILS)
        self.assertEqual(fetch.call_count,api.MAX_DETAILS)
        self.assertEqual({c.args[0] for c in fetch.call_args_list},{ITEM,*numbers[:api.MAX_DETAILS-1]})

    def test_fallback_reuses_free_budget_and_never_sends_private_or_scheduled_queries(self):
        market=Future()
        market.set_result({"items":[]})
        with patch.object(api,"_free_lookup") as search:
            for term in ("red ceramic mugs to 97201","show me packing cubes","mail bob@example.org",
                         "shipping address here","makeup wipes password","blue earbuds to Portland"):
                self.assertFalse(api.lookup(term,[],market,time.monotonic()+5)["liveOptions"])
            self.assertFalse(api.lookup("red ceramic mugs",[],None,time.monotonic()+5)["liveOptions"])
            self.assertFalse(api.lookup("red ceramic mugs",[],market,time.monotonic()+.3)["liveOptions"])
            search.assert_not_called()
        with patch.object(api,"_get",return_value=dict(self.usage,requests_remaining=0)) as get:
            response=api.lookup("red ceramic mugs",[],market,time.monotonic()+5)
            self.assertFalse(response["liveOptions"])
            self.assertEqual(response["optionCheck"],"free-limit")
            get.assert_called_once()
            self.assertEqual(get.call_args.args[0],"/account/usage")

    def test_directory_never_supplies_amounts(self):
        with tempfile.TemporaryDirectory() as root,patch.object(directory,"OPTION_FILE",Path(root)/"options.json"):
            def read(row):
                directory.OPTION_FILE.write_text(json.dumps([row]))
                return directory.option_directory(TERM)
            self.assertEqual(read(self.identity),[self.identity])
            for change in ({"price":1},{"shipping":0},{"checkout":{}},{"variant":"XY-22A-C"},{"checkedAt":"2020-01-01"}):
                self.assertEqual(read(dict(self.identity,**change)),[])

    def test_scheduled_refresh_uses_only_validated_id_and_rechecks_selected_option(self):
        def ask(market=None):
            return api.lookup(TERM,[],market,time.monotonic()+4)["liveOptions"]
        data=dict(detail(),import_duty_included=True)
        with patch.object(api,"_get",side_effect=[self.usage,data]) as get:
            initial=ask(self.market)
            self.assertTrue(initial[0]["dutyIncluded"])
            self.assertEqual(ask(),initial)
            self.assertEqual(get.call_count,2)
            self.assertEqual(next(iter(api.VERIFIED_IDS.values()))[1],((ITEM,"exampletools"),))
        # The same seller must publish a fresh match after the detail TTL.
        api.CACHE.clear()
        data=detail()
        data["skus"][0]["pricing"]["sale_price"]=18
        with patch.object(api,"_get",side_effect=[self.usage,data]) as get:
            refreshed,=ask()
            self.assertEqual(refreshed["price"],18)
            self.assertNotIn("dutyIncluded",refreshed)
            self.assertIn("/product?product="+ITEM,get.call_args_list[-1].args[0])
        api.CACHE.clear()
        with patch.object(api,"_get",side_effect=[self.usage,dict(detail(),store={"name":"Changed Store"})]):
            self.assertEqual(ask(),[])
        api.CACHE.clear()
        with patch.object(api,"_get") as get:
            self.assertFalse(api.lookup("another product",[],None,time.monotonic()+5)["liveOptions"])
            with patch.object(api,"_key",return_value="another-fake-key"):
                self.assertFalse(ask())
            for ident,(_,ids) in api.VERIFIED_IDS.items():
                api.VERIFIED_IDS[ident]=(0,ids)
            self.assertFalse(ask())
            get.assert_not_called()

    def test_keyword_result_reuse_and_background_no_search(self):
        market=Future()
        market.set_result({"items":[]})
        search={"currency":"USD","results":[{"id":GLOBAL,"title":TERM+" Soldering Iron Kit",
                "sale_price":1,"store_name":self.seller}]}
        def ask():
            return api.lookup(TERM,[],market,time.monotonic()+5)["liveOptions"]
        with patch.object(api,"_get",side_effect=[self.usage,search,self.usage,detail()]) as get,ThreadPoolExecutor(2) as pool:
            jobs=[pool.submit(ask) for _ in range(2)]
            first,second=[j.result() for j in jobs]
            self.assertEqual(first[0]["price"],24.75)
            self.assertEqual(first,second)
            self.assertEqual(ask(),first)
            self.assertEqual(api.lookup(TERM,[],None,time.monotonic()+4)["liveOptions"],first)
            self.assertEqual(get.call_count,4)
        api.SEARCH_HINTS.clear()
        api.VERIFIED_IDS.clear()
        with patch.object(api,"_get",side_effect=[self.usage,{"currency":"USD","results":[]}]*3) as get:
            self.assertFalse(ask())
            self.assertFalse(ask())
            self.assertFalse(api.lookup(TERM,[],None,time.monotonic()+4)["liveOptions"])
            # Price, relevance and shorter base model searches are independently
            # coalesced, including misses. No quantities or buyer details.
            self.assertEqual(get.call_count,6)
            self.assertEqual([c.args[0] for c in get.call_args_list[::2]],["/account/usage"]*3)
            self.assertIn("query=Example+XY-22&",get.call_args_list[-1].args[0])

    def test_restricted_listing_cannot_become_regular_after_cache_projection(self):
        with patch.object(api,"_get",side_effect=[self.usage,dict(detail(),requires_coupon=True)]), \
                patch.object(api,"_product_search",return_value=[(ITEM,"")]):
            self.assertFalse(api.lookup(TERM,[],self.market,time.monotonic()+4)["liveOptions"])

    def test_free_quota_respects_both_active_account_and_published_budget(self):
        usage=dict(self.usage,requests_limit=1000,requests_remaining=975,requests_used=25)
        self.assertEqual(api._free_remaining(usage),975)
        self.assertEqual(api._free_remaining(dict(usage,requests_remaining=902,requests_used=98)),902)
        self.assertEqual(api._free_remaining(dict(usage,requests_remaining=899,requests_used=101)),899)
        self.assertEqual(api._free_remaining(self.usage),15)
        self.assertEqual(api._free_remaining(dict(usage,requests_limit=2000,requests_remaining=1975)),975)
        with patch.object(api,"_get",side_effect=[usage,detail()]) as get:
            self.assertIsNotNone(api._detail(ITEM,"fake",time.monotonic()+4))
            self.assertEqual(get.call_count,2)
        for change in ({"status":"inactive"},{"plan":"Starter"},{"requests_used":24},
                       {"requests_used":None},{"requests_used":True},
                       {"requests_used":1000,"requests_remaining":1000,"requests_limit":2000}):
            self.assertFalse(api._allow({**usage,**change}))
        with patch.object(api,"RESERVED",1),patch.object(api,"_get",
                return_value=dict(usage,requests_used=999,requests_remaining=1)) as get:
            self.assertEqual(api._free_lookup("/aliexpress/v2/search","fake",time.monotonic()+4),{})
            self.assertEqual(get.call_count,1)

    def test_exhausted_plan_backs_off_without_any_detail_or_search(self):
        exhausted=dict(self.usage,requests_remaining=0,requests_used=100)
        with patch.object(api,"_get",return_value=exhausted) as get:
            for path in ("/aliexpress/v2/product","/aliexpress/v2/search"):
                self.assertEqual(api._free_lookup(path,"fake",time.monotonic()+4),{})
            get.assert_called_once()
            self.assertEqual(get.call_args.args[0],"/account/usage")

    def test_temporary_failure_gets_only_one_retry_with_fresh_quota(self):
        for last,ok in ((detail(),True),(api._TemporaryDetailError(502),False)):
            with patch.object(api,"CACHE",api.OrderedDict()),patch.object(api,"_get",
                    side_effect=[self.usage,api._TemporaryDetailError(503),self.usage,last]) as get:
                self.assertEqual(bool(api._detail(ITEM,"fake",time.monotonic()+5)),ok)
                self.assertEqual(get.call_count,4)
                self.assertEqual(get.call_args_list[2].args[0],"/account/usage")
                self.assertEqual(get.call_args_list[1].args[0],get.call_args_list[3].args[0])
        with patch.object(api,"_get",side_effect=[self.usage,api._TemporaryDetailError(503),
                      dict(self.usage,requests_remaining=0)]) as get:
            self.assertIsNone(api._detail(ITEM,"fake",time.monotonic()+5))
            self.assertEqual(get.call_count,3)

    def test_retries_respect_denials_and_retry_after(self):
        for status,delay in ((403,None),(404,None),(429,None),(503,"90"),(402,None)):
            with patch.object(api,"HTTPSConnection") as connection,patch.object(api,"PAUSED",0):
                response=connection.return_value.getresponse.return_value
                response.status=status
                response.getheader.return_value=delay
                self.assertEqual(api._get("/aliexpress/v2/product?product="+ITEM,"fake",time.monotonic()+5),{})
                connection.return_value.request.assert_called_once()

    def test_free_plan_reserves_last_available_request_across_search_and_detail(self):
        with patch.object(api,"RESERVED",1),patch.object(api,"_get",
                return_value=dict(self.usage,requests_remaining=1)) as get:
            self.assertEqual(api._product_search(TERM,"fake",time.monotonic()+4),[])
            self.assertIsNone(api._detail(ITEM,"fake",time.monotonic()+4))
            self.assertEqual([call.args[0] for call in get.call_args_list],["/account/usage"]*2)

    def test_different_seller_and_conflicting_tracker(self):
        with patch.object(api,"_get",side_effect=[self.usage,dict(detail(),store={"name":"Wrong Seller"})]), \
                patch.object(api,"_product_search",return_value=[(GLOBAL,"wrongseller")]):
            self.assertFalse(api.lookup(TERM,[],self.market,time.monotonic()+4)["liveOptions"])
        data=dict(self.identity,price=32,trackedAt=AT)
        with patch("ali_chart_catalog.lookup_regular",return_value=[data,dict(data,price=10)]):
            self.assertFalse(refs._regular_options(TERM,time.monotonic()+3,False,[])["skuChecks"])

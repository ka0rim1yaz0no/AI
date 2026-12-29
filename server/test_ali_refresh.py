from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import affiliate_export as export
import ali_reference_prices as refs
import product_prices


class AliRefresh(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE="0"))
        for key,val in (("_DIP_CACHE",refs.OrderedDict()),("_DIP_WINDOW",refs.deque()),
                        ("_DIP_PENDING",{}),("_DIP_PAUSED",0)):
            self.enterContext(patch.object(refs,key,val))
        self.now=datetime.now(timezone.utc)
        self.identifier="3256801234567890"
        self.page=dict(usId=self.identifier,title="Travel packing cubes set", store="Example",
                       variant="Blue",city="Portland, OR",currency="USD",quantity=1,pieces=1,
                       eligibility="new shoppers",onePerShopper=True,price="3.00",shipping="1.20",
                       checkedAt=(self.now-timedelta(minutes=64)).isoformat())
        path=Path(self.enterContext(tempfile.TemporaryDirectory()))/"storefront.json"
        path.write_text(json.dumps([self.page]))
        self.enterContext(patch.object(export,"STORE_PAGE_FILE",path))
        self.record=dict(title=self.page["title"],id=self.identifier,price=7.75,
                         lastReadAt=(self.now-timedelta(hours=1)).isoformat(),market="us",currency="USD",
                         pageUrl="https://dipscout.com/product/example-i"+self.identifier,isActive=True,
                         shop="Example",shippingEstimate=0,dutyIncluded=True)
        self.header="Last recorded reading from the AliExpress affiliate API, not a live checkout lookup."
        def read(url,**kwargs):
            return url,json.dumps({"dataSource":self.header,"data":self.record})
        self.read=self.enterContext(patch.object(refs,"read_public",side_effect=read))

    def check(self):
        anchors=export.store_pages("packing cubes","97201",1,expired=True)
        return refs._listing_checks(anchors,time.monotonic()+3,True)["listingChecks"]

    def test_explicit_end_invalidates_the_same_sku_before_the_hour(self):
        end=self.now-timedelta(seconds=20)
        early=dict(self.page,sku="12000123456789012",promotionEndsAt=end.isoformat(),
                   checkedAt=(end-timedelta(minutes=5)).isoformat())
        latest=dict(early,variant="Red",sku="12000123456789013",
                    promotionEndsAt=(self.now+timedelta(minutes=10)).isoformat())
        export.STORE_PAGE_FILE.write_text(json.dumps([early,latest]))
        self.assertEqual(export.store_pages("packing cubes","97201",1)[0]["sku"],latest["sku"])
        past,=export.store_pages("packing cubes","97201",1,expired=True)
        self.assertEqual(past["sku"],early["sku"])
        self.assertEqual(past["expiresAt"],end.isoformat())
        self.assertFalse(export.store_pages("blue packing cubes","97201",1))

    def test_sku_identity_outlives_price_and_never_contains_buyer_data(self):
        row=dict(self.page,sku="12000123456789012",globalId="1005009999999999",
                 checkedAt=(self.now-timedelta(days=4)).isoformat())
        export.STORE_PAGE_FILE.write_text(json.dumps([row]))
        self.assertFalse(export.store_pages("packing cubes","97201",1,expired=True))
        anchor,=export.store_pages("packing cubes","97201",1,identities=True)
        self.assertEqual(set(anchor),{"title","url","store","globalUrl","variant","sku"})
        self.assertFalse(export.store_pages("ceramic mug","97201",1,identities=True))

    def test_catalog_only_shipping_never_enters_checkout_and_recheck_uses_first_expiry(self):
        import ali_regular
        original=dict(self.page,sku="12000123456789012",checkedAt=(self.now-timedelta(minutes=1)).isoformat())
        other=dict(original,store="Other seller",globalId="1005009999999999",sku="12000123456789013",
                   shippingScope="listing",shipsFrom="CN",checkedAt=(self.now-timedelta(minutes=56)).isoformat())
        other.pop("usId")
        export.STORE_PAGE_FILE.write_text(json.dumps([original,other]))
        promo,=export.store_pages("packing cubes","97201",1)
        card,=export.store_pages("packing cubes","97201",1,catalog_cards=True)
        self.assertNotIn("shipping",card)
        self.assertEqual(card["listedShipping"],1.20)
        self.assertFalse(export.store_pages("packing cubes","10001",1,catalog_cards=True))
        source={"storefrontOffers":[promo],"listings":[],"status":"results"}
        ali_regular.compare(source,"packing cubes","97201",1,cards=[card])
        group,=source["alternativeSellers"]["groups"]
        self.assertEqual(group["original"]["state"],"promotion")
        self.assertEqual(group["offers"][0]["state"],"promotion")
        self.assertNotIn("total",group["offers"][0])
        response={"supplier":source}
        product_prices._schedule_recheck(response)
        self.assertEqual(response["nextRefreshAt"],card["expiresAt"])

    def test_only_matching_sku_zip_and_reconciled_duty_make_a_total(self):
        receipt=dict(sku="12000123456789012",postalCode="97201",tax="0.00",duty="0.21",total="4.41")
        page=dict(self.page,sku=receipt["sku"],checkedAt=self.now.isoformat(),eligibility="displayed")
        for changes in ({},{"duty":None},{"postalCode":"97202"},{"total":"4.40"},{"sku":"12000123456789013"}):
            export.STORE_PAGE_FILE.write_text(json.dumps([dict(page,checkout={**receipt,**changes})]))
            row,=export.store_pages("packing cubes","97201",1)
            if changes:
                self.assertNotIn("checkout",row)
            else:
                self.assertEqual(row["checkout"],dict(postalCode="97201",tax=0,duty=.21,total=4.41))

    def test_partial_checkout_retains_only_explicit_sku_charges(self):
        sku="12000123456789012"
        page=dict(self.page,sku=sku,checkedAt=self.now.isoformat(),eligibility="regular",
                  shipsFrom="CN",onePerShopper=False)
        receipt=dict(sku=sku,postalCode="97201")

        def load(parts,**flags):
            export.STORE_PAGE_FILE.write_text(json.dumps([{**page,**flags,"checkout":{**receipt,**parts}}]))
            row,=export.store_pages("packing cubes","97201",1)
            self.assertNotIn("checkout",row)
            return row.get("partialCheckout")

        for fields, known in (({"shipping":"1.20"},{}),({"shipping":"1.20","total":"4.20","tax":"0.00"},{"tax":0}),
                              ({"shipping":"1.20","duty":"0.21"},{"duty":.21})):
            self.assertEqual(load(fields),{**receipt,"shipping":1.20,**known})
        self.assertEqual(load({"shipping":"0.00"},shipping="0.00")["shipping"],0)
        self.assertIsNone(load({"total":"3.00","tax":"0.00"},shipping="0.00"))
        for fields in ({},{"tax":"0.00"},{"shipping":"0.00"},{"shipping":False},
                       {"shipping":"1.20","total":"4.40"},{"shipping":"1.20","duty":None},
                       {"shipping":"1.20","sku":"12000123456789013"},
                       {"shipping":"1.20","postalCode":"97202"},{"shipping":"1.20","address":"private"}):
            with self.subTest(fields=fields):
                self.assertIsNone(load(fields))
        for flags in ({"eligibility":"new shoppers"},{"eligibility":"displayed"},{"onePerShopper":True}):
            self.assertIsNone(load({"shipping":"1.20"},**flags))

    def test_old_price_is_never_renewed_by_feed_and_refresh_bypasses_cache(self):
        self.assertFalse(export.store_pages("packing cubes","97201",1))
        first,=self.check()
        self.record["price"]=8.5
        next_row,=self.check()
        self.assertEqual((first["price"],next_row["price"]),(7.75,8.5))
        self.assertEqual(self.read.call_count,2)
        self.assertEqual(first["observedAt"],self.record["lastReadAt"])
        self.assertEqual(first["url"],"https://www.aliexpress.us/item/"+self.identifier+".html")
        self.assertTrue(first["comparisonOnly"])
        self.assertFalse(set(first)&{"variant","expiresAt","shipping","dutyIncluded","deliveredEstimate","shippingEstimate"})

    def test_mismatched_seller_market_stale_or_repurposed_listing_cannot_refresh(self):
        original=self.record.copy()
        for changes in ({"lastReadAt":(self.now-timedelta(days=15)).isoformat()},
                        {"shop":"Other seller"},{"market":"global"},{"title":"Travel packing cubes set replacement"},
                        {"title":"Travel mugs"},{"priceRange":[1,8]},{"pageUrl":"https://other.example/site"},
                        {"isActive":False},{"newShopper":True},{"id":"3256801234567891"}):
            self.record={**original,**changes}
            self.assertFalse(self.check(),changes)

    def test_missing_history_checks_single_public_id_without_buyer_details(self):
        def read(url,**kwargs):
            if "/products/" in url:
                raise refs.SourceHTTPError(404)
            self.assertEqual(url,"https://dipscout.com/api/v1/check?product="+self.identifier)
            return url,json.dumps({"dataSource":self.header,"data":{"product":self.record}})
        self.read.side_effect=read
        self.assertEqual(self.check()[0]["price"],7.75)
        self.assertEqual(self.read.call_count,2)
        self.read.side_effect=refs.SourceHTTPError(403)
        self.assertFalse(self.check())
        self.assertEqual(self.read.call_count,3)

    def test_expiry_during_fetch_preserves_history_and_retries_without_past_timer(self):
        old,=export.store_pages("packing cubes","97201",1,expired=True)
        record={"status":"key missing","listings":[],"storefrontOffers":[old],"expiresAt":old["expiresAt"]}
        output={"supplier":record}
        product_prices._schedule_recheck(output)
        self.assertEqual(record["refreshStatus"],"expired")
        self.assertEqual(record["lastObservedOffers"],[old])
        self.assertFalse(record["storefrontOffers"])
        self.assertGreater(datetime.fromisoformat(output["nextRefreshAt"]),self.now)
        future=(self.now+timedelta(minutes=3)).isoformat()
        output["chinaStores"]={"listings":[{"expiresAt":future}]}
        product_prices._schedule_recheck(output)
        self.assertEqual(output["nextRefreshAt"],future)

    def test_discovery_rechecks_without_an_operator_file(self):
        anchor={"title":self.page["title"],"url":"https://www.aliexpress.us/item/"+self.identifier+".html",
                "variant":"Blue","store":"Example"}
        with patch("ali_variant_tables.lookup",return_value=[anchor]):
            result=refs._supplement("packing cubes",time.monotonic()+2,False,True)
        self.assertEqual(result["listingChecks"][0]["price"],7.75)
        self.assertEqual(result["options"],[anchor])

    def test_rotated_catalog_uses_only_public_leads_with_fresh_price_and_time_limit(self):
        anchor={"title":self.page["title"],"url":"https://www.aliexpress.us/item/"+self.identifier+".html",
                "variant":"Blue","store":"Example","comparisonOnly":True,"price":3,"shipping":0,
                "city":"Portland, OR"}
        with patch.object(refs,"_LEADS",refs.OrderedDict()):
            refs.remember_leads("Travel packing cubes",{"optionRecords":[anchor]})
            self.assertEqual(refs.previous_leads("Different item"),((),()))
            saved,_=refs.previous_leads("travel packing cubes")
            self.assertEqual(set(saved[0]),{"title","url","store","variant"})
            self.assertEqual(refs._listing_checks(saved,time.monotonic()+2,True)["listingChecks"][0]["price"],7.75)
            with patch.object(time,"monotonic",return_value=time.monotonic()+86401):
                self.assertEqual(refs.previous_leads("Travel packing cubes"),((),()))

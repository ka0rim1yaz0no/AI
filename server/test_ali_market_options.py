"""The public US listing ID is a discovery hint, never proof of a shipping route."""
from concurrent.futures import Future
import os
from datetime import datetime, timezone
import time
import unittest
from unittest.mock import patch

import ali_reference_prices as refs
import ali_variant_tables as options


def complete(value):
    task = Future()
    task.set_result(value)
    return task


def card(n, price, **extra):
    number = str(3256801234567800+n)
    return {"listingId":number, "url":f"https://www.aliexpress.us/item/{number}.html",
            "price":price, "title":"Travel packing cubes", "store":f"Travel {n} Store",
            "currency":"USD", **extra}


class MarketOptions(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ,AISSISTLY_OFFLINE="0"))
        self.deadline = time.monotonic()+5
        self.direct = self.enterContext(patch("ali_seller_search.search_alternatives",return_value=[]))

    def search(self, rows, term="packing cubes", previous=()):
        return refs._market_options(term, [], complete({"options":previous}), self.deadline, False,
                                    complete({"items":rows}))

    def test_prioritize_four_valid_unread_ids_by_price(self):
        old = card(1,1)
        items = [old, card(21,1,url=old["url"]), card(33,1,currency="CAD"), card(31,True),
                 card(15,1,title="Ice cube tray"), card(16,1,listingId="1005001234567890"),
                 card(6,19),card(5,14),card(4,2),card(4,2),card(3,6),card(2,4)]
        with patch.object(options,"lookup",return_value=[]) as lookup:
            self.search(items, previous=[old])
        lookup.assert_called_once_with("packing cubes",self.deadline,False,
            preferred=tuple(card(n,1)["listingId"] for n in (4,2,3,5)),only_preferred=True)
        self.direct.assert_not_called()

    def test_seller_country_and_origin_come_from_original_variant_page(self):
        row = card(2, 1, title="Acme AX-35 Smart Iron")
        url = f'https://melovo.shop/tools/acme-smart-iron-{row["listingId"]}/'
        html = f"""<h1>{row['title']}</h1><h2>Product facts</h2><table>
        <tr><td>Product ID</td><td>{row['listingId']}</td></tr>
        <tr><td>Seller</td><td>{row['store']}</td></tr>
        <tr><td>Seller country</td><td>China</td></tr>
        <tr><td>New-shopper deal</td><td>No</td></tr>
        <tr><td>Data collected</td><td>12 Dec 2026</td></tr></table>
        <h2>All options and prices</h2><table><tr><th>Option</th><th>Price</th>
        <th>List price</th><th>Stock</th><th>Available</th></tr>
        <tr><td>Model: AX-35A-C / Ships From: China</td><td>$2.00</td><td></td><td>5</td><td>Yes</td></tr>
        <tr><td>Model: AX-35A-B / Ships From: US</td><td>$3.00</td><td></td><td>5</td><td>Yes</td></tr>
        <tr><td>Model: AX-35A-B / Ships From: China</td><td>$19.00</td><td></td><td>5</td><td>Yes</td></tr>
        </table>"""
        with patch.object(options,"search_catalog",return_value=[url]), \
             patch.object(options,"read_item",return_value=html), \
             patch.object(options,"now",return_value="2026-12-12T12:00:00+00:00"):
            matched, = self.search([row],term="Acme AX-35A-B")["options"]
            self.assertEqual((matched["sellerCountry"],matched["shipsFrom"],matched["price"]),
                             ("China","China",19))
            self.assertTrue(matched["comparisonOnly"])
            self.assertEqual(matched["referenceUrl"],url)
            self.assertNotIn("checkout",matched)
            self.assertFalse(self.search([{**row,"store":"Another store"}],term="Acme AX-35A-B")["options"])

    def test_no_duplicate_promo_or_failed_search(self):
        with patch.object(options,"lookup",return_value=[]) as lookup:
            result = self.search([card(2,4)], previous=[card(1,1,newShopper=True,variant="Blue")])
            self.assertIn("sellerSearch",result)
            self.assertEqual(lookup.call_count,1)
            cancelled = Future()
            cancelled.cancel()
            ready = complete({"options":[]})
            self.assertFalse(refs._market_options("packing cubes",[],ready,self.deadline,True,cancelled))
            self.assertFalse(refs._market_options("packing cubes",[],ready,0,True,Future()))
            self.assertFalse(self.search([card(2,2)],previous=[card(2,2)]))
            self.assertFalse(self.search([]))
            self.assertEqual(lookup.call_count,1)
        self.direct.assert_not_called()

    def test_scheduled_search_has_no_market_task(self):
        with patch.object(refs,"_SELLERS") as pool, patch.object(refs,"_EXTRA"), patch.object(refs,"_READERS"):
            refs.start("packing cubes", self.deadline, True)
            self.assertEqual(pool.submit.call_count,1)
            self.assertEqual(pool.submit.call_args.args[1],"ChartBuy")
            market = complete({"items":[]})
            refs.start("packing cubes", self.deadline, False,market=market)
            self.assertIs(pool.submit.call_args.args[0],refs._market_options)
            self.assertIs(pool.submit.call_args.args[-1],market)

    def test_more_sellers_reuses_one_search_and_checks_every_qualified_item(self):
        stamp = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        rows = [card(i, i+1, checkedAt=stamp, sourceMethod="OneFindMe", comparisonOnly=True,
                     referralUrl="https://s.click.aliexpress.com/e/_example") for i in range(13)]
        rows[10]["title"]="Ice cube tray"
        rows[11]["store"]="Travel 4 Store"
        source = {"marketListings":rows[:5],"linkChecks":{rows[12]["url"]:{"linkStatus":"blocked"}}}
        with patch("ali_options_discovery.additional_tables",return_value={}) as tables, \
             patch("ali_seller_search.search_market") as market:
            batch=refs.more_sellers(source,"packing cubes",complete({"items":rows}),self.deadline)
        market.assert_not_called()
        self.direct.assert_not_called()
        self.assertEqual(batch["summary"],{"matchedListings":11,"matchedSellers":10,
            "extraListings":6,"extraSellers":5,"tablesRead":0,"matchedTables":0})
        self.assertEqual(batch["candidates"][0]["store"],"Travel 5 Store")
        for item in batch["candidates"]:
            self.assertTrue(item["comparisonOnly"])
            self.assertFalse({"tax","shipping","duty","total","referralUrl"} & item.keys())
        self.assertIn("referralUrl",rows[0])
        self.assertEqual(tables.call_args.kwargs["preferred"][0],rows[5]["listingId"])
        self.assertIn(rows[12]["listingId"],tables.call_args.kwargs["excluded"])

    def test_more_sellers_empty_on_success_offline_deadline_and_strict_search(self):
        market = complete({"items":[card(1,4)]})
        with patch("ali_options_discovery.additional_tables") as tables:
            for source in ({"supplierOnly":True},{"chinaSourcing":{"offers":[{"total":18.21}]}}):
                self.assertFalse(refs.more_sellers(source,"packing cubes",market,self.deadline)["candidates"])
            self.assertFalse(refs.more_sellers({},"packing cubes",market,0)["candidates"])
            self.assertFalse(refs.more_sellers({},"packing cubes",None,self.deadline)["candidates"])
            with patch.dict(os.environ,AISSISTLY_OFFLINE="true"):
                self.assertFalse(refs.more_sellers({},"packing cubes",market,self.deadline)["candidates"])
            tables.assert_not_called()
        failed=Future()
        failed.set_exception(TimeoutError())
        with patch("ali_options_discovery.additional_tables",side_effect=TimeoutError()):
            self.assertFalse(refs.more_sellers({},"packing cubes",failed,self.deadline)["candidates"])

    def test_family_declarations_extend_search_without_turning_ads_into_quotes(self):
        stamp=datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        def make(i, title, **fields):
            return {**card(i,4,title=title), "comparisonOnly":True,"sourceMethod":"OneFindMe",
                    "checkedAt":stamp,"referralUrl":"https://example.com","free_shipping":True, **fields}
        items=[make(1,"Acme AX-35A-B Smart Iron"),make(2,"Acme AX-35 Smart Iron"),
               make(3,"Acme AX-35A-C Smart Iron"),make(4,"Acme AX-35A Replacement Tips"),
               make(5,"Other AX-35A Smart Iron"),make(6,"Acme AX-35A Smart Iron"),
               make(7,"Acme AX-35 Smart Iron",checkedAt="2019-01-03T00:00:00Z"),
               make(8,"Acme AX-35A Smart Iron",store="Travel 2 Store")]
        chart=make(9,"Acme AX-35 Smart Iron",listingId="1005002345678901",
                   url="https://www.aliexpress.com/item/1005002345678901.html",
                   sourceMethod="ChartBuy",priceDate=stamp[:10])
        source={"linkChecks":{items[5]["url"]:{"linkStatus":"blocked"}},
                "_sellerSearch":[{"provider":"ChartBuy","leads":[chart]}]}
        with patch("ali_options_discovery.additional_tables",return_value={}):
            batch=refs.more_sellers(source,"Acme AX-35A-B",complete({"items":items}),self.deadline)
        self.assertEqual(batch["summary"]["matchedListings"],1)
        self.assertEqual(batch["summary"]["discoveryListings"],3)
        self.assertEqual(batch["summary"]["discoverySellers"],2)
        leads=[c for c in batch["candidates"] if c.get("discoveryOnly")]
        self.assertEqual([c["store"] for c in leads],["Travel 2 Store","Travel 9 Store","Travel 2 Store"])
        for c in leads:
            self.assertTrue(c["comparisonOnly"])
            self.assertFalse({"price","shipping","free_shipping","referralUrl","duty","total"} & c.keys())
        self.direct.assert_not_called()

    def test_discovery_excludes_duplicates_with_conflicting_identity_and_wrong_links(self):
        stamp=datetime.now(timezone.utc).replace(microsecond=0)
        one=card(1,4,title="Acme AX-35 Iron",comparisonOnly=True,sourceMethod="OneFindMe",
                 checkedAt=stamp.isoformat())
        self.assertFalse(refs._discovery_ids({},"Acme AX-35A-B",[one,dict(one,store="Different Shop")],
                                              set(),{},stamp))
        self.assertFalse(refs._discovery_ids({},"Acme AX-35A-B",[dict(one,url=one["url"]+"?other=x")],
                                              set(),{},stamp))
        self.assertFalse(refs._discovery_ids({},"Acme AX-35A-B",[one],set(),dict.fromkeys(range(20)),stamp))

    def test_non_model_price_reference_can_supply_item_identity_only(self):
        stamp=datetime.now(timezone.utc).replace(microsecond=0)
        reference=card(1,4,sourceMethod="ChartBuy",listingId="1005002345678901",
                       url="https://www.aliexpress.com/item/1005002345678901.html",
                       referenceUrl="https://www.chartbuy.com/products/travel-packing-cubes-1005002345678901-12000045678912345",
                       sku="12000045678912345",checkedAt=stamp.isoformat(),priceDate=stamp.date().isoformat())
        def find(**changes):
            return refs._discovery_ids({"priceReferences":[{**reference,**changes}]},"packing cubes",[],set(),{},stamp)
        found,=find()
        self.assertEqual(found["store"],reference["store"])
        self.assertFalse({"price","sku","shipping"} & found.keys())
        self.assertFalse(find(conflict={"price":3}))
        self.assertFalse(find(sku="12000045678912346"))

    def test_live_aliases_are_identity_only_and_restrict_preexisting_ad(self):
        stamp = "2026-12-16T12:00:00+00:00"
        offer=card(1,9.9,variant="Blue",sku="12000000000000001",sourceMethod="Omkar",
                   sellerCountry="CN",shipsFrom="China",shippingCountry="US",countryShipping=4.95,
                   newShopper=False,priceBasis="standard-sale",checkedAt=stamp,
                   expiresAt="2026-12-16T13:00:00+00:00",
                   globalUrl="https://www.aliexpress.com/item/1005002345678901.html")
        ad=card(1,1.25,sourceMethod="OneFindMe",comparisonOnly=True)
        source={"marketListings":[ad],"liveOptions":[offer,dict(offer,variant="Grey",sku="12000000000000002")]}
        with patch("ali_options_discovery.additional_tables",return_value={}), patch("sources.now",return_value=stamp):
            batch=refs.more_sellers(source,"packing cubes",complete({"items":[]}),self.deadline)
        self.assertEqual([r["url"] for r in batch["candidates"]],[offer["url"],offer["globalUrl"]])
        for identity in batch["candidates"]:
            self.assertEqual(identity["sourceMethod"],"Omkar")
            self.assertEqual(identity["skus"],["12000000000000001","12000000000000002"])
            self.assertTrue(identity["comparisonOnly"] and identity["discoveryOnly"])
            self.assertFalse({"price","countryShipping","shipping","title","tax","duty","total"} & identity.keys())
        self.assertEqual(batch["summary"]["discoveryListings"],1)
        self.direct.assert_not_called()

    def test_live_sku_discovery_rejects_wrong_market_selection_and_stale_or_blocked_alias(self):
        stamp=datetime.fromisoformat("2026-12-16T12:15:00+00:00")
        item=card(1,12,variant="AX-35A-B",title="Acme AX-35 Smart Iron",sourceMethod="Omkar",
                  sku="12000000000000001",sellerCountry="CN",shipsFrom="China",newShopper=False,
                  priceBasis="regular",checkedAt="2026-12-16T12:00:00+00:00",
                  expiresAt="2026-12-16T13:00:00+00:00",
                  globalUrl="https://www.aliexpress.com/item/1005002345678901.html")
        def ids(rows,blocked=()):
            return refs._live_delivery_ids({"liveOptions":rows},"Acme AX-35A-B",set(blocked),stamp)
        self.assertEqual(len(ids([item])),2)
        self.assertEqual(len(ids([dict(item,url=item["globalUrl"])])),1)
        self.assertFalse(ids([item,dict(item,store="Different Store")]))
        for which in (item["listingId"],"1005002345678901"):
            self.assertFalse(ids([item],[which]))
        for changes in (dict(shipsFrom="United States"),dict(shippingCountry="CA"),dict(originCountry="HK"),
                        dict(sellerCountry="HK"),dict(currency="CNY"),dict(variant="AX-35A-C"),
                        dict(sourceMethod="unknown"),dict(sku="123"),dict(conflict=True),dict(newShopper=True),
                        dict(url=item["url"]+"?sku_id=3434"),dict(globalUrl="https://example.com/none"),
                        dict(globalUrl=item["globalUrl"]+"?tracking=1"),dict(expiresAt=stamp.isoformat()),
                        dict(checkedAt="2026-12-16T12:30:00+00:00")):
            with self.subTest(changes=changes):
                self.assertFalse(ids([{**item,**changes}]))

    def test_scheduled_delivery_reuses_live_ids_only_and_skips_bad_or_completed_sources(self):
        stamp="2026-12-16T12:00:00+00:00"
        item=card(1,10,variant="Blue",sku="12000000000000001",sourceMethod="Omkar",
                  sellerCountry="CN",shipsFrom="China",newShopper=False,priceBasis="regular",
                  checkedAt=stamp,expiresAt="2026-12-16T13:00:00+00:00",
                  globalUrl="https://www.aliexpress.com/item/1005002345678901.html")
        source={"liveOptions":[item],"marketListings":[card(2,2,sourceMethod="OneFindMe",comparisonOnly=True)]}
        def check(**changes):
            return refs.more_sellers({**source,**changes},"packing cubes",None,self.deadline)
        with patch("sources.now",return_value=stamp),patch("ali_options_discovery.additional_tables") as tables:
            found=check()
            self.assertEqual([r["url"] for r in found["candidates"]],[item["url"],item["globalUrl"]])
            self.assertEqual(found["summary"]["discoverySellers"],1)
            self.assertFalse(found["options"])
            self.assertFalse(check(linkChecks={item["globalUrl"]:{"linkStatus":"blocked"}})["candidates"])
            self.assertFalse(check(liveOptions=[dict(item,expiresAt=stamp)])["candidates"])
            self.assertFalse(check(supplierOnly=True)["candidates"])
            self.assertFalse(check(chinaSourcing={"offers":[{"total":15}]})["candidates"])
            with patch.dict(os.environ,AISSISTLY_OFFLINE="1"):
                self.assertFalse(check()["candidates"])
            tables.assert_not_called()
        self.direct.assert_not_called()

    def test_unresolved_cheaper_exact_selections_only_after_first_delivery(self):
        stamp="2026-12-16T12:00:00+00:00"
        expiry="2026-12-16T13:00:00+00:00"
        def live(n,**overrides):
            item=card(n,10,variant="Blue",sku=f"120000000000000{n:02d}",sourceMethod="Omkar",
                      sellerCountry="CN",shipsFrom="China",newShopper=False,priceBasis="standard-sale",
                      shippingCountry="US",countryShipping=4.99,checkedAt=stamp,expiresAt=expiry,
                      globalUrl=f"https://www.aliexpress.com/item/10050023456789{n:02d}.html")
            return {**item,**overrides}
        one=live(1)
        quote={"url":one["globalUrl"]+"?sku_id="+one["sku"],"seller":one["store"],"sku":one["sku"],
               "variant":"SKU "+one["sku"],"price":10,"total":15,"shippingPostalCode":"97201","dutyIncluded":True,
               "quantity":1,"checkedAt":stamp,"expiresAt":expiry}
        scope={"postalCode":"97201","quantity":1,"offers":[quote]}
        def check(rows,market=None,**changes):
            source={"liveOptions":[one,*rows],"chinaSourcing":scope,**changes}
            batch=refs.more_sellers(source,"packing cubes",market,self.deadline)
            self.assertEqual(batch["options"],[])
            for c in batch["candidates"]:
                self.assertFalse({"price","shipping","countryShipping","postalCode","tax","duty"} & c.keys())
            return [r["url"] for r in batch["candidates"]]
        with patch("sources.now",return_value=stamp),patch("ali_options_discovery.additional_tables") as tables:
            self.assertEqual(check([live(2)],complete({"items":[card(3,2)]})),[live(2)["url"],live(2)["globalUrl"]])
            self.assertEqual(check([live(2,countryShipping=None)]),[live(2)["url"],live(2)["globalUrl"]])
            separate={**scope,"offers":[dict(quote,dutyIncluded=False,duty=1.25)]}
            self.assertEqual(check([live(2,price=18)],chinaSourcing=separate),
                             [live(2)["url"],live(2)["globalUrl"]])
            self.assertFalse(check([live(2)],chinaSourcing={**scope,"quantity":2}))
            self.assertFalse(check([live(2)],chinaSourcing={**scope,"postalCode":"97202"}))
            self.assertFalse(check([live(2)],linkChecks={live(2)["globalUrl"]:{"linkStatus":"dead"}}))
            # A US-wide hint of $5 or $50 says nothing about the actual
            # Portland service. The $10 item can still beat a $15 checkout.
            for freight in (5,50):
                self.assertEqual(check([live(2,countryShipping=freight)]),[live(2)["url"],live(2)["globalUrl"]])
            for change in (dict(price=15),dict(countryShipping=-1),dict(countryShipping=True),
                           dict(price=16),dict(price=0),dict(packQuantity=2),dict(variant="Green"),
                           dict(shippingPostalCode="10001"),dict(shippingCountry="CA"),dict(shipsFrom=None),
                           dict(newShopper=True),dict(inStock=False),dict(expiresAt=stamp)):
                with self.subTest(change=change):
                    self.assertFalse(check([live(2,**change)]))
            bounded=check([live(n,price=12-n) for n in range(2,11)])
            self.assertEqual(bounded,[live(n)[key] for n in range(10,1,-1) for key in ("url","globalUrl")])
            self.assertEqual(len(check([live(n) for n in range(2,19)])),24)
            group=[live(n,price=2,store="One shop") for n in range(2,7)]
            distinct=check([*group,*[live(n,price=9) for n in range(7,11)]])
            self.assertEqual(distinct,[live(n)[key] for n in (2,7,8,9,10,3,4,5,6) for key in ("url","globalUrl")])
            tables.assert_not_called()
        self.direct.assert_not_called()

    def test_extra_seller_uses_exact_selected_variant_and_keeps_shipping_as_a_banner(self):
        item=card(8,2,title="Acme AX-35 Smart Iron")
        number=item["listingId"]
        url=f"https://melovo.shop/tools/acme-ax-35-smart-iron-{number}/"
        stamp=datetime.now(timezone.utc).replace(microsecond=0)
        item.update(checkedAt=stamp.isoformat(),sourceMethod="OneFindMe",comparisonOnly=True)
        html=f"""<h1>{item['title']}</h1><h2>Product facts</h2><table>
        <tr><td>Product ID</td><td>{number}</td></tr>
        <tr><td>Seller</td><td>{item['store']}</td></tr>
        <tr><td>Seller country</td><td>China</td></tr>
        <tr><td>New-shopper deal</td><td>No</td></tr>
        <tr><td>Shipping cost</td><td>Free</td></tr>
        <tr><td>Data collected</td><td>{stamp.strftime('%d %b %Y')}</td></tr></table>
        <h2>All options and prices</h2><table><tr><th>Option</th><th>Price</th>
        <th>List price</th><th>Stock</th><th>Available</th></tr>
        <tr><td>Model: AX-35A-B / Ships From: US</td><td>$1.00</td><td></td><td>1</td><td>Yes</td></tr>
        <tr><td>Model: AX-35A-C / Ships From: China</td><td>$2.00</td><td></td><td>5</td><td>Yes</td></tr>
        <tr><td>Model: AX-35A-B / Ships From: China</td><td>$17.00</td><td></td><td>5</td><td>Yes</td></tr>
        </table>"""
        def run(row):
            return refs.more_sellers({},"Acme AX-35A-B",complete({"items":[row]}),self.deadline)
        with patch("ali_options_discovery.additional_tables",return_value={url:html}):
            result=run(item)
            variant,=result["options"]
            self.assertEqual((variant["shippingBanner"],variant["price"]),("Free",17))
            self.assertTrue(variant["comparisonOnly"])
            self.assertEqual(result["summary"]["matchedTables"],1)
            self.assertEqual(result["summary"]["extraSellers"],1)
            self.assertNotIn("shippingEstimate",result["candidates"][0])
            self.assertFalse(run({**item,"store":"Changed seller"})["options"])

from concurrent.futures import ThreadPoolExecutor
import os
import json
import time
import unittest
from unittest.mock import patch

import ali_chart_catalog as catalog
from test_ali_chart_catalog import CHECKED, HUB, ITEM, TITLE, listing


ANCHOR={"url":"https://www.aliexpress.us/item/3256801234567890.html",
        "globalUrl":"https://www.aliexpress.com/item/1005001234567890.html",
        "sku":"12000000000000001","title":TITLE,"variant":"Red US", "store":"Keyboard Store",
        "shipping":0,"price":2,"deliveredEstimate":2}
NEIGHBOR=ITEM[:-1]+"2"
SITEMAP="/sitemaps/en-products-1.xml"


def tracked(price="24.95", day="2026-04-16", label="Regular returning-member price", **details):
    terms = {"@type":"OfferShippingDetails",
             "shippingRate":{"@type":"MonetaryAmount","value":0,"currency":"USD"},
             "shippingDestination":{"@type":"DefinedRegion","addressCountry":"US"}, **details}
    visible = (f'<div>${price} Reference List Price : $99.00</div>'
               f'<div>{label}</div>'
               f'<div>Data updated : {day}</div>')
    return listing(itemCondition="https://schema.org/NewCondition",shippingDetails=terms)+visible


def loc(path):
    return f"<loc>{catalog.BASE}{path}</loc>"


class ExactChart(unittest.TestCase):
    def setUp(self):
        self.pages={catalog.ROBOTS:"User-agent: *\nAllow: /\nSitemap: "+catalog.BASE+catalog.INDEX,
                    catalog.INDEX:loc(SITEMAP),SITEMAP:loc(NEIGHBOR)+loc(ITEM),
                    catalog.DIRECTORY:loc(HUB),HUB:f'<a href="{ITEM}">{TITLE}</a>',
                    ITEM:listing(),NEIGHBOR:listing(price=1).replace(ANCHOR["sku"],NEIGHBOR.rsplit("-",1)[1])}
        def read(url,**kwargs):
            self.assertEqual(kwargs["redirects"],0)
            return url,self.pages[url.removeprefix(catalog.BASE)]
        self.enterContext(patch.dict(os.environ,AISSISTLY_OFFLINE="0"))
        for key,value in (("_CACHE",catalog.OrderedDict()),("_PENDING",{}),("_PAUSED_UNTIL",0)):
            self.enterContext(patch.object(catalog,key,value))
        self.enterContext(patch.object(catalog,"now",return_value=CHECKED))
        self.enterContext(patch.object(catalog,"pace"))
        self.read=self.enterContext(patch.object(catalog,"read_public",side_effect=read))

    def lookup(self,*anchors,refresh=False):
        return catalog.lookup_skus(list(anchors or [ANCHOR]),time.monotonic()+3,refresh)

    def test_same_listing_adjacent_sku_cannot_supply_price(self):
        self.pages[SITEMAP]=loc(NEIGHBOR)
        self.pages[HUB]=f'<a href="{NEIGHBOR}">{TITLE}</a>'
        self.assertFalse(self.lookup())
        self.assertNotIn(catalog.BASE+NEIGHBOR,[c.args[0] for c in self.read.call_args_list])

    def test_exact_tracked_returning_price_and_country_freight_only(self):
        self.pages[ITEM] = tracked(label='* Regular returning-member price (logged-out 1-time '
                                        '"Welcome Deal", SKU option, or live FX may show lower/different checkout prices).')
        row, = self.lookup()
        self.assertTrue(row["trackedRegular"] and row["comparisonOnly"])
        self.assertEqual((row["countryShipping"],row["shippingCountry"]),(0,"US"))
        self.assertEqual((row["trackedAt"],row["trackedUntil"]),("2026-04-16T03:22:01.340Z","2026-05-16"))
        self.assertFalse({"priceBasis","shipping","shippingEstimate","shippingPostalCode","total","duty",
                          "tax","deliveredEstimate","_tracked"} & row.keys())
        self.pages[HUB]=f'<a href="{ITEM}">{TITLE}</a>'
        generic, = catalog.search_catalog("mechanical keyboard",time.monotonic()+4)
        self.assertFalse({"_tracked","trackedRegular","countryShipping"} & generic.keys())

    def test_country_shipping_requires_us_only_without_extra_conditions(self):
        for changes in ({"shippingDestination":{"@type":"DefinedRegion","addressCountry":"CA"}},
                        {"shippingDestination":{"@type":"DefinedRegion","addressCountry":"US","postalCode":"97201"}},
                        {"shippingRate":{"@type":"MonetaryAmount","value":0,"currency":"EUR"}},
                        {"shippingRate":{"@type":"MonetaryAmount","value":True,"currency":"USD"}},
                        {"doesNotShip":True},{"eligibleTransactionVolume":100}):
            self.pages[ITEM] = tracked(**changes)
            row, = self.lookup(refresh=True)
            self.assertTrue(row["trackedRegular"])
            self.assertNotIn("countryShipping",row)

    def test_coupon_schedule_is_optional_and_cannot_change_regular_sku_price(self):
        promo=dict(code="SAVE3",countries="US",minSpendUsd="20.00",discountUsd="3.00",
                   startsAt="$D2026-04-25T05:00:00Z",expiresAt="$D2026-04-27T05:00:00Z",isActive=True)
        def page(extra=None,**changes):
            record=dict(marketplace="aliexpress",productId="1005001234567890",skuId=ANCHOR["sku"],
                        isOutOfStock=False,currentPriceUsd=24.95,bestPromo={**promo,**changes})
            record.update(extra or {})
            script=json.dumps([1,"42:"+json.dumps(["$","$L39",None,record])+"\n"],separators=(",",":"))
            return tracked()+'<div>Final Est. Price: $21.95 ( with code SAVE3 )</div><script>self.__next_f.push('+script+')</script>'
        self.pages[ITEM]=page()
        row,=self.lookup()
        self.assertEqual(row["price"],24.95)
        self.assertEqual(row["couponScenario"]["itemPrice"],21.95)
        self.assertEqual(row["couponScenario"]["startsAt"],"2026-04-25T05:00:00+00:00")
        self.assertNotIn("total",row)
        for bad in (page({"skuId":"12000000000000002"}),page({"currentPriceUsd":24.99}),
                    page({"storeCoupon":{"discountUsd":"1.00"}}),page(isActive=False),page(code="OTHER"),
                    page(countries="CA"),page(discountUsd="2.00"),page(minSpendUsd="25.00"),
                    page(startsAt="yesterday"),page(expiresAt="$D2026-04-20T04:00:00Z"),
                    page(startsAt="$D2026-04-29T00:00:00Z"),page()+page()):
            self.pages[ITEM]=bad
            rows=self.lookup(refresh=True)
            self.assertFalse(any(r.get("couponScenario") for r in rows))
            self.assertTrue(all(r["price"]==24.95 for r in rows))

    def test_expanded_navigation_and_independent_seller_badge(self):
        nav='<div>$1.00</div><div>Navigation · Tariff Calculator</div>'+''.join(
            f'<div>Product categories navigation {i}</div>' for i in range(18))
        seller='<div>Keyboard Store · A-Tier High-Volume Verified</div>'
        markup=tracked().split('<script',1)[1]
        offer=nav+seller+'<script'+markup
        self.pages[ITEM]=offer
        row,=self.lookup()
        self.assertEqual((row["store"],row["price"],row["countryShipping"]),("Keyboard Store",24.95,0))
        self.assertTrue(row["trackedRegular"])
        for page in (offer.replace(seller,seller+seller.replace('Keyboard','Other')),
                     offer.replace(seller,'<div>Related Products</div>'+seller),
                     offer+f'<link rel="canonical" href="{catalog.BASE}{NEIGHBOR}">'):
            self.pages[ITEM]=page
            self.assertFalse(self.lookup(refresh=True))
        self.pages[ITEM]=offer.replace('Regular returning-member price','Welcome Deal') + '<div>View Deal on AliExpress</div>' + tracked().split('</script>')[1]
        self.assertFalse(self.lookup(refresh=True)[0].get('trackedRegular'))

    def test_temporary_rate_limit_cannot_redate_a_tracked_price(self):
        self.pages[ITEM]=tracked()
        first,=self.lookup()
        expiry,_,stamp=catalog._CACHE[ITEM]
        self.read.side_effect=catalog.SourceHTTPError(429,"300")
        held,=self.lookup(refresh=True)
        self.assertEqual(held,{**first,"recheckDeferred":True})
        self.assertEqual(catalog._CACHE[ITEM][0],expiry)
        self.read.reset_mock()
        self.assertEqual(self.lookup(refresh=True),[held])
        catalog._CACHE[ITEM]=(time.monotonic()-1,catalog._CACHE[ITEM][1],stamp)
        self.assertFalse(self.lookup(refresh=True))
        self.read.assert_not_called()

    def test_missing_or_conflicting_price_evidence_remains_unclassified(self):
        for page in (tracked(label="Welcome price"), tracked(price="14.95"), tracked(day="2026-04-13"),
                     tracked(label="Regular returning-member price (with coupon)"),
                     tracked().replace('"sku":','"other":')):
            self.pages[ITEM]=page
            row,=self.lookup(refresh=True)
            self.assertFalse({"trackedRegular","countryShipping"} & row.keys())

    def test_exact_id_dedupe_refresh_and_no_checkout_fields(self):
        row,=self.lookup(ANCHOR,dict(ANCHOR))
        self.assertEqual(row["price"],24.95)
        for key in ("sku","variant","url","globalUrl","store","title"):
            self.assertEqual(row[key],ANCHOR[key])
        self.assertTrue(row["comparisonOnly"])
        self.assertFalse({"shipping","deliveredEstimate","tax","duty"} & row.keys())
        self.assertEqual(row["referenceUrl"],catalog.BASE+ITEM)
        self.pages[ITEM]=listing(price=19)
        self.assertEqual(self.lookup(refresh=True)[0]["price"],19)
        self.assertEqual(self.read.call_count,5)

    def test_absent_or_invalid_ids_offline_and_timeouts_do_not_read(self):
        for change in ({"sku":0},{"sku":"abc"},{"sku":"123"},{"url":None},
                       {"globalUrl":"https://www.aliexpress.com/item/1005001234567890.html?x=1"},
                       {"globalUrl":""},{"url":"https://wrong.test/item/3256812345678901.html"}):
            self.assertFalse(self.lookup(dict(ANCHOR,**change)))
        self.assertFalse(self.lookup(ANCHOR,dict(ANCHOR,variant="Other")))
        self.assertFalse(catalog.lookup_skus([ANCHOR],time.monotonic()-1))
        with patch.dict(os.environ,AISSISTLY_OFFLINE="1"):
            self.assertFalse(self.lookup())
        self.read.assert_not_called()

    def test_public_directory_only_and_brand_identity(self):
        self.pages[catalog.ROBOTS]="User-agent: *\nAllow: /"
        self.assertEqual(len(self.lookup()),1)
        self.assertFalse(self.lookup(dict(ANCHOR,title="Quiet Mechanical Keyboard Replacement Keycaps")))
        self.assertFalse(self.lookup(dict(ANCHOR,store="Another Store")))
        self.assertFalse(self.lookup(dict(ANCHOR,globalUrl=ANCHOR["globalUrl"].replace("7890","7891"))))
        self.pages[ITEM]=listing(sku=NEIGHBOR.rsplit("-",1)[1])
        self.assertFalse(self.lookup(refresh=True))
        self.pages[ITEM]=listing(validFrom="2024-01-01")
        self.assertFalse(self.lookup(refresh=True))

    def test_robots_denied_no_product_page(self):
        self.pages[catalog.ROBOTS]+="\nDisallow: /products/"
        self.assertFalse(self.lookup())
        self.assertEqual(self.read.call_count,1)

    def test_shared_catalog_load_across_users(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            result=list(pool.map(lambda _:self.lookup(),range(3)))
        self.assertEqual([r[0]["price"] for r in result],[24.95]*3)
        self.assertEqual(self.read.call_count,4)

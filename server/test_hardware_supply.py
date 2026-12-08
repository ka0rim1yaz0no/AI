import copy
import unittest
from unittest.mock import patch

import hardware_supply as hs
from sources import SourceHTTPError
from test_site_crawl import Publisher, html


class HardwareSupply(unittest.TestCase):
    name="OXO Good Grips Swivel Peeler"
    stamp="2026-12-08T12:00:00+00:00"
    origin='<div id="desc4-tab">Origin</div><div id="desc4" aria-labelledby="desc4-tab">China</div>'

    def setUp(self):
        title="OXO Good Grips Swivel Vegetable Peeler 20081 Swivel Peeler"
        self.offer={"type":"Offer","price":"13.99","currency":"USD","availability":"InStock","seller":"Hardware Supply",
                    "priceValidUntil":"12/8/2026","fields":[{"field":"price","value":"13.99","recordLocator":"Offer.price"},
                                                            {"field":"priceValidUntil","value":"12/8/2026"}]}
        self.item={"url":hs.LISTING,"canonicalUrl":hs.LISTING,"name":title,"sku":"DB619771","manufacturer":"OXO International",
                   "fields":[{"field":"mpn","value":"20081"}],"description":"Pkg Qty: 1 Package Type: Card","offers":[self.offer]}
        self.page={"headings":[title],"passages":[hs.SPEC,"In Stock Quantity: 64"],"checkedAt":self.stamp,"products":[self.item]}
        self.policy={"checkedAt":self.stamp,"passages":["Q) Do you ship Internationally ?",
                     "A) No - We only ship to the lower 48 Continental United States.",
                     "Q) Do you have a minimum order size ?",
                     "A) Yes, the minimum order size is $15 of product price. (this excludes the shipping amount)."]}
        def opened(url,on_page=None):
            if url==hs.LISTING:
                on_page(url,self.origin)
                return self.page
            if isinstance(self.policy,Exception):
                raise self.policy
            self.assertEqual(url,hs.FAQ)
            return self.policy
        self.enterContext(patch.object(hs,"read",side_effect=opened))

    def test_both_markets_keep_exact_offer_and_lower_48_minimum(self):
        for route,role in (("CN_US","merchant-retail-ask"),("US_CN","us-source-retail-ask")):
            rows,checks=hs.observations(self.name,route)
            by_role={r["priceRole"]:r for r in rows}
            self.assertEqual(by_role["merchant-declared-origin"]["value"],"China")
            self.assertEqual(by_role["merchant-product-identity"]["value"],"719812200811")
            self.assertEqual(by_role["merchant-order-minimum"]["recordUrl"],hs.FAQ)
            ask=by_role[role]
            self.assertEqual((ask["amount"],ask["minimumMerchandiseSubtotal"],ask["country"],ask["expiresAt"]),("13.99","15","US","2026-12-08"))
            self.assertFalse(ask["standalonePurchase"] or ask["useForCost"])
            self.assertEqual(ask["marketRecordUrl"],hs.FAQ)
            self.assertEqual(checks[0]["status"],"confirmed")
            self.assertFalse(any("sold" in r["priceRole"] or "shipping" in r["priceRole"] for r in rows))

    def test_incomplete_or_expired_offers_retain_other_independent_facts(self):
        initial=copy.deepcopy(self.offer)
        for change in ({"priceValidUntil":"12/7/2026"},{"price":"12.99"},{"currency":"CAD"},{"seller":"Another seller"},
                       {"availability":"OutOfStock"},{"type":"AggregateOffer"},{"eligibleQuantity":5}):
            with self.subTest(change=change):
                self.item["offers"]=[{**initial,**change}]
                rows,_=hs.observations(self.name,"US_CN")
                self.assertEqual({r["priceRole"] for r in rows},{"merchant-product-identity","merchant-declared-origin"})
        self.item["offers"]=[initial]
        self.policy=SourceHTTPError(403)
        rows,checks=hs.observations(self.name,"US_CN")
        self.assertEqual(len(rows),2)
        self.assertEqual((checks[0]["status"],checks[0]["httpStatus"]),("blocked",403))

    def test_rejects_other_types_models_and_non_product_panels(self):
        for other in ("OXO Good Grips Pro Swivel Peeler","OXO 20081BK","OXO Good Grips Swivel Peeler 3-pack","OXO Y Peeler"):
            self.assertFalse(hs.eligible(other))
        self.item["fields"][0]["value"]="20081BK"
        self.assertEqual(hs.observations(self.name,"CN_US"),([],[]))
        self.assertFalse(hs.declared_origin(self.origin.replace(">Origin<",">Ships from<")))
        self.assertFalse(hs.declared_origin(self.origin+self.origin))


class ReadPublisherPolicy(unittest.TestCase):
    def test_inspection_obeys_robots_and_noindex(self):
        from site_crawl import scan_site
        url=hs.LISTING
        for robots,body in (("User-agent: *\nDisallow: /",html("Item")),
                            ("User-agent: *\nAllow: /",html("Item",'<meta name="robots" content="noindex">'))):
            with patch("site_crawl.pace"), patch("site_crawl.read_public",side_effect=Publisher({hs.ORIGIN+"/robots.txt":robots,url:body})):
                calls=[]
                scan_site(url,max_pages=1,on_page=lambda *args:calls.append(args))
                self.assertFalse(calls)

"""Offline checks for seller-published Alibaba delivery to the selected ZIP."""
import os
import time
import unittest
from collections import OrderedDict
from datetime import timedelta
from unittest.mock import patch

import alibaba_delivery as delivery
from manufacturer_public import _page_offers
from site_products import boundary
from sources import now
from test_manufacturer_public import MAKER, NAME, PAGE, PRODUCT, markup
from tradelane_shipping import TAX


ID = "1601234567890"
LINK = f"https://www.alibaba.com/product-detail/Ceramic-mugs_{ID}.html"
ZIP = "97201"


class PublishedAlibabaDelivery(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(delivery, "_PAGES", OrderedDict()))
        self.enterContext(patch.object(delivery, "_LOOKUPS", OrderedDict()))
        self.enterContext(patch.dict(os.environ, AISSISTLY_OFFLINE="1", AISSISTLY_SEARXNG_URL="example"))
        self.maker = {**MAKER, "address":{"@type":"PostalAddress", "addressCountry":"CN"}}
        self.product = {**PRODUCT, "name":"Ceramic mugs", "sku":"777"}
        self.offer = self.product["offers"] = {
            **PRODUCT["offers"], "sku":"777", "name":"Black", "url":LINK,
            "eligibleQuantity":{"value":1, "unitCode":"H87"}}
        self.route = self.offer["shippingDetails"] = {
            "@type":"OfferShippingDetails", "name":"Air parcel", "orderQuantity":1,
            "shippingOrigin":{"addressCountry":"CN"},
            "shippingDestination":{"addressCountry":"US", "postalCode":ZIP},
            "shippingRate":{"currency":"USD", "value":"3.15"}, "shippingTerms":"DDP",
            "description":"All import duties, taxes and customs clearance fees are included.",
            "purchaseTax":{"currency":"USD", "value":"0"}}
        stamp = now()
        self.row = dict(url=LINK, title="Ceramic mugs", scope="tier", listingId=ID, sku="777",
                        variant="Black", currency="USD", unit="piece", seller="Lumen Ceramics",
                        checkedAt=stamp, expiresAt=(boundary(stamp)+timedelta(minutes=30)).isoformat(),
                        available=True, quantity=1, moq=1, unitPrice=1.85, goodsTotal=1.85, shipsFrom="CN",
                        postalCode=ZIP, countryFreight=6.7, estimatedTotal=8.55)

    def publish(self, stamp=None):
        _page_offers(NAME, PAGE, markup(self.product, self.maker), stamp or now())

    def check(self, *rows, term=NAME, deadline=None):
        result = {"offers":list(rows or (self.row,)), "postalCode":ZIP, "quantity":1}
        delivery.attach_published({"alibaba":result}, term, ZIP, 1, deadline or time.monotonic()+2)
        return result

    def catalog(self,term=NAME,postal=ZIP,quantity=1,automatic=False):
        result={"links":[{"url":LINK,"listingId":ID,"kind":"listing","title":"Ceramic mugs"}]}
        delivery.attach_catalog({"alibaba":result},term,postal,quantity,time.monotonic()+2,automatic=automatic)
        return result

    def test_public_catalog_discovers_listing_and_sku_without_api(self):
        os.environ["AISSISTLY_OFFLINE"]="0"
        with patch.object(delivery,"indexed_factory_pages",return_value=[{"url":PAGE}]) as search,\
             patch.object(delivery,"read_factory_page",side_effect=lambda *_:self.publish()),\
             patch("alibaba_prices._read") as api:
            self.assertNotIn("offers",self.catalog(automatic=True))
            search.assert_not_called()
            result=self.catalog()
            api.assert_not_called()
            self.assertEqual(result["provider"],"Manufacturer catalog")
            row,=result["offers"]
            self.assertEqual((row["url"],row["sku"],row["referenceUrl"]),(LINK,"777",PAGE))
            self.assertEqual((row["unitPrice"],row["moq"],row["shipping"],row["total"]),(1.85,1,3.15,5))
            self.assertTrue(row["dutyIncluded"])
            self.assertFalse(row["checkoutVerified"])
            self.assertEqual(row["priceEvidence"]["url"],PAGE)
            self.assertIn("eligibleQuantity",row["moqEvidence"]["locator"])
            self.assertNotIn("total",self.catalog(postal="90210")["offers"][0])
            self.assertNotIn("offers",self.catalog(term="packing cubes"))
            self.assertNotIn("offers",self.catalog(term="white ceramic mugs"))

    def test_public_catalog_requires_stock_moq_and_current_unambiguous_offer(self):
        self.assertNotIn("offers",self.catalog())
        self.publish((boundary(now())-timedelta(minutes=31)).isoformat())
        self.assertNotIn("offers",self.catalog())
        for changes in (dict(availability="OutOfStock"),dict(couponCode="ABC"),dict(sku="123"),
                        dict(eligibleQuantity={"minValue":2,"unitCode":"H87"})):
            self.product["offers"]={**self.offer,**changes}
            self.publish()
            self.assertNotIn("offers",self.catalog())
        self.product["offers"]=[self.offer,dict(self.offer,price="0.30")]
        self.publish()
        self.assertNotIn("offers",self.catalog())

    def test_public_catalog_higher_minimum_keeps_price_without_inventing_route(self):
        del self.offer["shippingDetails"]
        self.offer.update(minOrderQuantity=12,eligibleQuantity={"minValue":12,"maxValue":24,"unitCode":"H87"})
        self.publish()
        row,=self.catalog()["offers"]
        self.assertEqual((row["moq"],row["quantity"],row["goodsTotal"],row["scope"]),(12,12,22.2,"reference"))
        self.assertIn("minOrderQuantity",row["moqEvidence"]["locator"])
        self.assertIsNone(row["shipsFrom"])
        self.assertNotIn("total",row)
        self.assertNotIn("offers",self.catalog(quantity=25))

    def test_public_catalog_exact_kit_and_plug_must_match_selected_variant(self):
        term="FNIRSI HS-02A-B US plug"
        self.product["name"]=term+" soldering iron"
        self.offer["url"]=LINK.replace("Ceramic-mugs","FNIRSI-HS-02A-B")
        for label in ("HS-02A-B / US plug","HS-02A-C / US plug","HS-02A-B / EU plug","HS-02A-B"):
            self.offer["name"]=label
            _page_offers(term,PAGE,markup(self.product,self.maker),now())
            result=self.catalog(term=term)
            self.assertEqual(bool(result.get("offers")),label=="HS-02A-B / US plug")

    def test_public_ddp_is_evidenced_once_and_is_not_checkout(self):
        self.publish()
        expensive = {**self.row, "seller":"Another seller", "scope":"delivered", "total":7}
        result = self.check(expensive, self.row)
        self.assertEqual(result["offers"][0]["seller"], "Lumen Ceramics")
        self.assertEqual(result["deliveredSellers"], 2)
        self.assertEqual(result["publishedChecks"]["deliveryQuotes"], 1)
        self.assertEqual(self.row["scope"], "delivered")
        self.assertEqual((self.row["shipping"], self.row["tax"], self.row["total"]), (3.15, 0, 5))
        self.assertTrue(self.row["dutyIncluded"])
        self.assertFalse(self.row["checkoutVerified"])
        self.assertEqual([r["url"] for r in self.row["deliveryEvidence"]], [PAGE]*3)
        self.assertNotIn("estimatedTotal", self.row)
        self.assertNotIn("countryFreight", self.row)

    def test_different_item_or_personalized_offer_cannot_supply_a_charge(self):
        self.publish()
        for change in (dict(sku="888"), dict(variant="White"), dict(seller="Another seller"),
                       dict(unit="set"), dict(quantity=2), dict(postalCode="90210"), dict(unitPrice=1.75),
                       dict(goodsTotal=2), dict(listingId="9999999"), dict(packQuantity=2),
                       dict(shipsFrom="US"), dict(available=False), dict(matchIssue="option"), dict(expiresAt=now())):
            with self.subTest(change=change):
                row = {**self.row, **change}
                self.check(row)
                self.assertNotIn("total", row)
        for change in (dict(url=LINK+"?sku_id=555"), dict(couponCode="SALE"), dict(seller="Unknown"),
                       dict(minOrderQuantity=2), dict(availability="OutOfStock"), dict(name="White"),
                       dict(importChargesIncluded=False), dict(shippingTerms="DAP"), dict(purchaseTax=3)):
            with self.subTest(change=change):
                delivery._PAGES.clear()
                self.product["offers"] = {**self.offer, **change}
                self.publish()
                self.check()
                self.assertNotIn("total", self.row)

    def test_route_missing_tax_duty_or_destination_conflict_never_fills_total(self):
        for change in (dict(shippingDestination={"addressCountry":"US","postalCode":"90210"}),
                       dict(shippingOrigin={"addressCountry":"DE"}), dict(orderQuantity=2), dict(handlingFee=2),
                       dict(purchaseTax=None), dict(shippingTerms="DAP"), dict(description="Buyer pays on delivery."),
                       dict(description=self.route["description"]+" Extra fees apply."),
                       dict(shippingRate={"currency":"USD","value":"5","handlingSurcharge":2}),
                       dict(shippingRate={"currency":"CAD","value":"5"})):
            with self.subTest(change=change):
                self.offer["shippingDetails"] = {**self.route, **change}
                self.publish()
                self.check()
                self.assertNotIn("total", self.row)
        alternate = {**self.route,"shippingRate":{"currency":"USD","value":"1.25"}}
        self.offer["shippingDetails"] = [self.route, alternate]
        self.publish()
        self.check()
        self.assertNotIn("total", self.row)
        alternate["name"] = "Surface parcel"
        self.publish()
        self.check()
        self.assertEqual(self.row["total"], 3.10)

    def test_tax_absent_only_current_verified_oregon_can_fill_it(self):
        del self.route["purchaseTax"]
        self.publish()
        self.check()
        self.assertNotIn("total", self.row)
        self.row.update(tax=0, taxUrl=TAX, taxCheckedAt=(boundary(now())-timedelta(hours=2)).isoformat())
        self.check()
        self.assertNotIn("total", self.row)
        self.row["taxCheckedAt"] = now()
        self.check()
        self.assertEqual(self.row["total"], 5)
        self.assertEqual(self.row["deliveryEvidence"][2]["url"], TAX)

    def test_online_lookup_only_searches_public_ids_once_and_respects_budget(self):
        os.environ["AISSISTLY_OFFLINE"] = "0"
        with patch.object(delivery, "indexed_factory_pages", return_value=[{"url":PAGE}]) as search, \
             patch.object(delivery, "read_factory_page", side_effect=lambda *_:self.publish()) as read:
            self.check(term="contact someone@example.com")
            self.check(deadline=time.monotonic()-.01)
            search.assert_not_called()
            result = self.check()
            self.assertEqual(result["publishedChecks"]["itemIdsSearched"], 1)
            self.assertEqual(result["publishedChecks"]["pagesAttempted"], 1)
            self.assertEqual(self.row["total"], 5)
            self.assertTrue(search.call_args.kwargs["identity_only"])
            query = search.call_args.kwargs["catalog_terms"]
            self.assertIn(ID, query)
            for private in (NAME, ZIP, self.row["seller"]):
                self.assertNotIn(private, query)
            self.check({**self.row, "scope":"tier", "sku":"888"})
            search.assert_called_once()
            read.assert_called_once()

    def test_hidden_listing_ids_are_checked_in_bounded_independent_batches(self):
        os.environ["AISSISTLY_OFFLINE"]="0"
        ids=[str(1605000000000+i) for i in range(17)]+[ID]
        catalog={"links":[],"listingIds":[*ids,ID,"private text","999999999999"]}
        def search(*args,**kw):
            query=kw["catalog_terms"]
            if ids[0] in query:
                return None
            return [{"url":PAGE}] if ID in query else []
        with patch.object(delivery,"indexed_factory_pages",side_effect=search) as index,\
             patch.object(delivery,"read_factory_page",side_effect=lambda *_:self.publish()) as read:
            delivery.attach_catalog({"alibaba":catalog},NAME,ZIP,1,time.monotonic()+2)
        self.assertEqual(index.call_count,3)
        read.assert_called_once()
        sent=" ".join(c.kwargs["catalog_terms"] for c in index.call_args_list)
        for ident in ids:
            self.assertEqual(sent.count(ident),1)
        for private in ("private text","999999999999",NAME,ZIP):
            self.assertNotIn(private,sent)
        stats=catalog["publishedChecks"]
        self.assertEqual((stats["itemIdsSearched"],stats["batchesCompleted"]),(18,2))
        self.assertTrue(stats["interrupted"])
        self.assertEqual(catalog["offers"][0]["total"],5)

    def test_expired_pages_and_non_china_makers_never_count(self):
        self.publish((boundary(now())-timedelta(minutes=31)).isoformat())
        self.check()
        self.assertNotIn("total", self.row)
        self.maker["address"]["addressCountry"] = "US"
        self.publish()
        self.check()
        self.assertNotIn("total", self.row)

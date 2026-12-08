import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

import beelle_offers as beelle
from sources import SourceHTTPError


STAMP = "2026-12-08T12:00:00+00:00"
ROBOTS = "User-agent: *\nAllow: /\nDisallow: /cart/\nDisallow: /checkout/"
SHIPPING = """<title>Shipping Policy</title><main><p>Last updated: 28 October 2026</p>
<p>We ship worldwide from Guangzhou, China. If your country is not available at checkout, contact us.</p>
<p>Shipping is calculated by destination, weight, and volumetric size. The cost is shown at checkout.</p>
<p>Orders are shipped DDU (delivered duty unpaid) by default. Any import duties, VAT, or handling fees charged
by your country are the buyer’s responsibility.</p></main>"""
TERMS = """<title>Terms of Service</title><main><p>All prices are listed in US Dollars (USD) and are exclusive of any
import duties, taxes, or customs charges levied by your country. Those charges are the buyer’s responsibility.</p></main>"""


def listing(model="B-171", price="26", sku="B-171-WHT", colour="White", currency="USD", physical=None):
    titles = {"B-171": "Canvas Braided Chain Tote Bag", "B-455": "Lightweight Travel Commuter Laptop Bag",
              "B-76": "Woven Bento Box Bag", "B-402": "PU Leather Original Soft Crossbody Phone Bag — Minimalist Mini Bag for Women"}
    url = beelle._url(model)
    data = {"@context": "https://schema.org", "@graph": [{"@type": "Product", "sku": sku, "offers": {
        "@type": "Offer", "seller": {"name": "BEELLE"}, "url": url, "price": price, "priceCurrency": currency,
        "itemCondition": "NewCondition", "availability": "http://schema.org/InStock",
        "priceSpecification": {"price": price, "priceCurrency": currency}}}]}
    details = physical or """<div><dt>Weight</dt><dd>340 g</dd></div>
    <div><dt>Dimensions</dt><dd>38 x 7 x 29 cm (L x W x H)</dd></div>
    <div><dt>Packaging</dt><dd>38 x 7 x 29 cm</dd></div>"""
    return f'''<title>Bag | BEELLE</title><script type="application/ld+json">{json.dumps(data)}</script>
    <main><h1>{titles[model]}</h1><p>In stock and ready to ship with worldwide delivery.</p>
    <span class="tp-price">${price}</span><span class="tp-price-note">per piece · shipping calculated per item at checkout</span>
    <div class="tp-stock">In stock — ready to ship</div><span class="tp-qty-hint">1 piece minimum</span>
    <button aria-pressed="true" class="tp-color active" data-name="{colour}">{colour}</button>
    <a data-product_sku="{sku}">Add to cart</a><dl class="tp-specs"><div><dt>SKU</dt><dd>{sku}</dd></div>{details}</dl>
    <p>Ships from our Guangzhou warehouse with tracking.</p></main>'''


class BeelleOffersTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"AISSISTLY_OFFLINE": "0"}))
        self.enterContext(patch.object(beelle, "_backoff_until", 0))
        self.enterContext(patch.object(beelle, "pace"))
        self.enterContext(patch.object(beelle, "_POLICY_CACHE", {}))
        self.enterContext(patch.object(beelle, "_PRODUCT_CACHE", {}))
        self.enterContext(patch.object(beelle, "_CATALOG_CACHE", {}))

    def sale(self, body, subject="B-171-WHT", variant=None, *, shipping=SHIPPING, terms=TERMS, order_text=""):
        with (patch.object(beelle, "_POLICY_CACHE", {}), patch.object(beelle, "_PRODUCT_CACHE", {}),
              patch.object(beelle, "read_public", side_effect=[("robots", ROBOTS), ("shipping", shipping),
                                                            ("terms", terms), ("item", body)])):
            return beelle.lookup_beelle_offer(subject, "CN_US", variant, as_of=STAMP, order_text=order_text)

    def test_exact_ask_separates_goods_from_freight_and_gross_weight(self):
        result = self.sale(listing())
        price, terms, minimum, packaging = result["rows"]
        self.assertEqual((price["sku"], price["colour"], price["amount"], price["currency"], price["quantity"]),
                         ("B-171-WHT", "White", "26.00", "USD", 1))
        self.assertEqual((price["shipsFromCountry"], price["destinationCountry"], price["observationDate"]),
                         ("CN", "US", "2026-12-08"))
        self.assertTrue(price["crossBorderOffer"] and price["purchaseVariantVerified"] and price["useForCost"])
        self.assertNotIn("manufacturingOrigin", price)
        self.assertEqual((terms["priceRole"], terms["effectiveDate"], terms["freightStatus"], terms["importChargesPaidBy"]),
                         ("merchant-dispatch-terms", "2026-10-28", "pending-verification", "buyer"))
        self.assertNotIn("amount", terms)
        self.assertEqual(minimum["minimumOrderQuantity"], 1)
        self.assertEqual((packaging["productWeightGrams"], packaging["packageDimensionsCm"]), (340, [38, 7, 29]))
        self.assertNotIn("packedWeightGrams", packaging)
        self.assertEqual([x["url"] for x in result["attempts"]],
                         [beelle.ROBOTS_URL, beelle.SHIPPING_URL, beelle.TERMS_URL, beelle._url("B-171")])

    def test_price_ambiguity_withholds_price_for_requested_variant(self):
        body = listing(model="B-455", price="18", sku="B-455-IVR", colour="Apricot")
        model = self.sale(body, subject="B-455")["rows"][0]
        self.assertEqual((model["offerBasis"], model["amount"]), ("listing-model", "18.00"))
        self.assertFalse(model["purchaseVariantVerified"] or model["useForCost"])
        self.assertNotIn("sku", model)
        for subject, variant in (("B-455 Apricot", None), ("B-455", "B-455-IVR"), ("B-455", "Pink")):
            self.assertEqual(self.sale(body, subject, variant)["rows"], [])

    def test_descriptive_color_mismatch_cannot_use_another_variant(self):
        self.assertEqual(self.sale(listing(), subject="BEELLE B-171 in Black")["rows"], [])
        self.assertEqual(self.sale(listing(), subject="B-171", variant="B171-WHT")["rows"][0]["sku"], "B-171-WHT")

    def test_changed_variant_from_followup_cannot_use_previous_model_entry(self):
        for edit in ("Check the black one instead", "Show me B-171-BLK", "What if I sell it in black for $50?",
                     "Color: black", "Switch to BEELLE B-76", "Check blue instead"):
            with self.subTest(edit=edit):
                self.assertFalse(self.sale(listing(), subject="B-171", order_text=edit)["rows"])
        same = self.sale(listing(), subject="B-171", order_text="Check the white one")
        borough = self.sale(listing(), subject="B-171", order_text="What if the order ships to White Plains, NY?")
        self.assertEqual([result["rows"][0]["sku"] for result in (same, borough)], ["B-171-WHT", "B-171-WHT"])

    def test_currency_prices_stock_and_policy_must_agree(self):
        for body in (listing(currency="CAD"), listing().replace("$26", "$25"),
                     listing().replace("1 piece minimum", "6 pieces minimum"),
                     listing().replace("In stock — ready to ship", "Sold out"),
                     listing().replace("data-product_sku=\"B-171-WHT\"", "data-product_sku=\"B-171-BLK\"")):
            self.assertEqual(self.sale(body)["rows"], [])
        self.assertEqual(self.sale(listing(), shipping=SHIPPING.replace("DDU", "DDP"))["rows"], [])
        self.assertEqual(self.sale(listing(), terms=TERMS.replace("USD", "CAD"))["rows"], [])
        refused = TERMS.replace("</main>", "<p>You may not use robots or automated means to access this site.</p></main>")
        self.assertIn("disallow automated access", self.sale(listing(), terms=refused)["reason"])

    def test_only_explicit_packed_gross_weight_is_published(self):
        product = self.sale(listing(physical="<dt>Weight</dt><dd>340 g</dd><dt>Gross Weight</dt><dd>0.5 kg</dd>"))
        packing = product["rows"][-1]
        self.assertEqual((packing["productWeightGrams"], packing["packedWeightGrams"]), (340, 500))
        inconsistent = self.sale(listing(physical="<dt>Weight</dt><dd>340 g</dd><dt>Gross Weight</dt><dd>50 g</dd>"))
        self.assertNotIn("packedWeightGrams", inconsistent["rows"][-1])

    def test_new_exact_sku_and_public_product_url_do_not_need_a_hardcoded_entry(self):
        subject = "BEELLE B-402-WHT"
        self.assertTrue(beelle.eligible_beelle_subject(subject, "CN_US"))
        self.assertFalse(beelle.eligible_beelle_subject("B-402-WHT", "CN_US"))
        body = listing("B-402", "4", "B-402-WHT", "White")
        for alias in (subject, beelle.ORIGIN + "/products/beelle-b-402/"):
            result = self.sale(body, subject=alias)
            self.assertEqual((result["rows"][0]["sku"], result["rows"][0]["amount"]), ("B-402-WHT", "4.00"))
        self.assertFalse(self.sale(body, subject="BEELLE B-403")["rows"])
        self.assertTrue(beelle.eligible_beelle_subject(beelle.ORIGIN + "/products/beelle-lx-20261208-ae-347/", "CN_US"))

    def test_conflicting_material_labels_are_cited_beside_the_live_price(self):
        page = listing("B-402", "4", "B-402-WHT", "White", physical="<dt>Material</dt><dd>PU leather</dd>")
        page = page.replace("PU Leather Original", "Oxford Fabric")
        row = self.sale(page, subject="BEELLE B-402-WHT")["rows"][0]
        self.assertIn("Oxford Fabric", row["materialConflict"]["conditions"])
        self.assertIn("PU leather", row["materialConflict"]["conditions"])
        self.assertIn("Confirm the outer material", row["conditions"])

    def test_native_collection_resolves_only_exact_branded_named_product(self):
        subject = "BEELLE PU Leather Original Soft Crossbody Phone Bag"
        title = "PU Leather Original Soft Crossbody Phone Bag — Minimalist Mini Bag for Women"
        page = (f'<title>Phone Bags</title><main><h1>Phone Bags</h1><a href="{beelle._url("B-402")}">{title}</a>'
                f'<a href="https://example.com/fake/">{title}</a></main>')
        body = listing("B-402", "4", "B-402-IVR", "Black")
        with patch.object(beelle, "read_public", side_effect=[("r", ROBOTS), ("s", SHIPPING), ("t", TERMS),
                                                              ("collection", page), ("product", body)]) as read:
            exact = beelle.lookup_beelle_offer(subject, "CN_US", as_of=STAMP)
            near = beelle.lookup_beelle_offer(subject + " with Metal Chain", "CN_US", as_of=STAMP)
        self.assertEqual(exact["rows"][0]["amount"], "4.00")
        self.assertFalse(exact["rows"][0]["purchaseVariantVerified"])
        self.assertTrue(exact["attempts"][-2]["url"].endswith("/products/?collection=phone-bags"))
        self.assertFalse(near["rows"])
        self.assertEqual(read.call_count, 5)

    def test_ambiguous_collection_or_unpurchasable_lx_listing_has_no_price(self):
        subject = "BEELLE Woven Bento Box Crossbody Bag"
        name = "Woven Bento Box Crossbody Bag"
        page = (f'<title>Crossbody Bags</title><main><a href="{beelle._url("B-402")}">{name}</a>'
                f'<a href="{beelle._url("B-403")}">{name}</a></main>')
        with patch.object(beelle, "read_public", side_effect=[("r", ROBOTS), ("s", SHIPPING), ("t", TERMS),
                                                              ("collection", page)]) as read:
            skipped = beelle.lookup_beelle_offer(subject, "CN_US", as_of=STAMP)
        self.assertFalse(skipped["rows"])
        self.assertEqual(read.call_count, 4)
        unavailable = '<title>Accessories Gift Set</title><main><h1>Accessories Gift Set</h1><p>Price on request</p></main>'
        link = beelle.ORIGIN + "/products/beelle-lx-20261208-ae-347/"
        self.assertFalse(self.sale(unavailable, subject=link)["rows"])

    def test_batch_shares_policy_reads_and_keeps_individual_results(self):
        middle = listing(model="B-76", price="19", sku="B-76-IVR", colour="Burgundy")
        first = listing(model="B-455", price="18", sku="B-455-IVR", colour="Apricot")
        with patch.object(beelle, "read_public", side_effect=[("robots", ROBOTS), ("shipping", SHIPPING), ("terms", TERMS),
                                                              ("first", first), ("middle", middle), ("last", listing())]) as read:
            result = beelle.lookup_beelle_shortlist(["B-455", "B-76", "B-171-WHT", "B-440"], "CN_US", as_of=STAMP)
        self.assertEqual([row["rows"][0]["amount"] for row in result.values()], ["18.00", "19.00", "26.00"])
        self.assertEqual([call.args[0] for call in read.call_args_list], [beelle.ROBOTS_URL, beelle.SHIPPING_URL, beelle.TERMS_URL,
                                                                        *map(beelle._url, ("B-455", "B-76", "B-171"))])

    def test_concurrent_requests_share_policy_and_coalesce_model_without_restamping(self):
        first_product = Event()
        release_read = Event()
        other_stamp = "2026-12-08T12:00:20+00:00"
        first_url = beelle._url("B-171")
        second_url = beelle._url("B-76")
        documents = {beelle.ROBOTS_URL: ROBOTS, beelle.SHIPPING_URL: SHIPPING, beelle.TERMS_URL: TERMS,
                     first_url: listing(), second_url: listing("B-76", "19", "B-76-IVR", "Burgundy")}

        def fetch(url, **_):
            if url == first_url:
                first_product.set()
                self.assertTrue(release_read.wait(5))
            return url, documents[url]

        with patch.object(beelle, "read_public", side_effect=fetch) as read, ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(beelle.lookup_beelle_offer, "B-171-WHT", "CN_US", as_of=STAMP)
            self.assertTrue(first_product.wait(3))
            second = pool.submit(beelle.lookup_beelle_offer, "B-171", "CN_US", as_of=other_stamp)
            third = pool.submit(beelle.lookup_beelle_offer, "B-76", "CN_US", as_of=other_stamp)
            self.assertFalse(second.done() or third.done())
            release_read.set()
            a, b, c = [task.result(timeout=5) for task in (first, second, third)]
        self.assertEqual([x["rows"][0]["checkedAt"] for x in (a, b, c)], [STAMP, STAMP, other_stamp])
        self.assertEqual(c["rows"][1]["checkedAt"], STAMP)
        self.assertEqual(b["attempts"][-1]["checkedAt"], STAMP)
        self.assertCountEqual([call.args[0] for call in read.call_args_list], documents.keys())

    def test_cached_records_expire_without_carrying_prices_across_dates(self):
        next_day = "2026-12-09T00:00:05+00:00"
        date_records = [beelle.ROBOTS_URL, beelle.SHIPPING_URL, beelle.TERMS_URL, beelle._url("B-171")]
        documents = [("r", ROBOTS), ("s", SHIPPING), ("t", TERMS), ("p", listing())]
        newer = [*documents[:-1], ("p", listing(price="28"))]
        with patch.object(beelle, "read_public", side_effect=[*documents, *newer]) as read:
            first = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=STAMP)
            second = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=next_day)
        self.assertEqual((first["rows"][0]["amount"], second["rows"][0]["amount"]), ("26.00", "28.00"))
        self.assertEqual(second["rows"][0]["checkedAt"], next_day)
        self.assertEqual([call.args[0] for call in read.call_args_list], date_records * 2)

    def test_explicit_refresh_reopens_public_terms_and_price_without_redating_cache(self):
        later = "2026-12-08T12:00:20+00:00"
        documents = [("r", ROBOTS), ("s", SHIPPING), ("t", TERMS), ("p", listing())]
        observed = [*documents[:-1], ("p", listing(price="28"))]
        with patch.object(beelle, "read_public", side_effect=[*documents, *observed]) as read:
            first = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=STAMP)
            cached = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=later)
            reread = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=later, refresh=True)
        self.assertEqual([result["rows"][0]["amount"] for result in (first, cached, reread)], ["26.00", "26.00", "28.00"])
        self.assertEqual([result["rows"][0]["checkedAt"] for result in (first, cached, reread)], [STAMP, STAMP, later])
        self.assertEqual(read.call_count, 8)

    def test_policy_blocks_and_http_backoff_stop_further_reads(self):
        def guarded_read(url, *, guard, **_):
            guard(url)
            return url, "User-agent: *\nDisallow: /shipping-policy/"

        with patch.object(beelle, "read_public", side_effect=guarded_read):
            denied = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=STAMP)
        self.assertIn("disallows", denied["reason"])
        for status in (403, 429):
            with patch.object(beelle, "_backoff_until", 0), patch.object(beelle, "read_public",
                    side_effect=SourceHTTPError(status, "900")) as read:
                limited = beelle.lookup_beelle_offer("B-171", "CN_US", as_of=STAMP)
                repeated = beelle.lookup_beelle_offer("B-455", "CN_US", as_of=STAMP)
            self.assertFalse(limited["rows"] or repeated["rows"])
            self.assertEqual(read.call_count, 1)

    def test_offline_unrelated_and_off_origin_urls_never_start_reads(self):
        self.assertTrue(beelle.eligible_beelle_subject(beelle._url("B-171"), "CN_US"))
        for subject in ("travel bag", "B-171 and B-455", beelle._url("B-171") + "?variant=3",
                        "https://shop.beelle.cn@example.com/products/beelle-b-171/", "https://example.com/b-171/"):
            self.assertFalse(beelle.eligible_beelle_subject(subject, "CN_US"))
        with patch.dict(os.environ, {"AISSISTLY_OFFLINE": "1"}), patch.object(beelle, "read_public") as read:
            self.assertIsNone(beelle.lookup_beelle_offer("B-171", "CN_US", as_of=STAMP))
            self.assertEqual(beelle.lookup_beelle_shortlist(["B-171"], "CN_US", as_of=STAMP), {})
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()

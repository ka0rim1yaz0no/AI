import unittest
from unittest.mock import patch

from evidence_prices import acceptable_model, discover_exact, merchant_search_identity, merchant_url, sales_search_identity
from sources import SourceHTTPError, discover


class MerchantDiscovery(unittest.TestCase):
    def test_search_provider_403_uses_an_independent_public_search(self):
        other="https://retailer.example/products/dewalt-dcd791"
        with patch.dict("os.environ",{"AISSISTLY_SEARXNG_URL":"http://127.0.0.1:8888"}), \
             patch("sources.local_json",side_effect=SourceHTTPError(403)) as preferred, \
             patch("sources.public",return_value=("https://html.duckduckgo.com/html/",f'<a class="result__a" href="{other}">item</a>')) as alternate:
            self.assertEqual(discover("DeWalt DCD791","en-US"),[other])
        preferred.assert_called_once()
        alternate.assert_called_once()
        self.assertIn("duckduckgo.com",alternate.call_args.args[0])

    def test_catalog_name_searches_carry_public_identity_only(self):
        self.assertEqual(merchant_search_identity("DeWalt DCD791"),'"DeWalt" "DCD791"')
        self.assertEqual(merchant_search_identity("Casio F91W"),'"Casio" "F91W"')
        self.assertEqual(merchant_search_identity("Breville Bambino Plus"),'"Breville Bambino Plus"')
        self.assertEqual(merchant_search_identity("Breville Bambino BES450 Alice Smith"),'"Breville" "BES450"')
        self.assertEqual(merchant_search_identity("Cotton tote bag"),'"Cotton tote bag"')
        for value in ("Breville BES450 my shipping address", "Alice Smith", "Sony WH-1000XM5 ABC99", "Private package 4313"):
            with self.subTest(name=value):
                self.assertFalse(merchant_search_identity(value))

    def test_search_navigates_to_public_products_and_preserves_variant(self):
        target="https://www.seattlecoffeegear.com/products/breville-the-bambino-plus-espresso-machine?variant=47157187576115"
        secondary="https://www.wholelattelove.com/products/breville-bambino-plus"
        def search(query, language):
            self.assertEqual(language,"en-US")
            self.assertIn('"Breville Bambino Plus"',query)
            if "site:www.seattlecoffeegear.com" in query:
                return [target+"&utm_campaign=remove", "https://www.seattlecoffeegear.com/collections/breville", target]
            return ["https://www.breville.com/en-us/product/bes500", secondary,
                    "https://www.ebay.com/itm/123456789012", "https://www.amazon.com/dp/AB01234567"]
        with patch("evidence_prices.discover",side_effect=search):
            self.assertEqual(discover_exact("Breville Bambino Plus"),[target,secondary])

    def test_known_first_party_item_id_needs_no_search_engine(self):
        with patch("evidence_prices.discover") as search:
            self.assertEqual(discover_exact("Adafruit 4313"),["https://www.adafruit.com/product/4313"])
            search.assert_not_called()

    def test_supplemental_search_excludes_the_primary_seller_and_marketplaces(self):
        target="https://www.robotshop.com/products/pololu-4975"
        with patch("evidence_prices.discover",return_value=[target,"https://pololu.com/product/4975",
                   "https://www.ebay.com/itm/123456789012"]) as search:
            self.assertEqual(discover_exact("Pololu 4975",excluded_hosts=("www.pololu.com",),sales=True),[target])
        self.assertEqual(search.call_args_list[0].args[0],"Pololu 4975")
        self.assertIn('"Pololu" "4975" US units sold -site:ebay.com -site:amazon.com -site:pololu.com',search.call_args_list[1].args[0])

    def test_general_discovery_needs_a_product_and_keeps_private_fields_local(self):
        for name in ("Alice Smith", "Private package 4313"):
            with self.subTest(name=name):
                self.assertFalse(sales_search_identity(name))
        for name in ("Leifheit CleanTenso", "Ruffwear Front Range Dog Harness", "Speedo Vanquisher 2.0"):
            self.assertEqual(sales_search_identity({"name":name,"kind":"user-named"}),f'"{name}"')
        for name in ("Quote 1234 for Leifheit", "Leifheit Alice@example.test", "Leifheit 415 555 0199", "My supplier address"):
            self.assertFalse(sales_search_identity({"name":name,"kind":"user-named"}))

    def test_discovery_preserves_a_sales_lead_from_an_unknown_brand_in_either_market(self):
        product={"name":"Ruffwear Front Range Dog Harness","kind":"user-named"}
        price="https://example.com/products/ruffwear-front-range-dog-harness"
        sale="https://example.net/pdp/9784"
        for route,lang,sales_term in (("CN_US","en-US","units sold"),("US_CN","zh-CN","销量")):
            with self.subTest(route=route),patch("evidence_prices.discover",side_effect=lambda q,_,**opts:[sale] if sales_term in q else [price]) as search:
                self.assertEqual(discover_exact(product,route,sales=True),[sale,price])
                self.assertEqual(search.call_count,2)
                self.assertTrue(all(call.args[1]==lang and "Ruffwear Front Range Dog Harness" in call.args[0]
                                    and call.kwargs["limit"]==8 for call in search.call_args_list))

    def test_search_route_and_merchant_access_guards(self):
        with patch("evidence_prices.discover",return_value=[]) as search:
            self.assertEqual(discover_exact("DeWalt DCD791","US_CN"),[])
        self.assertTrue(any("mainland China" in args.args[0] and args.args[1]=="zh-CN" for args in search.call_args_list))
        for url in ("https://thermos.com/products/x", "https://thermos.com./products/x", "https://www.breville.com/product/x",
                    "https://shop.pimoroni.com/products/x", "https://shop.kingarthurbaking.com/items/x",
                    "http://shop.example/products/model", "https://shop.example/products/model?email=someone",
                    "https://shop.example/support/product/x", "https://127.0.0.1/products/model"):
            with self.subTest(url=url):
                self.assertEqual(merchant_url(url),"")

    def test_model_checks_exact_identifier_brand_and_variants(self):
        self.assertTrue(acceptable_model("DeWalt DCD791","DeWalt 20V Compact Drill",identifiers=("DCD791",)))
        self.assertTrue(acceptable_model("Breville Bambino Plus","Breville the Bambino Plus Espresso Machine"))
        self.assertTrue(acceptable_model("Breville Bambino Plus","The Bambino Plus Espresso Machine",identifiers=("Breville",)))
        self.assertTrue(acceptable_model("Adafruit 4313","Adafruit Color Display",identifiers=("4313",)))
        self.assertTrue(acceptable_model("Pololu 4975","3pi+ OLED Robot",identifiers=("Pololu","4975")))
        self.assertFalse(acceptable_model("Pololu 4975","Pololu 3pi+ OLED Robot",identifiers=("4976",)))
        self.assertFalse(acceptable_model("Breville Bambino","Breville Bambino Plus Espresso Machine"))
        self.assertFalse(acceptable_model("DeWalt DCD791","DeWalt DCD7910 20V Compact Drill"))
        self.assertFalse(acceptable_model("DeWalt DCD791","DeWalt DCD791 / DCD7910 20V Compact Drill"))
        self.assertFalse(acceptable_model("DeWalt DCD791","DeWalt DCD791 Replacement Motor",identifiers=("DCD791",)))
        self.assertFalse(acceptable_model("DeWalt DCD791 2-pack","DeWalt DCD791 Drill 3-pack"))
        self.assertFalse(acceptable_model("Sony WH-1000XM5 Black","Sony WH-1000XM5 Silver"))
        self.assertTrue(acceptable_model("Leifheit 51000","Cordless Window Vacuum",published_brand="Leifheit",published_codes=("51000",)))
        self.assertFalse(acceptable_model("Leifheit 51000","Cordless Window Vacuum 2-pack",published_brand="Leifheit",published_codes=("51000",)))

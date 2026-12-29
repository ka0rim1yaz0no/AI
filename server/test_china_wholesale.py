import time
import unittest
from unittest.mock import patch

from china_wholesale import WIPE_CATALOG, catalog_record, lookup_catalog, request_count


STAMP = "2026-12-11T16:30:00+00:00"
LISTING = '''<a href="/store/6141643" class="shop__link ellipsis">义乌纸品商户</a>
<a href="/store/6141643" class="shop__link ellipsis">义乌纸品商户</a>
<h1 class="product__title-box ellipsis2"><span>25片温和卸妆湿巾</span></h1>
<div class="mulit-price-section"><p><span>¥</span>0.80</p><div><span>≥</span>3</div></div>
<div class="item freight"><div>物流</div><div>浙江省 金华市</div><div>至</div><div>浙江省</div><div>快递：</div></div>
<div class="item supply"><div>货源</div><div>现货</div></div><div class="item deal">近30天内100人想买</div>
<div class="sku-list"><div class="sku-item"><div class="default-item"><div>默认规格</div><div>库存1000件</div>
<div class="column-num"></div></div></div></div>
<span>商品货号<!---->：</span><span>76640809544977015</span>
<div>Recommended product ¥1.00</div>'''


def merchant_profile(value, *, field="经销模式"):
    return ('<header><a href="/store/6141643" class="shop__link ellipsis">义乌纸品商户</a>'
            '<div class="shop__info-dialog"><div class="shop__info-container"><div class="container__left">'
            f'<div class="cell flex"><p class="cell_title">{field}：</p>'
            f'<p class="cell_content">{value} <!----></p></div></div>'
            '<div class="container__right"></div></div></div></header>')


class ChinaWholesaleTests(unittest.TestCase):
    def test_one_pack_tier_keeps_its_currency_quantity_and_domestic_scope(self):
        row = catalog_record(LISTING, WIPE_CATALOG, "make up wipes", STAMP)
        self.assertEqual((row["value"], row["packQuantity"], row["minOrderQuantity"]), ("CNY 0.80", 25, 3))
        self.assertEqual((row["country"], row["priceRole"], row["recordUrl"]), ("CN", "china-wholesale-listing", WIPE_CATALOG))
        self.assertFalse(row["useForCost"])
        self.assertNotIn("periodEnd", row)

    def test_existing_wipes_address_does_not_replace_live_discovery(self):
        found = "https://www.chinagoods.com/store/goodsdetail/495839"
        read = lambda link, **_: (link, "User-agent: *\nAllow: /" if link.endswith(".txt") else LISTING)
        with patch("china_wholesale.discover", return_value=[found]) as discover, \
                patch("china_wholesale.read_public", side_effect=read), patch("china_wholesale.pace"):
            rows, _ = lookup_catalog("makeup wipes", time.monotonic() + 8)
        self.assertEqual([row["recordUrl"] for row in rows], [WIPE_CATALOG, found])
        self.assertIn("卸妆湿巾", discover.call_args.args[0])

    def test_rejects_a_mixed_tier_wrong_pack_and_ambiguous_seller(self):
        cases = [LISTING.replace("0.80", "0.70–0.80"), LISTING.replace("现货", "缺货"),
                 LISTING.replace("浙江省 金华市", "California"), LISTING.replace("25片", "25片 / 30片"),
                 LISTING.replace("默认规格", "选择香型"), LISTING.replace("纸品商户", "另一家", 1)]
        self.assertTrue(all(catalog_record(body, WIPE_CATALOG, "make up wipes", STAMP) is None for body in cases))
        self.assertIsNone(catalog_record(LISTING, WIPE_CATALOG, "makeup remover wipes 30 count", STAMP))
        self.assertIsNone(catalog_record(LISTING, WIPE_CATALOG + "?variant=2", "make up wipes", STAMP))
        self.assertIsNone(request_count("Neutrogena make up wipes"))

    def test_generic_stocked_variant_and_quantity_bound_price_tiers(self):
        body = LISTING.replace("25片温和卸妆湿巾", "Garden Trowel 2个装")
        block = '<div class="priceItem"><p>¥12.00</p><div>3 - 99</div></div>' \
                '<div class="priceItem"><p>¥9.00</p><div>≥100</div></div>'
        body = body.replace('<p><span>¥</span>0.80</p><div><span>≥</span>3</div>', block)
        for quantity, price, low, high, eligible in [(1, "12.00", 3, 99, False), (60, "12.00", 3, 99, True),
                                                       (100, "9.00", 100, None, True)]:
            row = catalog_record(body, WIPE_CATALOG, "garden trowel", STAMP, quantity=quantity)
            self.assertEqual((row["amount"], row["tierMinQuantity"], row["tierMaxQuantity"],
                              row["meetsRequestedQuantity"]), (price, low, high, eligible))
            self.assertEqual((row["minOrderQuantity"], row["packQuantity"], row["manufacturerStatus"]),
                             (3, 2, "factory-unconfirmed"))
            self.assertFalse(row["useForCost"])
        for variant, quantity in [(body.replace("≥100", "≥90"), 60), (body.replace("≥100", "≥105"), 100),
                                  (body, 1001), (body, 0), (body, 1.5)]:
            self.assertIsNone(catalog_record(variant, WIPE_CATALOG, "garden trowel", STAMP, quantity=quantity))

    def test_generic_model_and_source_policy_at_lookup_entry_point(self):
        title = "FNIRSI HS-02A Soldering Kit"
        body = LISTING.replace("25片温和卸妆湿巾", title)
        url = "https://www.chinagoods.com/store/goodsdetail/495839"
        read = lambda link, **_: (link, "User-agent: *\nAllow: /" if link.endswith(".txt") else body)
        with patch("china_wholesale.discover", return_value=[url]) as discover, \
                patch("china_wholesale.read_public", side_effect=read), patch("china_wholesale.pace"):
            rows, checks = lookup_catalog(title, time.monotonic() + 10, quantity=5)
        self.assertEqual([row["recordUrl"] for row in rows], [url])
        self.assertIn(title, discover.call_args.args[0])
        self.assertEqual(checks[0]["status"], "confirmed")
        self.assertIsNone(rows[0]["packQuantity"])
        self.assertEqual(rows[0]["salesUnit"], "listing unit")
        for other in ("FNIRSI HS-02B Soldering Kit", "Replacement case for FNIRSI HS-02A Soldering Kit",
                      "FNIRSI HS-02A Soldering Kit 配件"):
            self.assertIsNone(catalog_record(body.replace(title, other), url, title, STAMP))
        with patch("china_wholesale.discover", return_value=[url]), patch("china_wholesale.read_public",
                return_value=(url, "User-agent: *\nDisallow: /store/")) as read:
            rows, checks = lookup_catalog(title, time.monotonic() + 10)
        self.assertEqual(rows, [])
        self.assertEqual(read.call_count, 1)
        self.assertIn("excludes", checks[0]["reason"])

    def test_supplier_declaration_is_bound_to_shop_profile_and_scoped_to_merchant(self):
        for declaration, status in [("自有工厂", "factory-owner-declared"), ("生产加工", "factory-owner-declared"),
                                    ("经销批发", "reseller-declared")]:
            row = catalog_record(merchant_profile(declaration) + LISTING, WIPE_CATALOG, "makeup wipes", STAMP)
            self.assertEqual(row["manufacturerStatus"], status)
            self.assertEqual(row["supplierRoleEvidence"], {"field":"经销模式", "value":declaration, "scope":"merchant",
                             "seller":row["seller"], "recordUrl":WIPE_CATALOG, "checkedAt":STAMP})
            self.assertEqual((row["market"], row["currency"]), ("Mainland China domestic wholesale", "CNY"))
            self.assertNotIn("countryOfOrigin", row)
            self.assertNotIn("manufacturerAddressCountry", row)
        for unrelated in [merchant_profile("自有工厂", field="贸易类型"), merchant_profile("不属于自有工厂"),
                          merchant_profile("经销批发") + merchant_profile("自有工厂"),
                          merchant_profile("自有工厂").replace("shop__info-dialog", "related-shop"),
                          "<p>自有工厂 · 厂家直销</p>"]:
            row = catalog_record(unrelated + LISTING, WIPE_CATALOG, "makeup wipes", STAMP)
            self.assertEqual(row["manufacturerStatus"], "factory-unconfirmed")
            self.assertNotIn("supplierRoleEvidence", row)
        self.assertIsNone(catalog_record(merchant_profile("自有工厂") + LISTING, WIPE_CATALOG, "screwdriver", STAMP))

    def test_discovery_uses_bilingual_suffix_once_and_keeps_brand_model_identity(self):
        name = "Example K2 screwdriver"
        body = LISTING.replace("25片温和卸妆湿巾", "Example K2 螺丝刀")
        url = "https://www.chinagoods.com/store/goodsdetail/495839"
        read = lambda link, **_: (link, "User-agent: *\nAllow: /" if link.endswith(".txt") else body)
        with patch("china_wholesale.discover", side_effect=[[], [url]]) as discover, \
                patch("china_wholesale.read_public", side_effect=read), patch("china_wholesale.pace"):
            rows, _ = lookup_catalog(name, time.monotonic()+10)
        self.assertEqual([row["recordUrl"] for row in rows], [url])
        self.assertEqual(discover.call_count, 2)
        self.assertIn("example k2 螺丝刀", discover.call_args.args[0])
        for wrong in ("Other K2 螺丝刀", "Example K3 螺丝刀", "Example K2 螺丝刀 保护套", "螺丝刀"):
            self.assertIsNone(catalog_record(body.replace("Example K2 螺丝刀", wrong), url, name, STAMP))
        with patch("china_wholesale.discover", side_effect=[[], []]) as discover, \
                patch("china_wholesale.read_public", side_effect=read):
            lookup_catalog(name, time.monotonic()+10)
        self.assertEqual(discover.call_count, 2)


if __name__ == '__main__':
    unittest.main()

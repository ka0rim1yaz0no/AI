import unittest

from china_wholesale import WIPE_CATALOG, catalog_record, request_count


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


class ChinaWholesaleTests(unittest.TestCase):
    def test_one_pack_tier_keeps_its_currency_quantity_and_domestic_scope(self):
        row = catalog_record(LISTING, WIPE_CATALOG, "make up wipes", STAMP)
        self.assertEqual((row["value"], row["packQuantity"], row["minOrderQuantity"]), ("CNY 0.80", 25, 3))
        self.assertEqual((row["country"], row["priceRole"], row["recordUrl"]), ("CN", "china-wholesale-listing", WIPE_CATALOG))
        self.assertFalse(row["useForCost"])
        self.assertNotIn("periodEnd", row)

    def test_rejects_a_mixed_tier_wrong_pack_and_ambiguous_seller(self):
        cases = [LISTING.replace("0.80", "0.70–0.80"), LISTING.replace("现货", "缺货"),
                 LISTING.replace("浙江省 金华市", "California"), LISTING.replace("25片", "25片 / 30片"),
                 LISTING.replace("默认规格", "选择香型"), LISTING.replace("纸品商户", "另一家", 1)]
        self.assertTrue(all(catalog_record(body, WIPE_CATALOG, "make up wipes", STAMP) is None for body in cases))
        self.assertIsNone(catalog_record(LISTING, WIPE_CATALOG, "makeup remover wipes 30 count", STAMP))
        self.assertIsNone(catalog_record(LISTING, WIPE_CATALOG + "?variant=2", "make up wipes", STAMP))
        self.assertIsNone(request_count("Neutrogena make up wipes"))


if __name__ == '__main__':
    unittest.main()

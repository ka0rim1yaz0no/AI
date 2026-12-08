import unittest
from unittest.mock import patch

import cn_commercial as cn
from evidence_prices import merchant_report_rows
from site_products import boundary
from sources import SourceError


STAMP = "2026-12-08T10:00:00Z"
NOTICE = cn.POLICY_INDEX+"202611/t20261109_4004260.htm"
INDEX = (f'<a href="{NOTICE}">国务院关税税则委员会关于调整对原产于美国的进口商品加征关税措施的公告</a>')
BODY = ("<p>税委会公告2026年第6号</p><p>自2026年11月10日13时01分起，调整对原产于美国的进口商品"
        "规定的加征关税措施，在2个月内继续暂停实施24%的对美加征关税税率，保留10%的对美加征关税税率。</p>")
URL = "https://merchant.example/products/cast-iron-pan"


class CommercialChina(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cn,"now",return_value=STAMP))
        self.enterContext(patch.object(cn,"read_public",side_effect=lambda url,**_: (url,INDEX if url==cn.POLICY_INDEX else BODY)))

    def product_origin(self,country):
        name="Example Cast Iron Pan"
        website={"websiteScan":{"pages":[{"url":URL,"checkedAt":STAMP}],"products":[{"id":"one","name":name,"sku":"PAN20","productUrl":URL}]},
                 "sections":[{"productId":"one","items":[{"field":"countryOfOrigin","value":country,"status":"sourced",
                              "recordUrl":URL,"recordLocator":"Product.countryOfOrigin","checkedAt":STAMP}]}]}
        return merchant_report_rows(website,name,boundary(STAMP))

    def report(self, *origins, customs=None, query="Example Cast Iron Pan"):
        return {"query":query,"description":"Example Cast Iron Pan","productEvidence":{"facts":list(origins)},
                "investmentContext":{"fields":{"customs":customs} if customs else {}}}

    def test_current_notice_checks_retained_rate_and_expiration(self):
        ref,=cn.references(self.report())
        self.assertEqual((ref["value"],ref["recordUrl"]),("10%",NOTICE))
        self.assertEqual(ref["expiresAt"],"2027-01-10T13:01:00+08:00")
        self.assertFalse(ref["useForCost"])
        with patch.object(cn,"now",return_value="2027-01-10T05:01:00Z"),self.assertRaises(SourceError):
            cn.references(self.report())

    def test_exact_us_origin_and_explicit_customs_value_allow_illustration(self):
        us,=self.product_origin("United States")
        self.assertEqual(us["priceRole"],"merchant-declared-origin")
        _,row=cn.references(self.report(us,customs={"currency":"CNY","amount":"415.25"}))
        self.assertEqual(row["value"],"CNY 41.53")
        self.assertEqual(row["calculationInputs"][0]["recordUrl"],URL)
        self.assertTrue(row["conditional"])
        self.assertFalse(row["useForCost"])

    def test_no_amount_for_wrong_or_conflicting_origin_and_retail_or_future_entry(self):
        us,=self.product_origin("USA")
        china,=self.product_origin("China")
        value={"currency":"CNY","amount":"415.25"}
        for report in (self.report(us),self.report(china,customs=value),self.report(china,us,customs=value),
                       self.report({**us,"matchedProduct":"Other pan"},customs=value),self.report(us,customs={**value,"currency":"USD"}),
                       self.report(us,customs=value,query="Example Cast Iron Pan for personal use"),
                       self.report(us,customs=value,query="Example Cast Iron Pan entry date 2027-01-11")):
            self.assertEqual(len(cn.references(report)),1)

    def test_updated_index_cannot_fall_back_to_expired_terms(self):
        new=cn.POLICY_INDEX+"202612/t20261206_1234.htm"
        updated=INDEX+f'<a href="{new}">国务院关税税则委员会关于调整对原产于美国的进口商品加征关税措施的公告</a>'
        with patch.object(cn,"read_public",side_effect=lambda url,**_: (url,updated if url==cn.POLICY_INDEX else "Unmatched notice")) as read:
            with self.assertRaises(SourceError):cn.latest_notice()
        self.assertEqual([call.args[0] for call in read.call_args_list],[cn.POLICY_INDEX,new])

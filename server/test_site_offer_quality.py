import json
import unittest

from site_analysis import assemble, describe
from site_products import extract_products


URL="https://shop.example/products/mugs"
STAMP="2026-07-14T12:00:00Z"


def offer(price=18, **changes):
    return {"@type":"Offer","price":price,"priceCurrency":"USD","priceValidUntil":"2026-07-14",
            "availability":"https://schema.org/InStock",**changes}


def page(offers, **page_meta):
    graph={"@type":"Product","name":"River mug","sku":"R-1","offers":offers}
    markup='<script type="application/ld+json">'+json.dumps(graph)+'</script>'
    return {"url":URL,"title":"River mug","checkedAt":STAMP,
            "products":extract_products(markup,URL,STAMP),**page_meta}


def report(source, query="Which has the lowest price?"):
    return assemble({"query":query,"direction":"CN_US"},{"pages":[source],"checkedAt":STAMP,"seedUrl":URL})


def field_rows(result,field):
    return [r for s in result["sections"] for r in s["items"] if r.get("field")==field]


class WebsiteOfferQualityTests(unittest.TestCase):
    def test_batch_starts_before_page_opens_current_sku_remains_eligible(self):
        checked="2026-07-14T12:00:07Z"
        graph=[{"@type":"Product","name":"Blue enamel cup","sku":"B12","offers":offer("15.25",priceValidUntil="2026-08-01")},
               {"@type":"Product","name":"Red enamel cup","sku":"R16","offers":offer("4.50",priceValidUntil="2026-07-01")}]
        html='<script type="application/ld+json">'+json.dumps(graph)+'</script>'
        source={"url":URL,"title":"Enamel cups","checkedAt":checked,"products":extract_products(html,URL,checked)}
        result=report(source)
        self.assertEqual(result["websiteScan"]["checkedAt"],checked)
        self.assertEqual(result["checkedAt"],checked)
        self.assertIn("lowest observed was USD 15.25 for Blue enamel cup",result["answer"])
        self.assertEqual([r["value"] for r in result["websiteScan"]["highlights"]],["15.25"])
        self.assertEqual(field_rows(result,"price")[1]["validityStatus"],"expired")

    def test_active_only_is_ranked_but_dates_stock_and_old_values_are_preserved(self):
        result=report(page([offer(3,priceValidUntil="2026-02-12"),offer(5,validFrom="2026-07-15",priceValidUntil="2026-08-31"),
                            offer(7,availability="https://schema.org/Discontinued"),offer(12,validForMemberTier={"name":"Gold"}),
                            offer("18.00",validFrom="2026-07-01")]))
        rows=field_rows(result,"price")
        self.assertEqual([r["actionablePrice"] for r in rows],[False,False,False,False,True])
        self.assertEqual([r["validityStatus"] for r in rows[:2]],["expired","future"])
        self.assertEqual(rows[2]["availabilityStatus"],"reported-unavailable")
        self.assertTrue(rows[3]["conditionalPrice"])
        self.assertEqual((rows[4]["effectiveDate"],rows[4]["expiresAt"]),("2026-07-01","2026-07-14"))
        self.assertEqual(len({r["recordLocator"] for r in rows}),5)
        self.assertTrue(all(r["recordUrl"]==URL for r in rows))
        self.assertEqual([r["value"] for r in result["websiteScan"]["highlights"]],["18.00"])
        self.assertIn("lowest observed was USD 18",result["answer"])
        self.assertIn("historical, expired 2026-02-12",result["answer"])
        self.assertIn("future offer, starts 2026-07-15",result["answer"])
        self.assertFalse(result["economicInputs"])

    def test_future_starts_earliest_expiry_offset_and_inclusive_date(self):
        source=page([offer(validThrough="2026-07-14T13:15:00+02:00"),offer(),
                     offer(availabilityStarts="2026-07-14T15:00:00+02:00"),offer(validFrom="2026-07-10",priceValidUntil="2026-07-01"),
                     offer(priceValidUntil=["2026-07-14","2026-07-20"]),offer(validThrough="unspecified")])
        records=source["products"][0]["offers"]
        self.assertEqual([o["validityStatus"] for o in records],["expired","within-window","future","conflicting-or-invalid","conflicting-or-invalid","conflicting-or-invalid"])
        self.assertEqual(records[0]["expiresAt"],"2026-07-14T13:15:00+02:00")
        self.assertEqual(records[2]["effectiveDate"],"2026-07-14T15:00:00+02:00")

    def test_repeated_amounts_keep_both_exact_paths_without_extra_highlights(self):
        result=report(page([offer("18.0"),offer("18.00"),offer(["18.00","18"])]))
        self.assertEqual(len(field_rows(result,"price")),4)
        self.assertEqual(len(result["websiteScan"]["highlights"]),1)
        self.assertEqual(result["websiteScan"]["conflicts"],[])
        self.assertEqual(result["answer"].count("USD 18.00 ("),1)

    def test_price_conflict_gates_report_highlights_and_source_amounts(self):
        result=report(page([offer(18),offer(19)]))
        self.assertTrue(result["websiteScan"]["conflicts"])
        self.assertTrue(all(r["actionablePrice"] is False for r in field_rows(result,"price")))
        self.assertTrue(all(o["actionablePrice"] is False for o in result["sources"][0]["offers"]))
        self.assertFalse(result["websiteScan"]["highlights"])
        self.assertIn("current lowest price is unverified",result["answer"])

    def test_old_page_modified_date_missing_stock_currency_and_expiry(self):
        raw=offer(9);del raw["availability"]
        no_ccy=offer(10);del no_ccy["priceCurrency"]
        no_expiry=offer(11);del no_expiry["priceValidUntil"]
        result=report(page([raw,no_ccy,no_expiry],publicationDate="2020-06-01",pageModifiedDate="2021-01-01",dateDisagreements=["Conflicting page updates"]))
        rows=field_rows(result,"price")
        self.assertEqual(rows[0]["availabilityStatus"],"unknown")
        self.assertNotIn("currency",rows[1])
        self.assertEqual(rows[2]["validityStatus"],"unknown")
        self.assertNotIn("effectiveDate",rows[2]);self.assertNotIn("expiresAt",rows[2])
        self.assertTrue(all(not r["actionablePrice"] for r in rows))
        self.assertEqual(rows[2]["checkedAt"],STAMP)
        for k in ("publicationDate","pageModifiedDate","dateDisagreements"):
            self.assertEqual(result["sources"][0][k],result["websiteScan"]["pages"][0][k])
        self.assertFalse(result["websiteScan"]["highlights"])
        self.assertFalse(result["economicInputs"])

    def test_nested_coupon_and_unavailable_parent_keep_exact_offer_condition(self):
        raw=offer(12,name="Member-only supply",priceSpecification={"@type":"UnitPriceSpecification","price":"8"})
        unavailable=offer(20,availability="https://schema.org/OutOfStock",priceSpecification={"@type":"UnitPriceSpecification","price":"14"})
        result=report(page([raw,unavailable]))
        self.assertEqual([r["value"] for r in field_rows(result,"price")],["12","8","20","14"])
        self.assertTrue(all(r["actionablePrice"] is False for r in field_rows(result,"price")))
        nested=field_rows(result,"price")[1]
        self.assertEqual((nested["currency"],nested["expiresAt"]),("USD","2026-07-14"))
        self.assertEqual(field_rows(result,"price")[-1]["availabilityStatus"],"reported-unavailable")
        self.assertTrue(nested["conditionalPrice"])
        self.assertFalse(result["websiteScan"]["highlights"])

    def test_followup_preserves_observation_and_rechecks_remaining_validity(self):
        result=report(page([offer()]))
        answer=describe(result,"lowest price?","2026-07-16T12:00:00Z")
        self.assertIn("historical, expired 2026-07-14",answer)
        self.assertIn("last page check was "+STAMP,answer)
        self.assertFalse(result["websiteScan"]["highlights"])
        self.assertTrue(field_rows(result,"price")[0]["actionablePrice"])

    def test_disagreeing_stock_on_same_amount_blocks_purchase_but_retains_both_locators(self):
        result=report(page([offer("18.0"),offer("18.00",availability="OutOfStock")]))
        self.assertEqual(result["websiteScan"]["conflicts"][0]["differentConditions"],["availability"])
        self.assertFalse(result["websiteScan"]["highlights"])
        self.assertFalse(any(row["actionablePrice"] for row in field_rows(result,"price")))
        self.assertEqual(len(field_rows(result,"availability")),2)


if __name__=="__main__":
    unittest.main()

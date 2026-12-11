import os
import unittest
from datetime import date, datetime
from unittest.mock import patch

import tradelane_openai as ai
import tradelane_research as lane
from sources import SourceError


def request(query, **kwargs):
    return {"query":query, "direction":"CN_US", **kwargs}


def record(**extra):
    return {"label":"Completed sale price","value":"USD 18.00","status":"sourced",
            "recordUrl":"https://market.example/item/1","recordLocator":"Transaction 1",
            "variant":"Model X, black, one pack","observationDate":"2026-08-01",
            "checkedAt":"2026-12-08T12:00:00Z","priceRole":"marketplace-completed-sale",**extra}


class ResearchTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"AISSISTLY_OFFLINE":"1","AISSISTLY_VISION":"off"})
        self.env.start()
        self.addCleanup(self.env.stop)
        with lane.CACHE_LOCK:
            lane.CACHE.clear()

    def test_product_only_quick_actions_and_tab_consent(self):
        with patch.object(ai,"ask",side_effect=AssertionError("no external AI")):
            product = lane.analyze(request("FNIRSI HS-02A kit"))
            self.assertEqual(product["title"],"FNIRSI HS-02A kit")
            self.assertEqual(product["calculatorInputs"]["quantity"],1)
            self.assertEqual([s["title"] for s in product["sections"]],list(ai.HEADINGS))
            trends = lane.analyze(request("Best product trends"))
            self.assertIn("trendRoundup",trends["report"])
            launches = lane.analyze(request("Newest products"))
            self.assertIn("launchResearch",launches["report"])
            self.assertTrue(launches["report"]["launchResearch"]["manufacturers"])
            shortlist = lane.analyze(request("What to sell with $2,000"))
            self.assertTrue(shortlist["report"]["productCandidates"])

    def test_pasted_quote_preserves_values_arithmetic_and_missing_costs(self):
        a = lane.analyze(request("Product: Blue mug\nQuantity: 2\nUnit price: USD 5\nFreight: USD 7\n"
                                 "Insurance: USD 1\nDuty: USD 2\nOther import fees: USD 1\nSelling price: USD 25"))
        seed = a["calculatorInputs"]
        self.assertEqual((seed["quantity"],seed["unitPrice"],seed["freight"],seed["sellingPrice"]),(2,5,7,25))
        self.assertNotIn("landedTotal",seed)
        self.assertIn("Known upfront subtotal: USD 21.00",a["sections"][3]["text"])
        self.assertIn("your supplied assumption",a["sections"][2]["text"])
        self.assertEqual(a["recommendation"],"Test small")
        b = lane.analyze(request("What would it cost to import that product?"),a)
        self.assertIn("Blue mug",b["title"])

    def test_newest_queries_cover_two_weeks_and_keep_china_same_day_release(self):
        stamp = "2025-04-02T16:10:00Z"
        for query in ("Newest products","List product releases across different categories in China.",
                      "Show me the last 2 weeks of new product launches in China.",
                      "What are the newest products within two weeks in China?"):
            with self.subTest(query=query), patch("manufacturer_releases.instant",return_value=datetime.fromisoformat(stamp)):
                scope=lane.analyze(request(query))["report"]["launchResearch"]
                self.assertEqual((scope["from"],scope["to"]),("2025-03-21","2025-04-03"))
                self.assertTrue(scope["manufacturers"])
        row = {"label":"Manufacturer release", "value":"Example model", "releaseDate":"2025-04-03",
               "status":"sourced", "recordUrl":"https://example.org/launch", "recordLocator":"Release date paragraph",
               "country":"China", "effectiveDate":"2025-04-03", "checkedAt":stamp}
        mocked = {"title":"Example model","kind":"trends","checkedAt":stamp,"sections":[{"items":[row]}],
                  "sources":[{"url":row["recordUrl"],"title":row["value"],"evidenceRole":"record"}],
                  "launchResearch":{"targetMarket":"China","timezone":"Asia/Shanghai","from":"2025-03-21","to":"2025-04-03"}}
        with patch.object(lane,"local_report",return_value=mocked):
            answer=lane.analyze(request("Newest products"))
        self.assertIn("Example model",answer["sections"][1]["text"])
        self.assertEqual(answer["sections"][1]["citations"][0]["date"],"2025-04-03")
        self.assertEqual(row["quality"]["status"],"dated")

    def test_budget_in_calculation_even_when_product_only(self):
        report = lane.analyze(request("FNIRSI HS-02A kit",budget=200))["report"]
        self.assertEqual(report["investmentContext"]["fields"]["budget"]["amount"],"200")

    def test_aliexpress_name_and_photo_leads_are_separate_from_ranked_offers(self):
        with patch("research.inspect_product_image",return_value={"name":"black baseball cap","candidates":[],"modelLabel":""}):
            photo = lane.analyze(request("Analyze this product photo",image="data:image/png;base64,iVBORw0KGgo="))
        named = lane.analyze(request("Find the lowest price for FNIRSI HS-02A kit on AliExpress"))
        self.assertEqual(named["title"],"FNIRSI HS-02A kit")
        for answer,keyword in ((photo,"black-baseball-cap"),(named,"FNIRSI-HS-02A-kit")):
            report = answer["report"]
            sourcing = report["productEvidence"]["aliexpress"]
            self.assertIn(keyword,sourcing["searchUrl"])
            self.assertFalse(sourcing["records"])
            self.assertFalse(any("aliexpress." in str(row.get("recordUrl")) for row in lane.figures(report)))

    def test_aliexpress_checkout_is_never_an_automatic_verified_price(self):
        url = "https://www.aliexpress.com/item/1005006735806317.html"
        stamp = "2026-12-08T22:00:00+00:00"
        capture = (f"AliExpress checkout\nItem URL: {url}\nProduct: FNIRSI HS-02A kit\nVariant: FNIRSI HS-02A kit\n"
                   "Seller: Example Store\nCondition: New\nPack quantity: 1\nQuantity: 1\nCurrency: USD\n"
                   "Capture date: 2026-12-08\nDestination: US 97201\nItem subtotal: 12.50\nShipping: 3.50\n"
                   "Tax: 1.25\nDuties: 2.00\nCheckout total: 19.25")
        with patch("conversation.now",return_value=stamp):
            answer = lane.analyze(request(capture))
        self.assertEqual(answer["title"],"FNIRSI HS-02A kit")
        self.assertEqual(answer["report"]["aliexpressCapture"]["orderTotal"],"19.25")
        self.assertNotIn("landedTotal",answer["calculatorInputs"])
        self.assertFalse(any(row.get("recordUrl")==url for row in lane.figures(answer["report"])))

    def test_ali_recheck_uses_current_product_and_refreshes_sources(self):
        product = {"name":"FNIRSI HS-02A kit","kind":"user-named"}
        item = "https://www.aliexpress.com/item/1005009682292746.html"
        archive = "https://www.pricearchive.org/aliexpress.com/item/1005009689776263"
        prior = {"kind":"tradelane","report":{"direction":"CN_US","sourceScope":"aliexpress-only",
                  "investmentContext":{"candidates":[product],"selected":0},
                  "productEvidence":{"aliexpress":{"candidates":[{"recordUrl":item},{"recordUrl":archive}]}},
                  "sources":[{"url":"https://example.com/other-seller"}]}}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), \
                patch("aliexpress_offers.direct_checks",return_value=[]) as direct, \
                patch("aliexpress_offers.discover",side_effect=AssertionError("No search index")), \
                patch("conversation.product_look",side_effect=AssertionError("No other sellers")), \
                patch.object(ai,"ask",side_effect=AssertionError("No external AI")):
            result = lane.analyze(request("Recheck AliExpress",allowExternalAi=True),prior)
            direct.assert_called_once_with([item],True)
            self.assertEqual((result["title"],result["sourceScope"]),(product["name"],"aliexpress-only"))
            self.assertEqual(result["report"]["sources"],[])
            self.assertEqual(result["report"]["productEvidence"]["aliexpress"]["candidates"][0]["basis"],"prior-listing-link")
            changed = lane.analyze(request("Check AliExpress only for Sony WH-1000XM5"),prior)
            self.assertEqual(changed["title"],"Sony WH-1000XM5")
            self.assertEqual(changed["report"]["productEvidence"]["aliexpress"]["candidates"],[])
            direct.assert_called_with([],True)

    def test_comparison_request_can_include_other_sellers(self):
        report = lane.aliexpress_only_report(request("Compare FNIRSI HS-02A kit on AliExpress with other sellers"),None)
        self.assertIsNone(report)

    def test_ali_first_and_name_only_keep_exact_product_and_postal_scope_for_seller_fallback(self):
        name = "FNIRSI HS-02A kit"
        prompts = (
            name + " to Portland 97201",
            f"Check AliExpress for {name} to Portland 97201",
            f"Check AliExpress first for {name} shipped to Portland, OR 97201, then check other free live sellers.",
            f"Find {name} on AliExpress first for Portland 97201. If it blocks, check other sellers.",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                result = lane.analyze(request(prompt))
                report = result["report"]
                self.assertEqual(result["title"],name)
                self.assertNotEqual(result.get("sourceScope"),"aliexpress-only")
                self.assertIn("97201",report["investmentContext"]["deliveryDestination"])
                self.assertNotIn("97201",report["productEvidence"]["aliexpress"]["searchUrl"])
                self.assertEqual(report["sourcingComparison"]["quantity"],1)

        prior = lane.analyze(request(prompts[0]))
        with patch.object(lane,"cache_get",side_effect=AssertionError("Recheck must be fresh")):
            result = lane.analyze(request("Recheck AliExpress"),prior,cache_owner="test")
        self.assertEqual(result["title"],name)
        self.assertIn("97201",result["report"]["sourcingComparison"]["destination"])
        self.assertFalse(result["report"]["productEvidence"]["aliexpress"].get("storefrontOnly"))

    def test_default_chat_checks_a_catalog_name_without_inference_and_keeps_the_delivery_zip(self):
        import conversation

        with patch.object(conversation,"interpret_name",side_effect=AssertionError("Known catalog brand")):
            audio = conversation.respond(request("Moondrop Chu II",mode="chat",_preferAliexpress=True))
        self.assertEqual(audio["title"],"Moondrop Chu II")
        self.assertEqual(audio["productEvidence"]["aliexpress"]["marketplace"],"AliExpress")
        tool = conversation.respond(request("FNIRSI HS-02A kit to Portland 97201",mode="chat",_preferAliexpress=True))
        self.assertEqual(tool["title"],"FNIRSI HS-02A kit")
        self.assertIn("97201",tool["investmentContext"]["deliveryDestination"])

    def test_ali_only_checkout_populates_same_order_and_rejects_new_scope(self):
        name = "FNIRSI HS-02A kit"
        stamp = "2026-12-10T20:00:00Z"
        evidence = (f"AliExpress checkout\nItem URL: https://www.aliexpress.com/item/1005006735806317.html\nVariant: {name}\n"
                    "Seller: Test Fixture\nCondition: New\nPack quantity: 1\nQuantity: 1\nCurrency: USD\n"
                    "Capture date: 2026-12-10\nDestination: US 97201\nItem subtotal: 20\nShipping: 4\n"
                    "Tax: 2\nDuties: Included in item price\nCheckout total: 26")
        with patch.object(lane,"now",return_value=stamp):
            prior = lane.analyze(request(f"Check AliExpress only for {name} to Portland 97201"))
            submitted = lane.analyze(request("Analyze this product listing.\n\nPasted page text\n"+evidence),prior)
            self.assertEqual(submitted["sourceScope"],"aliexpress-only")
            saved = submitted["report"]["aliexpressCapture"]
            self.assertEqual(saved["orderTotal"],"26.00")
            later = lane.analyze(request("Recheck AliExpress"),submitted)
            self.assertEqual(later["report"]["aliexpressCapture"],saved)
            wrong = lane.analyze(request(f"Check AliExpress only for {name} to Portland 97201; quantity: 2\n"+evidence),prior)
            self.assertEqual(wrong["report"]["economicInputs"]["quantity"],2)
            self.assertFalse(wrong["report"]["aliexpressCapture"]["records"])
        with patch.object(lane,"now",return_value="2026-12-11T20:00:00Z"):
            stale = lane.analyze(request("Recheck AliExpress"),submitted)
            self.assertNotIn("aliexpressCapture",stale["report"])

    def test_ali_only_portland_zip_preserves_product_name_and_capture_scope(self):
        for prompt in ("Check AliExpress only for FNIRSI HS-02A kit to Portland 97201",
                       "Find the lowest price for FNIRSI HS-02A kit shipped to Portland, OR 97201 on AliExpress only"):
            with self.subTest(prompt=prompt):
                result = lane.analyze(request(prompt))
                self.assertEqual(result["title"],"FNIRSI HS-02A kit")
                report = result["report"]
                self.assertEqual(report["investmentContext"]["deliveryDestination"],"Portland, OR 97201")
                self.assertNotIn("97201",report["productEvidence"]["aliexpress"]["searchUrl"])
                self.assertFalse(report["productEvidence"]["aliexpress"]["records"])
        stamp = "2026-12-10T20:00:00Z"
        capture = ("AliExpress checkout\nItem URL: https://www.aliexpress.com/item/1005006735806317.html\n"
                   "Variant: FNIRSI HS-02A kit\nSeller: Example Store\nCondition: New\nPack quantity: 1\nQuantity: 1\nCurrency: USD\n"
                   "Capture date: 2026-12-10\nDestination: US 10001\nItem subtotal: 20\nShipping: 4\n"
                   "Tax: 2\nDuties: 0\nCheckout total: 26")
        with patch.object(lane,"now",return_value=stamp):
            report = lane.analyze(request(prompt + "\n\n" + capture))["report"]
        self.assertFalse(report["aliexpressCapture"]["complete"])
        self.assertIn("destination",report["aliexpressCapture"]["issues"][0])

    def test_sourcing_comparison_preserves_exact_scope_and_separate_checkout_provenance(self):
        stamp, title = "2026-12-08T22:00:00Z", "Example Model 200, black, with carrying bag"
        product = {"name":title,"mpn":"M200B"}
        charges = [record(label=label,value=value) for label,value in (
            ("Merchandise", "USD 45.00"), ("Shipping", "USD 5.00"), ("Import duty", "Included"), ("Sales tax", "USD 0.00"))]
        offer = {**record(), "label":"Delivered price", "priceRole":"merchant-delivered-landed-cost", "amount":"50.00",
                 "value":"USD 50.00", "currency":"USD", "route":"CN_US", "country":"US", "postalCode":"97201",
                 "checkedAt":stamp,"observationDate":stamp[:10],"status":"calculated","quantity":1,"seller":"Example Store",
                 "brand":"Example","mpn":"M200B","variant":title,"condition":"new","packQuantity":1,"shipsFromCountry":"CN",
                 "calculationInputs":charges}
        report = {"checkedAt":stamp,"direction":"CN_US","query":title,"economicInputs":{"quantity":1},
                  "productEvidence":{"aliexpress":{"searchUrl":"https://www.aliexpress.com/"}},
                  "investmentContext":{"candidates":[product],"selected":0},"sections":[{"items":[
                      offer, {**offer,"postalCode":"10001"}, {**offer,"mpn":"M200R"}]}]}
        comparison = lane.sourcing_comparison(report)
        self.assertEqual(comparison["destination"],"Portland, OR 97201")
        self.assertEqual([row["value"] for row in comparison["offers"]],["USD 50.00"])
        self.assertEqual(comparison["offers"][0]["recordLocator"],offer["recordLocator"])
        self.assertEqual(comparison["offers"][0]["postalCode"],"97201")
        self.assertNotIn("checkout",comparison)
        capture = {"complete":True,"postalCode":"97201","quantity":1,"currency":"USD","orderTotal":"45.00","seller":"Ali seller",
                   "variant":title,"condition":"new","packQuantity":1,"recordUrl":"https://www.aliexpress.com/item/1005006735806317.html",
                   "records":[]}
        report["aliexpressCapture"] = capture
        self.assertNotIn("checkoutRelation",lane.sourcing_comparison(report)["offers"][0])
        capture.update(brand="Example",mpn="M200B")
        comparison = lane.sourcing_comparison(report)
        self.assertEqual((comparison["checkout"]["value"],comparison["offers"][0]["checkoutRelation"]),("USD 45.00","lower"))
        capture["postalCode"] = "10001"
        self.assertNotIn("checkout",lane.sourcing_comparison(report))
        report["economicInputs"]["quantity"] = 3
        self.assertFalse(lane.sourcing_comparison(report)["offers"])

    def test_delivered_match_ranking_requires_full_charges_and_the_same_in_stock_variant(self):
        stamp, title = "2026-12-10T14:00:00Z", "Example Model 200 black"
        def offer(seller, item, freight, duty="Included", **extra):
            charges = [record(label=label,value=value) for label,value in (
                ("Merchandise", f"USD {item:.2f}"), ("Shipping", f"USD {freight:.2f}"),
                ("Import duty", duty), ("Sales tax", "No general sales tax"))]
            total = item + freight + (int(duty[4:]) if duty.startswith("USD ") else 0)
            return {**record(),"label":"Delivered price","priceRole":"merchant-delivered-landed-cost",
                    "route":"CN_US","shipsFromCountry":"CN","postalCode":"97201","country":"US","currency":"USD",
                    "seller":seller,"recordUrl":f"https://{seller.lower()}.example/products/m200","recordLocator":"Total",
                    "amount":str(total),"value":f"USD {total:.2f}","quantity":1,"status":"calculated",
                    "checkedAt":stamp,"observationDate":stamp[:10],"variant":title,"matchedSubject":title,
                    "brand":"Example","mpn":"M200","condition":"new","packQuantity":1,
                    "availabilityStatus":"reported-available","calculationInputs":charges,**extra}
        first = offer("First",15,20)
        second = offer("Second",22,2,"USD 3")
        no_tax = offer("NoTax",10,1)
        no_tax["calculationInputs"].pop()
        report = {"checkedAt":stamp,"direction":"CN_US","query":title,"economicInputs":{"quantity":1},
                  "productEvidence":{"aliexpress":{"searchUrl":"https://www.aliexpress.com/"}},
                  "investmentContext":{"candidates":[{"name":title}],"selected":0},"sections":[{"items":[
                      first,second,no_tax,offer("Blue",11,0,variant="Example Model 200 blue"),
                      offer("Out",10,0,availabilityStatus="out-of-stock"),
                      offer("Domestic",10,0,shipsFromCountry="US")]}]}
        winner,runner_up,other = lane.sourcing_comparison(report)["offers"]
        self.assertEqual((winner["seller"],winner["value"],winner["comparableSellerCount"]),("Second","USD 27.00",2))
        self.assertEqual((runner_up["seller"],runner_up["deliveredPriceRank"]),("First",2))
        self.assertNotIn("deliveredPriceRank",other)
        report["sections"][0]["items"].append(offer("Tie",25,2))
        tied = [row["seller"] for row in lane.sourcing_comparison(report)["offers"] if row.get("tiedForLowest")]
        self.assertEqual(tied,["Second","Tie"])

    def test_duty_followup_uses_the_same_product_and_portland_zip(self):
        product = {"name":"Sample THS #223 Simplified Chinese Near Mint"}
        prior = {"title":product["name"],"investmentContext":{"candidates":[product],"selected":0}}
        prompt = "Find the actual duty-paid cost to ship that exact card from China to Portland so I can see the net profit on the $36 sale."
        with patch("conversation.product_look", return_value=prior) as lookup:
            self.assertIs(lane.local_report(request(prompt),prior,None,False),prior)
        payload, previous, selected = lookup.call_args.args
        from delivery_scope import requested_delivery
        self.assertEqual(requested_delivery(payload["query"]),"Portland, OR 97201")
        self.assertTrue(payload["_freshSources"])
        self.assertEqual((previous,selected),(prior,product))
        with patch("conversation.product_look", return_value=prior) as lookup:
            lane.local_report(request(prompt.replace("Portland","Portland, Maine")),prior,None,False)
        self.assertIn("Portland, Maine",lookup.call_args.args[0]["query"])

    def test_independent_portland_delivery_provider_checks_follow_missing_seller_rate(self):
        product = {"name":"Example Model 200"}
        checked = "2026-12-08T22:00:00+00:00"
        anchor = record(recordUrl="https://www.ebay.com/itm/123456789012",priceRole="merchant-retail-ask")
        report = {"title":product["name"],"direction":"CN_US","checkedAt":checked,"query":"Example Model 200",
                  "economicInputs":{"quantity":1},"investmentContext":{"candidates":[product],"selected":0},
                  "sections":[{"title":"Evidence","items":[anchor]}],"sources":[]}
        unavailable = {"rows":[],"attempts":[{"sourceName":"eBay Browse","url":anchor["recordUrl"],
                                               "status":"rate limited","reason":"HTTP 429","checkedAt":checked}]}
        with patch.dict(os.environ,{"AISSISTLY_OFFLINE":"0"}), \
                patch("tradelane_shipping.openelab_lookup",return_value={"rows":[],"attempts":[]}), \
                patch("tradelane_ebay.duty_paid_lookup",return_value=unavailable) as browse:
            lane.supplement_delivery(report)
            browse.assert_called_once()
            self.assertEqual(browse.call_args.kwargs["postal_code"],"97201")
            self.assertIn(anchor["recordUrl"],browse.call_args.kwargs["product_urls"])
            self.assertEqual(browse.call_args.kwargs["anchors"],[anchor])
            self.assertTrue(report["retryableDelivery"])
            report["investmentContext"]["deliveryDestination"]="Portland, Maine"
            lane.supplement_delivery(report)
            browse.assert_called_once()

    def test_date_scope_and_missing_transaction_are_preserved(self):
        r = record()
        old = lane.row_paragraph(r,date(2026,12,8))
        self.assertTrue(old["citations"][0]["old"])
        self.assertEqual(old["citations"][0]["date"],"2026-08-01")
        self.assertFalse(lane.row_paragraph({**r,"quality":{"status":"future"}},date(2026,12,8)))
        sale = lane.analyze(request("TTArtisan 50mm f/2 Fujifilm X"))
        self.assertFalse(any(row.get("transactionId")=="157180769165" for row in lane.figures(sale["report"])))
        checks = lane.source_checks({"productEvidence":{"attempts":[{"sourceName":"Example","reason":"HTTP 403","url":"https://example.org/a"}]}}, date(2026,12,8))
        self.assertEqual(checks[0]["status"],"blocked")

    def test_north_american_sale_handoff_uses_only_the_selected_printing_and_cost_basis(self):
        from resale_economics import ALTERNATE_PROCEEDS, BENCHMARK_FEE, BENCHMARK_POSTAGE
        from marketplace_fee_sources import MANA_POOL
        clock = "2026-12-08T22:00:00+00:00"
        sale = record(recordLocator="FIN #248 recent_sales 2026-12-04",observationDate="2026-12-04",checkedAt=clock,
                      value="USD 36.00",amount="36.00",marketplace=MANA_POOL,condition="Near Mint",currency="USD",
                      saleState="completed",saleMarketType="consumer-resale",quantity=1,packQuantity=1,
                      priceBasis="item-only",marketplaceVariantId="variant1",evidenceMode="publisher-api",
                      variant="Example card #248 · Chinese Non-foil",soldAt="2026-12-04T00:00:00Z")
        others = {**sale,"variant":"Example card #248 · English Foil","recordLocator":"Other printing","amount":"100.00"}
        basis = {**sale,"marketplaceName":"Mana Pool","marketBasis":"completed sale","status":"calculated"}
        fee = {**basis,"label":"Modeled selling fee","priceRole":BENCHMARK_FEE,"amount":"3.18","recordUrl":"https://market.example/fee"}
        postage = {**basis,"label":"Modeled seller postage","priceRole":BENCHMARK_POSTAGE,"amount":"1.31","recordUrl":"https://mail.example/postage"}
        r = {"title":"Example card #248 Chinese Near Mint","direction":"CN_US","checkedAt":clock,"economicInputs":{"quantity":1},
             "investmentContext":{"selected":0,"candidates":[{"name":"Example card #248 Chinese Near Mint"}]},
             "sections":[{"title":"Sales","items":[sale,others]},{"title":"Resale costs","items":[fee,postage,
                          {**basis,"priceRole":ALTERNATE_PROCEEDS,"amount":"32.86"}]}]}
        seed = lane.seed_inputs(r)
        self.assertEqual([seed[k] for k in ("sellingPrice","totalSellingFee","sellerShipping","buyerShipping")],[36,3.18,1.31,1.35])
        self.assertIn("Chinese Non-foil",seed["name"])
        self.assertNotIn("freight",seed)
        self.assertNotIn("landedTotal",seed)
        self.assertNotIn("adRate",seed)
        self.assertEqual(seed["sources"][0]["date"],"2026-12-04")
        self.assertEqual(seed["sources"][0]["checked"],"2026-12-08")
        r["sections"].pop()
        self.assertNotIn("sellingPrice",lane.seed_inputs(r))

    def test_caching_is_private_conditional_and_cancellable(self):
        with patch.object(lane,"local_report",return_value={"kind":"general","title":"Example"}) as lookup:
            first = lane.analyze(request("Example"),cache_owner="alpha")
            again = lane.analyze(request("Example"),cache_owner="alpha")
            self.assertFalse(first["cached"])
            self.assertTrue(again["cached"])
            self.assertEqual(again["checkedAt"],first["checkedAt"])
            self.assertFalse(lane.analyze(request("Example"),cache_owner="beta")["cached"])
            self.assertFalse(lane.analyze(request("Example",budget=20),cache_owner="alpha")["cached"])
            self.assertEqual(lookup.call_count,3)
            with self.assertRaises(lane.Cancelled):
                lane.analyze(request("Changed"),cache_owner="alpha",cancelled=lambda:True)
            self.assertEqual(lookup.call_count,3)

    def test_link_and_photo_use_existing_public_and_local_adapters(self):
        with patch("conversation.product_link_request",return_value={"kind":"general","title":"Maker's model"}) as link:
            self.assertEqual(lane.analyze(request("https://merchant.example/products/model"))["title"],"Maker's model")
            link.assert_called_once()
            self.assertFalse(link.call_args.args[0]["_competitorRequested"])
        with patch("research.inspect_product_image",return_value={"name":"black baseball cap","candidates":[],"modelLabel":""}) as vision:
            a=lane.analyze(request("",image="data:image/png;base64,iVBORw0KGgo="))
            vision.assert_called_once()
            self.assertIn("black baseball cap",a["sections"][1]["text"])
            self.assertNotIn("landedTotal",a["calculatorInputs"])


class ResponsesTests(unittest.TestCase):
    def test_key_and_limits_once_only(self):
        settings={"AISSISTLY_ANALYST_AI":"openai","OPENAI_API_KEY":"test-only","AISSISTLY_OFFLINE":"0"}
        with patch.dict(os.environ,settings), patch.object(ai,"send",return_value={}) as send:
            with self.assertRaises(SourceError):
                ai.ask(request("Widget"),"",[])
            ai.ask(request("Widget",allowExternalAi=True,image="data:image/png;base64,iVBORw0KGgo="),"",
                   [{"id":n} for n in range(25)])
            send.assert_called_once()
            body=send.call_args.args[0]
            self.assertEqual(body["max_tool_calls"],3)
            self.assertEqual(body["tool_choice"],"required")
            self.assertEqual(body["tools"][0]["type"],"web_search")
            self.assertEqual(body["input"][0]["content"][1]["type"],"input_image")
            self.assertNotIn('"id": 15',body["input"][0]["content"][0]["text"])
            self.assertFalse(body["store"])

    def test_only_native_reopened_citations_qualify(self):
        text="Photo type: mug\nPrices | Model X is offered at $20.00. [1]\n"
        annotation={"type":"url_citation","url":"https://market.example/x","start_index":text.index("[1]"),
                    "end_index":text.index("[1]")+3}
        response={"output":[{"type":"web_search_call"},{"type":"message","content":[
            {"type":"output_text","text":text,"annotations":[annotation]}]}]}
        photo,leads=ai.annotated_lines(response)
        self.assertEqual(photo,"mug")
        self.assertEqual(len(leads),1)
        heading,quote,url=leads[0]
        with patch.object(ai,"open_source",return_value={"url":url,"text":quote,"title":"Model X","checkedAt":"2026-12-08"}):
            self.assertEqual(ai.check_extract(heading,quote,url,product="Model X")["citation"]["dateKind"],"checked")
            with self.assertRaises(SourceError):
                ai.check_extract(heading,quote,url,product="Model X 750ml")
            with self.assertRaises(SourceError):
                ai.check_extract(heading,"Model X costs $30.00",url,product="Model X")
        response["output"] = response["output"][1:]
        self.assertEqual(ai.annotated_lines(response),("",[]))

    def test_sales_date_must_be_in_published_passage(self):
        passage="Model X reports 7 sold at $75."
        with patch.object(ai,"open_source",return_value={"url":"https://merchant.example/1","text":passage,
                  "title":"Model X","publicationDate":"2026-11-09","checkedAt":"2026-12-08"}):
            with self.assertRaises(SourceError):
                ai.check_extract("Prices",passage,"https://merchant.example/1",product="Model X")

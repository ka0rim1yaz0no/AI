# Named-product source and conversation audit

On 7 December 2026 UTC the public site lost the named handset in all four screenshot turns. A local candidate using the production frontend and live public sources retained **Huawei Mate 60 Pro in all four turns**. The eBay chat kept its channel through two consecutive import-cost follow-ups. The independent second chat retained its own channel selection.

| Exercise | Result |
| --- | --- |
| Existing Hostinger site, two private sessions, four sequential messages | Both named prompts asked for the product again. Both import-cost follow-ups returned the same gross-margin definition. All four produced zero sources. The sessions were removed after observation. |
| Deployed Hostinger release `20261207T182428Z-6a1efc9c`, 18:25 UTC, two fresh Chrome sessions | **34 of 34 checks passed.** All four screenshot turns stayed on the named product and correct channel. The first eBay answer displayed all three dated Huawei launch variants, Giztop’s out-of-stock notice and an SGD 2,030.00 retailer asking price for the cyan 12GB/512GB version. Four merchant color rows were retained. The eBay completed-sales page returned HTTP 403. The answer asked for an authorized sold-record export. Both disposable conversations were successfully deleted. |
| Local candidate, two separate Chrome contexts, 18:20 UTC | 38 of 38 checks passed. The two initial messages ran concurrently. One workspace completed a follow-up while the other displayed a simulated HTTP 429. The second user pressed **Retry message** and recovered the correct model, with one persisted copy of that turn. Replaying an accepted request returned its original job. |
| Local public-mode API and SQLite with a shared simulated IP | 48 completed questions succeeded across two signed sessions. Every job was private to its owner. A fourth simultaneous request by one owner received a temporary 429. Another workspace could submit. On a full queue the response included Retry-After and the same rejected request succeeded after a slot reopened. Inference was replaced with a deterministic reply only in this capacity test. |

The initial prompts differ only in the words “on ebay”. The two follow-ups are identical and contain no merchant, model or price. No test supplied a quantity, condition or storage. The candidate disclosed supplier quotation, freight, applicable duties, fees and completed destination sales as missing inputs. It kept shipment and profit totals open.

## Original records reopened

| Original source and locator | Observation | Proper use |
| --- | --- | --- |
| [Huawei Mainland China first-sale table](https://consumer.huawei.com/cn/support/content/zh-cn15967410/), exact Mate 60 Pro rows | 12GB + 256GB, CNY 6,499 at first sale on 8 September 2023. 12GB + 512GB, CNY 6,999 on 29 August 2023. 12GB + 1TB, CNY 7,999 on 8 September 2023. | Historical launch benchmarks for three separate variants. The user has not selected one. |
| [Huawei model-specific manual](https://consumer.huawei.com/cn/support/content/zh-cn15967849/), applicability panel | Huawei lists the ALN-AL00 and ALN-AL80 manual and separates the storage/network versions. | Confirm model family against the actual carton and label. A US radio grant requires a separate record. |
| [XTECHZ+ merchant product](https://www.xtechzplus.com/products/huawei-mate-60-pro-5g-dual-sim-12gb-512gb-china-version), Product → offers | Hostinger opened the page at 18:11:19 UTC. It declared new, in-stock China 12GB/512GB phones at **SGD 2,030**. The cyan SKU is XTM803891. Purple, black and silver each had their own SKU and variant link. The retailer declared price validity through 8 December 2027. Its robots policy allowed the exact product path. | Retail asking price in Singapore dollars at the observed time. The local candidate encountered HTTP 429 and reported that result. Fresh source availability depends on the requester and time. |
| [MIOT Store product](https://miot-store.com/products/huawei-mate-60-pro-12gb-512gb-screen-fingerprint-identification-6-69-inch-harmonyos-4-0-kirin-9000s-octa-core-up-to-2-62ghz-nfc-otg-not-support-google-playblack), SKU EDA005454301C | The search index advertised stock. The same Hostinger reader received HTTP 404 from the exact merchant path. | Exclude the cached figure from current offers. |
| [Giztop handset](https://www.giztop.com/huawei-mate-60-pro.html), exact title/SKU/stock message | The local candidate opened the merchant's source and read “Out of stock.” | Carry availability evidence without treating the listing as a usable current quotation. |
| [eBay completed listings](https://www.ebay.com/sch/i.html?_nkw=Huawei+Mate+60+Pro&LH_Sold=1&LH_Complete=1) and [selling fees](https://www.ebay.com/help/selling/fees/fees-sellers?id=4822) | The completed-item search returned HTTP 403 during the candidate run. The fee schedule yielded separate standard, eligible-store and category-specific rows and a fixed fee conditional on sale amount. | Request an authorized eBay Product Research export with paid amount, accepted-offer price, condition, shipping, destination and date. Select the actual seller plan and category before using a fee. |

## Checks beyond price

* US radio equipment eligibility affects whether the proposed eBay sale is feasible. A China release announcement establishes no US grant. Obtain the exact unit’s FCC ID, check its grant and current status, and resolve applicable import/marketing restrictions before relying on a US resale model. The FCC’s Huawei scope and its process for previously authorized equipment are documented in the original orders. [FCC 22-84, paragraphs 144–146](https://docs.fcc.gov/public/attachments/FCC-22-84A1.pdf) and [FCC 25-71](https://docs.fcc.gov/public/attachments/FCC-25-71A1.pdf)
* A phone retail weight or battery capacity cannot price a shipment. The battery transport rule identifies the product or battery model, test-report identification and date, and watt-hour rating in the required test summary. Request the matching summary and a carrier quote for the packed cartons, route and service. [49 CFR 173.185(a)(3)](https://www.ecfr.gov/current/title-49/section-173.185)
* Census publishes commodity-level monthly trade by origin and destination. Its developer guide requires an activated key for API queries. An official bilateral all-goods table can provide broad context without exposing a key. Product-level demand requires a scoped commodity observation and an appropriate unit. [Census monthly data and examples](https://www.census.gov/data/developers/data-sets/international-trade.html) and [Census API guide](https://www.census.gov/foreign-trade/reference/guides/Guide_to_International_Trade_Datasets.pdf)

The [directory inventory](directory-coverage.md) accounts for **all 37 operating references in eight research areas**. It records the route, actual research path and material evidence required for each. An explicit recheck now covers all eligible authorities within the requested scope. If an accessible result is missing, it can try additional published records within a fixed limit. Sign-in forms, quote portals and access challenges retain their access status. An opened guide remains distinct from a verified product record.

## Reproduction

Use the project dependencies, a local candidate server and an installed Chromium browser. On Windows PowerShell:

```powershell
$env:AISSISTLY_CHECK_SITE='http://127.0.0.1:8765'
$env:AISSISTLY_CHROME='C:/Program Files/Google/Chrome/Application/chrome.exe'
node tests/named-product-source-audit/audit.mjs candidate
python -m unittest discover -s server -p test_chat_capacity.py
python -m unittest discover -s server -p test_reference_recheck.py
```

The browser evidence is in live-results.json (local audit artifact), baseline-results.json (local audit artifact) and candidate-results.json (local audit artifact). Each includes the exact prompts, visible answers, dated original-record URLs and access outcomes, with private session and job identifiers omitted. The 429 was injected only for the staged browser retry. All publisher outcomes above came from ordinary source reads.

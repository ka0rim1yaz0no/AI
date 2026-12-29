# US customs estimates in Product data

China → USA product searches share one public tariff lookup for three hours per backend process. No API key or customer details are sent to USITC, USTR or CBP. The app reviews each live seller and eligible new-shopper selection independently. The comparison and CSV keep the estimated cost if duty is extra separate from confirmed ZIP totals. The US customs row retains its own preferred regular offer.

## Seller checks

The free US product feed supplies the selected SKU, price basis and shipping service. Where available, the reader also checks the product's official text description, subject to its access rules. It discards the signed link and description body. Images, generic marketing phrases and free shipping cannot establish who pays import duty.

Each review expires with its source. Its SKU, seller, price, service, destination and buyer eligibility must still match when displayed. US-wide shipping can support a scenario. A confirmed total requires a matching destination-specific record with reconciled goods, freight, tax and duty. The app ranks prepaid offers alongside checkouts with a separately stated duty amount. Promotions and unavailable warehouse options stay outside the regular ranking.

## Evidence and calculation

* [USITC release archive](https://www.usitc.gov/harmonized_tariff_information/hts/archive/list) supplies the current HTS edition, statistical descriptions, general column and Chapter 99 rates. Classification by name remains conditional.
* The [USTR search data](https://ustr.gov/themes/custom/ustr2021/tariff/hts_new.json) associates an eight-digit subheading with a China action. Missing, conflicting or compound rates require review.
* [CBP guidance](https://content.govdelivery.com/accounts/USDHSCBP/bulletins/421d887) supplies the July 2026 action. The service checks the agency attachment against the reviewed exclusion index. A product-specific or end-use exception requires review. It does not resolve every trade remedy, material or regulatory restriction.
* The one-unit calculation uses a current regular offer, separately stated freight for the same variant and ZIP, and checkout tax or supported general sales tax evidence. A Shopify quote with uncertain dispatch is a comparison under the assumption of Chinese manufacture and China dispatch. A public catalog price cannot establish a returning buyer's AliExpress price.
* [19 CFR 159.3](https://www.ecfr.gov/current/title-19/chapter-I/part-159/subpart-A/section-159.3) governs rounding of customs value for the single-rate invoice. Merchandise cost in the estimate keeps its original cents. The [FY 2027 fee schedule](https://www.govinfo.gov/content/pkg/FR-2026-07-31/html/2026-15530.htm) supports an additional automated informal entry scenario. Postal, courier, brokerage and formal entry fees can differ.

## Maintenance

Run `python scripts/build_cbpexclusions.py test-results/cbp-301.pdf --check` against the reviewed [CBP attachment](https://content.govdelivery.com/attachments/USDHSCBP/2026/07/23/file_attachments/3723786/Forced%20Labor%20HTS%20LIST.pdf). If CBP revises the attachment, review the actual headings and eligibility text before updating extraction and integrity checks. The PDF reader is used only for this maintenance step. Review the fee schedule for the next fiscal year before extending the entry scenario.

Run `python -m unittest test_us_customs test_ali_sourcing test_ali_regular test_affiliate_export` from `server/`. The live UI test from the workspace root is `node tests/auto-sourcing-live.mjs https://your-host customs-lowkit`. It submits just the model name and checks the arithmetic independently from the published table.

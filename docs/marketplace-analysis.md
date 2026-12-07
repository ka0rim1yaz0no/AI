# Marketplace analysis in the development branch

AI/SSISTLY uses the existing local Python server, SQLite database, React frontend and optional loopback model. This branch was developed for Assistly BPO Corporation. The app retains its existing header, footer and saved conversation format.

## Run locally

Use Node 22.12 or later and Python 3.10 or later. From the repository root run `npm ci`, `npm run build`, and `npm start`. Open the address printed by the server. These changes require no billing account, card, external model or new environment variable. Source availability depends on the publisher and the installation's network. The server can use the existing free SearXNG integration. [Local setup](../README.md) · [Marketplace access and optional merchant settings](../server/MARKETPLACES.md) · [Local model evaluation and operator review](../tools/ANALYST.md)

## Research a supplier

Enter **Find stainless steel bottle suppliers on Made-in-China**. Chat shows a supplier search for the product and candidate product links when public discovery succeeds. The audit guide helps check the company and scope of its inspection. A negotiated quotation establishes the offered price, tier, named place and expiry. AI/SSISTLY does not submit an RFQ, contact a supplier or place an order. [Made-in-China supplier audits](https://www.made-in-china.com/audited-suppliers/for-buyers/) · [Buyer services](https://www.made-in-china.com/tradeservice/main/)

Use **Download offer template** to compare written offers in chat. Attach the completed CSV or paste its header and rows. Reports retain the recorded price, quantity basis, observation date, terms, and the quote or transaction locator. Enter **Use supplier offer 2 for 24 units** to cost a qualifying USD or CNY quote. When quantity is omitted the app tests one unit against the quote. Freight, duties and supplier identity retain their own evidence requirements. [Blank CSV](../public/AISSISTLY-offer-template.csv)

Ask **What sources are available for Etsy?** to see the marketplace's individual reference records, supported uses, access limits and directory review date. **Compare Bose QC45 across Etsy and Amazon** starts product research for that model. Only an exact eligible record can establish a price on the requested marketplace. For an individual source that requires merchant access, a seller-authorized export can supply the underlying observations.

| Field | What to enter |
| --- | --- |
| `platform`, `seller_or_manufacturer`, `marketplace_country`, `variant` | The platform, seller, market and exact model, color and size on the record. The marketplace country describes the observed market. Record manufacturing origin separately for customs. |
| `permission_scope` | One of `own quote`, `authorized export`, `authorized capture`, or `own seller record`. Upload only the product and commercial fields needed for the comparison. |
| `price_basis` | `supplier quote`, `asking price`, or `completed sale`. Enter the pack total in the corresponding `wholesale_price`, `asking_price`, or `completed_sale_price` column. |
| `pricing_currency`, `pack_quantity` | Currency code and number of individual units covered by the price. Unit prices are rounded for display. Order totals use the original pack price. |
| `moq`, `bulk_tier` | Minimum order in individual units. A tier can be an exact quantity, a range such as `12-60`, or an open tier such as `120+`. |
| `capture_time`, `sale_date`, `quote_date`, `effective_end` | Use ISO dates. A completed sale needs the transaction date. Selecting a supplier quote requires a documented validity end, MOQ, eligible whole-pack quantity and applicable price tier. |
| `exact_listing_url`, `source_locator` | Underlying listing URL when available, and the quote ID, transaction ID or exact record locator. A private written quote can use its quote ID without a URL. |
| `condition`, `buyer_shipping`, `coupon_and_membership`, `tax_inclusion` | State the documented terms for retail comparisons. Record any delivery area, named place, discount qualification and tax basis explicitly. |

Each import supports up to 60 offers within the chat attachment limit. The app calculates minimum, median and maximum per-unit prices where current observations match in the destination market, variant, identifier, pack, condition, currency, price basis and delivery/tax terms. Retail observations used for those statistics cover the preceding seven days. Conflicting observations stay visible with their source locators. A price observation count describes the sample, not total sales or market share.

## Investment decisions

In the product report, expand **Opportunity score**. Each scenario has its own weights. Demand, competitive position and the other qualitative ratings require an analyst's rating, source, reason and review validity. Contribution margin and budget coverage derive from the scenario. The score displays its coverage and each factor's contribution. The decision still requires the existing financial and verification checks. An incomplete score can coexist with a valid calculation for a known cost.

The calculator supports dated customs and fee schedules, including quantity charges and fee tiers. The exact marketplace, destination, category, seller plan, fulfillment, classification and effective dates determine which schedule applies. Written rate evidence is required where a public source does not establish a total. [Order economics and fee schedules](order-economics.md) · [Carrier rate worksheets](../server/FREIGHT.md)

## Verification and remaining coverage

The original trade directory, training sourcebook, and both marketplace directory files matched the supplied downloads byte for byte. The separately named accuracy upgrade pack, implementation guide, and additional economics test file were unavailable in the project and supplied resources. The repository includes independent tests with known amounts for pack normalization, quote expiration, currency rounding, tariffs, marketplace fees, margins and changing shipment quantities.

On December 8, 2026 (Manila), live Made-in-China discovery checks covered stainless steel water bottles, canvas tote bags, and mechanical keyboards. Public search returned HTTP 202. The branch returned the official product-specific supplier search link in each case and recorded the failed lookup. Those checks established no supplier price, stock or sales count. Free live tests of other sources returned a Pololu US asking price and a dated Montgomery County beverage sales record. Buyer shipping and total import profit still depend on the exact shipment, charges and selling conditions. [Product-by-product live results and citations](../tools/ANALYST.md)

| Acceptance check | Result on the development branch |
| --- | --- |
| Backend unit and integration suite | 468 passed |
| Additional analyst arithmetic and advice tests | 24 passed |
| JavaScript economics and opportunity-scoring tests | 26 passed |
| Desktop and mobile browser workflows | 33 passed, including supplier CSV upload, evidence display, saved history and report edits |
| Independent analyst evaluation | 51 cases passed all 150 criteria |
| Local HTTP concurrency | Six simultaneous workspaces received the six expected answers and saved six conversations without duplicate turns |

The browser and calculation suites use controlled fixtures. The live checks above report what publishers returned during the test. Production access and deployment require a separate owner decision.

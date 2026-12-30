# Marketplace price search on Hostinger

## Comparing AliExpress and Alibaba.com checkouts

Public catalog mode is the default. Both Omkar readers are disabled, including their usage checks. A saved key alone cannot start them. The optional integrations below require explicit server configuration with `AISSISTLY_ENABLE_OMKAR=1` and a valid key.

### Finding duty-paid quotes without a buyer session

The product-name search uses public seller pages for both marketplaces. It can find a page by an exact item or SKU identifier even if the indexed title is translated. A separate model-family search checks store pages that publish their shipping terms only in structured data. Index excerpts can rule out parts-only listings but never supply prices. A saved SKU is an identity hint and does not renew a previous price.

On a seller page the reader follows either a Product's offers or a single standalone Offer pointing back to the Product through a unique local `itemOffered` reference. A missing forward link may be resolved this way. An ambiguous or broken link cannot be repaired by matching a price or SKU alone. Source links and record locations stay attached to the original fields.

Only comparable quotes with an exact option, merchant, quantity, current price, matching destination and explicit shipping, duty and tax coverage qualify for the duty-paid comparison. The lowest result is scoped to qualifying records found. A seller quote is distinct from a verified checkout. If no qualifying record is published, the UI keeps dated item observations and conditional cost scenarios separate. No marketplace login, browser connection or private cart is used for these searches.

The supplier pass can reuse public product URLs found within the previous 24 hours when new results leave page slots open. The existing SQLite cache stores a hashed product key, a URL without query parameters and its discovery time. Each recovered page must be read again for this request. An old price or delivery promise cannot fill a missing field. The seller checks panel counts requests separately from verified totals.

Some merchants publish delivery zones as explicit US postal prefixes. The reader checks literal three- or four-digit prefixes against the requested ZIP while preserving excluded areas. This establishes geographic coverage only. Prepaid duty still requires explicit seller evidence for this order.

US coupons appear only when the public tracker shows the same SKU, base price, code and discounted amount as the promotion schedule. A scheduled coupon stays separate from regular pricing, landed cost and profit. Its start and expiration can trigger a refresh while the page is open. A discount remains conditional until accepted at checkout.

Without that integration, Alibaba.com discovery quotes individual product terms and filters the result URLs to recognized listing and supplier paths. A broader model family can locate a supplier but is labeled separately. An indexed excerpt cannot supply a price. The manufacturer catalog reader checks published records for the Alibaba item ID, SKU, chosen option, maker identity, origin, availability, quantity tier and MOQ. Its price and minimum order point to the maker's page. A published duty-paid shipping service must also match the order and destination before it can supply a delivered quote. This route does not access an account or place orders.

For a China-to-US AliExpress offer, AI/SSISTLY first checks the exact option's price label, the selected shipping service, US duty specifications and public seller terms. A label that explicitly includes import charges can establish coverage for that offer. A tax estimate cannot establish prepaid duty. Contradictory duty terms prevent an inclusion claim.

If coverage remains unknown on a one-unit offer, the app checks the selected service code against the US row in [AliExpress's logistics agreement, Annex 6](https://cdn.contract.alibaba.com/terms/b_platform_service_agreement/20240710161002714/20240710161002714.html). Sections 2.4 and 3.19 describe participation and the scope of the service. Membership alone cannot establish whether a particular price includes duty. Sellers can also arrange separate clearance. This information never changes a subtotal, a profit calculation or the winning seller.

The server shares this public reference across searches for up to three hours. It sends no buyer or product information to the agreement host. A blocked, malformed or missing table leaves the service check off the offer. To test the live display, enable CHECK_ROUTE alongside CHECK_SELLERS and PORTLAND_TEST in tests/alibaba-coverage-live.mjs for an offer that has a selected route and unresolved duty.

The interactive US search also checks AliExpress Choice for additional sellers. Each listing must pass the original product and variant checks. Choice and duty-related keywords help select which listings to open within the existing twelve-listing limit. Repeat searches keep prior exact matches and prioritize new candidates over previously inspected misses. An alternative shipping service can win only with a matching current seller-published DDP schedule for the exact option, ZIP, quantity, shipping method and charges. The five-store dropdown reserves a slot for the lowest qualifying duty-paid quote. A second offer from one seller keeps its own link.

When enabled, the [AliExpress reader](https://www.omkar.cloud/tools/aliexpress-scraper-api/playground) can select the US market. The [Alibaba.com reader](https://www.omkar.cloud/tools/alibaba-scraper/playground) can select USD. Neither reader has a buyer checkout or a ZIP input. No payment, cart change, address or buyer login is sent by the catalog search.

The app displays the lowest qualifying cost within the checked sellers on each platform. A cross-marketplace checkout winner requires two reconciled checkouts for the same selection, pack, quantity and ZIP. DDP seller quotes, duty scenarios, promotions and references have separate labels. A model with no explicit plug confirmation can be shown as a reference for an explicit plug request. A conflicting plug is excluded.

The optional server-only Alibaba.com receipt importer reads `/var/lib/aissistly/alibaba-checkouts.json` on each comparison. It does not fetch a private cart. When no authorized source supplies this file, the app retains public offers and seller quotes. Keep raw receipts, addresses, account information, tokens, buyer-specific discounts and checkout URLs out of this feed. Restrict writes to the trusted operator. Only public terms authorized for sharing across users qualify.

The file is a JSON array of up to 1,000 records and 1 MB. The expected fields are

* `marketplace` = `Alibaba.com`, `publicTerms` = true, `priceBasis` = `regular`, `currency` = `USD`, `shipsFrom` = `CN`, `destination` = `US`, and `postalCode` as a five-digit string.
* `listingId` and `sku` as strings, `url` as the public Alibaba.com item URL, `seller`, `variant`, `unit`, integer `packQuantity` and integer `quantity`, all matching the current available item.
* `checkedAt` as a timezone-qualified timestamp, `service` as the public shipping service and `dutyIncluded` as a boolean. `goodsTotal`, `shipping`, `tax`, `duty` and `total` must be two-decimal USD strings. Only a documented zero may use `"0.00"`. A bundled duty has no separately charged duty.

The latest consistent receipt per service expires in at most 15 minutes. Totals must reconcile exactly. Checkout data is applied after the public catalog cache, so a cached SKU cannot carry a previous ZIP or renew an expired charge. An operator feed verifies the matching and arithmetic of an authorized record. It cannot independently authenticate the source document.

## Free AliExpress checks

The public lookup can check exact option IDs in the existing free search index when the listing-ID search has no duty declaration. Only the public numeric identifiers go into this follow-up search. Seller pages still need to match the exact item, option, seller, terms and destination. A country-wide delivery rate cannot establish a ZIP-specific checkout.

The same store may sell the same model under more than one listing. Tied results show their SKU IDs. While a checkout tab is connected, a refresh keeps the previously matched SKU if it still ties for first under the same terms. A lower comparable offer or stronger evidence can change the ranking. Duty coverage stays with the exact option that supplied it.

If a shopper connects an AliExpress checkout tab, the browser reads the visible summary locally when the shopper returns, when the offer changes and when a private result expires. A fresh quote requires two matching reads, a matching price and quantity, the requested shipping ZIP, explicit import charges and a reconciled USD total. A cheaper or more expensive preview with included duty appears as a price difference only. It cannot establish the regular offer's duty status and invalidates a previous private quote for that selection. Closing the tab, reloading the app or stopping sharing ends the connection. No account credentials, street addresses or images are sent to the server.

The price comparison checks duty for each seller, SKU, service and destination. A reconciled checkout or published ZIP total already accounts for duty. Explicit inclusion means no additional buyer duty. Explicit buyer liability permits one tariff estimate. When the seller gives no definitive terms, the dropdown shows the known subtotal and labels duty as unconfirmed. The tariff scenario stays separate from seller ranking and profit. The server's `withDuty` field retains that scenario for earlier reports. Use `dutyStatus` and `comparisonAmount` for the current comparison and `ifDutyExtra` only for the alternative cost if separately billed.

The [Omkar Free plan](https://www.omkar.cloud/tools/aliexpress-scraper-api/pricing) listed 1,000 requests per month on 21 December 2026. The server checks plan, status and remaining allowance before search or product detail calls. It uses the smaller of the active allowance and that published limit. A search can check several products. An exhausted account pauses for five minutes before the next usage check. The app never switches to a paid plan.

Ordinary searches and AliExpress-only searches can use the free public catalog. The server keeps up to 256 sets of public seller, item and option identifiers indexed by a digest of the product name. General discovery uses the last seven days. Public trackers can reopen identifiers for up to 30 days. No prices, shipping charges, buyer details or checkout terms enter this index.

ChartBuy must match the listing, SKU, title and store or supply an explicit option. The app compares the visible returning-member price and date with the structured offer. A different canonical URL or a conflicting selection disqualifies the record. Product data shows observations under seven days old that were checked within the last hour. A temporary rate limit may preserve a valid observation until its original expiry. OneFindMe ads, DipScout listing checks and welcome prices remain separate. Country shipping is a comparison only. Duty scenarios require the same SKU, price and destination, and stay out of checkout totals and profit.

For a store outside mainland China dispatching a China-origin item, the comparison can use a seller-published duty-paid offer matching the live store, SKU, unit price, service, shipping charge, quantity and ZIP. The total must reconcile with tax and every record must still be current. This cannot qualify a store as a mainland manufacturer. Regular and new-shopper prices never share duty evidence.

## Selecting China suppliers

For China → USA, the AliExpress supplier list requires mainland seller evidence and a separate mainland shipping origin for the selected item. A matched manufacturer declaration also needs a manufacturer address, the product origin, and an exact seller or shop identity. A store name, brand, US storefront or price in USD cannot establish those facts. The app checks these records after resolving the product name, including names obtained from photos.

Manufacturers appear first. Each group ranks complete offers before item-only prices. The lowest delivered cost covers both groups and may come from a store. Only a current checkout or an in-stock, SKU-specific public seller offer with matching order quantity, ZIP, freight, tax and duty coverage qualifies. An inclusive charge remains labeled as included. Bulk order totals never become single-unit costs.

Public option tables supply dated seller and dispatch leads. They cannot supply a checkout total. Other AliExpress asking prices and deliveries from other marketplaces appear in competitor analysis. Where a competing merchant's warehouse is unknown, a duty-inclusive delivery estimate from that merchant stays separate from the China supplier comparison.

## Free delivery checks without affiliate credentials

For China → USA product searches, check the primary AliExpress observations and seller declarations for a complete delivery first. If no total qualifies, the app reuses the original OneFindMe batch, inspects up to six additional public option tables, and checks the additional factory results for AliExpress declarations. It can reuse a seller's product page already opened during a Shopify or independent merchant comparison. Only an offer explicitly linking to the same AliExpress SKU can supply its price and delivery terms. The page's own retail shipping rate never carries over.

When time remains, the local search index checks groups of public item IDs for matching independent seller pages. Up to four additional distinct sites can be opened. A search result, an option table and an advertised shipping banner stay outside the checkout calculation. The app shares a time limit across these checks. The normal product response returns the supplemental factory result so the browser can reuse it. Strict source-only requests and unattended refreshes stay outside the on-demand third-party expansion.

For ZIP 97201, the current [Oregon general tax rule](https://www.oregon.gov/dor/programs/businesses/Pages/sales-tax.aspx) can cover an absent sales-tax field on eligible goods. The amount is labeled as a state-rule calculation. It cannot replace a malformed tax quote, a special tax, international freight or evidence of duty payment.

Run `node tests/auto-sourcing-live.mjs https://your-host delivery-lowkit` to check a name-only search. Other cases include `delivery-lowkeys`, `delivery-lows`, `delivery-lowmugs` and `delivery-lowbeauty`. Verify the number of candidate stores, record dates, location evidence and the separate count of qualified totals. Passing a live test does not imply a merchant published all charges.

## Comparing the lowest prices

For US searches, Product data ranks up to five eligible AliExpress stores by advertised USD price and displays competitor asking prices separately. A user search or manual refresh can request one [OneFindMe search](https://onefindme.com/openapi.json) covering up to 20 AliExpress results and a separate eBay sample. These results expire after 15 minutes. Scheduled refreshes skip this service. The official feed takes precedence for duplicate eBay items.

Every displayed price links to the listing. A store can offer multiple variants under one item ID. A past option match helps identify the listing but cannot prove the current price of that option. Known welcome offers, unconfirmed related models and conflicting observations cannot win the regular-price comparison. An advertised minimum may still be conditional. Compare pack sizes, options and shipping before ordering.

The retail panel ranks item prices, item plus published US shipping, and ZIP-specific subtotals separately. Each subtotal must reconcile to the cent on a single offer. No asking price counts as a completed sale. No missing shipping, tax or duty is filled with zero.

## Regular prices after a welcome offer

For ordinary US sourcing, a selected option marked as a new-shopper deal triggers parallel searches of other AliExpress stores via ChartBuy and [OneFindMe](https://onefindme.com/openapi.json). OneFindMe receives a filtered product label and US market, without a photo, ZIP or account details. Searches share in-flight requests and respect backoff. Neither discovery source proves what a returning buyer would pay at checkout.

The AliExpress item minimum is selected before collapsing multiple offers from one shop or applying the five-seller display limit. Each option has its own minimum, including stores registered outside mainland China that ship from China. The selected variant controls both price links. Shipping and confirmed delivered totals retain independent rankings. The lowest item amount never substitutes for a checkout total.

For AliExpress-only US searches, the app checks AliExpress option records and skips competitor catalogs. If the free option allowance has run out and no live price was returned, an interactive search can use the AliExpress listing section of the OneFindMe response. It ignores all other marketplaces. The ad links to the product page. Previously observed SKU links are labeled separately, even if several SKUs have the same variant name. Scheduled rechecks do not query OneFindMe.

The server checks indexed Melovo option tables against the requested product, origin and exact option values. Product links from other stores without an option match are shown separately. The comparison separates new-shopper deals, unclear eligibility, published regular item prices and full quotes. It excludes crossed-out reference prices. Each regular total needs a current, consistent breakdown for the same SKU, quantity and ZIP. General Oregon sales tax and free shipping do not establish duty treatment.

The private storefront feed accepts explicit `eligibility` values of `regular`, `new shoppers` or `displayed`. Use `shipsFrom: "CN"` only for evidence of shipment from mainland China. For a page-wide shipping banner, use `shippingScope: "listing"` and include the numeric SKU and a directly observed US or global ID. These rows stay separate from checkout and profit. Store observations expire after at most an hour. Reopening an index does not renew an old observation. The free app has no signed-in buyer checkout service. It can only rank delivered offers when the necessary evidence is provided.

## Exact options and expiry

The app rechecks prices while the results view is open and online. It catches up on return. It does not run a background crawler for inactive users. A store check lasts at most one hour. A published `promotionEndsAt` with a time zone shortens that window. The clock tracks evidence freshness and cannot tell when a seller will stop running a discount.

The same workflow handles a product name or a name obtained from a photo. Where an observation includes a regional item, global item and numeric `sku`, ChartBuy must match the global ID, SKU, seller and title. The independent Melovo lookup matches the requested options in a single row from the same listing. DipScout supplies a separate listing-level check. Public catalog coverage varies. No tracker supplies proof of checkout freight or duty. A fresh comparison cannot inherit shipping from an older offer. A crossed-out list price cannot replace a promotion.

The storefront adapter shows past evidence for at most 24 hours and can reuse public identity fields alone for up to 90 days. It checks again after 15 minutes while an expired observation is visible. For a one-unit Portland observation, an optional checkout breakdown must include the same SKU, destination postal code and USD amounts for tax, duty and total. Its total must reconcile to the cent with the item and freight. Missing duty cannot be inferred from free shipping or Oregon's general sales tax. The adapter does not sign into buyer accounts or make purchases.

The regular chat and Product Analyst can search AliExpress and six U.S. competitor sources. The search covers USD item prices for U.S. buyers. The lowest and median figures apply to the listings in that search. A price gap uses the lowest matched manufacturer offer when one qualifies, otherwise the lowest eligible marketplace listing. Freight, import duty, selling fees and ads require separate evidence.

## How to read China manufacturer results

The app searches for a product page on the manufacturer's own site. A qualifying page must identify the maker, give a mainland Chinese address and declare Chinese origin for the product. The page must also identify the manufacturer as seller of the exact AliExpress item or link both that item and the matching numeric shop ID. Conflicting identities and incompatible pack sizes disqualify a price. This is a manufacturer declaration. It does not establish an independent factory inspection or the shipping origin of an individual parcel.

An item header check must succeed before a price can appear under China manufacturers. The app hides invalid links and HTTP 404 or 410 responses. It can retry skipped addresses once within the original lookup deadline. A successful HTTP response does not establish stock, checkout eligibility or price. The separate marketplace list shows other prices with their source dates. An expired promotional export cannot supply a current price.

## AliExpress product prices and eligibility

The price panel separates three different kinds of evidence.

- A US storefront observation records a single selected variant, the displayed store, shipping to the indicated city, and any new-shopper or purchase limit. The optional private operator file `/var/lib/aissistly/affiliate-storefront.json` contains only dated public fields. Observations expire in an hour. The current format supports Portland, OR for one unit. A city-level offer cannot establish a ZIP-specific total. A store page with a first-purchase condition cannot supply a general acquisition cost.
- The signed API is preferred for automatic primary offers. Ad Center exports are short-lived promotional samples. For up to one day after the observation an expired row can supply an item title and link only. Opening or refreshing the report never renews the price.
- When official results are missing or limited to an export, standard China to US searches also compare independent AliExpress records from ChartBuy and Kubabu. The adapters read permitted product pages and public directories with bounded requests and caching. Strict AliExpress-only searches skip independent catalogs. The catalog match uses the product name or photo-derived name locally. ChartBuy supplies an offer date and a SKU. Kubabu supplies a page update date only. Both dates must fall within 14 days. Conflicting reports are shown separately and excluded from the lowest price. A tracked price cannot establish the seller's country, delivery eligibility, checkout total, profit or a completed sale.

The lowest price is specific to the listings found and their pack sizes. Catalog coverage varies. Direct AliExpress links can redirect by region. Set the storefront to the intended destination when checking the price. For a live rendering check use `node tests/factory-table-live.mjs https://your-host "product name" --aliexpress`.

For Shopify the app checks up to three distinct merchant sites, starting with the lowest item price and the lowest price with shipping. Checks use the remaining lookup time and respect merchant crawl rules. The app removes HTTP 404 and 410 links before ranking, labels inconclusive checks and offers an alternate listing when one responds. The alternate can differ in size or pack.

For photos the local model reads the visible product category and legible labels. A compatible caption can refine the query. A conflicting caption and photo pause the search for the user to choose the intended product. Image results are possible matches.

## Factory price and minimum order

When the China-to-US search has no manufacturer-backed AliExpress price, the regular chat and Product Analyst check Shopify, Amazon, eBay, TikTok Shop and Etsy. Explicit AliExpress-only requests stay within their selected source. The extra checks use the same public product identity for names and photos. No image bytes, customer details or shipping address go into the link index query.

The app uses the existing permitted catalog feeds and a limited public web index lookup per marketplace. The latter returns navigation leads only. Missing provider access, empty samples and timeouts remain visible in the marketplace checks in Product data. The search can inspect up to three independent Shopify storefronts within a shared time limit. It requires the item, selected variant, manufacturer, seller and origin to agree. For marketplace offers published in a manufacturer catalog the supplier must identify itself as the seller on the product record and declare the order floor. The linked offer may change at checkout.

The factory comparison uses the manufacturer's opening quantity unless the search specifies a quantity. A pack count or a price tier cannot establish an MOQ. Only comparable variants with matching units, quantity, market and terms can have a lowest-price winner. Published factory guides remain separate and ranges retain both endpoints. Subtotals include merchandise only.

Run `python tests/marketplace-ranking-live.py --base https://your-host --mode chat "product name"` to test a named search through the report and prices endpoints. Run `python tests/photo-search-live.py --base https://your-host` for photo and conflicting-caption checks using the public sample images. Both create test jobs on that host.

## Where the credentials go

Connect to the existing VPS and use `sudoedit /etc/aissistly/app.env`. The existing `aissistly.service` loads this environment file. Enter the provider-issued values there, with one assignment per line. Keep it owned by root with mode `0600`. After saving, run `sudo systemctl restart aissistly`. In the app, enter a product name and use **Refresh** to check each connection.

### AliExpress

Get the app key and secret for an Affiliate app with permission to call `aliexpress.affiliate.product.query`. Create or select the publisher's tracking ID in the AliExpress Portals account. This method uses signed application credentials and a publisher tracking ID. A buyer login alone cannot issue a signed Affiliate request. [Affiliate application guide](https://openservice.aliexpress.com/doc/doc.htm?docId=1391) · [AliExpress Portals](https://portals.aliexpress.com/) · [Gateway](https://openservice.aliexpress.com/doc/doc.htm?docId=1388) · [Request signing](https://openservice.aliexpress.com/doc/doc.htm?docId=1386) · [Product query reference](https://developer.alibaba.com/docs/api.htm?apiId=45803)

```dotenv
ALIEXPRESS_APP_KEY=
ALIEXPRESS_APP_SECRET=
ALIEXPRESS_TRACKING_ID=
```

The backend requests up to three 50-item pages, with US delivery, USD, English and ascending item price. It filters and de-duplicates the returned offers before displaying the five least expensive matches. Feedback and 30-day sales appear when published. Destination tax treatment can affect the displayed item price. Shipping, duty and checkout totals require separate evidence. The official schema marks the product query as free of API charges. [AliExpress product query schema](https://openservice.aliexpress.com/handler/share/apidoc/getApi.json?path=aliexpress.affiliate.product.query&methodType=GET%2FPOST)

If the live query omits a price, the backend can recheck a matching product ID using the free [product details service](https://openservice.aliexpress.com/handler/share/apidoc/getApi.json?path=aliexpress.affiliate.productdetail.get&methodType=GET%2FPOST). If a successful query has no matching prices, it can check [hot products](https://openservice.aliexpress.com/handler/share/apidoc/getApi.json?path=aliexpress.affiliate.hotproduct.query&methodType=GET%2FPOST). The methods share a deadline and need an approved app. A partial response keeps the matching rows from completed pages with a warning.

### Optional dated US Ad Center batches

While there is no signed price connection, the app automatically searches any current US/USD Ad Center batches for the requested product. It uses each export's original check time and stops using it after one hour. Refresh cannot extend this period. Without the API, an export cannot renew itself or cover products absent from the file. An indexed item link alone never supplies a price.

An operator can use the official AliExpress Ad Center **Export selected** action for multiple categories at once, with ship-to United States and USD, and then run the following from the local project folder. Use the timestamp of the original observation including its actual UTC offset. The original workbook stays local. Install the free xlrd package in the local Python environment or in `.aissistly/xls-reader`.

```powershell
.\deploy\import-affiliate.ps1 -Target $env:AISSISTLY_SSH_TARGET -Workbook $Workbook -Market US -CheckedAt $OriginalCheckTime
```

SSH sends only the normalized public offer fields. The backend looks in `/var/lib/aissistly/affiliate-exports` outside the public web root. It reads up to 16 batches, picks the newest observation per product ID, and excludes conflicting same-time rows. The discount price is a promotion for a listing. Sales180Day is separate from the live API's 30-day field. Shipping, current eligibility, selected variant, import tax, and final checkout price require their own evidence.

### Manufacturer pricing

All China-to-US product lookups also search for makers unless the customer explicitly requests AliExpress only. For example, “Find the lowest factory price for insulated bottles” begins a search for insulated bottles. Without an explicit order size, each published opening tier is checked separately from the one-unit retail comparison.

A manufacturer offer requires a product-level maker declaration, a matching seller, evidence of a Chinese address or origin, and a current product record. The price comparison groups the same product identity, selling unit, pack, currency, terms and quantity. If terms or identity are unclear it keeps the records separate. A company declaring factory ownership may still sell other manufacturers' goods, so its guides and price ranges remain indicative. Resellers appear separately. The merchandise subtotal never includes an assumed freight or tax figure.

Run `python tests/marketplace-ranking-live.py --base https://your-host --mode analyst "travel mug" "tent pegs"` for a live check of product routing, listing links, retail prices, shipping calculations and any available factory subtotals.

### Competitor sources

| Source | Server settings | Where to obtain access |
| --- | --- | --- |
| Shopify | Search works without credentials. Optionally set `SHOPIFY_CATALOG_CLIENT_ID` and `SHOPIFY_CATALOG_CLIENT_SECRET` together for authenticated catalog limits. | Shopify Dev Dashboard → Catalogs → Get an API key. [Catalog guide](https://shop.dev/docs/catalog-api) |
| Amazon | `AMAZON_CREATORS_CLIENT_ID`, `AMAZON_CREATORS_CLIENT_SECRET`, `AMAZON_PARTNER_TAG` | Use U.S. Creators API credentials for version 3.1 and the site's Associates tag. With Amazon's written authorization for this app's featured-offer analysis and comparison display, set `AMAZON_ANALYTICS_APPROVED=true`. [Creators API guide](https://affiliate-program.amazon.com/creatorsapi/docs/en-us/get-started/using-curl) · [Program policies](https://affiliate-program.amazon.com/help/operating/policies) |
| eBay | `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET`. The existing integration also supports `AISSISTLY_EBAY_BROWSE_TOKEN`. | Use the App ID and Cert ID of the authorized **production** keyset in the eBay Developers Program. [eBay credentials](https://developer.ebay.com/api-docs/static/oauth-credentials.html) · [Existing Hostinger setup](EBAY.md) |
| TikTok Shop | No credentials. The row opens the product search. | [TikTok Shop](https://www.tiktok.com/shop) |
| Walmart | `WALMART_CONSUMER_ID`, `WALMART_KEY_VERSION`, `WALMART_PRIVATE_KEY_PATH` | Register the app and public signing key with Walmart I/O. Store the RSA private PEM outside the repository in a directory readable by the service account, e.g. under `/etc/aissistly/` with owner root, group aissistly and mode `0640`. The backend uses OpenSSL to sign the request. Set `WALMART_ANALYTICS_APPROVED=true` once Walmart authorizes this use. [Onboarding](https://www.walmart.io/onboarding) · [Signed requests](https://walmart.io/docs/affiliates/v1/additional-headers) · [Access terms](https://walmart.io/termsandcondition) |
| Etsy | `ETSY_KEYSTRING`, `ETSY_SHARED_SECRET` | Get the Etsy Open API v3 application keystring and shared secret. Set `ETSY_ANALYTICS_APPROVED=true` once Etsy authorizes analytics in writing. [Authentication](https://developers.etsy.com/documentation/essentials/authentication/) · [API terms](https://www.etsy.com/legal/api/) |

Missing keys and refused requests have separate statuses. Each marketplace retains its own product-search link. An unsuccessful AliExpress price search also tries the existing public link index for exact item URLs. Those links display **price not verified**.

## Freshness and verification

An AliExpress API result may be reused for up to ten minutes and retains its source check time. **Refresh** fetches it again. Competitor prices are fetched on each search. Chat history stores the search name for the price tables. Opening an earlier table requests observations again.

For the US market the [Shopify Global Catalog](https://shopify.dev/docs/agents/catalog/global-catalog) can supply an estimated shipping option to a ZIP for one offered package. The app compares the item alone and the item plus shipping separately. The displayed default ZIP is Portland 97201. These estimates exclude tax and do not establish international freight. Marketplace medians describe the returned retail sample. A supplier-to-retail gap requires the same identity, package and condition.

To test the local candidate with real marketplace data and a temporary chat database, run `python tests/marketplace-prices-live.py --chat` from the project root. The command prints the checked time, source status, sample size, lowest listing, and median for each name. Use `--base https://your-host` to test an installed release. Authenticated providers require their server settings for a live integration test.

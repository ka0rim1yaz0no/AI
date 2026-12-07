# AI/SSISTLY marketplace sources

The supplied JSON and CSV contain the same 101 reference records for 42 platforms. The application loads the JSON locally. Each record has its original URL, source ID, geographic scope, access class, supported uses, limitations and directory review date. Open `/api/marketplaces` on your running installation for the complete source and access matrix. A directory review date describes the directory. Each price, sale or quote in a report needs its own dated evidence.

## Available routes

| Source | What this installation can do | Scope |
| --- | --- | --- |
| Made-in-China | Select it by name or public product URL. The app searches a public index for up to three candidate product links and provides an official supplier search prefilled with the product name. It links the audit guide and the RFQ process. | Addresses are leads. Legal identity, manufacturing capability, certificates, MOQ, tiers, freight and price need the corresponding authorized record. |
| eBay | Existing public category and listing routes and free operator-authorized Browse, when available. | A chart position, active offer and estimated listing count retain separate meanings and periods. |
| Taobao, Tmall, JD | Existing readers of dated published chart samples and permitted exports. | Each sample has its originating publisher, marketplace, coverage and observation window. Default installations have no merchant account access. |
| Shopify and independent merchants | Eligible storefront and exact listing readers retain the public variant, price, availability and stated conditions. | The existing eligible catalog searches have bounded scopes. Private orders require authorized exports. |
| WooCommerce | Search explicitly configured merchants' public Store APIs and reopen a matching individual product. | The report shows the publisher's exact currency and minor-unit precision, SKU, stock and price. Each read uses the market configured for the storefront. |
| Other listed platforms | Account, research, pricing, supplier and permission references selected by product category, business model, country and budget. The app accepts authorized evidence for comparison. | See each reference's `access`, `can_support` and `limitations` fields. Availability of platform documentation does not establish production API entitlement. |

## Made-in-China

For example, enter `Find suppliers for insulated water bottles on Made-in-China`. A public index may decline a lookup. The named official supplier search works independently. An exact product URL supplied by the user remains labeled as a user-provided link. The app does not send an RFQ, contact sellers, harvest supplier details, read login-only pages or assign sales and prices to directory links. [Publisher's official linking instructions](https://www.made-in-china.com/aboutus/linktous/) · [Supplier audit guide](https://www.made-in-china.com/audited-suppliers/for-buyers/) · [Easy Sourcing](https://sourcing.made-in-china.com/easy-sourcing-service.html) · [Publisher's declaration](https://www.made-in-china.com/help/declaration/)

## Optional WooCommerce merchants

Use your own storefront or a merchant that authorizes this application to display its public catalog prices and retain the cited observations. Set the following environment variable before starting the server. Replace the example origin with the merchant's actual HTTPS origin and select `US` or `CN` for the storefront's buyer market.

```powershell
$env:AISSISTLY_WOO_STORES = '{"https://shop.example.org":"US"}'
```

The default value is an empty object. No API key or credit card is required. The public product route uses read-only calls with a six-second per-store deadline. The app considers up to two configured stores per market and three search results per store, then reopens one matching single-variant product record. Ambiguous, conditional, password-protected, out-of-stock and mismatched offers are excluded. The app allows one in-flight lookup per store and pauses that store for 60 seconds after a 401, 403 or 429. A published asking price can support a destination comparison. Import freight, taxes and completed sales require separate records. [Store API and access scope](https://developer.woocommerce.com/docs/apis/store-api/) · [Product record fields](https://developer.woocommerce.com/docs/apis/store-api/resources-endpoints/products/)

## Verify locally

From the repository root, run `python -m unittest discover -s server -p "test_marketplace_directory.py" -v`. The suite verifies JSON/CSV parity, country and business-model routing, source permissions and redirects, exact product reopening, currency scaling, refused-source cooldown and the distinction between a supplier lead and a written quote.

# eBay Browse production access for AI/SSISTLY

AI/SSISTLY uses public eBay category charts by default. The optional Browse integration reads precise eBay US fixed-price listing records. Its three figures are the seller’s asking price, shipping for one listing unit to ZIP 10001, and eBay’s estimated quantity sold when supplied. The API’s estimate has no published measurement window. Import freight requires a separate carrier quote for the actual shipment.

TradeLane makes a separate one-unit request for Portland, Oregon 97201. It calculates landed cost only when the exact listing meets the destination, variant, stock and published duty-paid shipping requirements. It uses independently verified completed sales for resale analysis.

## Apply through eBay

1. Sign in to the [eBay Developers Program](https://developer.ebay.com/) and [eBay Partner Network](https://partnernetwork.ebay.com/). Use the owner’s own eBay account.
2. Open the [Buy API questionnaire](https://partnernetwork.ebay.com/page/developer-questionnaire). Use the public [AI/SSISTLY app](https://aissistly.srv1624366.hstgr.cloud/) and your verified owner and business details. Supply screenshots of the product results and evidence screen plus the data flow. The questionnaire asks for the production App ID. The Cert ID stays private.
3. After EPN approval, follow eBay’s [production access process](https://www.developer.ebay.com/api-docs/buy/buy-requirements.html#production-access-process) for the Developer Support review and approved production keyset. eBay lists a free Browse tier and a free Application Growth Check. Confirm that any terms for this particular use fit your zero-extra-cost requirement before activation. [Free-tier guidance](https://partnernetwork.ebay.com/solutions/step-4-optimizing-and-automating) · [Application Growth Check](https://developer.ebay.com/develop/get-started/application-growth-check)

Use this description as a starting point for the application.

> AI/SSISTLY is a public import-research workspace for China and the United States. When a user selects a product or category, the proposed integration would search eBay US Browse and open individual item records. The workspace would display listing-level asking prices, reported buyer shipping and estimated quantity sold with the source and check time. Each listing would link to eBay. Users can reopen chat history and save evidence in product reports. The app provides no eBay checkout or repricing. Please confirm whether this research, display and evidence-retention flow is approved and specify any retention, display or cost terms.

Explain openly how you expect the app to benefit eBay and what you can measure in a pilot. Obtain eBay’s written approval for the proposed data uses. Review the [eBay API License Agreement](https://developer.ebay.com/join/api-license-agreement) when discussing retained evidence and market statistics.

## Verify an approved connection

Store the approved production App ID and Cert ID as `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` in the server-side environment. Keep both out of source control and the browser. A configured `AISSISTLY_EBAY_BROWSE_TOKEN` takes precedence. The service loads its root-owned environment on restart. [Hostinger service configuration](README.md)

On Hostinger, run `python3 /opt/aissistly/connect-ebay.py` once the helper has been transferred from this folder. Its hidden inputs accept the two production keys. A free Browse test runs before it updates the private environment and restarts the service. After accepting both values, wait for the health result before closing the terminal.

Run the read-only audit against the hosted app. It creates isolated test chats, clears them after the jobs complete, and prints the exact record and field locator for each available figure.

```powershell
node deploy/check-ebay-browse.mjs --require-browse
```

Run without `--require-browse` to check the free public fallback. For dated actual transaction comparisons, eligible eBay sellers can open [Product Research](https://www.ebay.com/help/selling/selling-tools/product-research?id=4853) and supply an authorized record through the app.

# AI/SSISTLY research service

## Start on Windows

Open PowerShell in the project folder. Use Python 3.10 or newer and the Node.js version in the project setup guide. The local backend uses Python's standard library, including SQLite.

```powershell
npm ci
npm run build
npm start
```

Open [AI/SSISTLY on this computer](http://127.0.0.1:8765). Stop the service with **Ctrl+C** in that terminal. For a trusted private network use `npm start -- --host 0.0.0.0`, run `ipconfig`, and open the PC's private IPv4 address on port 8765 from another device on the same Wi-Fi. Permit the app through the Windows private-network firewall if prompted. The exact direct backend command is `py -3 server/app.py --host 127.0.0.1 --port 8765`. Set `$env:AISSISTLY_PYTHON` to your full Python executable path if the Windows launcher is unavailable.

Keep the app's browser cookie to reopen private reports in that browser profile. Each profile receives a random signed workspace cookie. Saved versions live in `server/data/AISSISTLY.sqlite3`. The SQLite database does not contain a directory of personal accounts. Back up the database after stopping the app. Clearing the cookie or using a new hostname creates a fresh workspace. Browser downloads are independent copies.

## Research services and limits

All local tools and the anonymous public endpoints below accept requests without a service account, API key or payment card. Disk, CPU, electricity and network throughput come from the machine running the app. A public installation on an existing VPS uses that server's subscription and storage.

| Tool | Purpose and storage | Limit and behavior |
| --- | --- | --- |
| Python WSGI and SQLite | Run the API and persist personal conversations and report versions on the host disk. | Three workers can process independent jobs, with one model call at a time and 12 queued jobs. Up to three jobs per workspace and one unfinished turn per chat are allowed. SQLite retains chat turns across restarts. The research request limit is 6 MiB. A saved report can use up to 12 MiB including its attachments. [SQLite limits](https://www.sqlite.org/limits.html) |
| Public DuckDuckGo HTML or local SearXNG | Discover original documents in English and Chinese. Search snippets stay out of evidence. | Public engines may block or rate-limit automated requests. The app reports the specific lookup failure. Configure a self-hosted JSON endpoint for SearXNG below. [DuckDuckGo HTML](https://duckduckgo.com/duckduckgo-help-pages/features/non-javascript) · [SearXNG search API](https://docs.searxng.org/dev/search_api.html) |
| Merchant storefronts | Use direct public catalog searches at Thermos, UGREEN and MUJI USA for supported categories. | The app retrieves at most two candidate names per catalog, then attempts the original product page. Catalog matches are leads. Only a readable product offer with an explicit currency supplies an asking price. USD, availability, wholesale terms and landed budget fit are never inferred from the domain. [Shopify predictive search](https://shopify.dev/docs/api/ajax/reference/predictive-search) |
| Product evidence | Use a supported public catalog identity to discover and open exact product offers. Keep the published asking price, scoped buyer delivery rate, and dated product-level sold count with their record locations. | Respect product-site access restrictions and report conflicting values. Buyer delivery is a retail offer term. Import freight requires the actual route, parcel or freight details, and applicable charges. [Merchant offer structured data](https://developers.google.com/search/docs/appearance/structured-data/merchant-listing) |
| Open Food Facts Open Prices | Match a US grocery product name or barcode to a dated US receipt or shelf tag from the past 30 days. Open the individual price record before showing it in the report. | Contributor records cover specific packages, locations, and dates. Receipt quantity measures the individual transaction. The data is available under ODbL. [Open Prices API](https://prices.openfoodfacts.org/api/docs) · [Data license](https://openfoodfacts.github.io/open-prices/guides/data/) |
| City of Seattle fleet sales | Match a used vehicle or equipment make and model, with optional year and equipment class, to completed resale records from the past 90 days. | The count covers matching assets in the city's dataset, with exact sale dates and prices. International freight and sales from other sellers have separate evidence. [Sold Fleet Equipment](https://data.seattle.gov/City-Administration/Sold-Fleet-Equipment/y6ef-jf2w) |
| Pololu | Open the exact robotics product and its individual US shipping badge, then confirm the policy before showing the price and delivery charge. | The free delivery term applies to a US retail order consisting of that eligible item. Add-on shipping and checkout-dependent rates have different terms. [Pololu ordering policy](https://www.pololu.com/ordering#freeshipping) |
| Montgomery County Alcohol Beverage Services | Match an exact beverage catalog item and package to the latest available county retail and wholesale case totals, plus a current listed retail price where available. | Sales stay in the original case unit and county channel. Transfers and delivery terms are separate. [Warehouse and Retail Sales](https://data.montgomerycountymd.gov/d/v76h-r7br) |
| Foreign exchange | Read the dated yuan observation in the Federal Reserve H.10 release. The ECB daily reference feed provides an alternative cross-rate. The report names the provider and formula actually used. | Observations more than seven days old are kept for reference. Payments need a bank or FX provider quote. [Federal Reserve H.10](https://www.federalreserve.gov/releases/h10/) · [ECB reference rates](https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/html/index.en.html) |
| USITC | Search the official US Harmonized Tariff Schedule by keyword or supplied code on USA-bound routes. | Up to three candidate descriptions. Parent rules, exclusions, manufacturing origin and entry date still require review. No general rate goes into the calculator automatically. [HTS API guide](https://www.usitc.gov/documents/hts/hts_external_user_guide.pdf) |
| UN Comtrade | With an explicit six-digit HS code, query the prior calendar year's bilateral imports for the chosen destination. | The free public preview returns at most 500 rows. Rate limits and missing data are reported. A category's annual import value does not measure item-level retail sales. [UN public API](https://comtrade.un.org/en/api-docs) |
| World Bank and manufacturer newsrooms | Request the three most recent annual national consumption growth measurements for buyer trends; look for a matching dated Apple or UGREEN announcement for supplier activity. | The report names the country, year and measure. Product demand requires independent evidence. A matching manufacturer release is a single example from its catalog. [World Bank indicator and license](https://data.worldbank.org/indicator/NE.CON.PRVT.KD.ZG) · [UGREEN newsroom](https://www.ugreen.com/blogs/news) · [Apple Newsroom](https://www.apple.com/newsroom/) |
| Ollama and Gemma 3 4B | Local photo interpretation. Model download is approximately 3.4 GB plus local runtime memory. No image is sent to the web search services. | A PNG, JPEG or WebP can be at most 4 MiB. If the model is missing, busy, too slow or uncertain, the app asks for material, size and label details. [Model](https://ollama.com/library/gemma3:4b) · [Vision API](https://docs.ollama.com/capabilities/vision) |

Listing requests accept standard HTTP/HTTPS ports, validate public addresses at each redirect, and cap each response at 1.5 MB. Evidence text contains short excerpts. An HTTP block, unsupported file type, certificate error or timeout surfaces in the report. Previously saved sources keep their original dates on refresh.

The original [37-source directory](AISSISTLY_Trade_Reference_Sources.json) is loaded at runtime. The question and trade direction select relevant authorities. A directory entry, opened guide, specific record, and user-supplied record have distinct labels. The Census bilateral goods table supplies monthly trade context. China NBS retail releases can provide broader demand context. Buyer prices, supplier identity and model compliance still require a matching transaction, registry record or regulatory document. Store an authorized export, screenshot or dated quote through the relevant report check when direct access is unavailable.

The calculator applies the validation and record-tracing practices documented by [AI Analyst Lab](https://github.com/ai-analyst-lab/ai-analyst#what-it-does) to the app's own sources. Order charges retain their amount, rate, basis and source. A published tariff line appears as a reference. The calculation requires the confirmed shipment charge or an explicitly scoped scenario input. If the same charge is supplied both as a cash amount and as a rate with a basis, the calculator checks that they agree before projecting contribution.

In chat, a dated manual record can use the following fields. Replace the example values with the details of an actual record. The report identifies its source as user-provided.

```text
What will buyers actually pay?
Product: [exact model and variant]
Source ID: us_sold
Evidence reference: [export filename, page and row or exact completed-sale link]
Observation date: [YYYY-MM-DD]
Evidence finding: [currency, accepted offer, pack, condition and shipping]
```

The launch check covers the requested category in the named Apple or UGREEN newsroom, using the requested number of days or the last 180 days. It requires a first-party publication date, model and availability market. An announcement date and a retail release date can differ. For currency observations, the app cites the permanent H.10 release when the observation on that page matches the current weekly table. For tariff classifications, it opens the individual USITC export row before citing a candidate heading.

Keep the UN Comtrade source attribution on the single bilateral category observation. Review the applicable terms before expanding data distribution. [UN data-use policy](https://uncomtrade.org/docs/policy-on-comtrade-data-use/) · [Redistribution guidance](https://uncomtrade.org/docs/re-dissemination-of-data/).

## Local conversations and photo recognition

### Website and eBay questions

An item URL opens the underlying product page. The report records the seller's published name, SKU, variant and currency-qualified asking price when the page supplies them. For “eBay”, the app checks the first-party Collected and Watchlist publications for the actual ranked entries, metric, market and survey period. Category coverage varies by report. A sold-unit ranking requires comparable sales rows. An active listing requires its own listing date. The two dated source pages are [eBay Collected](https://pages.ebay.com/collected/) and [eBay Watchlist](https://pages.ebay.com/ebay-watchlist-trend-report/).

Attach or paste a CSV or TSV export in chat. English and Simplified Chinese headers are supported. Sales rows need a product title, units sold, and either a sale date or a reporting start/end date. Listing rows need a product title and listing date. Add the marketplace, category, variant SKU, transaction ID, status, and returns when available. The service compares units within the supplied rows. It excludes cancellations, handles returns, and requires the same marketplace and comparable periods. For a change in sales, use two adjacent, equal-length reporting windows. Use ISO dates such as `2026-01-09`. Keep customer contact details out of exports.

Public eBay category charts and newly listed searches work without operator credentials. When a source is blocked, attach a dated export or screenshot. An operator with approved Browse production access can set `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` in the server’s secret store. The app reuses its application token until expiry. An existing `AISSISTLY_EBAY_BROWSE_TOKEN` takes precedence when set. The app verifies search results against each exact Browse item record. [Production access requirements](https://www.developer.ebay.com/api-docs/buy/buy-requirements.html) · [Browse item record](https://developer.ebay.com/develop/api/buy/browse_api/item/getItem)

The optional eBay US sample checks new, fixed-price listings. Prices refer to active seller offers. Buyer shipping, when available, covers one listing unit to ZIP 10001. Estimated sold quantity has no published sales window or accepted sale price. Import costing uses the user’s supplier quote, order size, shipping, duty and resale assumptions. A dated Product Research export can support comparisons over a specific period. [eBay Product Research](https://www.ebay.com/help/selling/selling-tools/product-research?id=4853)

For the free listing evidence path, paste the following block in chat using the real item and capture date. Include the `var` parameter when the exact eBay variant has one. Place the planned order, supplier quote and resale assumptions before the block.

```text
eBay listing capture
Item URL: <exact item URL>
Product: <listing title>
Condition: <seller’s condition>
Capture date: <YYYY-MM-DD>
Pack size: <pieces per listing unit>
Asking price: <USD amount shown>
Listing sold: <listing-wide count shown>
Buyer shipping: <USD amount or free>
Buyer destination: US <ZIP>
Buyer quantity: <number of listing units>
```

For the USA → China direction, the USPS lookup checks the current public postage schedule alongside the country’s service and parcel limits. Ask for `USPS First-Class Package International Service; 1 parcel for the entire order; packed weight 1 lb; dimensions 10 x 6 x 4 in; declared value USD 80` with the actual packed measurements and value. [USPS postage schedule](https://pe.usps.com/text/dmm300/Notice123.htm) · [China service conditions](https://pe.usps.com/text/imm/ce_009.htm)

Install [Ollama for Windows](https://ollama.com/download/windows) and start it. In PowerShell:

```powershell
ollama pull gemma3:4b
ollama list
```

The app uses the loopback service at port 11434. If Ollama is installed as a command-line program without a running desktop service, start it with `ollama serve` in another terminal. To release the model from memory, run `ollama stop gemma3:4b`. Close the Ollama tray app or stop its terminal with Ctrl+C to stop the service. Gemma's model files remain on disk.

Chat accepts general questions, images plus instructions and follow-up turns. Both modalities use the installed Gemma model by default. Set `$env:AISSISTLY_CHAT_MODEL='qwen3:4b'` to use an already installed alternative for text. General questions use recent local conversation context. Only product research uses external discovery services. The calculator and plain-language goods/budget comparisons use arithmetic in application code. An unavailable conversation service displays a retry explanation. Pasted quotes, product research and saved report access still work.

Reversing a trade route reuses the product identity, specifications and planned quantity or budget. Earlier origin records, price tiers, freight and duties remain in the saved original quote context. The new active query omits them and submits fresh destination research. Follow-ups use the active route and user-confirmed quote terms.

Short names are interpreted locally before any product discovery. A recognized public person or place gets a direct explanation. An unclear name gets a clarifying question. Only a physical product interpretation opens the trade research path. For natural trade math, try the explicitly fictional input “100 mugs at $3 each plus $45 shipping: what is the goods and shipping cost per mug?” The goods and shipping subtotal is $345.00, or $3.45 per ordered mug. Duties and other entry costs still need evidence.

## Optional self-hosted search on Windows

Install the free [Podman desktop or CLI](https://podman.io/docs/installation), enable WSL 2 when prompted, and restart Windows if required. The Podman VM and SearXNG image take extra local disk space. Use these PowerShell commands from the project root for a fresh installation. If Podman already has a machine, skip its initialization.

```powershell
podman machine init
podman machine start
$searchConfig = Join-Path $PWD '.aissistly\search'
New-Item -ItemType Directory -Force -Path $searchConfig | Out-Null
$secret = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
@"
use_default_settings: true
server:
  secret_key: "$secret"
  limiter: false
search:
  formats:
    - html
    - json
"@ | Set-Content -Encoding utf8 (Join-Path $searchConfig 'settings.yml')
podman run --name aissistly-search -d -p 127.0.0.1:8888:8080 -v "${searchConfig}:/etc/searxng" ghcr.io/searxng/searxng:latest
Invoke-RestMethod 'http://127.0.0.1:8888/search?q=water+bottle&format=json&language=en-US'
$env:AISSISTLY_SEARXNG_URL = 'http://127.0.0.1:8888'
npm start
```

On later starts use `podman machine start`, `podman start aissistly-search`, set the same environment variable, and start the app. Stop the app with Ctrl+C followed by `podman stop aissistly-search`. Use `podman machine stop` when other containers can also stop. SearXNG can return empty results when its upstream engines block requests. [SearXNG container setup](https://docs.searxng.org/admin/installation-docker.html) · [Podman machine setup](https://docs.podman.io/en/latest/markdown/podman-machine-init.1.html)

## Paste a quote

Use one `Field: value` per line for exact input transfer. The following is fictional test data for learning the workflow.

```text
Product: Test bottle
Material: Stainless steel
Country of manufacture: China
Shipping origin: Shanghai
Quantity: 100
Price tier: 100-199
Unit price: USD 10
MOQ: 100
Quote date: 2026-12-01
Valid until: 2026-12-31
Budget: USD 2000
Air cost: USD 80
Air delivery: 7-9 days
Air route: Shanghai to Los Angeles
Air coverage: Airport to airport
Shipment size: 2 cartons, 18 kg
```

Provide `Freight: USD 80` only after selecting a freight option for this scenario. Use `Freight included: yes` for a confirmed inclusive price. A blank duty stays unknown. Explicit percentage fields accept values such as `Duty: 3%`. Monetary fields accept USD or CNY explicitly. Bare currency symbols on quote lines stay as supplied text until their currency is confirmed. Paste both quantity and tier to match the price. Unreadable and expired quotes remain visible and do not seed current costs. A report saved after edits preserves the original message and input evidence.

## Operation and tests

For an offline research session run `$env:AISSISTLY_OFFLINE='1'` before `npm start`. Vision still runs locally if installed. Clear the setting via `Remove-Item Env:AISSISTLY_OFFLINE` and restart to enable online lookups.

| Setting | Use |
| --- | --- |
| `AISSISTLY_DB` | Absolute SQLite filename; its directory must be writable by the service user. |
| `AISSISTLY_PUBLIC=1` | HTTPS-only workspace cookies. Each workspace can run up to three simultaneous research jobs and save 90 reports per hour. Chat uses a bounded queue shared by the workers. Report storage allows 500 versions or 50 MiB per workspace and 1 GiB across the server. |
| `AISSISTLY_VISION=off` | Disable local inference on a machine without a model. |
| `AISSISTLY_CHAT=off`, `AISSISTLY_CHAT_MODEL` | Disable general text inference or pick its installed local model. Trade arithmetic still runs locally. |
| `AISSISTLY_MODEL_TIMEOUT`, `AISSISTLY_CHAT_CONTEXT` | Inference timeout in seconds (10–240, default 150) and context window (2048–8192, default 4096). For a CPU host that shares one vision/text model, use 240 and 2048. |
| `AISSISTLY_VISION_MODEL`, `AISSISTLY_OLLAMA_URL` | Override the local model name or loopback Ollama address. Cloud model names are rejected. |
| `AISSISTLY_HOSTED=1` | Ephemeral-host mode for a frontend built with browser report storage. Use public mode alone on a persistent VPS. |

For Linux public deployment install `server/requirements-host.txt` in a dedicated venv and start `gunicorn --chdir server --workers 1 --threads 8 --timeout 150 --bind 127.0.0.1:8765 app:application`. Place it behind an HTTPS reverse proxy. Forward `Host` unchanged, set `X-Real-IP` from the connecting client, and allow 12 MiB on the report save endpoint and 6 MiB on research requests. A single Gunicorn process owns the three-worker queue. On restart it resumes interrupted durable chat turns. Standalone research jobs can be resubmitted. SQLite retains saved report snapshots. See the project deployment guide for the actual service.

For fast local receipt transcription, install Tesseract with English and Simplified Chinese language data and make `tesseract` available on the server PATH. The Windows build also detects the default Program Files installation. AI/SSISTLY keeps low-confidence tokens marked as unclear. If the executable is missing, the app can use the installed Ollama vision model. In both cases the user can confirm or correct the text before it enters an estimate.

Run `py -3 -m unittest discover -s server -p "test_*.py"` for backend regression checks. Run `npm run test:ui` from the root for deterministic browser tests. To repeat the genuine local model check, first run `npm run build`, then `node server/verify-live.mjs` with Ollama and its model running. This opens an isolated browser and writes to a temporary SQLite file. It sends an unlabeled cylinder through the photo control. A successful run prints the model's own candidates and question and writes a screenshot to `test-results/AISSISTLY-local-vision.png`. The exact wording and time vary with the model and hardware.

Run `node server/verify-live.mjs --chat` for two real model turns through the chat UI, `node server/verify-live.mjs --names` for general name interpretation, or `node server/verify-live.mjs --trade` for the goods-plus-shipping example. These checks bind a temporary server to port 18983. Run them one at a time or choose another port with `AISSISTLY_VISION_TEST_PORT`.

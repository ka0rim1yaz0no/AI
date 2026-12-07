# AI/SSISTLY

**Your AI Trade Analyst**  
Know your costs before you import.

AI/SSISTLY, pronounced “AI Assistly,” is a browser-based trade research and landed-cost workspace for China → USA and USA → China. It records where a number came from, tracks the amount of cash tied up in an order, and keeps missing quotes visible. The company name is Assitly.

[Open AI/SSISTLY online](https://aissistly.srv1624366.hstgr.cloud/)

The marketplace development branch includes Made-in-China supplier discovery, a 101-reference directory, dated supplier and retail offer comparison, and editable opportunity scoring. See [Marketplace analysis and CSV fields](docs/marketplace-analysis.md) and [source integration status](server/MARKETPLACES.md).

### From a product shortlist to an import estimate

For freight quote coverage, customs and marketplace fee schedules, itemized costs, inventory and profit formulas, see the [order economics guide](docs/order-economics.md).

Name a product, paste a listing, or select an item in a previous answer. Ask “What would it cost to import that product?” to see the quote subtotal, relevant public cost records and the charges still needed. With an order quantity, selling price and fees, the analyst calculates projected order contribution and break-even price. Open **View evidence** beside a figure to check its source and terms.

You can also start with “Can you estimate the cost and profit of a product?” and share the name, listing or photo in your next message. The chat retains the request after reload. An expired quote or a quote outside its volume tier stays in the evidence and needs a current replacement before it can feed the estimate.

Ask what physical products are trending in China, or name a category and marketplace. Each search can return up to 40 distinct marketplace listings grouped by department. Each row keeps the exact publisher title, original chart position, measurement period and date. Open the evidence beside a sales count or displayed consumer offer to see its source. The chart coverage is a sample of public records across Taobao, Tmall and JD.

Choose **Estimate import cost and profit** beside a product, or ask about a named product in the same chat. Give the quantity, supplier quote and freight to calculate the known cash commitment. Add entry charges, selling fees, destination selling price and expected units sold for a profit scenario. Unknown charges remain pending. Consumer offers retain their marketplace, date and purchase conditions.

### Check a research answer

Ask “Which machines are bestsellers on eBay?” to compare the products on eBay US category charts for sewing, espresso, laundry, milling and rowing machines. Select a category name to narrow the search, or follow up with “What about espresso machines specifically?” Each result links to the chart and product, shows when the chart was checked and displays a rank only when eBay publishes one. The category charts do not disclose units sold or the sales period.

Ask “Find a top-selling hardware machine on eBay” for separate charts covering drills, grinders, compressors, milling and engraving. If the operator already has approved eBay Browse access, listing samples also show the asking price, any buyer shipping quote for the stated ZIP and eBay’s estimated units sold. Choose **View evidence** for the underlying record or select a product to estimate import cost with your own order and selling assumptions. [eBay operator settings](server/README.md)

A product name or “Analyze product [name]” starts a product estimate. The report opens the relevant eBay search links and carrier references. On the free public path, attach an authorized Product Research export or paste a dated eBay listing capture to show exact asking price, buyer delivery and listing sold count. Market observations stay separate from the supplier quote, freight and your resale assumptions.

For one eligible US-origin parcel to mainland China, give the USPS retail service, the packed weight, dimensions and declared value. With a supplier quote and the entire order in that parcel, the estimate shows a goods-plus-published-postage subtotal. Additional transport charges, insurance and entry costs determine the landed total.

Open **View evidence** beside a figure to see the exact record and where the value appeared. The panel distinguishes when AI/SSISTLY opened the page, when the publisher measured or released the figure, and when a price or rate applies. Missing dates remain visible. **Source checks** summarizes historical, expired, future-dated, user-supplied and unresolved records in the report.

Choose **Recheck sources** on a chart or website answer to request a fresh lookup. The new reply appears in the same chat, preserving the original observation. If the publisher is unavailable, the answer identifies any older observation it reuses. A price on a merchant page is an asking price. To use it for a purchase, check the currency, availability, validity dates, seller, quantity and membership terms shown with the record. A nationwide bestseller claim needs a source covering that market and measuring sales.

## Start on Windows

The supplied **AISSISTLY.zip** contains both the editable source and the built website. Extract it into a folder. If Node.js and Python are already installed, open PowerShell there and run **npm.cmd start**, then open [the local workspace](http://127.0.0.1:8765). Use the full setup below when installing the tools or rebuilding the source.

1. Install Node.js 22.12 or later from [Node.js](https://nodejs.org/en/download) and Python 3.10 or later from [Python for Windows](https://www.python.org/downloads/windows/). Enable the Python launcher during setup. PowerShell can use an existing Codex-bundled Python installation too.
2. In File Explorer, open the project folder, type `powershell` in its address bar and press Enter.
3. Run the following commands. The first two install the locked public packages and build the website. These need an internet connection on the first run.

```powershell
npm.cmd ci
npm.cmd run build
npm.cmd start
```

4. Open [the local workspace](http://127.0.0.1:8765). Leave PowerShell open while using it. Press **Ctrl+C** there to stop. Start it again with **npm.cmd start**. Rebuild after changing the frontend.

The web server uses Python's standard library and SQLite. Running locally requires no pip packages. If the launcher cannot find Python, set its exact path for the current PowerShell session before starting:

```powershell
$env:AISSISTLY_PYTHON = 'C:\Path\To\python.exe'
npm.cmd start
```

### Use a phone on the same Wi-Fi

Stop the local server, then run:

```powershell
ipconfig
npm.cmd start -- --host 0.0.0.0 --port 8765
```

Find the Wi-Fi adapter's IPv4 address. On the phone, open `http://YOUR-PC-IP:8765`. For example, a PC at 192.168.1.20 uses `http://192.168.1.20:8765`. Allow Python on the Windows **Private** network if prompted. Keep the PC awake. Stop with **Ctrl+C**.

### Local vision and search

Install [Ollama for Windows](https://ollama.com/download/windows) and start the application. Open PowerShell and download the local vision model once:

```powershell
ollama pull gemma3:4b
ollama list
```

AI/SSISTLY uses the loopback Ollama API. The model download is about 3.4 GB and inference needs additional RAM. An unavailable model prompts for the product's material, dimensions, label or model number. Server settings, SearXNG installation, search sources and lookup limits are in [the research setup](server/README.md).

## Run an analysis

Paste a public product URL or storefront into chat. Open **Product details and evidence** to inspect the exact source for an asking price, SKU, size, availability, shipping condition or return policy. **Scan coverage** lists pages read and any access limits. **Scan more pages** continues with discovered links in that chat. Each pass reads up to eight pages, within its time and transfer limits. A saved scan can cover up to 64 pages. For login-only catalogs or transaction records, share an authorized export, pasted text or a dated screenshot.

Ask **“What’s trending in China?”** for physical products offered on Taobao, Tmall and JD. Each result needs a dated publisher observation or measurement window ending today in China. A No. 1 request also needs an original first-place row. AI/SSISTLY shows the exact product, source, marketplace, chart position, and any dated sales signal. The date on the chart and the time the app opened it appear separately. An undated rolling count cannot qualify. Public affiliate charts cover their participating listings. A market with no qualifying record is marked **Pending verification**.

Type a category such as **beauty** in the same chat, or ask **“Which fishing reels are trending on JD?”** A narrow search needs a matching category board or an identified product row. **View evidence** shows the exact record beside the figure. **Categories searched** shows the coverage of that answer. **Recheck sources** requests a new reading while preserving the prior one. Import eligibility and supplier availability still require checks for the individual SKU and destination. [DiuJi shopping charts](https://www.diuji.com/hot.html) · [JD affiliate household chart](https://solotoken.cn/board?category=rank-200007&platform=jd-rank-24h&site=cn)

Paste **https://www.ebay.com/** and ask about new listings or launches. AI/SSISTLY searches newly listed items automatically and checks individual item IDs. A current listing needs the seller’s original start date for today on eBay US, using Pacific time. A commercial launch needs a separate, matching manufacturer announcement naming the model, market and release date. When the site limits access, **Sources checked** shows the attempted records and the result of the lookup.

The public Hostinger installation runs research and local inference on the existing VPS. Paid AI calls are disabled for that installation. A ChatGPT Pro subscription is optional for the app owner and visitors. [Hostinger model configuration](deploy/OPENAI.md)

Type a name or ask a question, then press Enter. Paste a product link, drop a screenshot, or attach a photo with your question. Use **New chat** to start another conversation. Reopen an earlier one from the sidebar, or use the trash button beside its title to delete it after confirmation. Returning to a chat after reloading the page shows its saved prompts and replies, including the status of a request still running. Shift+Enter adds a line.

Images can be JPG, PNG or WebP up to 4 MiB. Text, Markdown, CSV, TSV and JSON attachments can contain up to 12,000 characters and 64 KB. A PDF excerpt can be pasted as text or attached as a screenshot. The trade direction sits immediately above the input. A broad China trends question opens the current physical-product shortlist. A supplier or manufacturer launch question searches its own evidence sources.

For trade analysis, select **Open product report** under the answer to see the verdict, its evidence and the next verification step. **Edit costs** changes the modeled order. **Save report** records an immutable snapshot. Saved versions and the calculator are available through **Chat tools**. **Refresh research** creates another report version. A signed browser cookie identifies the workspace. People sharing a computer can use separate browser profiles. Reopening chats requires the original profile and cookie.

Ask “What is trending on eBay?” to check dated marketplace evidence. For a sales comparison, attach an authorized CSV with the listing or product name, marketplace, category, sale date and units sold. For the newest listing, include the listing start date. The reply identifies the comparison period and the extent of the records. A single product page can support its displayed asking price. Establishing marketplace-wide sales rank requires a source with that coverage.

Product-name matching uses 14,606 English and Simplified Chinese retail categories from the same Shopify release and selected revision-pinned Wikidata synonyms. Share model, size, pack and condition for a comparison. A receipt or supplier screenshot produces a draft transcription for review. The app asks you to confirm monetary amounts before using them in an order.

The [training and evaluation sourcebook](server/AISSISTLY_Training_Sourcebook.json) includes ten dataset references and three synthetic examples. It informed bilingual lookup, comparison rules and evaluation. The app uses the existing local model weights. For historical CSV excerpts, name the source in your prompt. UCI invoices preserve cancellations, BACI rows preserve the two trade directions, and BLS observations retain the series and month. A supplied FoodData Central branded record can be checked against a separately entered label barcode and brand.

For an arithmetic-only example, open **Cost calculator → Load test data**. Return to live inputs when done. Ordinary reports start with missing rates and quotes. The freight allowance and affordable order quantity assume the shipping terms and supplier tier remain valid at the modeled order size.

To enter a dated supplier quote, paste its details on separate lines. **The following is test data**:

```text
Product: Test aluminum stand
Quantity: 100
Unit price: USD 10.00
Price tier: 100-199
MOQ: 100
Quote date: 2026-12-01
Freight included: no
```

## Check the evidence behind a figure

Open a product report and select **View evidence** beside a figure. The record shows its source, check date, applicable date, market, unit, currency, variant, quantity and conditions when available. A calculated result shows the inputs and formula behind it. **Research checks and references** lists the authorities used for the current question and route. The 37 entries come from the [supplied research directory](server/AISSISTLY_Trade_Reference_Sources.json).

When a source requires an account or a quote, choose **Add a source record** in chat or **Add product-specific evidence** under the relevant report check. Identify the exact listing, tariff line, quote or other record, include the excerpt, and record the dates and scope. An authorized export or screenshot can be kept with the report. The saved finding identifies how you obtained it.

To compare written quotes in chat, put each quote in a separate block with a blank line between them. Use fields such as `Source`, `Record ID`, `Quote date`, `Variant`, `Quantity`, `Shipping terms` and `Unit price`. Conflicting observations retain their individual values. Check the differing terms and choose the applicable record with a reason. Where an unresolved item could change the decision, the report shows **Pending verification** and the evidence needed. The calculator can show a maximum affordable freight amount when the other required figures are known.

For a newest-product question, the answer identifies the manufacturer or manufacturers, product categories and time interval actually searched. A verified launch needs an exact model and a dated manufacturer announcement for the relevant market.

## Online deployment

**Hostinger VPS** runs the public workspace. Nginx serves its dedicated HTTPS hostname. Gunicorn runs the research application, SQLite persists on VPS disk and each visitor receives a separate workspace cookie. Search and model inference run on the server so the PC can be shut down. Installation, service controls and update instructions are in the [Hostinger deployment guide](deploy/README.md).

**Optional free Render preview** uses the included Dockerfile and Blueprint. Push the source to a repository you own. In Render choose **New → Blueprint**, connect the repository, and verify the web service plan is **Free**. Keep the workspace without a payment method. The build selects browser-local IndexedDB for saved snapshots because the server's free filesystem resets. Open the same browser and origin to reopen reports, and export JSON copies before clearing browser storage. This lightweight preview supports evidence lookups and calculator-based answers. Open-ended conversation and image inference require the model service supplied by the Hostinger or local installation. The preview has no dependency on your PC.

Render's free service sleeps after 15 idle minutes and the first request can take about a minute to wake it. A workspace has 750 free instance hours monthly. Exhausting those hours suspends free services. In a workspace with no payment method, bandwidth exhaustion suspends services and build-minute exhaustion stops new builds until reset. Check current workspace allowances in the dashboard. Render describes this tier as a preview environment. [Render free service documentation](https://render.com/docs/free)

## Software and usage limits

| Software or service | Use | Account or payment card | Limits and behavior |
|---|---|---|---|
| React, Vite, Node.js, npm, Lucide, bundled Manrope and IBM Plex Mono | Local frontend build, icons and typography | Neither | Local disk and memory bound the build. A resource error stops installation or compilation. |
| Three.js, React Three Fiber, Drei, React Three Postprocessing and postprocessing | Original interactive cargo model | Neither | Browser GPU and memory. Motion pauses offscreen and the local Blender render supplies the reduced-motion or WebGL fallback. |
| GSAP, GSAP React and Lenis | Entrance, hover, report and card transitions, counters and desktop scrolling | Neither | Local browser execution, no per-use charge. [GSAP licensing](https://gsap.com/community/standard-license/) |
| Python, SQLite and production Gunicorn/Nginx | Research queue, private chats and saved snapshots | Neither for software | Three jobs can run concurrently, with one local model call at a time, twelve waiting jobs and up to three outstanding requests per workspace. Each chat has one active turn. Images are limited to 4 MiB. Requests over capacity receive a queue or retry response. |
| Self-hosted SearXNG and public evidence providers | English/Chinese discovery, underlying pages, FX and official trade records | No paid keys | Providers can block pages, rate-limit requests, or lack the needed geographic period. The app labels gaps and retains dated evidence. [Search API](https://docs.searxng.org/dev/search_api.html) |
| Ollama and a local vision model | Image-based product candidates | Neither for local use | Model size and RAM depend on the installation. If inference fails, manual identification remains available. [Ollama vision](https://docs.ollama.com/capabilities/vision) |
| Blender and Blender Lab MCP, Codex design skills | Asset authoring and development | No additional paid service | Uses local disk, CPU and GPU. The deployed app serves the exported model directly. [Tool checks](AISSISTLY-TOOLS.md) |
| Playwright and Chromium | Browser acceptance testing | Neither | Uses local processes and temporary test databases. |
| Existing Hostinger VPS | Online application and persistent storage | Existing paid account selected by owner | Capacity comes from the existing hosting plan. App deployment adds no usage-priced API dependency. Monitor disk and service memory. |
| Optional Render Free web service | Online preview with browser-local storage | Account required; use a workspace without a payment method | Free hours, bandwidth and build limits described above. |

## Development and verification

### Product analyst training

The chat uses a small supervised English–Chinese model to recognize questions about margins and break-even prices, supplier quotes, demand, product comparisons and market validation. You can ask “My landed cost is USD 9 and I sell for USD 15. What are my gross margin and markup?” The answer shows 40% gross margin and 66.67% markup on those figures and identifies costs still to confirm. In the same chat, “What if the selling price drops to USD 12 instead?” reuses the stated unit cost and shows 25% gross margin. Live market questions, product images and dated source records continue through their dedicated research paths.

The fitted model ships with the app and runs offline on a CPU. The development-branch model uses 440 original labeled examples and a separate calibration set of 66, including mixed English–Chinese questions. Fitting needs NumPy only on the development machine. A separate candidate file is produced for evaluation. The review workflow, candidate setup and results are in [Analyst training and evidence](tools/ANALYST.md).

```powershell
py -3 tools/train-analyst.py
py -3 -m unittest discover -s server -p 'test_*.py'
py -3 -m unittest discover -s tests -p 'test_analyst_advice.py'
```

### Run the application checks

For live editing, start `npm.cmd start` in one terminal and `npm.cmd run dev` in another. Use the local URL printed by Vite. The Vite development proxy forwards API requests to port 8765. Stop each terminal with Ctrl+C.

```powershell
npm.cmd run build
node --test tests/economics.test.mjs
npm.cmd run test:ui
node tests/economics-ui.mjs --isolated
```

The UI checks use installed Chrome on this PC. On another system install a browser with `npx.cmd playwright install chromium`, or set `CHROME_PATH` to the Chrome executable. The main workflow suite starts an isolated server and database, simulates unavailable providers and a blocked listing, and captures desktop/mobile screenshots in `test-results`. See [the verification results](AISSISTLY-TESTS.md) for the distinction between controlled cases and live checks.

The December 8 analyst update passed 24 prompts on the hosted app, 30 isolated browser workflows, and 303 backend tests. Three controlled benchmarks passed all 51 questions and 150 checks.

Run `node tests/analyst-live.mjs` to repeat the hosted checks. The script uses separate sessions, deletes its test chats, and saves the results locally in `test-results/AISSISTLY-analyst-live.json`.

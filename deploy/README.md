# AI/SSISTLY on Hostinger

The website uses the existing Hostinger VPS, nginx installation and Let's Encrypt account. The default installation runs its model on the VPS and requires no external API key. The underlying VPS keeps its existing billing arrangement. The hosted site runs independently of the Windows PC. [Public AI/SSISTLY site](https://aissistly.srv1624366.hstgr.cloud/)

## Services and limits

| Component | Address and storage | Capacity and behavior at the limit |
| --- | --- | --- |
| Website | nginx serves the built files from `/opt/aissistly/current/dist`. Only the app hostname receives this virtual host. | HTTP redirects to HTTPS. certbot renews via the hostname's HTTP challenge directory. |
| App | The `aissistly` systemd unit runs one Gunicorn process with six HTTP threads on `127.0.0.1:8786`. SQLite stores private conversations, reports and the workspace signing secret under `/var/lib/aissistly`. | Three research workers share twelve waiting slots. Each browser workspace can run three jobs, with one pending turn per conversation. Up to two workers can request model inference at once. The app has a 512 MiB ceiling. Saving a report accepts 12 MiB. Other request paths accept 6 MiB. |
| Search | The `aissistly-search` unit runs SearXNG under a separate user, on `127.0.0.1:8888`, with a private secret and JSON enabled. | A 512 MiB ceiling and 60% of one CPU core limit the service. Engines can block queries independently. The app retains source dates and reports missing evidence. |
| Local inference | The `aissistly-vision` unit runs Ollama on `127.0.0.1:11434`. A dedicated user owns the model under `/var/lib/aissistly-vision`. | One Qwen 3.5 2B instance processes up to two chat or photo requests. This unit can use up to 6.5 GiB RAM and 2.5 CPU cores. An idle model expires after ten minutes. First replies after an idle period can take longer while the model reloads. |

The search and model downloads use upstream public sources. The deployment pins the SearXNG revision and verifies the uv and Ollama release archives by SHA-256. Search uses an isolated CPython 3.13 runtime. The web service uses the existing system Python. [SearXNG installation](https://docs.searxng.org/admin/installation-searxng.html) · [Ollama Linux](https://docs.ollama.com/linux) · [Qwen 3.5 2B](https://ollama.com/library/qwen3.5:2b) · [uv installation](https://docs.astral.sh/uv/getting-started/installation/)

## Publish an update from Windows

Use PowerShell from the project directory with the existing authorized SSH key and trusted host key. The helper builds the frontend and packages the build plus the named backend modules. The account, server configuration, model and databases stay on the VPS across releases.

```powershell
npm ci
.\deploy\publish.ps1
```

Use `-UpdateService` when releasing a change to `deploy/aissistly.service`. The publisher installs that unit after the staging checks pass. The unit allows up to 96 processes and threads within the existing 512 MiB memory limit so simultaneous product searches can contact independent publishers.

The helper creates a unique release, switches the `current` link and checks the app through Gunicorn. If a later release fails this check, it restores the previous release. Existing browser sessions retain their reports, chats and signing secret. Interrupted chat turns resume from their saved input after a process restart. Standalone research jobs use an in-memory queue and may need to be resubmitted after an update. Keep Gunicorn at one process so the three background workers share the queue and inference limit.

A browser workspace can store up to 100 conversations and 600 turns. A conversation accepts up to 80 turns. New submissions also check the stored payload size against 24 MiB per conversation and 96 MiB per workspace. The app offers deletion of completed chats to reclaim their space. Clearing the workspace cookie removes the browser's access to its saved data.

To check an archive without publishing, run `.\deploy\publish.ps1 -UseBuiltFrontend -StageOnly` after building. The VPS compares each file with its local SHA-256, parses the included Python modules and verifies the original 37-record source JSON. A temporary database then exercises two independent conversations, per-unit calculations, duplicate requests and ownership. To apply an updated site-specific nginx configuration with the release, pass `-UpdateNginx`. The helper checks nginx syntax before reloading it.

For the initial installation on this same VPS layout, verify DNS points to the VPS, ports 8786, 8888 and 11434 are free, this hostname has no current nginx site, and the paths and service accounts listed above are available. Run `.\deploy\publish.ps1 -FirstInstall`. The script prints a private staging path. In an SSH session, switch to the printed `deploy` directory and run these commands to add the local engines.

```bash
bash search.sh
bash enable-addons.sh search
bash vision.sh
bash enable-addons.sh vision
```

The search activation checks English and Chinese results. The vision activation warms the model, checks the app's container artwork and sets `AISSISTLY_MODEL_CONCURRENCY` from the running Ollama service. The public status endpoint reports the app's configured inference limit. Standalone installations default to one request.

## Operate the public site

Set `AISSISTLY_SSH_TARGET` to your SSH login and host before running the publishing script, or pass `-Target user@your-vps`. Connect with that same SSH target to check the services.

```bash
systemctl is-active aissistly aissistly-search aissistly-vision
curl -fsS https://aissistly.srv1624366.hstgr.cloud/api/status
readlink -f /opt/aissistly/current
journalctl -u aissistly -n 30 --no-pager
```

To stop AI/SSISTLY for maintenance, use `systemctl stop aissistly aissistly-search aissistly-vision`. To start it, use `systemctl start aissistly-search aissistly-vision aissistly`. The other sites keep their nginx configurations and upstream services.

For a transaction-consistent backup of the reports, run the following in the SSH session. The resulting file also contains the session-signing secret. Keep it in private storage.

```bash
umask 077
python3 -c 'import sqlite3,time; s=sqlite3.connect("/var/lib/aissistly/AISSISTLY.sqlite3"); d=sqlite3.connect("/var/lib/aissistly/AISSISTLY-backup-"+str(int(time.time()))+".sqlite3"); s.backup(d); d.close(); s.close()'
```

## Public browser verification

These checks ran against the public hostname in Chrome on December 7, 2026.

| Check | Result |
| --- | --- |
| TLS, all five screens and both directions | Passed. Chrome accepted the certificate and the trade-direction controls changed routes. The workspace cookie had Secure and HttpOnly flags. |
| Calculator example | Passed. Loading the labeled test data showed a 22.5% margin. |
| General question | Passed. Asked why stainless steel resists rust. The conversation answered that a protective chromium oxide layer forms on the surface. |
| Bare name on the final release | Passed. Entering “Marie Curie” returned an inline explanation of her research on radioactivity and the discovery of polonium and radium. |
| Landmark name | Passed on the final release. Entering only “Eiffel Tower” returned a direct answer identifying the Paris landmark and the 1889 exhibition. |
| Goods and shipping arithmetic on the final release | Passed. The public chat calculated 100 mugs at $3 each plus $45 freight as $345 total and $3.45 per ordered unit. It identified the customs and other costs still needed to estimate landed cost. |
| Image plus question | Passed. Asked for the color of the main object in the app’s own illustration. The answer identified an orange shipping container directly in the same conversation. |
| Trade follow-up | Passed. A third turn about importing insulated steel bottles displayed an answer and opened a branded report with a Pending verification decision. |
| Mobile navigation | Passed at a 390-pixel viewport. Chat fit the screen width, and the navigation opened Market trends. |
| English and Chinese search | Passed through the private SearXNG JSON endpoint with results in both queries. Availability depends on individual engines. |
| Figure-level provenance | Passed. The live Census table returned USD 31,484.6 million for the September 2026 U.S. imports-from-China column. The figure’s evidence panel displayed the matching monthly row and date. This is nominal bilateral goods trade across all merchandise. [Census table](https://www.census.gov/foreign-trade/balance/c5700.html) |
| Conflicting quotes and failed lookup | Passed in an isolated test workspace. Prices of USD 7 and USD 9 for different variants were withheld. The verdict stayed Pending verification, and the saved fallback retained its original check timestamp. |
| Scoped launch lookup | Passed. The public reply reported that it could not confirm a dated model launch from UGREEN’s consumer electronics newsroom over June 11–December 7, 2026. |
| Upload limits | Passed. A 7 MiB report request reached application validation. A 7 MiB research request and a 13 MiB report request received HTTP 413. |

The checks used isolated browser workspaces. The evidence check saved a report in its own test workspace to verify reopen and fallback. Release `20261207T131347Z-3ea9db49` served `index-D_SMdUTG.js` (SHA-256 `7aaaf0d8fa0f3f8b5223485ddb8485e8cabeb2e7437f8a3d99d2aa8be02bdb42`). All 25 release files matched the manifest, including the byte-for-byte original 37-record directory. The public status endpoint confirmed search, chat and vision configuration.

### December 7 chat history and marketplace release

Release `20261207T134047Z-03489087` served `index-5E9Q9W8d.js` with SHA-256 `28dfa794b039a202edc70bba624019b85326202bb37055ca39233e5953c9f087`. All 31 release files matched the manifest.

| Public check | Observed result |
| --- | --- |
| Concurrent orders | In independent Chrome sessions, 100 mugs at USD 3 plus USD 45 freight returned USD 345 total and USD 3.45 per mug. A concurrent order of 50 bottles at USD 4 plus USD 15 freight returned USD 215 total and USD 4.30 per bottle. Server execution overlapped for 2.219 seconds. |
| Switching and reloading | One browser switched to a second conversation, reloaded and received the answer “Mars” to the Red Planet question. Returning to the original chat restored the mug calculation. Resending the same turn ID left one saved turn. Cross-workspace detail/job requests returned HTTP 404. |
| Marketplace evidence | A live “eBay” request opened the publisher's Jan–Sep 2026 Collectibles search rankings and global American fashion label purchase rankings. The reply identified the different measures and requested transaction data to establish an item-level sales leader. [eBay Collected](https://pages.ebay.com/collected/) · [eBay Watchlist](https://pages.ebay.com/ebay-watchlist-trend-report/) |
| Receipt OCR | The service account selected Tesseract 4.1.1 with English, Simplified Chinese and Indonesian. The initial reader matched 2 of 5 reference numeric tokens and emitted 2 extra on CORD test row 0. It matched 0 of 5 reference numeric tokens on the tested NVIDIA document. These results prompted the two-pass update below. |

Release `20261207T134549Z-243a2def` added agreement checks between two OCR passes while retaining the same frontend bundle. The staged archive passed all 31 SHA-256 checks. A clean test quotation submitted through the public browser returned 24 units, USD 3.50 per unit and USD 84.00 subtotal. The answer labeled each value as unconfirmed transcription. Tesseract abstained on both publisher samples, CORD-v2 test row 0 and NVIDIA OCR document `e9667665-28fc-48d5-834a-ed0d3e10024a`. Each sample contained five reference numeric tokens and the reader returned zero tokens for each. All three checks left the automatic cost inputs empty. Document quality and layout affect coverage.

To repeat the public checks on Windows, run `npm ci` from the project directory, then run the following commands. The check uses the site's own public artwork and a temporary browser profile.

```powershell
$env:AISSISTLY_CHROME = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
node deploy/check-public.mjs
node deploy/check-evidence.mjs
node deploy/check-concurrency.mjs
node deploy/check-marketplace.mjs
```

## Local-only inference policy

This Hostinger deployment locks chat and photo inference to its existing VPS. The application reports its local-only policy at `/api/status`. The repository also documents the inactive adapter for separately operated installations. [Deployment cost policy](OPENAI.md)

For eBay, use the [Browse approval and live verification guide](EBAY.md). Public eBay category charts are available while the application is under review.


# Analyst training and evidence

AI/SSISTLY uses a local supervised selector to choose methods for supplier comparisons, product comparisons, market validation, demand interpretation and margin calculations. A sixth label returns the question to the other research or chat handlers. Those handlers cover product names, images, URLs, budgets, shipping, taxes, marketplace searches and general conversation. Supply-chain records and figures come from the research and calculation paths.

## Terminology and research guidance

Ask “Compare SKU and GTIN,” “Amazon BSR 是什么意思？” or “What is chargeable weight?” Chat retrieves the applicable English or Chinese note and links to the official document, its section, and the date it was reviewed. The knowledge file includes GS1 US, Amazon, Google, DHL, ICC and U.S. Customs and Border Protection. Specific product identifiers, actual shipping charges, current rankings and fees continue through the product research paths. Review and update the underlying guidance and its review date if a publisher revises the method. [Knowledge records](../server/AISSISTLY_Analyst_Knowledge.json)

## Fit and evaluate on a development machine

Install NumPy in a development Python environment. Production inference uses the Python standard library. These commands run locally. The candidate path resides in the ignored workspace directory. The evaluation label must be new each time to preserve previous runs.

```powershell
py -3 -m pip install numpy
py -3 tools/train-analyst.py
$env:AISSISTLY_ANALYST_MODEL = (Resolve-Path '.aissistly/analyst-candidate.json').Path
py -3 -m unittest discover -s server -p 'test_analyst_*.py'
py -3 tests/analyst-holdout.py --runtime candidate --lane controlled --label my_candidate_01
Remove-Item Env:AISSISTLY_ANALYST_MODEL
```

The frozen HTTP harness checks the original packaged runtime archive against its lock file even for candidate runs. Workspaces supplied without that archive can run the server tests and the advice tests with `py -3 -m unittest discover -s tests -p test_analyst_advice.py`. The archived holdout is excluded from Git. For a release evaluation, obtain the original archive from the project owner and check it using the hash in the holdout lock.

Inspect each case, wrong route, financial claim and abstention before promoting an evaluated candidate to `server/AISSISTLY_Analyst_Model.json` on a development branch. An accepted model’s training metadata carries the training and calibration hashes, threshold and per-class counts. The runtime accepts an optional operator-configured `AISSISTLY_ANALYST_MODEL` path for isolated evaluation. Reverting to the bundled file requires clearing this variable and restarting the evaluation process. [Locked evaluation protocol](../tests/analyst-holdout/README.md)

On December 8, 2026, the prior selector and the trained candidate each passed 23 of 24 cases and 70 of 71 criteria in the offline replay. A cost-and-demand question had been read as a request to find a product called “records.” After fixing the routing, all 24 cases and 71 criteria passed, including every predefined harmful-claim check. These are previously locked regression questions. Performance on unseen products or live records requires separate evaluation. On the 66 calibration cases the candidate selected 35 expected methods, correctly deferred 27 inputs, abstained on four method questions and made zero wrong affirmative selections.

The separate 14-case release replay initially scored 12/14. Two corrections restored the original product name in missing-price replies and recognized a replacement component in a Chinese completed-sale comparison. The final release replay passed 14/14 cases and 45/45 criteria. The focused replay passed 13/13 cases and 34/34 criteria. Across the three final controlled runs, all 51 cases and 150 criteria passed with zero predefined harmful claims. Each suite used its own temporary database and localhost process.

## December 14 sourcing evaluation

Version `2026-12-14.1` adds 100 original bilingual examples to the 440 training prompts. The selector learns when a request needs fresh marketplace data and when it calls for a calculation or comparison method. It also retains Chinese phrases that start with numerals. No model weights came from merchant pages or private conversations.

Run `py -3 tools/evaluate-analyst-sourcing.py` after fitting a candidate. Pass `--model .aissistly/analyst-candidate.json` to check a separate candidate. The command rejects overlap with either training or calibration. It uses the current tokenizer, so reproducing a historical comparison also requires that version's tokenizer.

On December 14, the previous selector and tokenizer passed 24 of 32 synthetic sourcing prompts. The new one passed 30 of 32, including all 12 research handoffs. It deferred one quantity-tier question and one question about a pilot with only asking prices. Calibration stayed separate and improved from 62 to 64 correct out of 66. Both model versions made zero incorrect affirmative selections on calibration.

The controlled HTTP suites passed 51 of 51 cases and 150 of 150 checks after the routing changes. These offline checks cover the specific prompts and expected outcomes only. Live inventory, price changes, shipping availability and launch dates require independent checks.

## December 28 reasoning and routing checks

Version `2026-12-28.1` adds 87 original English and Chinese training examples, bringing the selector to 627 prompts. Its minimum score stays at 0.52 and the minimum lead over the second choice stays at 0.20. The local chat model is unchanged.

| Evaluation | Previous selector | Bundled selector |
| --- | ---: | ---: |
| Synthetic sourcing prompts | 30/32 | 32/32 |
| Research requests handed to research | 12/12 | 12/12 |
| Calibration prompts routed as expected | 64/66 | 65/66 |

The 12 research requests are part of the 32 sourcing prompts. On calibration the selector chose 38 methods correctly and correctly handed off 27 other questions. It deferred one Chinese question about whether category searches establish sales of one product. The app now answers that type of question directly in either language. A search or click can show interest. Counting sales requires paid units for the same variant, channel, market and period, adjusted for cancellations and returns.

### Follow a calculation across turns

Ask “I bought 100 units at $5 each. I sell at $12. What is my profit?” The analyst asks how many units sold. Reply “80 units” and then “Why?” The explanation should reproduce the calculation from the saved inputs.

| Measure | Calculation | Expected result |
| --- | --- | ---: |
| Sales receipts | 80 × $12 | $960 |
| Contribution on sold units | 80 × ($12 − $5) | $560 |
| Cost of remaining stock | 20 × $5 | $100 |
| Cash after paying for the full order | $960 − 100 × $5 | $460 |

This example assumes all receipts were collected and the full purchase was paid. Freight, fees, returns and overhead would change the result. The analyst keeps requested revisions within the same scenario. It asks for clarification when currencies, package sizes, quantities or cost bases do not match.

Chat and TradeLane share the calculation and product request handlers. Direct answers bypass supplier discovery. The product overview refreshes after evidence checks so a disputed input cannot justify a profit recommendation. A comparison price can still appear with its scope labeled.

When a user attaches a photo to a product form, labeled specifications such as material and country of manufacture remain user-supplied evidence. If local image identification fails, the chat asks for clarification and keeps those fields editable. The isolated browser suite covers this path, revisions to a saved report, freight calculations and evidence disputes. Run it with `node tests/economics-ui.mjs --isolated`.

The three controlled HTTP suites passed 51 cases and 150 checks. With local Gemma 3 4B enabled, the model suite passed 8 cases and 24 checks. Five cases appear in both runs. These results describe saved prompts with external research disabled. They do not verify live prices, stock or delivery. Run `py -3 -m unittest discover -s server -p test_analyst_reasoning.py` to exercise the calculation, saved chat, evidence and routing regressions.

## Live product-name checks

On December 8, 2026, between 07:19 and 07:22 Manila time, the branch was served locally and submitted product names through its ordinary chat, job and saved-chat HTTP endpoints. Independent browser-cookie sessions used a temporary database, free public publisher access and local-only cost settings. No merchant had authorized a WooCommerce store for these checks. The WooCommerce adapter remained disabled.

| Name and direction | Observed result |
| --- | --- |
| Smirnoff Vodka 750 mL, China → USA | The county connection timed out on the first run. A fresh check returned item 35181 at USD 12.99 in the November 27 catalog, with current stock unconfirmed. The November 1–30 record contained 45.33 retail cases and 6 warehouse cases, each scoped to Montgomery County. [County catalog row](https://data.montgomerycountymd.gov/resource/ib5t-5ncy.json?%24select=%3Aid%2C%3Aupdated_at%2Ccode%2Cdescription%2Ccategory%2Csize%2Ctotalinventory%2Cprice&%24where=code+%3D+%2735181%27+and+%3Aid+%3D+%27row-mrga_m652~r85d%27&%24limit=2) · [County sales row](https://data.montgomerycountymd.gov/resource/v76h-r7br.json?%24select=%3Aid%2Ccalendar_year%2Ccal_month_num%2Citem_code%2Citem_description%2Citem_type%2Crtl_sales%2Cwhs_sales&%24where=item_code+%3D+%2735181%27+and+calendar_year+%3D+2026+and+cal_month_num+%3D+11+and+%3Aid+%3D+%27row-nz5r.wqph.t7ew%27&%24limit=2) |
| Pololu 2133, China → USA | The manufacturer identified the DRV8825 Stepper Motor Driver Carrier, High Current, and displayed an in-stock U.S. retail asking price of USD 15.95. The cited JSON-LD offer was checked December 7 UTC. The app showed USD 15.95 as the conditional break-even ceiling if one unit sells at that price. No purchaser shipping rate or sold count was verified. [Pololu product 2133](https://www.pololu.com/product/2133) |
| Adafruit 4313 display, USA → China | The app selected the product and attempted its exact manufacturer ID. The publisher disconnected and the public discovery request returned HTTP 202. The result carried the failures without attaching a product price or sales count. [Attempted Adafruit record](https://www.adafruit.com/product/4313) |
| OXO Good Grips Swivel Peeler, USA → China | An initial check with local model inference disabled exposed a name-routing defect. After correcting brand-plus-category recognition, the same kitchen product entered research from its name alone. Public search returned HTTP 202. The product retained its supplied identity and one-unit assumption. The China selling price and sold count remained unknown. |

The dated FX record in these reports was 6.6701 CNY per USD on December 4, published in the December 7 Federal Reserve H.10 release. The branch kept the reference rate separate from product-specific prices. None of the four product-name checks established all international freight, applicable entry charges and selling expenses needed for an actual profit figure. [Federal Reserve H.10 release](https://www.federalreserve.gov/releases/h10/20261207/)

## Operator feedback and review

The feedback command runs under the local operator's operating-system account. Give access to the review database only to staff authorized for corrections. The default file is `.aissistly/feedback.sqlite3`, separate from user chats. To keep reviews outside a shared or synchronized workspace, pass `--db` with a private, access-controlled path before the command. The tool reads only the correction file the operator supplies.

Create a UTF-8 JSON file containing a de-identified prompt, the observed behavior, a correction and its basis. Use an original or appropriately licensed example. Leave private seller or customer records in their authorized system. Include an optional selector method only for a question suitable for that training set.

```json
{
  "kind": "match",
  "prompt": "Can I compare the price of a jar lid with the whole jar?",
  "observed": "The trial grouped the replacement lid with the full item.",
  "correction": "Separate the accessory from the complete item before comparing prices.",
  "basis": "Original synthetic example. The listing describes a lid only.",
  "method": "comparable"
}
```

```powershell
py -3 tools/analyst_feedback.py add .aissistly/correction.json
py -3 tools/analyst_feedback.py list
py -3 tools/analyst_feedback.py show 1
py -3 tools/analyst_feedback.py review 1 approved --note "Checked the expected route and permission to use this original example."
py -3 tools/analyst_feedback.py export
```

Correction kinds are `match`, `currency`, `missing-cost`, `calculation`, `intent`, `freshness`, `source`, and `classification`. A reviewer can reject a case with a recorded reason. Export includes approved, labeled prompts only and excludes prompts with conflicting approved labels. Curate selected examples into the training file, keeping calibration and independent evaluation separate. Approval never changes the production model or a previously saved report.

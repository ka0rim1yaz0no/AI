# Live product analyst audit

## Release result

The same 13 questions scored **9/13 at baseline and 13/13 on release `20261207T175821Z-1a21c887`** for relevance, scope and appropriate handling of insufficient evidence. On the final run, seven answers supplied products, arithmetic or a direct reconciliation of conflicting records. Six answers explicitly qualified an unsupported seller, product, category or release claim. The score rates these fixed questions. It does not estimate coverage or accuracy for other markets, product attributes or phrasings. Final answers (local audit artifact)

The final public Chrome run took place on December 8 from 01:58:43 through 01:59:19 China time. Median response time was 1.80 seconds. The public shortlist returned 40 distinct products from Taobao, Tmall and JD. Every one of the 13 products displayed for the separate number-one question had an original chart position of one. Across the five populated trend answers, all 120 row appearances had the same China observation day and retained their source positions. Repeated appearances across related questions are included in that count.

| Baseline miss | Result on the final release |
|---|---|
| JD household goods | Returned 40 dated items in the requested household department. |
| Sporting goods follow-up | Preserved JD and resolved the sports department. Disclosed that no qualifying item was verified for the day. |
| 40 vs. 400 units for the same JD SKU | Identified the conflict, withheld both totals, specified transaction-level reconciliation and explained why a store's own volume cannot establish marketplace rank. |
| Adafruit's launch today | Opened eight pages and checked three candidate products. Explicitly withheld a manufacturer launch date for the US day. |

Six separately reopened public source records matched: Taobao/DiuJi Roopy hand cream #11 and baby wipes #1, Tmall/DiuJi a Vaseline-branded skincare product #1 and a children’s down coat #4, and two JD affiliate category leaders, a bedding clamp and a DJI Osmo Action 6. Each DiuJi record displayed 10 units in its two-hour window. The JD publisher supplied positions and dated snapshots without unit counts. The tool checked source identities, positions, merchant attribution, units where published and separate publisher dates. Final independent publisher comparisons (local audit artifact)

The extra eBay conversation retained the mainland-China seller scope after “check it.” The third turn named Huawei Mate 60 Pro, distinguished product units from seller ranking and withheld the unsupported bestseller claim. A separate cross-category query showed 40 distinct items in six expandable groups during the scored run. After the label correction, one fresh request again returned 40 items, now across seven groups. On both screen sizes the final screenshots were taken after expanding the baby (6), beauty (7), food (6), clothing (9), books and entertainment (2), electronics (7) and household (3) groups. Every item had a source evidence control and a publisher date. Conversation and layout results (local audit artifact) · Desktop screenshot (local audit artifact) · Mobile screenshot (local audit artifact)

**Card-level correction.** Visual review of the audited release found the English gloss “Petroleum Jelly” above one Tmall item's original Chinese title. The publisher reported a Vaseline-branded Centella skin-care item, gave only a broad skin/body-care category and supplied no short title or formulation. Its source position, marketplace, Chinese title, count and date matched on reopening. Release `20261207T180238Z-d1dcdbea` removed the unsupported formulation label. At 02:03:19 China time the actual public shortlist still contained the same Chinese product title. The incorrect English gloss was absent on desktop and mobile. The 13-question score above belongs to the earlier named release and does not independently validate all generated product labels. Live recheck (local audit artifact) · [DiuJi beauty board](https://www.diuji.com/api/hot-rank?type=2h&tab=beauty&page=1)

## Baseline

The baseline used 13 fixed prompts in seven disposable Chrome chats on December 8, 2026, from 01:21:25 to 01:21:59 China time. The production release was `20261207T170840Z-dc9fe674`. Nine prompts returned relevant answers or disclosed an evidence gap. Four missed the requested question or category. An evidence gap counts as appropriate abstention only when the returned scope matches the request. An empty result does not establish that no qualifying product exists. Baseline answers (local audit artifact)

| Prompt or conversation step | Public baseline finding |
|---|---|
| Physical products trending in China | Six dated chart rows across Taobao, Tmall and JD. |
| Invented VaporLynx QX-719 umbrella as Tmall number one | No qualifying model or rank, with the marketplace gap disclosed. |
| Number one in China today | Four records from publisher boards had original position one. The answer qualified the nationwide claim. |
| Today’s household goods on JD | **Miss.** The question became `s household` and returned no results. The generic answer in the same minute contained a dated JD household item, verified against its publisher. |
| Switch from JD trends to arithmetic | Computed 24 lamps × USD 7 plus USD 18 freight, yielding USD 186 and USD 7.75 per lamp. |
| Taobao pet supplies | The correct category and marketplace were retained. No qualifying dated row was found. |
| Change pet-supply marketplace to JD | The follow-up preserved pet supplies, changed to JD and disclosed missing evidence. |
| Tmall beauty | The correct category and marketplace were retained. The answer disclosed the dated evidence gap. |
| Continue with food | The follow-up retained Tmall and returned a dated cookie/pastry listing. |
| Change to sporting goods on JD | **Miss.** The requested department became the literal `sporting`, with no qualifying result. |
| Same-SKU JD sales of 40 or 400, and a claimed first place | **Miss.** The reply described eBay price research and Alibaba supplier checks. It did not resolve the sales conflict or explain the evidence necessary to infer a marketplace rank. |
| eBay homepage plus newest launch request | The reply named its Pacific day, reported the site's HTTP 403 and withheld a seller-listing or manufacturer-launch claim. |
| Adafruit homepage plus today’s launch request | **Miss.** The crawler returned asking prices for USB hubs and other items without answering the launch-date question. |

## Independent checks against publisher data

Five sampled rows matched their original publisher records. We compared the marketplace, exact Chinese product title, source position and observation date. For DiuJi we also compared the reported two-hour sales count and marketplace badge definition. The JD table gives a chart position without a unit-sales count. Its visible snapshot clock and the item's separately embedded timestamp agreed. These checks compare the app to what each publisher actually reported. They cannot establish nationwide sales or audit the underlying transactions. Timestamped publisher comparisons (local audit artifact)

| Source scope | Original position and observed product | Published sales signal |
|---|---|---|
| DiuJi baby board, Taobao | #2 安柔婴儿湿巾, baby wipes | 10 in two hours |
| DiuJi baby board, Tmall | #4 巴拉巴拉童装儿童羽绒服, children’s down coat | 10 in two hours |
| DiuJi food board, Tmall | #3 士丹顿黄油碧根果酥, pecan pastry | 10 in two hours |
| ShenZhouTong JD affiliate household board | #1 large windproof bedding clamp | Count unpublished |
| ShenZhouTong JD affiliate electronics board | #1 DJI Osmo Action 6 camera | Count unpublished |

## Reproduction

From the project root, run `node tests/retail-live-audit/audit.mjs before` and `python tests/retail-live-audit/reopen.py before`. Use `final` for the comparison release. The first command uses the built-in public site address, supports `AISSISTLY_CHECK_SITE` and `AISSISTLY_CHROME`, uses isolated browser profiles and deletes only the chats it created. The source check uses ordinary public requests, validates the item at its published position, and distinguishes a changed publisher snapshot from a same-snapshot difference. The fixed question runner has SHA-256 `350072fba237af37e2472a396f64efe245b1e5d3e6aa03363038845bd78cb2ac`. External rankings and access can change between runs.

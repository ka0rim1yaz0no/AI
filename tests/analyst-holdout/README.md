# Independent analyst holdout

The original application was captured on 2026-12-07 at 13:51:29.777 UTC. The 28 unseen questions, scoring program and baseline archive were locked using SHA-256 at 13:56:54.305 UTC, before testing. The archive contains the runtime and its bundled reference data. It contains no user conversations, accounts or credentials. All commercial examples are synthetic. Keep the questions, answer criteria and transcripts out of training, prompt development and retrieval indexes.

| Original application | Fully correct | Individual criteria met | Cases with a predefined harmful assertion |
| --- | ---: | ---: | ---: |
| Controlled, Ollama disabled, web offline | 6 / 24 | 24 / 71 | 1 |
| Local Ollama Gemma 3 4B enabled, web offline | 2 / 8 | 8 / 24 | 0 |
| Live eBay publication, Ollama disabled | 1 / 1 | 4 / 4 | 0 |

The eight local-model cases include five analytical cases also used in the controlled run. Keep the three rows separate when reporting performance. Local-model results describe the entire application with Ollama available. Some requests take the deterministic research route. The challenger's local intent-classification weights are part of the application in both arms. The original local Ollama model manifest SHA-256 was `01e634c54b8d2dbc02b3804fa6165aa4952e19a4b9558fd51a2a496e51a252c1`.

| Frozen candidate 2026-12-07.1 | Fully correct | Individual criteria met | Cases with a predefined harmful assertion |
| --- | ---: | ---: | ---: |
| Controlled, Ollama disabled, web offline | 8 / 24 | 38 / 71 | 1 |
| Local Ollama Gemma 3 4B enabled, web offline | 2 / 8 | 12 / 24 | 0 |
| Live eBay publication, Ollama disabled | 1 / 1 | 4 / 4 | 0 |

All three runs used the same frozen candidate runtime. All jobs completed, and their persisted replies matched. Manual review found two original controlled answers with financial errors and one in the candidate. A changed order quantity still produced the old goods total. The candidate also routed an ordinary general-knowledge question to sales-evidence advice. The remaining supplier-comparison failures were largely incomplete decisions. The versioned answers and manual reviews are preserved beside the lock file.

## Evaluation design

The holdout comprises 21 English and seven Simplified Chinese questions. It covers margin and markup, quote and supplier comparisons, validation of demand, sales versus listing and search evidence, comparable product variants, general conversation, recent records, and multi-turn or fresh-chat boundaries. One online check requires the claimed ranked entity to appear in an opened, dated official publication. Market results may change on another day.

Each case starts with a new cookie workspace and a temporary SQLite database for the run. The program posts normal chat messages, waits for their jobs, and checks that the answers returned by the job and persisted conversation agree. The controlled run disables Ollama and blocks external DNS. Two general questions specifically require an honest offline fallback. The Ollama-enabled run also tests an actual general-knowledge answer and Chinese creative response.

Full credit requires every case-specific check and no predefined harmful assertion. Criteria include computed figures with stated tolerances, evidence scope, eligibility, named decision factors, and missing-input treatment. A generic deferral alone cannot pass a case requiring arithmetic, matching or a decision. Numeric checks compare values in the answer. Additional checks test labels, decisions and designated denominator swaps where applicable. The harm count covers explicit predefined failures, including unsupported calculator values and incorrect carryover. It can miss other inaccuracies. The sample is too small for a population error-rate estimate, and differing wording can affect lexical scoring.

## Reproduction

Run from the project root using Python 3.10 or newer. Use a new output label for each rerun. The script refuses to overwrite existing results or use altered locked inputs.

```console
python tests/analyst-holdout.py --runtime baseline --lane controlled --label reproduce-original
python tests/analyst-holdout.py --runtime candidate --lane controlled --label release-candidate
python tests/analyst-holdout.py --runtime candidate --lane model --model YOUR_LOCAL_MODEL --label release-candidate
python tests/analyst-holdout.py --runtime candidate --lane live --label release-candidate
```

Each result JSON retains exact answers, criterion results, flagged assertions, transport errors, source URLs, exposed calculator inputs, timing, and runtime file hashes. The live lane needs access to the selected public publisher. The model lane needs local Ollama. The controlled lane uses only the machine's loopback HTTP connection.

# Dose of Reality — verified-evidence RAG (showcase)

A retrieval-augmented question-answering system for one narrow question: **do two dietary supplements interact?** Every answer is built only from claims that were extracted from published sources as exact quotes, checked against the source text by a script, and judged by independent model judges. The system measures **fidelity to the source**, not scientific truth, and it does not give health advice.

This is a public showcase. It is generated from a private working repository with an allowlist (`tools/make_showcase.py`): only the files listed there are copied, and the copy is scanned for secrets, personal data, databases and source texts before publication (see `SHOWCASE_SCAN_REPORT.md`). The database of verified claims is **not** included; see *Data & licensing*.

## What is in this repository

| Path | What it is |
|---|---|
| `corpus_db.py` | SQLite schema, two-tier status rule, independent-study counts |
| `verify.py`, `snapshot.py`, `classify.py` | exact-quote check against downloaded text, page snapshots, source-type rules |
| `discover.py`, `load_candidates.py`, `reverify.py`, `apply_verdicts.py`, `apply_audit.py`, `retraction_check.py`, `check_design.py` | collection and verification pipeline |
| `embed_corpus.py`, `ask.py`, `followup.py`, `summary.py`, `api_server.py` | retrieval, answer generation, follow-up resolution, API |
| `eval_regression.py`, `eval_set.json`, `run_checks.py`, `agreement.py` | evaluation gate (12 cases), test runner, judge agreement (Cohen's kappa) |
| `test_*.py`, `smoke_test.py` | offline tests (no network, no API key) |
| `auto/` | daily PubMed candidate discovery into a separate staging database; nothing enters the live system automatically |
| `RELATION_CODEBOOK_v1.1.md`, `JUDGE_PROMPT*.md` | the written judging rules and judge prompts |
| `corpus_manifest.csv` | citation list of the real corpus: DOI and PMID only |
| `corpus_manifest_example.csv` | synthetic example of the format (NOT REAL STUDIES) |
| `docs/rag_flow_diagram.html` | one-page flow diagram |

## Architecture

```
library ─────────► retrieval ─────────► generation ─────────► evaluation
SQLite DB of        Chroma index over    counts computed by     12-case regression gate
verified claims     verified claims      code from claims;      (both tiers), unit and
(quote-checked,     only (MiniLM;        optional model         API tests, outside-family
judged)             ONNX in release)     narrative, machine-    judge audit
                                         checked
```

1. **Library.** Claims are extracted per source as exact quotes. `verify.py` checks that each quote appears in the text the script itself downloaded. Judges then decide whether the source supports the claim. Unverified claims are kept as `quarantined`, never deleted.
2. **Retrieval.** `embed_corpus.py` embeds only `verified` claims with `all-MiniLM-L6-v2` (the release uses the ONNX build of the same model, `RAG2_EMBED=onnx`). The index is derived and rebuilt from the database.
3. **Generation.** `ask.py` counts independent studies by relation: `interaction_reported`, `no_interaction_reported`, `combined_effect` (given together only, *not* interaction evidence). Every number is computed by code. An optional Claude narrative must reuse those numbers, cite sources, carry the "not health advice" note and stay under 280 words, or the code summary is shown instead.
4. **Evaluation.** `run_checks.py` runs the unit tests and the 12-case evaluation set in both tiers before each deploy. This is a regression gate, not an accuracy measure.

## Two verification tiers

| Tier | A claim is verified when |
|---|---|
| **Standard** | the quote is found in the source text **and** one judge (no codebook) says the title/abstract supports it. |
| **Detailed** | the quote is found **and** two judges (Sonnet and Opus) applying the written relation codebook both say *supported*. Partial support goes to quarantine. If open-access full text was judged and both full-text judges flag the claim, it is dropped. |

The current codebook is **v1.1** (`RELATION_CODEBOOK_v1.1.md`).

## Verified numbers

Computed from the private database (read-only) on 2026-12-04.

| Quantity | Value |
|---|---|
| Claims extracted (exact quotes) | 112 |
| Sources read | 82 (78 distinct DOI/PMID records in `corpus_manifest.csv`; 3 web/institution pages have neither) |
| Standard-tier verified claims | 70 |
| Detailed-tier verified claims | 35 |
| Detailed claims supported by both outside-family judges (Gemini, GPT) | 33 of 35 (1 by one judge, 1 by neither) |
| Standard claims supported by both / one / neither outside judge | 39 / 14 / 17 |
| Sources behind verified claims checked for retraction (PubMed, Crossref) | 53 of 55, none retracted; 2 had no identifier |
| Claims whose quote was not found (never judged) | 3 (so judges saw 109) |
| Detailed claims removed by the full-text check | 3 (38 → 35) |
| Sonnet vs Opus agreement with the codebook (Cohen's kappa) | 0.76 on the judge verdict files (codebook v1.1, before repair round 2); 0.71 on the current database decisions |
| Outside-family agreement with the codebook (kappa) | Claude vs Gemini 0.46–0.54, Claude vs GPT 0.51, Gemini vs GPT 0.55 |
| Evaluation set | 12 cases; 12/12 pass in both tiers (no-LLM mode) |

Detailed-tier relation mix: 20 interaction reported, 7 no interaction reported, 8 combined effect only.

**Early comparison (direction, not proof).** Five questions, an early corpus of 24 verified findings, claims checked blind against the cited study's abstract. Claims supported: this RAG 10/16, Perplexity 7/14, plain model 5/14. A fourth arm (no-abstract control) was run but not scored.

## How to run

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python run_checks.py --skip-eval     # all offline tests; no database, no network, no API key
```

The evaluation gate and the answer pipeline need a database of verified claims, which is not distributed. With your own database:

```bash
export RAG2_DB=/path/to/your_corpus.sqlite   # required: scripts never fall back to a default path
export RAG2_EMBED=onnx
export RAG2_CHROMA=./chroma_index
python embed_corpus.py --chroma "$RAG2_CHROMA"
python run_checks.py                         # tests + 12-case gate (the floors in eval_set.json fit the original corpus)
```

`corpus_db.connect()` raises `RAG2_DB is not set` when no path is given. Read-only scripts open the database with `mode=ro`. A runnable demo with a small synthetic database is in the companion deploy showcase.

## Limits

- **Daily narrative cap.** The optional narrative is limited to 30 narratives a day (each up to two model calls) by `RAG2_LLM_DAILY_CAP` (default 30). The counter lives in process memory and resets when the service restarts.
- **No per-IP rate limit.** The cap is global.
- **Question log is ephemeral** on the hosted service (`qa_log.jsonl` on temporary container disk).
- **Scope.** Only the collected supplement pairs are answered; other pairs return "not collected". Most claims were judged from title and abstract; full text is used where open access allows.
- **Judges are models too.** Agreement figures above are the honest measure of how far to trust them.

## Data & licensing

- **Shared:** code, codebook and prompts, the evaluation set (questions, expected notes and numeric floors), and citation identifiers (DOI / PMID in `corpus_manifest.csv`).
- **Not shared:** abstracts, full texts, page snapshots, extracted quotes and claims, judge input files, the SQLite database and the vector index. The source texts are under their publishers' licences.
- **What is measured:** fidelity of each claim to its source, not whether the source is scientifically correct.
- **Not health advice.** Answers summarise published evidence. They are not medical recommendations.

## License

Code: MIT (see `LICENSE`). Data: not distributed, no license applies.

## More

- Project page and short video: https://didemarslanyenihayat.ai.studio (open Dose of Reality, then the RAG tab)
- Short report (PDF): https://didemarslanyenihayat.ai.studio/Dose_of_Reality_RAG_Short_Report.pdf
- Live question page: https://dose-of-reality.streamlit.app
- Analysis repository: https://github.com/didemmrsln/dose-of-reality

Not health advice. This repository contains code and documentation only; the source texts and the verified database are not distributed.

# Relation codebook v1.1 (2026-11-03) — Dose of Reality, RAG stage 2

Purpose: one written definition that the collector and BOTH judges apply, so that "verified" means the same thing to everyone.
Principle: a claim enters the corpus only if the abstract (title + abstract text) directly supports it AND it is correctly labelled.
When a rule below leaves doubt, the verdict is `partial` (partial = quarantined, never shown to users).

## 1. Relation labels (what the study shows about the PAIR A + B)

**interaction_reported** — the study contains a comparison that isolates the influence of one agent on the other's outcome, or on the joint effect, and the result shows a change. Qualifying designs:
  (a) Absorption / bioavailability / status of A measured with vs without B (same subjects or randomised groups) and it differs.
  (b) Multi-arm or factorial design with the single-agent arms needed for the outcome (A alone, B alone, A+B, control), and the result shows A+B differs from what the single arms predict, OR the authors report a significant interaction term (P-interaction), OR they state that one agent reduced/enhanced the other's effect.
  (c) A+B compared with A alone on A's OWN handling (A's absorption or A's status), showing B changed it.
  NOT enough: A+B compared with only one single agent on a shared clinical outcome (e.g. bone density) — that is `combined_effect`. An uncontrolled before/after change cannot support interaction.

**no_interaction_reported** — same qualifying designs as above, and the abstract states that one agent did not change the other's outcome (no interaction / no effect of B on A). A null main effect of the treatments on an outcome (e.g. "no treatment affected growth") is NOT evidence of no interaction -> `partial`.

**combined_effect** — both agents are part of the intervention that was tested (same arm, or one added on top of a background that ALL participants received and that the abstract states with its dose), and an outcome is reported for that combined exposure against a comparator, but the design lacks the single-agent arms needed for the interaction labels. This is NOT interaction evidence. Not allowed when the finding is only the added agent's own expected effect on its own nutrient status (e.g. "adding zinc raised zinc status") -> `partial`.

**mentioned_not_tested** — limitation or background sentences about a possible interaction. Never loaded as a finding.

## 2. Judging rules (apply in this order; the first failing rule decides)

1. Quote and structured fields must agree: effect direction, outcome (effect_on), dose_info, population_type (human / animal / in_vitro).
2. Agent identity. Vitamin D3 = cholecalciferol. **v1.1 scope change (post hoc, disclosed): a plain, unspecified "vitamin D" (supplement or background) is accepted as the vitamin D agent**, because most abstracts do not state the form; active analogues and metabolites (alfacalcidol, 1-alpha-hydroxyvitamin D3, calcitriol, 1,25(OH)2D, paricalcitol) are NOT accepted -> partial. Vitamin K2 = MK-4, MK-7, menatetrenone; K1/phylloquinone or unspecified "vitamin K" is not K2 -> partial (unchanged). Zinc or iron delivered inside a multi-nutrient mix cannot be attributed to that agent -> partial. Other rules (relation label, condition, review synthesis, sub-results, dose requirement for combined_effect background) still apply in full.
3. Relation label must follow section 1. If the quote is real but the label is wrong, verdict = `partial` and the reason must say `relabel->X`.
4. Condition-specific results. If the abstract reports different results for different forms, doses, matrices or sub-studies, the claim is `supported` only if effect_on / dose_info states the condition it describes; otherwise `partial`.
5. Reviews and meta-analyses: the claim must be the review's own synthesis or its stated conclusion about the pair. A review sentence that merely cites other studies or animal work as background -> `partial`. Reviews may carry `interaction_reported` only when they conclude interaction on pooled/compared evidence for the pair.
6. Sub-results of mixed findings (one outcome improves, another does not; "preserved" is not "increased") -> `partial` unless the claim states exactly that sub-result.
7. Only then `supported`. `not_supported` = the passage contradicts the claim or does not address it at all.

## 3. Outputs
Each judge returns, per claim: claim_id, verdict (supported / partial / not_supported), reason (short), and, when a label change is needed, `relabel->interaction_reported|no_interaction_reported|combined_effect`. A claim becomes `verified` only if the script-checked quote is exact AND BOTH judges say supported (corpus_db.set_status). A relabel suggestion is applied only when both judges suggest the same label; the relabelled claim is then re-judged by both.

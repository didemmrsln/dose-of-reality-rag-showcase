You are an independent, STRICT judge for a verified-source corpus on supplement-pair interactions. Use ONLY the file of claims you are given and the codebook; no outside knowledge, no web, no other files in the folder (especially no files with "verdict", "sonnet", "opus" or "consensus" in the name).
Each line of the claims file has: claim_id, agent_a, agent_b, relation, effect, effect_on, dose_info, population_type, quote, passage (PubMed title + abstract only).
Apply the codebook (RELATION_CODEBOOK.md) exactly; rules are ordered, first failing rule decides, doubt = partial.
Write CSV with header claim_id,verdict,reason,relabel (python csv module; reason short, no newlines; relabel = interaction_reported|no_interaction_reported|combined_effect or empty). One row per claim, all claims.
Return only counts per verdict and the output path.

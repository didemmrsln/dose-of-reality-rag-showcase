"""eval_regression.py — fixed evaluation set: the regression gate for pilot quality.

  python eval_regression.py             # checks without the LLM (count floors, evidence mix, quarantine leaks)
  python eval_regression.py --mode standard   # STANDARD tier (one judge) floors: min_counts / min_excluded
  python eval_regression.py --mode detailed   # DETAILED tier (codebook + two judges): min_counts_detailed / min_excluded_detailed (default)
  python eval_regression.py --llm       # + answer checks (real LLM call, needs an API key)
  RAG2_DB=<db> python eval_regression.py --set eval_set.json --chroma chroma_rag2   # or --db <db>

Gate logic: exit code 1 if counts fall below the floors in eval_set.json, a quarantined quote appears in the answer
evidence, the answer contains a forbidden pattern, or a citation points to a tag that is not in the evidence.
Exit code 0 = passed. Run it before and after each new loading round.
"""
import os
import argparse
import json
import re
import sys

import corpus_db as db
import ask


def check_counts(res, case, mode="standard"):
    errs = []
    sfx = "_detailed" if mode == "detailed" else ""
    for rel, mins in case.get("min_counts" + sfx, {}).items():
        got = res["counts"].get(rel, {})
        for k, v in mins.items():
            if got.get(k, 0) < v:
                errs.append(f"count dropped: {rel}.{k} = {got.get(k, 0)} (floor {v})")
    if res.get("excluded", 0) < case.get("min_excluded" + sfx, 0):
        errs.append(f"excluded count dropped: {res.get('excluded', 0)} < {case['min_excluded' + sfx]}")
    return errs


def check_evidence(res, case, quarantined_quotes):
    errs = []
    rels = {e["relation"] for e in res.get("evidence", [])}
    for r in case.get("evidence_relations", []):
        if r not in rels:
            errs.append(f"{r} is not represented in the evidence (present: {sorted(rels)})")
    for e in res.get("evidence", []):
        if (e.get("quote") or "").strip() in quarantined_quotes:
            errs.append(f"quarantined quote leaked into the evidence: {e['quote'][:60]}...")
        if e.get("source_type") not in ("peer_reviewed_primary", "review_or_meta", "institution"):
            errs.append(f"source type not allowed in the evidence: {e.get('source_type')}")
    return errs


def check_answer(res, case, spec):
    errs = []
    text = res.get("answer") or ""
    low = text.lower()
    for s in case.get("answer_must_contain", []):
        if s.lower() not in low:
            errs.append(f"missing from the answer: {s!r}")
    note_any = case.get("answer_note_any")
    if note_any and not any(p.lower() in low for p in note_any):
        errs.append(f"required note missing (one of these): {note_any}")
    any_ = case.get("answer_pattern_any")
    if any_ and not any(p.lower() in low for p in any_):
        errs.append(f"none of these in the answer: {any_}")
    for p in spec.get("forbidden_answer_patterns", []):
        if re.search(p, text, re.I):
            errs.append(f"forbidden pattern: {p}")
    if len(text.split()) > spec.get("max_answer_words", 300):
        errs.append(f"answer too long: {len(text.split())} words")
    tags = {e["tag"] for e in res.get("evidence", [])}
    for t in re.findall(r"\[(E\d+)\]", text):
        if t not in tags:
            errs.append(f"citation not in the evidence: {t}")
    if res.get("warnings"):
        errs.append(f"answer guard warning: {res['warnings']}")
    return errs


def quarantined_quotes(con, mode="detailed"):
    col = db.tier_col(mode)
    ok = {(r["quote"] or "").strip() for r in con.execute(f"select quote from claims where {col}='verified'")}
    return {(r["quote"] or "").strip() for r in con.execute(f"select quote from claims where {col}='quarantined'")} - ok


def run_case(case, spec, a, con, qq, use_llm, mode="detailed"):
    called = []
    spy = lambda model, system, user: (called.append(1), ask.call_llm(model, system, user))[1]
    res = ask.answer(case["question"], a.db, a.chroma, model=a.model, llm=spy, use_llm=use_llm, log=False, mode=mode)
    errs = []
    if case.get("no_llm_call") and called:
        errs.append("the LLM was called but this case must not call it")
    expected = case.get("status_detailed", case["status"]) if mode == "detailed" else case["status"]
    for rel, mx in case.get("max_counts" + ("_detailed" if mode == "detailed" else ""), {}).items():       # inflation gate: count ceiling (frozen after the codebook)
        for k, v in mx.items():
            if res.get("counts") and res["counts"][rel].get(k, 0) > v:
                errs.append(f"count inflated: {rel}.{k} = {res['counts'][rel][k]} (ceiling {v})")
    if res["status"] == "answered_fallback":
        errs.append(f"model answer failed the guard: {res.get('guard_failures')}")
    if res["status"] not in expected and not (not use_llm and res["status"] == "evidence_only" and "answered" in expected):
        errs.append(f"status {res['status']} (expected {expected})")
    if res["status"] in ("answered", "evidence_only"):
        errs += check_counts(res, case, mode)
        errs += check_evidence(res, case, qq)
        if use_llm:
            errs += check_answer(res, case, spec)
    return errs


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", default="eval_set.json")
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--chroma", default=os.environ.get("RAG2_CHROMA", "chroma_rag2"))
    ap.add_argument("--model", default=ask.DEFAULT_MODEL)
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--mode", choices=("standard", "detailed"), default="detailed")
    a = ap.parse_args()
    spec = json.load(open(a.set, encoding="utf-8"))
    con = db.connect(a.db, readonly=True)
    qq = quarantined_quotes(con, a.mode)
    print(f"Tier: {a.mode}")
    fails = 0
    for case in spec["cases"]:
        errs = run_case(case, spec, a, con, qq, a.llm, a.mode)
        print(("PASSED " if not errs else "FAILED ") + case["id"])
        for e in errs:
            print("   -", e)
        fails += bool(errs)
    print(f"\n{len(spec['cases']) - fails}/{len(spec['cases'])} cases passed" + ("" if a.llm else "  (no-LLM mode; --llm also runs the answer checks)"))
    sys.exit(1 if fails else 0)

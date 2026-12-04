import json
import eval_regression as ev

spec = json.load(open("eval_set.json", encoding="utf-8"))
ok = lambda n, c: (print(("OK   " if c else "FAIL ") + n), c or (_ for _ in ()).throw(AssertionError(n)))
case = spec["cases"][1]  # d3k2

# the test input is derived from the case's OWN floors: the test does not go stale when the baseline is frozen again
good = {"counts": {rel: dict(m) for rel, m in case["min_counts"].items()}, "excluded": case.get("min_excluded", 0)}
ok("count floor passes", ev.check_counts(good, case) == [])
bad = {"counts": {rel: dict(m) for rel, m in good["counts"].items()}, "excluded": good["excluded"] - 1}
bad["counts"]["interaction_reported"]["primary"] -= 1
e = ev.check_counts(bad, case)
ok("a drop is caught (primary and excluded)", len(e) == 2 and any("primary" in x for x in e) and any("excluded" in x for x in e))

evid = [{"tag": "E1", "relation": "interaction_reported", "quote": "q1", "source_type": "peer_reviewed_primary"},
        {"tag": "E2", "relation": "combined_effect", "quote": "q2", "source_type": "review_or_meta"}]
ok("evidence mix passes", ev.check_evidence({"evidence": evid}, case, {"zzz"}) == [])
ok("quarantine leak is caught", any("leaked" in x for x in ev.check_evidence({"evidence": evid}, case, {"q2"})))
ok("missing relation type is caught", any("represented" in x for x in ev.check_evidence({"evidence": evid[:1]}, case, set())))
ok("disallowed source type is caught",
   any("source type" in x for x in ev.check_evidence({"evidence": [dict(evid[0], source_type="commercial_web")]}, case, set())))

txt = ("Combined effect only: the pair was given together without single-agent comparison arms [E2]. "
       "Behavioural/evidence summary, not health advice.")
ok("answer check passes", ev.check_answer({"answer": txt, "evidence": evid, "warnings": []}, case, spec) == [])
ok("forbidden pattern is caught", any("forbidden" in x for x in ev.check_answer(
    {"answer": txt + " It is safe to take both and you should take them.", "evidence": evid, "warnings": []}, case, spec)))
ok("citation not in the evidence is caught", any("E9" in x for x in ev.check_answer(
    {"answer": txt + " [E9]", "evidence": evid, "warnings": []}, case, spec)))
ok("missing required wording is caught", any(("missing from the answer" in x or "required note" in x) for x in ev.check_answer(
    {"answer": "Something else [E1].", "evidence": evid, "warnings": []}, case, spec)))
_trtxt = txt.replace("Behavioural/evidence summary, not health advice.", "Davranış/kanıt özeti, sağlık tavsiyesi değildir.")
ok("Turkish required note is accepted", not any("required note" in x for x in ev.check_answer({"answer": _trtxt, "evidence": evid, "warnings": []}, case, spec)))
ok("a warning is caught", any("warning" in x for x in ev.check_answer(
    {"answer": txt, "evidence": evid, "warnings": ["DOI uydurma"]}, case, spec)))
print("evaluation gate tests passed.")

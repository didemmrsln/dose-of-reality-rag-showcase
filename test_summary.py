"""test_summary.py — summary sentences: numbers match the counts exactly, direction is right, no forbidden wording."""
import re
import summary as sm

ok = lambda n, c: (print(("OK   " if c else "FAIL ") + n), c or (_ for _ in ()).throw(AssertionError(n)))
def res(ir, nr, ce, irn=0, lang="en"):
    mk = lambda p, nh=0: {"primary": p, "primary_nonhuman": nh, "primary_human": p - nh, "review": 0, "institution": 0}
    return {"lang": lang, "pair": "iron × zinc", "counts": {"interaction_reported": mk(ir, irn), "no_interaction_reported": mk(nr), "combined_effect": mk(ce)},
            "evidence": [], "excluded": 0, "mixed": 0}

t = sm.plain_summary(res(17, 7, 4, 3))
ok("'both' when both directions are present", "both" in t)
ok("numbers match exactly", "17 independent primary studies reported an interaction and 7 reported none" in t and "3 of the 17" in t and "4 more primary studies" in t)
ok("majority direction is right", "interaction are more common" in t)
ok("closing gives no verdict", "not a verdict" in t)
t = sm.plain_summary(res(2, 5, 0))
ok("direction flips when no-interaction is the majority", "no interaction are more common" in t and "more primary" not in t)
t = sm.plain_summary(res(1, 1, 0))
ok("equal counts are called equal", "about equally common" in t and "1 independent primary study reported" in t)
t = sm.plain_summary(res(3, 0, 0, 3))
ok("interaction only + all in vitro/animal", "only report an interaction" in t and "All of the interaction reports come from in vitro or animal" in t and "so reports" not in t)
t = sm.plain_summary(res(0, 0, 2))
ok("says so when there is no primary interaction study", "no verified primary study reports an interaction" in t and "2 more primary studies" in t)
t = sm.plain_summary(res(4, 2, 1, 0, "tr"))
ok("Turkish: numbers and direction", "4 bağımsız birincil çalışma etkileşim, 2 çalışma etkileşim olmadığını bildirmiş, yani etkileşim bildirenler çoğunlukta" in t and "hüküm değildir" in t)
for r in (res(17, 7, 4, 3), res(0, 0, 2), res(1, 1, 0, 0, "tr")):
    tx = sm.plain_summary(r)
    ok("no advice/safety wording", not re.search(r"\b(safe|unsafe|should|avoid|recommend|güvenli|almalısınız|kaçının)\b", tx, re.I))
ok("balance bar counts", sm.balance(res(17, 7, 4)) == (17, 7, 4))
r = res(2, 1, 0); r["evidence"] = [
    {"relation": "interaction_reported", "study": "S1", "tag": "E1", "link": "u1", "population_type": "human", "population_detail": "infants", "dose_info": "10 mg", "effect_on": "zinc status", "study_design": "rct"},
    {"relation": "interaction_reported", "study": "S1", "tag": "E2", "link": "u1", "population_type": "human", "population_detail": "infants", "dose_info": "10 mg", "effect_on": "zinc status", "study_design": "rct"},
    {"relation": "no_interaction_reported", "study": "S2", "tag": "E3", "link": "u2", "population_type": "human", "population_detail": "", "dose_info": "", "effect_on": "", "study_design": "cohort"}]
secs = sm.detail_sections(r, design_fn=lambda d: d)
ok("sections in relation order, no combined effect because it is empty", [x["rel"] for x in secs] == ["interaction_reported", "no_interaction_reported"])
ok("a repeated study-outcome-dose is one line", len(secs[0]["items"]) == 1 and "infants" in secs[0]["items"][0]["line"] and "dose/form: 10 mg" in secs[0]["items"][0]["line"])
print("summary tests passed.")

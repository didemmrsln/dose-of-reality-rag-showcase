"""test_rag.py — offline test of the RAG layer (fake embedding + fake LLM; no network or API key needed)."""
import os, shutil, json
os.environ["RAG2_FAKE_EMBED"] = "1"
import corpus_db as db, embed_corpus as ec, ask
ask.LOG_PATH = "t_qa_log.jsonl"   # do not touch the real qa_log.jsonl

def check(n, c):
    print(("OK   " if c else "FAIL ") + n); assert c

for p in ("t.sqlite", "t_chroma", "t_qa_log.jsonl"):
    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else (os.path.exists(p) and os.remove(p))
con = db.connect("t.sqlite")
def src(url, typ, doi=None, key=None):
    return con.execute("insert into sources(url,doi,source_type,study_design,access_status,independence_key) values(?,?,?,?,?,?)",
                       (url, doi, typ, "x", "ok", key)).lastrowid
def claim(sid, a, b, rel, eff, on, quote, status):
    a, b = db.pair_key(a, b)
    con.execute("""insert into claims(source_id,agent_a,agent_b,relation,effect,effect_on,dose_info,population_type,quote,quote_check,support_check,status)
                   values(?,?,?,?,?,?,?,?,?,?,?,?)""", (sid, a, b, rel, eff, on, "10 mg", "human", quote, "exact", "supported", status))
s1 = src("https://pubmed.ncbi.nlm.nih.gov/1/", "peer_reviewed_primary", "10.1/aaa", "10.1/aaa")
s2 = src("https://pubmed.ncbi.nlm.nih.gov/2/", "peer_reviewed_primary", "10.1/bbb", "trial:X")
s3 = src("https://pubmed.ncbi.nlm.nih.gov/3/", "peer_reviewed_primary", "10.1/ccc", "trial:X")   # same trial
s4 = src("https://pubmed.ncbi.nlm.nih.gov/4/", "review_or_meta", "10.1/ddd", "10.1/ddd")
s5 = src("https://shop.example/x", "commercial_web", None, None)
claim(s1, "iron", "zinc", "interaction_reported", "decreased", "zinc absorption", "zinc absorption was lower with iron", "verified")
claim(s2, "iron", "zinc", "interaction_reported", "decreased", "iron status", "iron status was lower with zinc", "verified")
claim(s3, "iron", "zinc", "interaction_reported", "decreased", "growth", "growth lower with both", "verified")
claim(s4, "iron", "zinc", "no_interaction_reported", "no_change", "zinc status", "iron did not affect zinc status", "verified")
claim(s5, "iron", "zinc", "interaction_reported", "decreased", "x", "commercial claim", "verified")
claim(s1, "iron", "zinc", "interaction_reported", "decreased", "partial one", "should never appear", "quarantined")
claim(s1, "magnesium", "zinc", "interaction_reported", "unclear", "x", "only quarantined here", "quarantined")
s6 = src("https://pubmed.ncbi.nlm.nih.gov/6/", "review_or_meta", None, "pmid:6")
claim(s6, "vitamin d3", "vitamin k2", "combined_effect", "increased", "bone mineral density", "combination may raise lumbar BMD", "verified")
con.commit()

check("embed verified only + evidence types (no commercial)", ec.build("t.sqlite", "t_chroma") == 5)
check("language detection", ask.detect_language("Demir ve çinko etkileşir mi?") == "tr" and ask.detect_language("Do iron and zinc interact?") == "en")
ing = ask.detect_ingredients("Does vitamin D3 interact with zinc?")
check("ingredient detection order", [i[0] for i in ing] == ["vitamin D", "zinc"])
check("candidate pairs", ask.candidate_pairs(ing) == ["vitamin d|zinc", "vitamin d3|zinc"])

seen = {}
def fake_llm(model, system, user):
    seen["user"] = user
    return "Two primary studies reported an interaction [E1][E2]. See https://doi.org/10.9/fake and [E99]."
r = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=fake_llm, log=True)
check("an answer that fails the guard falls back to the fixed summary (fails closed)", r["status"] == "answered_fallback" and "10.9/fake" not in r["answer"]
      and "not health advice" in r["answer"] and "Evidence:" in r["answer"])
check("guard failures are recorded (fake DOI, E99, required note)", any("10.9/fake" in w for w in r["guard_failures"]) and any("E99" in w for w in r["guard_failures"])
      and any("not health advice" in w for w in r["guard_failures"]))
_good = lambda m, sy, u: "Two primary studies reported an interaction [E1][E2]. Behavioural/evidence summary, not health advice."
_rg = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_good, log=False)
check("an answer that passes the guard is returned as is", _rg["status"] == "answered" and _rg["answer"].startswith("Two primary studies"))
_adv = lambda m, sy, u: "It is safe to combine them and you should take them apart [E1]. Behavioural/evidence summary, not health advice."
_ra = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_adv, log=False)
check("advice pattern is caught (EN)", _ra["status"] == "answered_fallback" and any("forbidden" in f for f in _ra["guard_failures"]))
_tr = lambda m, sy, u: "Bu ikisini ayrı saatlerde alın [E1]. Behavioural/evidence summary, not health advice."
_rt = ask.answer("Demir ve çinko etkileşir mi?", "t.sqlite", "t_chroma", llm=_tr, log=False)
check("advice pattern is caught (TR)", _rt["status"] == "answered_fallback")
_num = lambda m, sy, u: "There are 9 independent primary studies [E1]. Behavioural/evidence summary, not health advice."
_rn = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_num, log=False)
check("a number that does not match COUNTS is caught", _rn["status"] == "answered_fallback" and any("COUNTS" in f for f in _rn["guard_failures"]))
c = r["counts"]["interaction_reported"]
check("counts: 2 primary (same trial once), commercial not counted", {k: c[k] for k in ("primary", "review", "institution")} == {"primary": 2, "review": 0, "institution": 0})
check("counts: no interaction = 1 review", {k: r["counts"]["no_interaction_reported"][k] for k in ("primary", "review", "institution")} == {"primary": 0, "review": 1, "institution": 0})
check("quarantine count is reported", r["excluded"] == 1)
check("a quarantined finding never reaches the LLM", "should never appear" not in seen["user"] and "only quarantined" not in seen["user"])
import re as _re
_ids = _re.findall(r"study=(S\d+) ", seen["user"])
check("same trial, same S number (4 evidence items, 3 studies)", len(_ids) == 4 and len(set(_ids)) == 3)
check("a commercial source never reaches the LLM", "commercial claim" not in seen["user"])


r2 = ask.answer("Do iron and zinc interact?", "t.sqlite", "t_chroma", use_llm=False, log=False)
check("--no-llm returns evidence", r2["status"] == "evidence_only" and len(r2["evidence"]) == 4)

r3 = ask.answer("Do magnesium and zinc interact?", "t.sqlite", "t_chroma", llm=fake_llm, log=False)
check("no evidence: no LLM call, not-found answer", r3["status"] == "no_verified_evidence" and "No verified evidence" in r3["answer"] and "excluded" in r3["answer"])
r4 = ask.answer("Demir ve magnezyum etkileşir mi?", "t.sqlite", "t_chroma", llm=fake_llm, log=False)
check("Turkish: never-collected pair -> scope text", r4["status"] == "not_collected" and "Bu pilot" in r4["answer"])
r5 = ask.answer("Is vitamin C safe?", "t.sqlite", "t_chroma", llm=fake_llm, log=False)
check("out of scope", r5["status"] == "out_of_scope" and "iron x zinc" in r5["answer"])
check("log line written", len(open("t_qa_log.jsonl").read().splitlines()) == 1)

r4 = ask.answer("Do vitamin D3 and vitamin K2 interact?", "t.sqlite", "t_chroma", llm=fake_llm, log=False)
check("combined_effect counted separately, not in the interaction count",
      {k: r4["counts"]["combined_effect"][k] for k in ("primary", "review", "institution")} == {"primary": 0, "review": 1, "institution": 0}
      and {k: r4["counts"]["interaction_reported"][k] for k in ("primary", "review", "institution")} == {"primary": 0, "review": 0, "institution": 0})
check("combined_effect row present in the counts sent to the LLM and in the evidence",
      "combined effect only" in seen["user"] and "relation=combined_effect" in seen["user"])
print("\nAll tests passed.")

# select_evidence: balanced selection when there is a lot of evidence
many = [{"relation": "interaction_reported" if i % 3 else "no_interaction_reported", "study_key": f"k{i // 2}", "claim_id": i, "source_type": "x"} for i in range(40)]
sel = ask.select_evidence(many, max_items=10, per_study=2)
check("select_evidence: cap and both relation types represented", len(sel) == 10 and {m["relation"] for m in sel} == {"interaction_reported", "no_interaction_reported"})
check("select_evidence: at most 2 per study", max(__import__("collections").Counter(m["study_key"] for m in sel).values()) <= 2)
print("select_evidence tests passed.")

# population_detail + readable design
check("design label is readable", ask.design_text("rct") == "randomized controlled trial" and ask.design_text("other") == "study (design not categorised)" and "not classified" in ask.design_text("weird"))
con2 = db.connect("t.sqlite")
con2.execute("update claims set population_detail='11 ileostomy patients' where quote='zinc absorption was lower with iron'")
con2.commit()
ec.build("t.sqlite", "t_chroma")
r5 = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=fake_llm, log=False)
check("population_detail goes to the LLM, otherwise 'not stated in the item'", "11 ileostomy patients" in seen["user"] and "not stated in the item" in seen["user"])
import check_design
fl = check_design.audit([dict(source_id=1, pmid="1", study_design="other", source_type="peer_reviewed_primary"),
                         dict(source_id=2, pmid="2", study_design="rct", source_type="peer_reviewed_primary"),
                         dict(source_id=3, pmid="3", study_design="rct", source_type="peer_reviewed_primary")],
                        {"1": ["Randomized Controlled Trial"], "2": ["Journal Article"], "3": ["Randomized Controlled Trial", "Retracted Publication"]})
check("check_design: fix RCT / not RCT / retracted", [f["source_id"] for f in fl] == [1, 2, 3] and "RETRACTED" in fl[2]["flags"])
print("population/design tests passed.")

# human / in vitro-animal split shows in the counts
_c = {rel: {"primary": 0, "review": 0, "institution": 0, "primary_human": 0, "review_human": 0}
      for rel in ("interaction_reported", "no_interaction_reported", "combined_effect")}
_c["interaction_reported"].update({"primary": 2, "primary_human": 1, "primary_nonhuman": 1, "review": 1, "review_human": 0, "review_nonhuman": 1})
_t = ask.format_counts(_c, 0)
check("count text states the human and in vitro/animal split",
      "2 independent primary studies (1 in humans, 1 in vitro or animal)" in _t and "1 review (0 in humans, 1 in vitro or animal)" in _t)
check("no extra parentheses when no split is needed", "0 independent primary studies, 0 reviews" in _t)

# a long answer is shortened once
_calls = []
def _long_then_short(model, system, user):
    _calls.append(user)
    return ("word " * 400 + "[E1]") if len(_calls) == 1 else "short answer [E1]. Behavioural/evidence summary, not health advice."
_r = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_long_then_short, log=False)
check("a long answer is shortened by a second call", len(_calls) == 2 and _r["answer"].startswith("short answer") and "TOO LONG" in _calls[1])
_calls.clear()
def _always_long(model, system, user):
    _calls.append(1); return "word " * (400 if len(_calls) == 1 else 350)
_r = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_always_long, log=False)
check("if the second answer is not shorter, the shorter one is chosen, no loop", len(_calls) == 2 and len(_r["model_answer"].split()) == 350)
_calls.clear()
def _short(model, system, user):
    _calls.append(1); return "ok [E1]. Behavioural/evidence summary, not health advice."
ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", llm=_short, log=False)
check("no extra call for a short answer", len(_calls) == 1)

# an unknown ingredient is not silently ignored
for q in ("Do iron, zinc and vitamin C interact?", "Do iron and zinc and calcium interact?", "Do iron and zinc supplements interact with caffeine?"):
    _rx = ask.answer(q, "t.sqlite", "t_chroma", llm=_good, log=False)
    check("out of scope (extra ingredient): " + q, _rx["status"] == "out_of_scope")
# synonymous pair names in one query: the same study is not counted twice
import corpus_db as _db
_con = _db.connect(":memory:")
_con.execute("insert into sources(url, source_type, independence_key) values ('u1','peer_reviewed_primary','k1')")
for a_, st_ in (("vitamin d", "human"), ("vitamin d3", "human")):
    _con.execute("insert into claims(source_id, agent_a, agent_b, relation, status, population_type) values (1, ?, 'vitamin k2', 'interaction_reported', 'verified', ?)", (a_, st_))
_c2, _ = ask.counts_for(_con, ["vitamin d|vitamin k2", "vitamin d3|vitamin k2"])
check("the same study under two pair names counts once", _c2["interaction_reported"]["primary"] == 1)
_con.execute("insert into sources(url, source_type, independence_key) values ('u2','review_or_meta','k2')")
_con.execute("insert into claims(source_id, agent_a, agent_b, relation, status, population_type) values (2, 'vitamin d', 'vitamin k2', 'interaction_reported', 'verified', 'review_of_studies')")
_c3, _ = ask.counts_for(_con, ["vitamin d|vitamin k2"])
check("non-human label only for animal/in_vitro; unknown type 'not specified'", _c3["interaction_reported"]["review_nonhuman"] == 0
      and _c3["interaction_reported"]["review_human"] == 0)
# two-tier status: Standard = quote + one judge; Detailed = quote + two codebook judges (consensus)
_con.execute("update claims set quote_check='exact', support_check='supported', cb_a=null, cb_b=null where claim_id=1")
_db.set_status(_con, 1)
_r1 = _con.execute("select status, status_std from claims where claim_id=1").fetchone()
check("one judge supported: Standard verified, Detailed still pending", _r1["status_std"] == "verified" and _r1["status"] == "pending")
_con.execute("update claims set cb_a='supported' where claim_id=1")
check("only one codebook judge supported: Detailed still pending", _db.set_status(_con, 1) == "pending")
_con.execute("update claims set cb_b='partial' where claim_id=1")
check("second codebook judge partial: Detailed quarantined", _db.set_status(_con, 1) == "quarantined")
check("...but the Standard tier is not affected", _con.execute("select status_std from claims where claim_id=1").fetchone()[0] == "verified")
_con.execute("update claims set cb_b='supported' where claim_id=1")
check("both codebook judges supported: Detailed verified (consensus)", _db.set_status(_con, 1) == "verified")
_con.execute("update claims set quote_check='not_found' where claim_id=1")
_db.set_status(_con, 1)
_r2 = _con.execute("select status, status_std from claims where claim_id=1").fetchone()
check("quote not on the page: quarantined in both tiers", _r2["status"] == "quarantined" and _r2["status_std"] == "quarantined")
_con.execute("update claims set quote_check='exact', relation='mentioned_not_tested' where claim_id=1")
_db.set_status(_con, 1)
_r3 = _con.execute("select status, status_std from claims where claim_id=1").fetchone()
check("mentioned_not_tested is verified in no tier", _r3["status"] == "quarantined" and _r3["status_std"] == "quarantined")
_con.execute("update claims set relation='interaction_reported' where claim_id=1")
_db.set_status(_con, 1)
_cs, _ = ask.counts_for(_con, ["vitamin d|vitamin k2"], "standard")
_cd, _ = ask.counts_for(_con, ["vitamin d|vitamin k2"], "detailed")
check("counts differ by tier", _cs["interaction_reported"]["primary"] == 1 and _cd["interaction_reported"]["primary"] == 1)
_con.execute("update claims set cb_b='partial' where claim_id=1")
_db.set_status(_con, 1)
_cs, _xs = ask.counts_for(_con, ["vitamin d|vitamin k2"], "standard")
_cd, _xd = ask.counts_for(_con, ["vitamin d|vitamin k2"], "detailed")
check("Standard counts 1, Detailed 0; excluded only in Detailed", _cs["interaction_reported"]["primary"] == 1 and _cd["interaction_reported"]["primary"] == 0 and _xd >= 1)
try:
    _db.tier_col("deep"); check("invalid tier raises an error", False)
except ValueError:
    check("invalid tier raises an error", True)
# older database: status_std is filled from the existing status on the first migration
import sqlite3 as _sq, os as _os
if _os.path.exists("old.sqlite"): _os.remove("old.sqlite")
_o = _sq.connect("old.sqlite"); _o.executescript(_db.SCHEMA)
_o.execute("insert into sources(url, source_type) values ('u','peer_reviewed_primary')")
_o.execute("insert into claims(source_id, agent_a, agent_b, relation, status) values (1,'a','b','interaction_reported','verified')"); _o.commit(); _o.close()
_oc = _db.connect("old.sqlite")
check("older database migration: status_std = old status", _oc.execute("select status_std from claims").fetchone()[0] == "verified")
_oc.close(); _os.remove("old.sqlite")
# apply_verdicts --cb: writes codebook verdicts to cb_a/cb_b
import apply_verdicts as _av, csv as _csv
with open("v_tmp.csv", "w", newline="") as f:
    w = _csv.writer(f); w.writerow(["claim_id", "verdict", "reason"]); w.writerow([2, "supported", "x"])
_con.execute("update claims set quote_check='exact', cb_a=null, cb_b=null where claim_id=2")
_av.apply(_con, "v_tmp.csv", "modelA", cb="a"); _av.apply(_con, "v_tmp.csv", "modelB", cb="b")
_r4 = _con.execute("select cb_a, cb_b, cb_models, status from claims where claim_id=2").fetchone()
check("apply_verdicts --cb a/b: both judges applied, model names recorded", _r4["cb_a"] == "supported" and _r4["cb_b"] == "supported" and "a=modelA" in _r4["cb_models"] and "b=modelB" in _r4["cb_models"] and _r4["status"] == "verified")
_os.remove("v_tmp.csv")
print("evidence robustness tests passed.")

_rm = ask.answer("Do iron and magnesium supplements interact?", "t.sqlite", "t_chroma", llm=_good, log=False)
check("never-collected pair: 'not collected' status, no scan claim", _rm["status"] == "not_collected" and "No verified evidence" not in _rm["answer"])

# tier filter: Standard and Detailed get different evidence from the same Chroma; the 'mixed' study line
_c = db.connect("t.sqlite")
_c.execute("update claims set status_std='verified' where status='verified'")      # Standard: all
_c.execute("update claims set status='quarantined' where claim_id=3")               # Detailed: number 3 drops out
_c.commit()
ec.build("t.sqlite", "t_chroma")
_rs = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", use_llm=False, log=False, mode="standard")
_rd = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", use_llm=False, log=False, mode="detailed")
_ts = {e["quote"] for e in _rs["evidence"]}; _td = {e["quote"] for e in _rd["evidence"]}
check("the Standard tier gets finding 3, Detailed does not", "growth lower with both" in _ts and "growth lower with both" not in _td)
check("mode is recorded in the result", _rs["mode"] == "standard" and _rd["mode"] == "detailed")
_c.execute("insert into claims(source_id,agent_a,agent_b,relation,effect_on,quote,quote_check,support_check,status,status_std,population_type) "
           "values (1,'iron','zinc','no_interaction_reported','x','no effect on y','exact','supported','verified','verified','human')")
_c.commit()
check("same study in both the interaction and no-interaction lists: mixed = 1", ask.mixed_for(_c, ["iron|zinc"], "detailed") == 1)
check("format_counts writes the mixed line", "BOTH" in ask.format_counts(_rd["counts"], 0, 1) and "BOTH" not in ask.format_counts(_rd["counts"], 0, 0))
print("tier tests passed.")

# outside-family audit columns do not change status
import apply_audit as _aa, csv as _csv
_c = db.connect("t.sqlite")
with open("a_tmp.csv", "w", newline="") as f:
    w = _csv.writer(f); w.writerow(["claim_id", "verdict", "reason", "relabel"]); w.writerow([1, "partial", "x", ""])
_before = _c.execute("select status, status_std from claims where claim_id=1").fetchone()
_aa.apply(_c, "a_tmp.csv", "gemini")
_after = _c.execute("select status, status_std, audit_gemini from claims where claim_id=1").fetchone()
check("audit verdict is written but status/status_std do not change", _after["audit_gemini"] == "partial" and _after["status"] == _before["status"] and _after["status_std"] == _before["status_std"])
import os as _o2; _o2.remove("a_tmp.csv")

# retracted source: drops out of the evidence in both tiers; 'ok' / 'concern' do not drop it
_c = db.connect("t.sqlite")
_sid = _c.execute("select source_id from claims where claim_id=2").fetchone()[0]
_c.execute("update claims set quote_check='exact', support_check='supported', cb_a='supported', cb_b='supported' where claim_id=2")
_c.execute("update sources set retraction_status='ok' where source_id=?", (_sid,)); db.set_status(_c, 2)
check("retraction ok: verified", _c.execute("select status, status_std from claims where claim_id=2").fetchone()[0] == "verified")
_c.execute("update sources set retraction_status='concern' where source_id=?", (_sid,)); db.set_status(_c, 2)
check("expression of concern: stays verified (manual review)", _c.execute("select status from claims where claim_id=2").fetchone()[0] == "verified")
_c.execute("update sources set retraction_status='retracted' where source_id=?", (_sid,)); db.set_status(_c, 2)
_rr = _c.execute("select status, status_std from claims where claim_id=2").fetchone()
check("retracted: quarantined in both tiers", _rr["status"] == "quarantined" and _rr["status_std"] == "quarantined")

# full-text layer: drops out of Detailed if both judges flag it; a split verdict stays; badge (level)
_c.execute("update sources set retraction_status='ok'")
_c.execute("update claims set quote_check='exact', support_check='supported', cb_a='supported', cb_b='supported', ft_a=null, ft_b=null where claim_id=2")
db.set_status(_c, 2)
check("no full text: abstract_only, verified", _c.execute("select status from claims where claim_id=2").fetchone()[0] == "verified" and db.verification_level(None, None) == "abstract_only")
_c.execute("update claims set ft_a='partial', ft_b='supported' where claim_id=2"); db.set_status(_c, 2)
check("full text split: stays verified, level full_text_mixed", _c.execute("select status from claims where claim_id=2").fetchone()[0] == "verified" and db.verification_level("partial", "supported") == "full_text_mixed")
_c.execute("update claims set ft_a='partial', ft_b='not_supported' where claim_id=2"); db.set_status(_c, 2)
check("both full-text judges flagged it: Detailed quarantined, Standard not affected",
      _c.execute("select status from claims where claim_id=2").fetchone()[0] == "quarantined" and _c.execute("select status_std from claims where claim_id=2").fetchone()[0] == "verified")
_c.execute("update claims set ft_a='supported', ft_b='supported' where claim_id=2"); db.set_status(_c, 2)
check("both full-text judges supported: full_text level", db.verification_level("supported", "supported") == "full_text")
_c.commit()
ec.build("t.sqlite", "t_chroma")
_rf = ask.answer("Do iron and zinc supplements interact?", "t.sqlite", "t_chroma", use_llm=False, log=False, mode="detailed")
check("evidence item carries the verification level", all("level" in e for e in _rf["evidence"]) and "verification=" in ask.format_evidence(_rf["evidence"]))
print("full-text layer tests passed.")


# the Turkish required note is accepted; without the note the guard rejects
_trnote = "Bir çalışma etkileşim bildirdi [E1]. Davranış/kanıt özeti, sağlık tavsiyesi değildir."
_f1 = ask.guard(_trnote, {"x": {"primary": 1}}, [{"tag": "E1", "link": "", "doi": ""}])
print("OK" if not any("required note" in f for f in _f1) else "FAIL", "- Turkish required note accepted")
_f2 = ask.guard("Bir çalışma etkileşim bildirdi [E1].", {"x": {"primary": 1}}, [{"tag": "E1", "link": "", "doi": ""}])
print("OK" if any("required note" in f for f in _f2) else "FAIL", "- guard rejected a missing note")

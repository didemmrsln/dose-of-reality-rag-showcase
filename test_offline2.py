"""Network-free test of the load_candidates + reverify + apply_verdicts line (fake fetch)."""
import csv, json, os, tempfile
import corpus_db as db, load_candidates as lc, reverify as rv, snapshot as snap, apply_verdicts as av

def check(n, c): print(("OK   " if c else "FAIL ") + n); assert c

d = tempfile.mkdtemp(); os.chdir(d); snap.SNAP_DIR = os.path.join(d, "snaps")
PAGE = ("Methods ... Eleven subjects took labelled zinc with 0, 100 or 400 mg iron. Results: zinc absorption was significantly higher in the absence of iron. " + "pad " * 300)
csvp = os.path.join(d, "c.csv")
with open(csvp, "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f); w.writerow(["pair","url","title","doi","pmid","source_label","study_design","agent_a","agent_b","relation","effect","effect_on","dose_info","population_type","quote","collector_access","independence_key","note"])
    w.writerow(["iron|zinc","https://ok.example/a","T","10.1/x","","peer_reviewed_primary","rct","iron","zinc","interaction_reported","decreased","zinc absorption","","human","zinc absorption was significantly higher in the absence of iron","ok","10.1/x",""])
    w.writerow(["iron|zinc","https://ok.example/a","T","10.1/x","","peer_reviewed_primary","rct","iron","zinc","interaction_reported","decreased","zinc","","human","iron lowers zinc absorption by half in every population studied","ok","10.1/x",""])
    w.writerow(["iron|zinc","https://blocked.example/b","","","","other","none_or_unclear","iron","zinc","interaction_reported","unclear","","","other","","captcha","",""])
    w.writerow(["iron|zinc","https://noquote.example/c","T3","","","peer_reviewed_primary","rct","iron","zinc","interaction_reported","unclear","","","human","","ok","",""])
con = db.connect(os.path.join(d, "t.sqlite"))
check("load: 3 sources, 2 findings", lc.load(con, csvp) == (3, 2))
check("reloading does not duplicate", lc.load(con, csvp) == (0, 0))

def fake_fetch(url, timeout=30):
    if "blocked" in url: return 200, "Please verify you are human " + "x" * 900, url
    return 200, PAGE, url
rv.fetch_source = fake_fetch
rv.run(con)
qc = {r["quote"][:20]: r["quote_check"] for r in con.execute("select quote, quote_check from claims")}
check("real quote exact", qc["zinc absorption was "] == "exact")
check("invented quote not_found", qc["iron lowers zinc abs"] == "not_found")
st = {r["quote"][:20]: r["status"] for r in con.execute("select quote, status from claims")}
check("invented quote quarantined", st["iron lowers zinc abs"] == "quarantined")
check("captcha source in the manual queue", "blocked.example" in open("manual_queue.txt").read())
check("downloaded source without a quote goes to the second round", "noquote.example" in open("to_read.txt").read())
j = [json.loads(l) for l in open("judge_input.jsonl")]
check("only verified quotes go to the judge", len(j) == 1 and "zinc absorption was significantly" in j[0]["passage"])
with open("v.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["claim_id","verdict","reason"]); w.writerow([j[0]["claim_id"], "supported", "states it"])
av.apply(con, "v.csv", "test")
st2 = lambda: tuple(con.execute("select status, status_std from claims where claim_id=?", (j[0]["claim_id"],)).fetchone())
check("after one judge: Standard verified, Detailed pending", st2() == ("pending", "verified"))
av.apply(con, "v.csv", "test cb a", cb="a")
check("one codebook judge is not enough: Detailed still pending", st2()[0] == "pending")
av.apply(con, "v.csv", "test cb b", cb="b")
check("after two codebook judges Detailed verified", st2() == ("verified", "verified"))
con.execute("update sources set source_type='commercial_web'"); con.commit()
check("a commercial source does not count as evidence", db.independent_study_count(con, "iron", "zinc") == 0)
con.execute("update sources set source_type='peer_reviewed_primary'"); con.commit()
check("independent studies 1", db.independent_study_count(con, "iron", "zinc") == 1)
ec = db.evidence_counts(con, "iron", "zinc")
check("evidence_counts birincil=1", ec == {"primary": 1, "primary_human": 1, "review": 0, "review_human": 0, "institution": 0})
con.execute("update sources set source_type='review_or_meta'"); con.commit()
check("evidence_counts keeps reviews separate", db.evidence_counts(con, "iron", "zinc") == {"primary": 0, "primary_human": 0, "review": 1, "review_human": 1, "institution": 0})
con.execute("update sources set source_type='peer_reviewed_primary'"); con.commit()
for bad in ("x"*100, "pbpaste > a\n"+"x"*4000):
    try:
        snap.check_manual_text(bad); ok=False
    except ValueError: ok=True
    check("a wrong paste is rejected", ok)
snap.check_manual_text("Zinc Fact Sheet for Health Professionals "+"word "*800, ("Zinc",))
print("\nAll tests passed.")

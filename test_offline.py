"""Tests that need no API or network: database, quote check, access classification, counting, status rules."""
import os, tempfile
import corpus_db as db, verify, snapshot as snap, classify

page = ("Iron and zinc compete for absorption. In this randomized trial, 40 women received ferrous sulfate 60 mg "
        "with or without zinc 30 mg; zinc absorption was “reduced” by 20% when given together – p<0.05. " + "filler " * 200)
def check(name, cond):
    print(("OK   " if cond else "FAIL ") + name); assert cond

# 1) quote check
check("exact (quote/dash normalisation)", verify.verify_quote('zinc absorption was "reduced" by 20% when given together - p<0.05', page) == "exact")
check("segments (split by …)", verify.verify_quote("ferrous sulfate 60 mg … zinc absorption was \"reduced\" by 20%", page) == "segments")
check("an altered quote without quote marks is rejected (strict)", verify.verify_quote("zinc absorption was reduced by 20% when given together", page) == "not_found")
check("an invented quote is rejected", verify.verify_quote("zinc absorption increased by 50% when given with iron", page) == "not_found")
check("whitespace difference accepted (D 3 ↔ D3)", verify.verify_quote("zinc is a cofactor of vitamin D3.", "zinc is a cofactor of vitamin D 3 . however") == "exact")
check("a very short quote is rejected", verify.verify_quote("zinc", page) == "not_found")

# 2) access classification
check("403 => paywalled", snap.classify_access(403, "x" * 5000) == "paywalled")
check("captcha hint", snap.classify_access(200, "Please verify you are human " + "x"*900) == "captcha")
check("short body => paywalled", snap.classify_access(200, "short page") == "paywalled")
check("normal page ok", snap.classify_access(200, page + "x" * 900) == "ok")

# 3) source type
check("ods.od.nih.gov => institution", classify.source_type("https://ods.od.nih.gov/factsheets/Zinc-HealthProfessional/") == "institution")
check("pubmed + rct => peer_reviewed_primary", classify.source_type("https://pubmed.ncbi.nlm.nih.gov/123/", "peer_reviewed_primary", "rct") == "peer_reviewed_primary")
check("pubmed + meta => review_or_meta", classify.source_type("https://pubmed.ncbi.nlm.nih.gov/1/", None, "meta_analysis") == "review_or_meta")
check("blog => commercial_web (not counted as evidence)", classify.source_type("https://www.somesupplementblog.com/x", "peer_reviewed_primary") == "commercial_web")
check("biorxiv => preprint", classify.source_type("https://www.biorxiv.org/content/1") == "preprint")

# 4) database: status rule and independent-study count
d = tempfile.mkdtemp(); con = db.connect(os.path.join(d, "t.sqlite"))
def add_src(url, doi, stype="peer_reviewed_primary"):
    return con.execute("insert into sources(url, doi, source_type, access_status, independence_key) values(?,?,?,?,?)", (url, doi, stype, "ok", doi)).lastrowid
def add_claim(sid, qc, sc, a="iron", b="zinc", cba=None, cbb=None):
    """Two-tier rule (corpus_db.set_status): returns (Detailed status, Standard status_std)."""
    cid = con.execute("insert into claims(source_id, agent_a, agent_b, relation, quote_check, support_check, cb_a, cb_b, status) values(?,?,?,?,?,?,?,?,?)",
                      (sid, a, b, "interaction_reported", qc, sc, cba, cbb, "pending")).lastrowid
    det = db.set_status(con, cid)
    return det, con.execute("select status_std from claims where claim_id=?", (cid,)).fetchone()[0]
s1, s2, s3 = add_src("u1", "10.1/a"), add_src("u2", "10.1/a"), add_src("u3", "10.1/b")
check("quote + one judge + two codebook judges => verified in both tiers", add_claim(s1, "exact", "supported", cba="supported", cbb="supported") == ("verified", "verified"))
check("second page of the same study verified", add_claim(s2, "exact", "supported", a="zinc", b="iron", cba="supported", cbb="supported") == ("verified", "verified"))
check("no codebook judges yet: Standard verified, Detailed pending", add_claim(s3, "exact", "supported") == ("pending", "verified"))
check("one codebook judge partial: Detailed quarantined, Standard verified", add_claim(s3, "exact", "supported", cba="supported", cbb="partial") == ("quarantined", "verified"))
check("no quote: quarantined in both tiers", add_claim(s3, "not_found", "not_checked") == ("quarantined", "quarantined"))
check("single judge does not support: Standard quarantined", add_claim(s3, "exact", "not_supported")[1] == "quarantined")
check("judge has not run yet: pending", add_claim(s3, "exact", "not_checked") == ("pending", "pending"))
check("independent study count (Detailed): same DOI on two pages = 1", db.independent_study_count(con, "iron", "zinc") == 1)
add_claim(s3, "exact", "supported", cba="supported", cbb="supported")
check("2 after a second DOI is added", db.independent_study_count(con, "zinc", "iron") == 2)

# 5) manual addition
snap.SNAP_DIR = d
snap.add_manual(con, "https://paywalled.example/x", page, "Article copied by hand")
r = con.execute("select access_status, snapshot_path from sources where url='https://paywalled.example/x'").fetchone()
check("manual source is saved with a snapshot", r["access_status"] == "manual" and os.path.exists(r["snapshot_path"]))
print("\nAll tests passed.")

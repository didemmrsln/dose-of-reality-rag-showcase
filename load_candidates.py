"""load_candidates.py — writes the collector's (in-session Claude) candidate list to the database. Findings enter as 'pending'.

  python load_candidates.py candidates_2026-11-03.csv
The same (url, quote) is not added twice. Rows with an empty quote are added as sources; the quote is extracted in a second round after the page is downloaded.
"""
import os
import csv
import sys

import corpus_db as db
import classify


def load(con, path, run_note="session collector (Claude, WebSearch/WebFetch)"):
    run_id = con.execute("insert into runs(started_at, model, pair, question, notes) values(?,?,?,?,?)",
                         (db.now(), "claude-sonnet-5-5 (session)", "multiple", "interaction sources", run_note)).lastrowid
    n_src = n_claim = 0
    for r in csv.DictReader(open(path, encoding="utf-8")):
        row = con.execute("select source_id from sources where url=?", (r["url"],)).fetchone()
        if row is None:
            stype = classify.source_type(r["url"], r["source_label"], r["study_design"])
            sid = con.execute("""insert into sources(url, doi, pmid, title, source_type, study_design, access_status, independence_key, found_by)
                                 values(?,?,?,?,?,?,?,?,?)""",
                              (r["url"], r["doi"] or None, r["pmid"] or None, r["title"] or None, stype, r["study_design"],
                               "pending_fetch", r["independence_key"] or r["doi"] or None, r.get("found_by") or None)).lastrowid
            n_src += 1
        else:
            sid = row["source_id"]
            stype2 = classify.source_type(r["url"], r["source_label"], r["study_design"])
            con.execute("""update sources set doi=coalesce(doi,?), pmid=coalesce(pmid,?), title=coalesce(title,?),
                           independence_key=coalesce(independence_key,?), found_by=coalesce(found_by,?),
                           source_type=case when source_type in ('other','commercial_web') then ? else source_type end,
                           study_design=case when study_design in ('none_or_unclear','') or study_design is null then ? else study_design end
                           where source_id=?""",
                        (r["doi"] or None, r["pmid"] or None, r["title"] or None, r["independence_key"] or r["doi"] or None,
                         r.get("found_by") or None, stype2, r["study_design"], sid))
        q = (r["quote"] or "").strip()
        if q and con.execute("select 1 from claims where source_id=? and quote=?", (sid, q)).fetchone():
            continue
        if not q:
            continue                      # row without a quote: source record only; the finding is added in the second round
        a, b = db.pair_key(r["agent_a"].strip().lower(), r["agent_b"].strip().lower())
        con.execute("""insert into claims(run_id, source_id, agent_a, agent_b, relation, effect, effect_on, dose_info,
                       population_type, population_detail, quote, quote_check, support_check, status, created_at)
                       values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (run_id, sid, a, b, r["relation"], r["effect"], r["effect_on"], r["dose_info"], r["population_type"],
                     (r.get("population_detail") or None), q, "not_checked", "not_checked", "pending", db.now()))
        n_claim += 1
    con.commit()
    return n_src, n_claim


if __name__ == "__main__":
    con = db.connect(sys.argv[2] if len(sys.argv) > 2 else None)
    print("sources: %d, findings: %d added" % load(con, sys.argv[1]))

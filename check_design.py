"""check_design.py — compares the study_design / source_type labels in the database with PubMed publication types.

  python check_design.py                 # report only: design_audit.csv
  python check_design.py --apply         # fixes the label in clear cases (PubMed says 'Randomized Controlled Trial', the DB does not say 'rct')

Flags: DESIGN_SHOULD_BE_RCT (can be fixed automatically), RCT_NOT_IN_PUBMED_TYPES (check by hand: does the abstract say 'randomized'?),
RETRACTED (must not enter the RAG: quarantine suggested), REVIEW_TYPE_MISMATCH. Needs the network (PubMed E-utilities).
"""
import os
import argparse
import csv
import re
import time

import corpus_db as db

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def pubtypes_for(pmids, client=None):
    import httpx
    c = client or httpx
    out = {}
    for i in range(0, len(pmids), 100):
        chunk = pmids[i:i + 100]
        j = c.get(EUTILS + "esummary.fcgi", params={"db": "pubmed", "id": ",".join(chunk), "retmode": "json"}, timeout=60).json()["result"]
        for p in chunk:
            out[p] = j.get(p, {}).get("pubtype", [])
        time.sleep(0.4)
    return out


def audit(rows, types):
    """rows: dict(source_id, pmid, study_design, source_type). Returns: a list of flags."""
    flags = []
    for r in rows:
        t = types.get(r["pmid"], [])
        tl = " ; ".join(t)
        f = []
        if "Randomized Controlled Trial" in t and r["study_design"] != "rct":
            f.append("DESIGN_SHOULD_BE_RCT")
        if r["study_design"] == "rct" and "Randomized Controlled Trial" not in t:
            f.append("RCT_NOT_IN_PUBMED_TYPES")
        if any(x in tl for x in ("Retract",)):
            f.append("RETRACTED")
        is_rev = any(x in tl for x in ("Review", "Meta-Analysis", "Systematic Review"))
        if r["source_type"] == "review_or_meta" and not is_rev:
            f.append("REVIEW_TYPE_MISMATCH")
        if f:
            flags.append(dict(r, pubtypes=tl, flags=",".join(f)))
    return flags


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--out", default="design_audit.csv")
    a = ap.parse_args()
    con = db.connect(a.db)
    rows = []
    for r in con.execute("select source_id, url, pmid, study_design, source_type, title from sources"):
        pm = r["pmid"] or (re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", r["url"] or "") or [None, None])[1]
        if pm:
            rows.append(dict(source_id=r["source_id"], pmid=str(pm), study_design=r["study_design"], source_type=r["source_type"],
                             title=(r["title"] or "")[:70]))
    types = pubtypes_for([r["pmid"] for r in rows])
    flags = audit(rows, types)
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["source_id", "pmid", "study_design", "source_type", "title", "pubtypes", "flags"])
        w.writeheader()
        w.writerows(flags)
    n = 0
    for fl in flags:
        print(fl["source_id"], fl["pmid"], fl["study_design"], "|", fl["flags"], "|", fl["title"])
        if a.apply and "DESIGN_SHOULD_BE_RCT" in fl["flags"]:
            con.execute("update sources set study_design='rct' where source_id=?", (fl["source_id"],))
            n += 1
    con.commit()
    print(f"{len(rows)} sources checked, {len(flags)} flags; {n} labels fixed ({a.out})")

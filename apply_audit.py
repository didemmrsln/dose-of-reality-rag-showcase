"""apply_audit.py — writes the outside-family judges' verdicts (Gemini, GPT) to the AUDIT columns. status / status_std do NOT change.

  python apply_audit.py out/judge/verdicts_v11_gemini.csv gemini
  python apply_audit.py out/judge/verdicts_v11_gpt.csv gpt
Columns: claims.audit_gemini, claims.audit_gpt (supported | partial | not_supported). Verdicts from the codebook (v1.1) condition are used.
"""
import os
import argparse
import csv

import corpus_db as db

COLS = {"gemini": "audit_gemini", "gpt": "audit_gpt"}


def apply(con, path, who):
    col = COLS[who]
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    ids = {r[0] for r in con.execute("select claim_id from claims")}
    miss = [r["claim_id"] for r in rows if int(r["claim_id"]) not in ids]
    if miss:
        raise ValueError(f"veri tabanında olmayan claim_id: {miss}")
    for r in rows:
        if r["verdict"] not in ("supported", "partial", "not_supported"):
            raise ValueError(f"geçersiz karar: {r}")
        con.execute(f"update claims set {col}=? where claim_id=?", (r["verdict"], int(r["claim_id"])))
    con.commit()
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("who", choices=sorted(COLS))
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    a = ap.parse_args()
    print(apply(db.connect(a.db), a.csv, a.who), "audit verdicts applied ->", COLS[a.who])

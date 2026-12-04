"""apply_verdicts.py — writes judge verdicts (verdicts.csv: claim_id,verdict,reason) to the database and updates the two-tier status.

  python apply_verdicts.py verdicts.csv "model note"                  # STANDARD tier judge (no codebook)  -> support_check
  python apply_verdicts.py v_sonnet.csv "claude-sonnet (codebook v1.1)" --cb a   # DETAILED tier, first judge  -> cb_a
  python apply_verdicts.py v_ft_sonnet.csv "model" --ft a             # FULL-TEXT check (ft_a / ft_b); if both judges flag it, it drops out of Detailed
  python apply_verdicts.py v_opus.csv   "claude-opus (codebook v1.1)"   --cb b   # DETAILED tier, second judge   -> cb_b
In the Detailed tier a finding is verified only when BOTH judges say 'supported' (and the quote occurs verbatim on the page).
A claim_id that is not in the database is not skipped silently: it raises an error and no verdict is applied.
"""
import os
import argparse
import csv

import corpus_db as db


def apply(con, path, judge_model, cb=None, ft=None):
    rows = list(csv.DictReader(open(path, encoding="utf-8")))
    ids = {int(r["claim_id"]) for r in con.execute("select claim_id from claims")}
    missing = [r["claim_id"] for r in rows if int(r["claim_id"]) not in ids]
    if missing:
        raise ValueError(f"claim_id not in the database: {missing}")
    for r in rows:
        if r["verdict"] not in ("supported", "partial", "not_supported"):
            raise ValueError(f"invalid verdict: {r}")
    for r in rows:
        cid = int(r["claim_id"])
        if ft:
            col = "ft_a" if ft == "a" else "ft_b"
            con.execute(f"update claims set {col}=? where claim_id=?", (r["verdict"], cid))
        elif cb:
            col = "cb_a" if cb == "a" else "cb_b"
            con.execute(f"update claims set {col}=? where claim_id=?", (r["verdict"], cid))
            old = con.execute("select cb_models from claims where claim_id=?", (cid,)).fetchone()[0] or ""
            parts = {p.split("=", 1)[0].strip(): p.split("=", 1)[1].strip() for p in old.split(";") if "=" in p}
            parts[cb] = judge_model
            con.execute("update claims set cb_models=? where claim_id=?", ("; ".join(f"{k}={v}" for k, v in sorted(parts.items())), cid))
        else:
            con.execute("update claims set support_check=?, judge_model=? where claim_id=?", (r["verdict"], judge_model, cid))
        db.set_status(con, cid)
    con.commit()
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("csv")
    ap.add_argument("note", nargs="?", default="unknown")
    ap.add_argument("--cb", choices=("a", "b"), help="Detailed-tier judge with the codebook (a = first, b = second)")
    ap.add_argument("--ft", choices=("a", "b"), help="FULL-TEXT judge (a = first, b = second); verdicts judged on open-access full text")
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    a = ap.parse_args()
    con = db.connect(a.db)
    print(apply(con, a.csv, a.note, a.cb, a.ft), "verdicts applied", f"({'Full text ' + a.ft if a.ft else ('Detailed ' + a.cb if a.cb else 'Standard')})")

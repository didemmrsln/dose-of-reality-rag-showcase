"""weekly_sample.py — a 15-candidate manual review sample from staging, with a fixed seed (seed = date).

  python auto/weekly_sample.py                 # writes auto/data/reports/sample_YYYY-WW.csv (never overwrites)
  python auto/weekly_sample.py --score [file]  # discovery hit rate from the review_label the user filled in
review_label: relevant | not_relevant | unsure
"""
import argparse
import csv
import datetime as dt
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

FIELDS = ["cand_id", "pmid", "pair", "title", "abstract_first_300", "is_open_access", "review_label", "note"]


def week_label(d):
    y, w, _ = d.isocalendar()
    return f"{y}-{w:02d}"


def pick(staging_path, today, k=15):
    con = core.open_ro(staging_path)
    con.row_factory = core.sqlite3.Row
    try:
        rows = con.execute("select * from cand_sources where status='new' order by cand_id").fetchall()
    finally:
        con.close()
    return random.Random(today.isoformat()).sample(rows, min(k, len(rows)))


def write_sample(cfg, today=None, force=False, k=15):
    today = today or cfg.today
    out = cfg.reports / f"sample_{week_label(today)}.csv"
    if out.exists() and not force:
        raise FileExistsError(f"{out} exists (may have been filled in by hand); use --force to overwrite")
    rows = pick(cfg.staging, today, k)
    cfg.reports.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(dict(cand_id=r["cand_id"], pmid=r["pmid"], pair=f"{r['pair_a']}|{r['pair_b']}", title=r["title"],
                            abstract_first_300=(r["abstract"] or "")[:300], is_open_access=r["is_open_access"],
                            review_label="", note=""))
    return out, len(rows)


def score(path):
    with open(path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    c = {"relevant": 0, "not_relevant": 0, "unsure": 0, "unlabeled": 0, "invalid": 0}
    for r in rows:
        lab = (r.get("review_label") or "").strip().lower()
        c[lab if lab in c and lab != "unlabeled" else ("unlabeled" if not lab else "invalid")] += 1
    decided = c["relevant"] + c["not_relevant"]
    return dict(n=len(rows), **c,
                hit_rate=(c["relevant"] / decided if decided else None),
                hit_rate_unsure_as_miss=(c["relevant"] / (decided + c["unsure"]) if decided + c["unsure"] else None))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--score", nargs="?", const="", metavar="CSV")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    cfg = core.config_from_env()
    if a.score is not None:
        path = a.score or cfg.reports / f"sample_{week_label(cfg.today)}.csv"
        s = score(path)
        print(f"{path}: {s}")
        if s["unlabeled"]:
            print(f"WARNING: {s['unlabeled']} rows empty; hit rate is partial.")
        if s["hit_rate"] is not None:
            print(f"discovery hit rate (relevant / [relevant+not_relevant]): {100 * s['hit_rate']:.0f}%")
        return 0
    out, n = write_sample(cfg, force=a.force)
    print(f"{n} candidates -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

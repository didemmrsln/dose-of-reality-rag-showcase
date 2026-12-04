"""prelabel.py — writes pre-labels made in a Claude session (relevant / maybe / not_relevant) to staging and
produces a review CSV for the user. The script does NOT CALL an LLM; labels come in as JSON. It does not touch review_label.

  python auto/prelabel.py --apply labels.json --by "claude-sonnet-5-5 session"   # {"cand_id": "R"|"M"|"N", ...}
  python auto/prelabel.py --export                                              # relevant + maybe list
  python auto/prelabel.py --todo                                                # candidates without a pre-label yet
"""
import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

CODE = {"R": "relevant", "M": "maybe", "N": "not_relevant"}
REASON = {"relevant": "human study giving/testing both agents together, or a review specific to the pair",
          "maybe": "both agents appear/are measured in the same study but combined use is not the main topic (multiple micronutrients, non-human model, etc.)",
          "not_relevant": "not about the pair (single agent, plant/material/method, mechanism, unrelated topic)"}
FIELDS = ["cand_id", "pmid", "pair", "prelabel", "title", "year", "pubtypes", "fulltext_status", "found_date", "pubmed_url",
          "review_label", "note"]


def apply(cfg, path, by):
    st = core.Staging(cfg.staging)
    labels = json.loads(Path(path).read_text())
    n = 0
    for cid, code in labels.items():
        lab = CODE[code]
        st.execute("update cand_sources set prelabel=?, prelabel_reason=?, prelabel_by=?, prelabel_at=? where cand_id=?",
                   (lab, REASON[lab], by, core.now_iso(), int(cid)))
        n += 1
    print(f"{n} candidates labelled")


def export(cfg):
    con = core.open_ro(cfg.staging)
    con.row_factory = core.sqlite3.Row
    rows = con.execute("""select * from cand_sources where prelabel in ('relevant','maybe') and status<>'rejected'
                          order by prelabel='maybe', pair_a, pair_b, cand_id""").fetchall()
    con.close()
    out = cfg.reports / f"prelabel_review_{cfg.today.isoformat()}.csv"
    cfg.reports.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        for r in rows:
            w.writerow(dict(cand_id=r["cand_id"], pmid=r["pmid"], pair=f"{r['pair_a']}|{r['pair_b']}", prelabel=r["prelabel"],
                            title=r["title"], year=r["year"], pubtypes=r["pubtypes"], fulltext_status=r["fulltext_status"],
                            found_date=r["found_date"], pubmed_url=f"https://pubmed.ncbi.nlm.nih.gov/{r['pmid']}/",
                            review_label="", note=""))
    print(f"{len(rows)} rows -> {out}")


def todo(cfg):
    con = core.open_ro(cfg.staging)
    n = con.execute("select count(*) from cand_sources where prelabel is null and status<>'rejected'").fetchone()[0]
    con.close()
    print(f"candidates without a pre-label: {n}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply")
    ap.add_argument("--by", default="claude oturumu")
    ap.add_argument("--export", action="store_true")
    ap.add_argument("--todo", action="store_true")
    a = ap.parse_args()
    cfg = core.config_from_env()
    if a.apply:
        apply(cfg, a.apply, a.by)
    if a.export:
        export(cfg)
    if a.todo or not (a.apply or a.export):
        todo(cfg)

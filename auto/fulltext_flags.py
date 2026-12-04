"""fulltext_flags.py — fills/refreshes the full-text status (Europe PMC) of staging candidates. Writes to staging only.

  python auto/fulltext_flags.py            # processes rows with an empty fulltext_checked_at
  python auto/fulltext_flags.py --summary  # only print the table
fulltext_status: oa_fulltext (openly licensed, machine-readable full text) | free_pmc_only (readable on PMC, no OA licence) | none (abstract only)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core


def summary(path):
    con = core.open_ro(path)
    rows = con.execute("""select found_date, count(*), sum(fulltext_status='oa_fulltext'), sum(fulltext_status='free_pmc_only'),
                          sum(fulltext_status='none'), sum(fulltext_status is null) from cand_sources group by 1 order by 1""").fetchall()
    tot = con.execute("select count(*), sum(fulltext_status='oa_fulltext') from cand_sources").fetchone()
    con.close()
    print("date         cand  oa_fulltext   pmc_readable_only  abstract_only  not_checked")
    for r in rows:
        print(f"{r[0]}  {r[1]:5d}  {r[2] or 0:12d}  {r[3] or 0:17d}  {r[4] or 0:11d}  {r[5] or 0:16d}")
    print(f"TOPLAM aday={tot[0]} tam metin (oa_fulltext)={tot[1] or 0}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--summary", action="store_true")
    a = ap.parse_args(argv)
    cfg = core.config_from_env()
    if not a.summary:
        st = core.Staging(cfg.staging)
        http = core.Http(min_interval=cfg.min_interval)
        todo = st.execute("select cand_id, pmid from cand_sources where fulltext_checked_at is null")
        n = err = 0
        for cid, pmid in todo:
            try:
                i = core.europepmc_info(http, pmid)
                st.execute("""update cand_sources set is_open_access=?, pmcid=coalesce(nullif(pmcid,''),?), fulltext_status=?,
                              license=?, fulltext_checked_at=? where cand_id=?""",
                           (i["oa"], i["pmcid"], i["fulltext_status"], i["license"], core.now_iso(), cid))
                n += 1
            except Exception as e:
                err += 1
                print(f"HATA {pmid}: {type(e).__name__}: {e}")
        print(f"updated={n} errors={err}")
    summary(cfg.staging)
    return 0


if __name__ == "__main__":
    sys.exit(main())

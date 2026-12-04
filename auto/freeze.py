"""freeze.py — Step 0: freeze v1. Looks at the source DB read-only; writes the copy under auto/data/frozen/.

  python auto/freeze.py [--source ~/rag2_local/corpus_rag2.sqlite]
Expected counts 112 / 70 / 35 / 82 (claims / Standard / Detailed / sources). On a mismatch it stops without writing anything (exit 2).
"""
import argparse
import hashlib
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

EXPECTED = (112, 70, 35, 82)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def counts(path):
    con = core.open_ro(path)
    try:
        q = lambda s: con.execute(s).fetchone()[0]
        c = (q("select count(*) from claims"), q("select count(*) from claims where status_std='verified'"),
             q("select count(*) from claims where status='verified'"), q("select count(*) from sources"))
        retr = con.execute("select coalesce(retraction_status,'(null)'), count(*) from sources group by 1 order by 1").fetchall()
    finally:
        con.close()
    return c, retr


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=os.environ.get("RAG2_LIVE_DB") or str(Path.home() / "rag2_local/corpus_rag2.sqlite"))
    ap.add_argument("--stamp", default="2026-11-10")
    a = ap.parse_args(argv)
    src = Path(a.source)
    c, retr = counts(src)
    if c != EXPECTED:
        print(f"MISMATCH: {c} != expected {EXPECTED}. Nothing written.")
        return 2
    frozen = core.HERE / "data" / "frozen"
    dest = frozen / f"corpus_rag2_v1_{a.stamp}.sqlite"
    if dest.exists():
        print(f"{dest} already exists; not overwritten. Hash:", sha256(dest))
        return 0
    frozen.mkdir(parents=True, exist_ok=True)
    # consistent copy: sqlite3 .backup (the source is opened read-only; the file may be in use)
    s_con, d_con = core.open_ro(src), sqlite3.connect(dest)
    try:
        s_con.backup(d_con)
    finally:
        d_con.close(); s_con.close()
    h_dst = sha256(dest)
    os.chmod(dest, 0o444)
    cc, rr = counts(dest)
    lines = [f"corpus_rag2_v1 freeze — {a.stamp}", f"source: {src}", f"file: {dest.name}", f"sha256: {h_dst}",
             f"size_bytes: {dest.stat().st_size}", "",
             f"claims: {cc[0]}", f"standard_verified: {cc[1]}", f"detailed_verified: {cc[2]}", f"sources: {cc[3]}",
             "retraction_status:"] + [f"  {k}: {v}" for k, v in rr]
    (frozen / "MANIFEST.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())

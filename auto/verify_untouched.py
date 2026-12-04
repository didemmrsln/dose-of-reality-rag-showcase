"""verify_untouched.py — are the sha256 of the live DBs and Chroma folders the same before/after a run? (read-only)

  python auto/verify_untouched.py --snapshot   # writes auto/data/untouched_baseline.json
  python auto/verify_untouched.py --check      # compares with the baseline; exit 1 on any difference
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core

HOME = Path.home()
TARGETS = [core.RAG2 / "chroma_rag2", core.RAG2 / "eval_set.json",
           HOME / "rag2_local/corpus_rag2.sqlite", HOME / "rag2_local/chroma_rag2",
           HOME / "deploy/api/corpus_rag2.sqlite"]


def tree_hash(p):
    p = Path(p)
    h = hashlib.sha256()
    files = [p] if p.is_file() else sorted(x for x in p.rglob("*") if x.is_file())
    for f in files:
        h.update(str(f.relative_to(p.parent)).encode())
        with open(f, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""):
                h.update(b)
    return h.hexdigest()


def snapshot(targets=TARGETS):
    return {str(t): (tree_hash(t) if Path(t).exists() else None) for t in targets}


def main(argv=None):
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--snapshot", action="store_true")
    g.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    base = core.HERE / "data" / "untouched_baseline.json"
    now = snapshot()
    if a.snapshot:
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_text(json.dumps(now, indent=1))
        for k, v in now.items():
            print((v or "NONE")[:16], k)
        return 0
    old = json.loads(base.read_text())
    bad = [k for k in now if now[k] != old.get(k)]
    for k, v in now.items():
        print(("CHANGED " if k in bad else "same    ") + (v or "NONE")[:16], k)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

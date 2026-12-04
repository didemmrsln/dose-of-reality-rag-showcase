"""run_checks.py — all gate checks in one command; writes the result to out/last_checks.json (release_manifest.py reads it).

  python run_checks.py                 # tests + eval (both tiers, no LLM)
  python run_checks.py --llm           # + eval with the LLM (needs an API key, spends credit)
  python run_checks.py --skip-eval     # tests only (when there is no database/index)
Exit code: 0 if everything passed, otherwise 1.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys


def run(name, cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    out = (p.stdout + p.stderr).strip().splitlines()
    last = next((l for l in reversed(out) if l.strip()), "")
    ok = p.returncode == 0
    # eval_regression may not return 0 on failure; also check the "N/N cases passed" line
    for l in out:
        if "cases passed" in l:
            n, m = l.strip().split()[0].split("/")
            ok = ok and n == m
            last = l.strip()
    print(("PASSED " if ok else "FAILED ") + name + "  |  " + last)
    if not ok:
        print("\n".join(out[-12:]))
    return {"name": name, "ok": ok, "summary": last}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", action="store_true")
    ap.add_argument("--skip-eval", action="store_true")
    a = ap.parse_args()
    py = sys.executable
    res = [run("test_rag", [py, "test_rag.py"]), run("test_eval", [py, "test_eval.py"]), run("test_api", [py, "test_api.py"]), run("test_followup", [py, "test_followup.py"]), run("test_summary", [py, "test_summary.py"]),
           run("test_offline", [py, "test_offline.py"]), run("test_offline2", [py, "test_offline2.py"])]
    if not a.skip_eval:
        for mode in ("standard", "detailed"):
            res.append(run(f"eval {mode}" + (" --llm" if a.llm else ""),
                           [py, "eval_regression.py", "--mode", mode] + (["--llm"] if a.llm else [])))
    os.makedirs("out", exist_ok=True)
    rec = {"time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "llm": a.llm, "all_ok": all(r["ok"] for r in res), "results": res}
    json.dump(rec, open("out/last_checks.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\nALL CHECKS PASSED" if rec["all_ok"] else "\nSOME CHECKS FAILED")
    sys.exit(0 if rec["all_ok"] else 1)

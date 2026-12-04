"""agreement.py — judge agreement table (Sonnet, Opus, Gemini): pairwise agreement, Cohen's kappa, three-way consensus.

  python agreement.py                      # default files (out/judge/)
Current Detailed-tier decisions: v1.1 (23 findings) written over v2 (first 109); Gemini judged the same union.
"""
import csv
import itertools
import os
from collections import Counter

ROOT = os.path.expanduser("~/rag2_local/out/judge")
CATS = ("supported", "partial", "not_supported")


def load(*names):
    d = {}
    for n in names:
        p = os.path.join(ROOT, n)
        if os.path.exists(p):
            for r in csv.DictReader(open(p, encoding="utf-8")):
                d[int(r["claim_id"])] = r["verdict"]
    return d


def kappa(x, y, ids):
    n = len(ids)
    po = sum(x[i] == y[i] for i in ids) / n
    px, py = Counter(x[i] for i in ids), Counter(y[i] for i in ids)
    pe = sum(px[c] * py[c] for c in CATS) / n ** 2
    return po, (po - pe) / (1 - pe) if pe < 1 else 1.0


def table(J, title):
    J = {k: v for k, v in J.items() if v}
    ids = sorted(set.intersection(*[set(v) for v in J.values()]))
    print(f"\n== {title} (shared findings: {len(ids)})")
    for a, b in itertools.combinations(J, 2):
        po, k = kappa(J[a], J[b], ids)
        print(f"{a:>7} x {b:<7} agreement %{100 * po:.0f}  kappa {k:.2f}")
    for k, v in J.items():
        print(f"{k:>7}: " + ", ".join(f"{c} {sum(v[i] == c for i in ids)}" for c in CATS))
    print("all supported:", sum(all(J[k][i] == 'supported' for k in J) for i in ids))


if __name__ == "__main__":
    import sys
    if "--plain" in sys.argv:        # no-codebook condition: four models, same input
        table({"sonnet": load("verdicts_plain_sonnet.csv"), "opus": load("verdicts_plain_opus.csv"), "gemini": load("verdicts_plain_gemini.csv"),
               "gpt": load("verdicts_plain_gpt.csv")},
              "NO CODEBOOK (Standard condition)")
        table({"sonnet": load("verdicts_v2_sonnet.csv", "verdicts_v11_sonnet.csv"), "opus": load("verdicts_v2_opus.csv", "verdicts_v11_opus.csv"),
               "gemini": load("verdicts_v11_gemini.csv"), "gpt": load("verdicts_v11_gpt.csv")}, "CODEBOOK v1.1 (Detailed condition)")
        P = {"sonnet": load("verdicts_plain_sonnet.csv"), "opus": load("verdicts_plain_opus.csv"), "gemini": load("verdicts_plain_gemini.csv"), "gpt": load("verdicts_plain_gpt.csv")}
        C = {"sonnet": load("verdicts_v2_sonnet.csv", "verdicts_v11_sonnet.csv"), "opus": load("verdicts_v2_opus.csv", "verdicts_v11_opus.csv"),
             "gemini": load("verdicts_v11_gemini.csv"), "gpt": load("verdicts_v11_gpt.csv")}
        P = {k: v for k, v in P.items() if v}
        C = {k: v for k, v in C.items() if v}
        print("\n== Same model, no codebook -> codebook (number supported)")
        for k in P:
            if k not in C:
                continue
            ids = sorted(set(P[k]) & set(C[k]))
            print(f"{k:>7}: {sum(P[k][i] == 'supported' for i in ids)} -> {sum(C[k][i] == 'supported' for i in ids)}  (findings whose verdict changed: {sum(P[k][i] != C[k][i] for i in ids)})")
        sys.exit()
    J = {"sonnet": load("verdicts_v2_sonnet.csv", "verdicts_v11_sonnet.csv"),
         "opus": load("verdicts_v2_opus.csv", "verdicts_v11_opus.csv"),
         "gemini": load("verdicts_v11_gemini.csv")}
    J = {k: v for k, v in J.items() if v}
    ids = sorted(set.intersection(*[set(v) for v in J.values()]))
    print(f"shared findings: {len(ids)}")
    for a, b in itertools.combinations(J, 2):
        po, k = kappa(J[a], J[b], ids)
        print(f"{a:>7} x {b:<7} agreement %{100 * po:.0f}  kappa {k:.2f}")
    for k, v in J.items():
        print(f"{k:>7}: " + ", ".join(f"{c} {sum(v[i] == c for i in ids)}" for c in CATS))
    allsup = [i for i in ids if all(J[k][i] == "supported" for k in J)]
    two = [i for i in ids if J["sonnet"][i] == J["opus"][i] == "supported"]
    print(f"all supported: {len(allsup)} | Sonnet+Opus supported: {len(two)}")
    if "gemini" in J:
        print("Findings where Gemini departs from the Claude consensus (id: sonnet/opus/gemini):")
        for i in ids:
            if J["sonnet"][i] == J["opus"][i] != J["gemini"][i]:
                print(f"  {i}: {J['sonnet'][i]}/{J['opus'][i]}/{J['gemini'][i]}")

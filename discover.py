"""discover.py — source discovery: asks Perplexity and Claude for a list of candidate studies per pair, resolves the candidates on PubMed.

Source finders (collectors) only produce CANDIDATES. The DOIs they give are not trusted (Perplexity was seen giving wrong DOIs):
each candidate is searched on PubMed by its title; PMID/DOI/title/year/publication type come from PubMed. The candidate is checked against the corpus.
Candidates NEVER enter the RAG without going through the verification line (write the quote -> find it on the page -> judge).

  python discover.py                       # 4 pilot pairs x (perplexity, claude)
  python discover.py --finders claude
  python discover.py --pairs "iron|zinc"
Output: discover_candidates.csv  (found_by, angle, pair, claimed_title, pmid, doi, pubmed_title, year, pubtypes, title_match, in_corpus)
"""
import argparse
import csv
import difflib
import json
import os
import re
import time

import corpus_db as db

PAIRS = {
    "iron|zinc": ("iron", "zinc"),
    "vitamin d|zinc": ("vitamin D", "zinc"),
    "magnesium|vitamin b6": ("magnesium", "vitamin B6"),
    "vitamin d3|vitamin k2": ("vitamin D3", "vitamin K2"),
}
_OLD_PROMPT = ("List up to 12 peer-reviewed studies (human trials, observational studies, systematic reviews or meta-analyses) "
          "that investigated whether {a} and {b} supplements interact, or that tested them together "
          "(including studies finding NO interaction). Return ONLY a JSON array, no prose. Each element: "
          '{{"title": "<exact article title>", "first_author": "<surname>", "year": <int>, "journal": "<journal>", '
          '"finding": "interaction | no_interaction | combined_effect | unclear"}}. '
          "Only include studies you are confident exist; do not guess titles.")


BASE = ("List up to 12 peer-reviewed studies (human trials, observational studies, systematic reviews or meta-analyses) "
        "{focus}that investigated whether {a} and {b} supplements interact, or that tested them together "
        "(including studies finding NO interaction). Return ONLY a JSON array, no prose. Each element: "
        '{{"title": "<exact article title>", "first_author": "<surname>", "year": <int>, "journal": "<journal>", '
        '"finding": "interaction | no_interaction | combined_effect | unclear"}}. '
        "Only include studies you are confident exist; do not guess titles.")
ANGLES = {   # different angles on the same pair: fewer repeats, surfaces different studies
    "general": "",
    "children": "in infants, children or adolescents ",
    "pregnancy": "in pregnant or lactating women, or women of reproductive age ",
    "absorption": "measuring mineral absorption with isotopes or plasma response (single-meal or solution studies) ",
    "fortification": "using fortified foods, micronutrient powders, or foods/meals rather than tablets ",
    "reviews": "that are systematic reviews or meta-analyses (not primary trials) ",
    "elderly_adults": "in adults, older adults or clinical patient groups ",
    "bone": "with bone mineral density, fracture or osteoporosis outcomes ",
    "vascular": "with arterial calcification, arterial stiffness or cardiovascular outcomes ",
    "biomarkers": "measuring osteocalcin, matrix Gla protein, vitamin K status or calcium metabolism markers ",
}


def parse_json_list(text):
    text = re.sub(r"```(?:json)?", "", text or "")
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [d for d in data if isinstance(d, dict) and d.get("title")]


def ask_claude(prompt):
    import ask
    return ask.call_llm(ask.DEFAULT_MODEL, "You are a careful biomedical literature assistant.", prompt)


def ask_perplexity(prompt):
    import compare
    from dotenv import load_dotenv
    import httpx
    if os.environ.get("RAG2_ENV"):   # .env is read only when given explicitly; no default path
        load_dotenv(os.environ["RAG2_ENV"])
    r = httpx.post("https://api.perplexity.ai/v1/agent",
                   headers={"Authorization": f"Bearer {os.environ['PERPLEXITY_API_KEY']}"},
                   json={"model": compare.PPLX_MODEL, "input": prompt, "tools": [{"type": "web_search"}], "max_output_tokens": 3000},
                   timeout=180)
    if r.status_code >= 400:
        raise RuntimeError(f"Perplexity HTTP {r.status_code}: {r.text[:300]}")
    out = []
    for item in r.json().get("output", []):
        if item.get("type") == "message":
            out += [c.get("text", "") for c in item.get("content", []) if c.get("type") == "output_text"]
    return "".join(out)


FINDERS = {"claude": ask_claude, "perplexity": ask_perplexity}
EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


def _norm(t):
    return re.sub(r"[^a-z0-9 ]", "", (t or "").lower()).strip()


def _get_json(url, params, client=None, tries=5):
    """E-utilities often returns 429 (too many requests); retries with exponential backoff. Uses NCBI_API_KEY if present (10 requests/s)."""
    import httpx
    c = client or httpx
    if os.environ.get("NCBI_API_KEY"):
        params = {**params, "api_key": os.environ["NCBI_API_KEY"]}
    last = None
    for i in range(tries):
        r = c.get(url, params=params, timeout=30)
        if r.status_code == 200:
            try:
                j = r.json()
                if "error" not in j:
                    return j
                last = j.get("error")
            except ValueError:
                last = "not json"
        else:
            last = f"HTTP {r.status_code}"
        time.sleep(1.5 * (2 ** i))
    raise RuntimeError(f"E-utilities did not respond ({last})")


def pubmed_resolve(title, year=None, client=None):
    """Searches PubMed by title; returns the best match: dict(pmid, doi, title, year, pubtypes, match)."""
    term = f"{title}[Title]"
    j = _get_json(EUTILS + "esearch.fcgi", {"db": "pubmed", "term": term, "retmode": "json", "retmax": 3}, client)
    ids = j.get("esearchresult", {}).get("idlist", [])
    if not ids:
        return None
    time.sleep(0.4)
    x = _get_json(EUTILS + "esummary.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "json"}, client)["result"]
    best = None
    for pid in ids:
        r = x.get(pid, {})
        score = difflib.SequenceMatcher(None, _norm(title), _norm(r.get("title"))).ratio()
        doi = next((a["value"] for a in r.get("articleids", []) if a.get("idtype") == "doi"), "")
        cand = dict(pmid=pid, doi=doi, title=r.get("title", ""), year=(r.get("pubdate") or "")[:4],
                    pubtypes="; ".join(r.get("pubtype", [])), match=round(score, 2))
        if best is None or cand["match"] > best["match"]:
            best = cand
    return best


def corpus_index(con):
    pm, doi = set(), set()
    for r in con.execute("select pmid, doi from sources"):
        if r["pmid"]:
            pm.add(str(r["pmid"]))
        if r["doi"]:
            doi.add(r["doi"].lower())
    return pm, doi


def run(pairs, finders, db_path, finder_fns=None, resolver=pubmed_resolve, sleep=0.5, angles=("general",), min_match=0.8):
    """Asks for candidates per (pair, finder, angle); resolves them on PubMed. Reliable matches (title_match >= min_match)
    are merged per (pair, PMID) and the finders are listed in found_by joined with '+'; weak/unresolved ones stay on separate rows."""
    fns = finder_fns or FINDERS
    pm, doi = corpus_index(db.connect(db_path))
    merged, loose = {}, []
    for key in pairs:
        a, b = PAIRS[key]
        for f in finders:
            for ang in angles:
                prompt = BASE.format(a=a, b=b, focus=ANGLES[ang])
                try:
                    cands = parse_json_list(fns[f](prompt))
                except Exception as e:
                    loose.append(dict(found_by=f, angle=ang, pair=key, claimed_title=f"ERROR {type(e).__name__}: {e}"))
                    continue
                for cd in cands:
                    try:
                        res = resolver(cd["title"], cd.get("year"))
                    except Exception as e:      # the round goes on even if one candidate fails
                        loose.append(dict(found_by=f, angle=ang, pair=key, claimed_title=cd["title"], claimed_year=cd.get("year"),
                                          in_corpus="unresolved", pubmed_title=f"ERROR {type(e).__name__}: {e}"))
                        continue
                    time.sleep(sleep)
                    row = dict(found_by=f, angle=ang, pair=key, claimed_title=cd["title"], claimed_year=cd.get("year"),
                               claimed_finding=cd.get("finding"))
                    if res and res["match"] >= min_match:
                        row.update(pmid=res["pmid"], doi=res["doi"], pubmed_title=res["title"], year=res["year"],
                                   pubtypes=res["pubtypes"], title_match=res["match"],
                                   in_corpus="yes" if (res["pmid"] in pm or res["doi"].lower() in doi) else "no")
                        if "Retract" in res["pubtypes"]:
                            row["in_corpus"] = "RETRACTED"
                        k = (key, res["pmid"])
                        if k in merged:
                            old = merged[k]
                            old["found_by"] = "+".join(sorted(set(old["found_by"].split("+")) | {f}))
                            old["angle"] = "+".join(sorted(set(old["angle"].split("+")) | {ang}))
                        else:
                            merged[k] = row
                    else:
                        row.update(title_match=res["match"] if res else 0, in_corpus="unresolved")
                        if res:
                            row.update(pmid=res["pmid"], pubmed_title=res["title"])
                        loose.append(row)
    return list(merged.values()) + loose


FIELDS = ["found_by", "angle", "pair", "claimed_title", "claimed_year", "claimed_finding", "pmid", "doi", "pubmed_title", "year",
          "pubtypes", "title_match", "in_corpus"]

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--pairs", default=",".join(PAIRS))
    ap.add_argument("--finders", default="perplexity,claude")
    ap.add_argument("--angles", default="general", help="comma-separated: " + ",".join(ANGLES))
    ap.add_argument("--out", default="discover_candidates.csv")
    a = ap.parse_args()
    rows = run(a.pairs.split(","), a.finders.split(","), a.db, angles=a.angles.split(","))
    w = csv.DictWriter(open(a.out, "w", newline="", encoding="utf-8"), fieldnames=FIELDS, extrasaction="ignore")
    w.writeheader()
    w.writerows(rows)
    import collections
    c = collections.Counter((r["found_by"], r.get("in_corpus", "error")) for r in rows)
    for k, v in sorted(c.items()):
        print(k, v)
    print("written:", a.out)

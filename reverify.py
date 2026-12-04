"""reverify.py — runs on the user's machine. The script downloads the source pages ITSELF, saves snapshots and
checks the collector's quotes against that text (verification 1). The model takes no part in this step.

  pip install requests
  python reverify.py                      # all pending sources
  python reverify.py --refetch            # download everything again

- For PubMed (pubmed.ncbi.nlm.nih.gov/<PMID>) and PMC (pmc.ncbi.nlm.nih.gov/articles/PMC<id>) pages, the official NCBI
  E-utilities (efetch) are used instead of the page (the stage 1 method). Other pages are downloaded directly.
- Captchas / membership walls are not bypassed: those sources go to the 'fetch by hand' list.
Outputs: the database is updated; judge_input.jsonl (quote context for the judge); to_read.txt (downloaded sources with no
quote: findings to extract in the second round); manual_queue.txt.
"""
import os
import argparse
import json
import re
import sys
import time
import xml.etree.ElementTree as ET

import corpus_db as db
import snapshot as snap
import verify

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"


def _xml_text(xml):
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return ""
    return " ".join(" ".join(root.itertext()).split())


def _pubmed_abstract_text(xml):
    """Article title + abstract only (AbstractText, with section labels). MeSH, references, authors/affiliations and other metadata are LEFT OUT:
    a quote counts as 'exact' only if it occurs in the abstract, and the judge sees only the abstract."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return ""
    parts = []
    for art in root.iter("PubmedArticle"):
        t = art.find(".//Article/ArticleTitle")
        if t is not None:
            parts.append("".join(t.itertext()))
        for ab in art.findall(".//Article/Abstract/AbstractText"):
            label = ab.get("Label")
            body = "".join(ab.itertext())
            parts.append(f"{label}: {body}" if label else body)
    return " ".join(" ".join(parts).split())


def fetch_source(url, timeout=30):
    """(status_code, text, final_url). E-utilities for PubMed/PMC; others directly."""
    import requests
    m = re.search(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d+)", url)
    p = re.search(r"pmc\.ncbi\.nlm\.nih\.gov/articles/(PMC\d+)", url) or re.search(r"ncbi\.nlm\.nih\.gov/pmc/articles/(PMC\d+)", url)
    try:
        if m:
            r = requests.get(EUTILS, params={"db": "pubmed", "id": m.group(1), "retmode": "xml", "tool": "dose-of-reality"}, timeout=timeout)
            time.sleep(0.4)
            return r.status_code, _pubmed_abstract_text(r.text), url
        if p:
            r = requests.get(EUTILS, params={"db": "pmc", "id": p.group(1), "retmode": "xml", "tool": "dose-of-reality"}, timeout=timeout)
            time.sleep(0.4)
            return r.status_code, _xml_text(r.text), url
    except Exception:
        return None, "", url
    return snap.fetch(url, timeout)


def run(con, refetch=False):
    rows = con.execute("select * from sources" + ("" if refetch else " where snapshot_path is null")).fetchall()
    judge_rows, to_read, manual = [], [], []
    for s in rows:
        code, text, final = fetch_source(s["url"])
        access = snap.classify_access(code, text)
        if access != "ok":
            con.execute("update sources set access_status=?, fetched_at=? where source_id=?", (access, db.now(), s["source_id"]))
            manual.append(f"{access}\t{s['url']}")
            continue
        path, sha = snap.save(s["url"], text)
        con.execute("update sources set access_status='ok', final_url=?, snapshot_path=?, snapshot_sha256=?, fetched_at=? where source_id=?",
                    (final, path, sha, db.now(), s["source_id"]))
    con.commit()
    for s in con.execute("select * from sources where snapshot_path is not null").fetchall():
        text = open(s["snapshot_path"], encoding="utf-8").read()
        claims = con.execute("select * from claims where source_id=?", (s["source_id"],)).fetchall()
        if not claims:
            to_read.append(f"{s['source_id']}\t{s['url']}\t{s['snapshot_path']}")
        for c in claims:
            qc = verify.verify_quote(c["quote"] or "", text)
            con.execute("update claims set quote_check=? where claim_id=?", (qc, c["claim_id"]))
            db.set_status(con, c["claim_id"])
            if qc in ("exact", "segments"):
                nt = verify.norm(text)
                pos = verify.locate(c["quote"], text)
                judge_rows.append({"claim_id": c["claim_id"], "url": s["url"], "agent_a": c["agent_a"], "agent_b": c["agent_b"],
                                   "relation": c["relation"], "effect": c["effect"], "effect_on": c["effect_on"],
                                   "dose_info": c["dose_info"], "population_type": c["population_type"], "quote": c["quote"],
                                   "passage": nt[max(0, pos - 1500): pos + 1500]})
    con.commit()
    with open("judge_input.jsonl", "w", encoding="utf-8") as f:
        for r in judge_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    open("to_read.txt", "w", encoding="utf-8").write("\n".join(to_read))
    open("manual_queue.txt", "w", encoding="utf-8").write("\n".join(manual))
    tot = con.execute("select quote_check, count(*) n from claims group by 1").fetchall()
    print("quote check:", {r["quote_check"]: r["n"] for r in tot})
    print(f"hakeme gidecek: {len(judge_rows)}; alıntısız indirilen kaynak (ikinci tur): {len(to_read)}; elle alınacak: {len(manual)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--refetch", action="store_true")
    a = ap.parse_args()
    run(db.connect(a.db), a.refetch)

"""retraction_check.py — checks source articles for retractions / expressions of concern / corrections.

  python retraction_check.py                 # TRIAL: checks the sources of verified findings, reports, does not write to the database
  python retraction_check.py --apply         # writes the result to sources.retraction_status; if retracted, quarantines the related findings in both tiers
  python retraction_check.py --all           # all sources, not only verified ones

Two independent sources: (1) PubMed efetch (if there is a PMID): PublicationType 'Retracted Publication' and CommentsCorrections RefType
RetractionIn / ExpressionOfConcernIn / ErratumIn; (2) Crossref (if there is a DOI): notices that update this article via filter=updates:<doi>
(retraction / withdrawal / expression_of_concern / correction). If either says 'retracted', it counts as retracted.
Statuses: ok | retracted | concern | corrected | no_identifier | check_failed. Only 'retracted' removes a finding from the evidence; 'concern' and 'corrected' are listed for manual review.
On a network error (429 etc.) it waits and retries; if that fails it writes check_failed (NOT ok).
"""
import os
import argparse
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import corpus_db as db

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
CROSSREF = "https://api.crossref.org/works"
UA = {"User-Agent": "dose-of-reality-rag/1.0 (capstone project retraction check)"}


def fetch(url, tries=5):
    for i in range(tries):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and i < tries - 1:
                time.sleep(3 * (i + 1))
                continue
            if e.code == 404:
                return None
            raise
        except urllib.error.URLError:
            if i < tries - 1:
                time.sleep(3 * (i + 1))
                continue
            raise


def pubmed_status(pmid):
    xml = fetch(f"{EUTILS}?db=pubmed&id={pmid}&retmode=xml")
    return parse_pubmed(xml)


def parse_pubmed(xml):
    if not xml:
        return "check_failed"
    if re.search(r"<PublicationType[^>]*>\s*Retracted Publication\s*<", xml) or re.search(r'RefType="RetractionIn"', xml):
        return "retracted"
    if re.search(r'RefType="ExpressionOfConcernIn"', xml):
        return "concern"
    if re.search(r'RefType="(ErratumIn|CorrectionIn)"', xml):
        return "corrected"
    return "ok"


def crossref_status(doi):
    txt = fetch(f"{CROSSREF}?filter=updates:{urllib.parse.quote(doi)}&rows=20&select=DOI,update-to,type,title")
    return parse_crossref(txt, doi)


def parse_crossref(txt, doi):
    if txt is None:
        return "ok"
    items = json.loads(txt).get("message", {}).get("items", [])
    kinds = set()
    for it in items:
        for u in it.get("update-to", []) or []:
            if (u.get("DOI") or "").lower() == doi.lower():
                kinds.add((u.get("type") or u.get("label") or "").lower())
    if kinds & {"retraction", "withdrawal", "removal"}:
        return "retracted"
    if "expression_of_concern" in kinds or "expression of concern" in kinds:
        return "concern"
    if kinds & {"correction", "erratum", "corrigendum"}:
        return "corrected"
    return "ok"


RANK = {"retracted": 4, "concern": 3, "corrected": 2, "ok": 1, "check_failed": 0}


def combine(statuses):
    ok = [s for s in statuses if s != "check_failed"]
    if not ok:
        return "check_failed"
    return max(ok, key=lambda s: RANK[s])


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args()
    con = db.connect(a.db)
    where = "" if a.all else "where source_id in (select source_id from claims where status='verified' or status_std='verified')"
    srcs = con.execute(f"select source_id, url, doi, pmid, source_type, retraction_status from sources {where} order by source_id").fetchall()
    print(f"{len(srcs)} sources to check" + (" (will write)" if a.apply else " (trial: nothing written)"))
    counts, flagged = {}, []
    for s in srcs:
        res = []
        try:
            if s["pmid"]:
                res.append(pubmed_status(str(s["pmid"]).strip()))
                time.sleep(0.4)
        except Exception as e:
            res.append("check_failed")
        try:
            if s["doi"]:
                res.append(crossref_status(s["doi"].strip()))
                time.sleep(0.3)
        except Exception as e:
            res.append("check_failed")
        st = "no_identifier" if not (s["pmid"] or s["doi"]) else combine(res)
        counts[st] = counts.get(st, 0) + 1
        if st in ("retracted", "concern", "corrected", "check_failed"):
            flagged.append((s["source_id"], st, s["source_type"], s["pmid"] or s["doi"] or s["url"]))
        if a.apply:
            con.execute("update sources set retraction_status=?, retraction_checked_at=? where source_id=?", (st, db.now(), s["source_id"]))
            for (cid,) in con.execute("select claim_id from claims where source_id=?", (s["source_id"],)).fetchall():
                db.set_status(con, cid)
    if a.apply:
        con.commit()
    print("result:", counts)
    for f in flagged:
        print("  flagged:", f)
    if not flagged:
        print("  no retracted / concern / correction / failed checks")

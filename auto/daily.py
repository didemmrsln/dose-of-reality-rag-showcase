"""daily.py — daily candidate source collection (Phase 1: no LLM, no paid API).

  python auto/daily.py --dry-run
  python auto/daily.py --max-new 10
  python auto/daily.py --pairs "iron|zinc"
Exit code: 0 success, 1 everything failed, 2 another run is in progress.
"""
import argparse
import json
import sys
import time
from collections import OrderedDict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core


def load_extra_pairs(path):
    try:
        import yaml
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    except (OSError, ImportError):
        return []
    return [core.canon_pair(p[0], p[1]) for p in (data.get("pairs") or []) if isinstance(p, (list, tuple)) and len(p) == 2]


def interleave(pools):
    """Round-robin: {pair: [pmid,...]} -> [(pair, pmid), ...]; no pair eats the whole quota."""
    pools = OrderedDict((k, list(v)) for k, v in pools.items())
    out = []
    while any(pools.values()):
        for k, v in pools.items():
            if v:
                out.append((k, v.pop(0)))
    return out


def staged_ids(c):
    return ({r[0] for r in c.execute("select pmid from cand_sources")},
            {r[0].lower() for r in c.execute("select doi from cand_sources where coalesce(doi,'')<>''")})


def gather(http, cfg, pair, query, stg_pm, live_idx, st, log):
    """Pages through one pair's results and collects new PMIDs (not in live/staging)."""
    new, start = [], 0
    while start < cfg.max_results and len(new) < cfg.max_new:
        count, ids = core.esearch(http, query, start, cfg.page_size)
        st["queries"] += 1
        if start == 0:
            st["found"] = count
        if not ids:
            break
        for p in ids:
            if core.is_live_dup(live_idx, p, ""):
                st["dup_live"] += 1
            elif p in stg_pm:
                st["dup_staging"] += 1
            else:
                new.append(p)
        start += len(ids)
        if start >= count:
            break
    return new[:cfg.max_new]


def run(cfg, http, dry_run=False, only_pairs=None, log=print):
    t0 = time.time()
    totals = dict(queries=0, fetched=0, new=0, dup_live=0, dup_staging=0, oa=0, flags=0, errors=0, rejected=0, check_failed=0, ft={})
    pairs = sorted(set(core.live_pairs(cfg.live_db)) | set(load_extra_pairs(cfg.pairs_yaml)))
    if only_pairs:
        want = {core.canon_pair(*p.split("|", 1)) for p in only_pairs}
        pairs = sorted(want)
    per = {p: dict(found=0, new=0, dup_live=0, dup_staging=0, rejected=0, queries=0, failed=False) for p in pairs}
    log(f"[{cfg.today}] pairs: {len(pairs)}  quota: {cfg.max_new}  dry_run={dry_run}")

    live_idx = core.live_index(cfg.live_db)
    stg_pm, stg_doi, con, run_id = set(), set(), None, None
    queries_used = {}
    code = 0
    try:
        if not dry_run:
            try:
                core.acquire_lock(cfg.lock)
            except core.LockBusy as e:
                log(f"EXIT: {e}")
                return 2, {}
            con = core.Staging(cfg.staging)
            stg_pm, stg_doi = staged_ids(con)
            run_id = con.execute("insert into auto_runs(started_at, pair_count, api_calls_paid) values(?,?,0)",
                                 (core.now_iso(), len(pairs)))
            con.commit()

        if dry_run and cfg.staging.exists():
            c = core.open_ro(cfg.staging)
            try:
                stg_pm, stg_doi = staged_ids(c)
            except Exception:
                pass
            c.close()

        # 1) search + PMID-level de-duplication
        pools = OrderedDict()
        for p in pairs:
            q = core.build_query(*p)
            queries_used[p] = q
            st = per[p]
            try:
                pools[p] = gather(http, cfg, p, q, stg_pm, live_idx, st, log)
            except Exception as e:
                pools[p] = []
                st["failed"] = True
                totals["errors"] += 1
                log(f"  ERROR search {p}: {type(e).__name__}: {e}")
            totals["queries"] += st["queries"]
            totals["dup_live"] += st["dup_live"]
            totals["dup_staging"] += st["dup_staging"]
        order = interleave(pools)[:cfg.max_new * 2]      # keep spares in case DOI duplicates drop out
        searched_ok = [p for p in pairs if not per[p]["failed"]]

        if dry_run:
            take = interleave(pools)[:cfg.max_new]
            dist = {}
            for p, _ in take:
                dist[p] = dist.get(p, 0) + 1
            for p in pairs:
                log(f"  {'|'.join(p):28s} found={per[p]['found']:6d} new_PMID={len(pools[p]):4d} "
                    f"in_live={per[p]['dup_live']:4d} in_staging={per[p]['dup_staging']:4d} to_take={dist.get(p, 0)}")
                log(f"      query: {queries_used[p]}")
            log(f"DRY-RUN: {len(take)} candidates would be fetched (efetch/Crossref/Europe PMC not called). Nothing written.")
            return (1 if pairs and not searched_ok else 0), {}

        # 2) fetch details until the quota is full, duplicate/retraction/OA checks, insert
        remaining = cfg.max_new
        i = 0
        while remaining > 0 and i < len(order):
            chunk = order[i:i + min(cfg.batch, remaining)]
            i += len(chunk)
            pair_of = dict((pm, pr) for pr, pm in chunk)
            try:
                recs = core.parse_articles(core.efetch_xml(http, [pm for _, pm in chunk]))
            except Exception as e:
                totals["errors"] += 1
                log(f"  ERROR efetch: {type(e).__name__}: {e}")
                continue
            totals["fetched"] += len(recs)
            for r in recs:
                pair = pair_of.get(r["pmid"])
                if pair is None or remaining <= 0:
                    continue
                st = per[pair]
                try:
                    doi = r["doi"].lower()
                    if core.is_live_dup(live_idx, r["pmid"], doi):
                        totals["dup_live"] += 1; st["dup_live"] += 1
                        continue
                    if r["pmid"] in stg_pm or (doi and doi in stg_doi):
                        totals["dup_staging"] += 1; st["dup_staging"] += 1
                        continue
                    sts = [r["pm_status"]]
                    if r["doi"]:
                        try:
                            sts.append(core.crossref_status(http, r["doi"]))
                        except Exception as e:
                            sts.append("check_failed")
                            log(f"  warning Crossref {r['doi']}: {e}")
                    rstat = core.retraction_check.combine(sts)
                    if rstat == "check_failed":
                        totals["check_failed"] += 1
                    status, reason = "new", None
                    if rstat in ("retracted", "concern"):
                        status, reason = "rejected", f"retraction_check: {rstat}"
                        totals["flags"] += 1
                    elif "Retraction of Publication" in r["pubtypes"]:
                        status, reason = "rejected", "retraction notice (Retraction of Publication)"
                        totals["flags"] += 1
                    oa, pmc, ftst, lic, ftat = 0, r["pmcid"], None, None, None
                    try:
                        inf = core.europepmc_info(http, r["pmid"])
                        oa, ftst, lic, ftat = inf["oa"], inf["fulltext_status"], inf["license"], core.now_iso()
                        pmc = pmc or inf["pmcid"]
                    except Exception as e:
                        log(f"  warning Europe PMC {r['pmid']}: {e}")
                    con.execute(
                        """insert into cand_sources(pmid,doi,pmcid,title,abstract,journal,year,pubtypes,pair_a,pair_b,query_used,
                           found_at,in_live_corpus,is_open_access,retraction_status,retraction_checked_at,status,reject_reason,
                           found_date,run_id,fulltext_status,license,fulltext_checked_at)
                           values(?,?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?,?)""",
                        (r["pmid"], r["doi"], pmc, r["title"], r["abstract"], r["journal"], r["year"], r["pubtypes"],
                         pair[0], pair[1], queries_used[pair], core.now_iso(), oa, rstat, core.now_iso(), status, reason,
                         cfg.today.isoformat(), run_id, ftst, lic, ftat))
                    con.commit()
                    stg_pm.add(r["pmid"])
                    if doi: stg_doi.add(doi)
                    remaining -= 1
                    totals["new"] += 1; st["new"] += 1
                    totals["oa"] += oa
                    totals["ft"][ftst or "bilinmiyor"] = totals["ft"].get(ftst or "bilinmiyor", 0) + 1
                    if status == "rejected":
                        totals["rejected"] += 1; st["rejected"] += 1
                except Exception as e:                       # the run goes on even if one candidate fails
                    totals["errors"] += 1
                    log(f"  ERROR candidate {r.get('pmid')}: {type(e).__name__}: {e}")
        if pairs and not searched_ok:
            code = 1
        elif pairs and totals["new"] == 0 and totals["fetched"] == 0 and totals["errors"] > 0:
            code = 1
    except Exception as e:                                   # unexpected: record it instead of crashing
        totals["errors"] += 1
        code = 1
        log(f"UNEXPECTED ERROR: {type(e).__name__}: {e}")
    finally:
        if con is not None:
            try:
                notes = json.dumps({"queries": {"|".join(k): v for k, v in queries_used.items()},
                                    "check_failed": totals["check_failed"], "rejected": totals["rejected"],
                                    "seconds": round(time.time() - t0, 1), "exit": code}, ensure_ascii=False)
                con.execute("""update auto_runs set finished_at=?, queries=?, fetched=?, new_candidates=?, duplicates_live=?,
                               duplicates_staging=?, oa_found=?, retraction_flags=?, errors=?, http_429=?, notes=? where run_id=?""",
                            (core.now_iso(), totals["queries"], totals["fetched"], totals["new"], totals["dup_live"],
                             totals["dup_staging"], totals["oa"], totals["flags"], totals["errors"], http.n429, notes, run_id))
                con.commit()
                con.close()
            except Exception as e:
                code = 1
                log(f"ERROR could not close auto_runs: {type(e).__name__}: {e}")
            try:
                write_report(cfg, per, totals, http.n429, code)
            except Exception as e:
                code = 1
                log(f"ERROR could not write the report: {type(e).__name__}: {e}")
            core.release_lock(cfg.lock)
    log(f"DONE code={code} new={totals['new']} fetched={totals['fetched']} duplicates(live/staging)="
        f"{totals['dup_live']}/{totals['dup_staging']} OA={totals['oa']} flagged={totals['flags']} errors={totals['errors']} 429={http.n429}")
    return code, totals


def write_report(cfg, per, t, n429, code):
    cfg.reports.mkdir(parents=True, exist_ok=True)
    new = t["new"]
    oa = f"{t['oa']}/{new} ({100 * t['oa'] / new:.0f}%)" if new else "—"
    seen = t["dup_live"] + t["dup_staging"] + new
    dup = f"{100 * (t['dup_live'] + t['dup_staging']) / seen:.0f}%" if seen else "—"
    L = [f"# Daily summary — {cfg.today}", "",
         f"- Status: {'FAILED (all searches failed)' if code == 1 else 'ok'}  (exit code {code})",
         f"- Queries: {t['queries']}   Records fetched in detail: {t['fetched']}",
         f"- New candidates: **{new}** (quota {cfg.max_new})",
         f"- Duplicates: live {t['dup_live']}, staging {t['dup_staging']}  → duplicate rate {dup}",
         f"- Open access: {oa}",
         f"- Full-text status (new candidates): {', '.join(f'{k}={v}' for k, v in sorted(t['ft'].items())) or '—'}",
         f"- Flagged (retracted/concern, rejected): {t['flags']}   Retraction check failed: {t['check_failed']}",
         f"- Errors: {t['errors']}   HTTP 429: {n429}   Paid API calls: 0", "",
         "## Per pair", "", "| pair | found (PubMed) | new | rejected | in live | in staging | search |", "|---|---|---|---|---|---|---|"]
    for p, s in per.items():
        L.append(f"| {p[0]} \\| {p[1]} | {s['found']} | {s['new']} | {s['rejected']} | {s['dup_live']} | {s['dup_staging']} | "
                 f"{'ERROR' if s['failed'] else 'ok'} |")
    (cfg.reports / f"{cfg.today.isoformat()}.md").write_text("\n".join(L) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pairs", help='e.g. "iron|zinc" (several, comma-separated)')
    ap.add_argument("--max-new", type=int)
    a = ap.parse_args(argv)
    cfg = core.config_from_env()
    if a.max_new is not None:
        cfg.max_new = a.max_new
    http = core.Http(min_interval=cfg.min_interval)
    code, _ = run(cfg, http, dry_run=a.dry_run, only_pairs=a.pairs.split(",") if a.pairs else None)
    return code


if __name__ == "__main__":
    sys.exit(main())

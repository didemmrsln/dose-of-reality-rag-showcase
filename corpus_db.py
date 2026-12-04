"""corpus_db.py — the verified-source database (SQLite, local).

Three tables:
  sources : a web page / article (URL, type, where its snapshot is and its digest, access status)
  claims  : a finding extracted from a source (pair, relation, verbatim quote, two separate verification results)
  runs    : each collection run (model, date, query), for traceability

Rule: a finding gets status='verified' and enters the RAG only if it passes both verifications.
  quote_check  : does the quote occur in the page text the script downloaded itself (verify.py)  -> script
  support_check: does the page text support the finding (judge.py)                     -> judge agent
"""
import os
import sqlite3
import datetime as dt

SCHEMA = """
create table if not exists runs(
  run_id integer primary key autoincrement,
  started_at text, model text, pair text, question text, notes text);
create table if not exists sources(
  source_id integer primary key autoincrement,
  url text unique, final_url text, doi text, pmid text, title text,
  source_type text,          -- peer_reviewed_primary | review_or_meta | preprint | institution | commercial_web | other
  study_design text,         -- rct | cohort | animal | in_vitro | review | meta_analysis | unclear (by source type)
  access_status text,        -- ok | paywalled | captcha | failed | manual
  snapshot_path text, snapshot_sha256 text, fetched_at text,
  independence_key text);    -- pages reporting the same study carry the same key (DOI/PMID or by hand)
create table if not exists claims(
  claim_id integer primary key autoincrement,
  run_id integer, source_id integer,
  agent_a text, agent_b text,
  relation text,             -- interaction_reported | no_interaction_reported | combined_effect | mentioned_not_tested
  effect text, effect_on text, dose_info text, population_type text,
  quote text,
  quote_check text,          -- exact | segments | not_found | not_checked
  support_check text,        -- supported | partial | not_supported | not_checked
  judge_model text,
  status text,               -- verified | quarantined | pending
  created_at text,
  foreign key(source_id) references sources(source_id));
create index if not exists ix_claims_pair on claims(agent_a, agent_b, status);
"""


MIGRATIONS = (("claims", "population_detail", "text"),   # e.g. "ileostomy patients, 11 people" (only what the source text says)
              ("claims", "support_check2", "text"),      # second independent judge (supported|partial|not_supported); if present, both must be supported for verified
              ("claims", "judge2_model", "text"),
              ("claims", "status_std", "text"),         # STANDARD tier: quote found + one judge (no codebook) supported
              ("claims", "cb_a", "text"),               # DETAILED tier: first judge with the codebook (supported|partial|not_supported)
              ("claims", "cb_b", "text"),               # DETAILED tier: second judge with the codebook (another model)
              ("claims", "cb_models", "text"),
              ("claims", "ft_a", "text"),               # FULL-TEXT check (open access; seeing Methods+Results), first judge
              ("claims", "ft_b", "text"),               # FULL-TEXT check, second judge
              ("claims", "audit_gemini", "text"),       # outside-family AUDIT verdict (codebook v1.1); does NOT change status
              ("claims", "audit_gpt", "text"),          # outside-family AUDIT verdict (codebook v1.1); does NOT change status          # "a=<model>; b=<model>"
              ("sources", "found_by", "text"),
              ("sources", "retraction_status", "text"),     # ok | retracted | concern | corrected | no_identifier | check_failed (retraction_check.py)
              ("sources", "retraction_checked_at", "text"))           # source finder: pubmed_search | related | perplexity | claude | ...


def connect(path=None, readonly=False):
    """Without a path, RAG2_DB is read; without that, an error (so it never silently connects to an old copy in the working directory).
    readonly=True: opens with mode=ro and runs no schema/migration (for scripts that only read)."""
    path = path or os.environ.get("RAG2_DB")
    if not path:
        raise RuntimeError("RAG2_DB is not set (pass a database path or export RAG2_DB)")
    if readonly:
        if not os.path.exists(path):
            raise FileNotFoundError(f"database not found: {path}")
        con = sqlite3.connect(f"file:{os.path.abspath(path)}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    for table, col, typ in MIGRATIONS:          # add missing columns to older databases (no data loss)
        cols = [r[1] for r in con.execute(f"pragma table_info({table})")]
        if col not in cols:
            con.execute(f"alter table {table} add column {col} {typ}")
            if col == "status_std":     # first migration: the old single-judge result is kept as the Standard tier
                con.execute("update claims set status_std=status")
    con.commit()
    return con


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def pair_key(a, b):
    """Unordered pair: ('zinc','iron') equals ('iron','zinc'). Name normalisation is in names.py."""
    return tuple(sorted([a, b]))


TIERS = {"standard": "status_std", "detailed": "status"}


def tier_col(mode):
    if mode not in TIERS:
        raise ValueError(f"mode must be 'standard' or 'detailed': {mode}")
    return TIERS[mode]


def verification_level(ft_a, ft_b):
    """Verification level of the evidence: full_text (both full-text judges supported) | full_text_mixed (full text exists, verdicts split) | abstract_only."""
    if ft_a == "supported" and ft_b == "supported":
        return "full_text"
    if ft_a or ft_b:
        return "full_text_mixed"
    return "abstract_only"


def set_status(con, claim_id):
    """Two-tier status. Returns: the DETAILED status (status); the STANDARD status is written to status_std.
      STANDARD : quote on the page + one judge (no codebook; support_check) 'supported'.
      DETAILED : quote on the page + BOTH codebook judges (cb_a, cb_b) 'supported' (consensus rule); with full text (ft_a, ft_b), dropped if BOTH are partial/not_supported.
    If a verdict is partial/not_supported, quarantined; if one is missing, pending. 'mentioned_not_tested' and retracted sources are verified in no tier."""
    r = con.execute("""select c.relation, c.quote_check, c.support_check, c.cb_a, c.cb_b, c.ft_a, c.ft_b, s.retraction_status
                       from claims c left join sources s using(source_id) where c.claim_id=?""", (claim_id,)).fetchone()
    q, sc, a, b = r["quote_check"], r["support_check"], r["cb_a"], r["cb_b"]
    qok = q in ("exact", "segments")
    bad = ("not_supported", "partial")
    if r["relation"] == "mentioned_not_tested" or q == "not_found" or r["retraction_status"] == "retracted":   # a retracted article is evidence in no tier
        std = det = "quarantined"
    else:
        std = "quarantined" if sc in bad else ("verified" if qok and sc == "supported" else "pending")
        det = "quarantined" if (a in bad or b in bad) else ("verified" if qok and a == "supported" and b == "supported" else "pending")
        if det == "verified" and r["ft_a"] in bad and r["ft_b"] in bad:     # if BOTH full-text judges flag it, that outweighs the abstract
            det = "quarantined"
    con.execute("update claims set status=?, status_std=? where claim_id=?", (det, std, claim_id))
    return det


def independent_study_count(con, a, b, relation='interaction_reported'):
    """How many INDEPENDENT studies the verified findings come from (by independence_key)."""
    a, b = pair_key(a, b)
    row = con.execute(
        """select count(distinct coalesce(s.independence_key, s.url)) n
           from claims c join sources s using(source_id)
           where c.status='verified' and c.relation=?
             and s.source_type in ('peer_reviewed_primary','review_or_meta')   -- commercial/other sources do not count as evidence
             and ((c.agent_a=? and c.agent_b=?) or (c.agent_a=? and c.agent_b=?))""",
        (relation, a, b, b, a)).fetchone()
    return row["n"]


def evidence_counts(con, a, b, relation="interaction_reported"):
    """Sources of verified findings: {'primary': number of primary studies (unique by independence_key),
    'review': number of reviews/meta-analyses, 'institution': number of institutional statements}. Reviews can summarise the same
    primary studies, so they are NOT ADDED to the primary studies; they are reported separately."""
    a, b = pair_key(a, b)
    out = {}
    for key, types in (("primary", ("peer_reviewed_primary",)), ("review", ("review_or_meta",)), ("institution", ("institution",))):
        q = ",".join("?" * len(types))
        row = con.execute(
            f"""select count(distinct coalesce(s.independence_key, s.url)) n
                from claims c join sources s using(source_id)
                where c.status='verified' and c.relation=? and s.source_type in ({q})
                  and ((c.agent_a=? and c.agent_b=?) or (c.agent_a=? and c.agent_b=?))""",
            (relation, *types, a, b, b, a)).fetchone()
        out[key] = row["n"]
        if key in ("primary", "review"):      # human subset (excluding in vitro / animal)
            rowh = con.execute(
                f"""select count(distinct coalesce(s.independence_key, s.url)) n
                    from claims c join sources s using(source_id)
                    where c.status='verified' and c.relation=? and s.source_type in ({q}) and c.population_type='human'
                      and ((c.agent_a=? and c.agent_b=?) or (c.agent_a=? and c.agent_b=?))""",
                (relation, *types, a, b, b, a)).fetchone()
            out[key + "_human"] = rowh["n"]
    return out


def evidence_counts_multi(con, pairs, relation, mode="detailed"):
    """Counts synonymous pair names (e.g. 'vitamin d' and 'vitamin d3') in ONE query: the same study is not counted twice.
    pairs: [(a, b), ...]. Returns: primary/review/institution (independent studies) + human / in vitro-animal subsets.
    Subsets by population_type: human | animal or in_vitro; any other value stays 'not stated' (not counted as human)."""
    sc = tier_col(mode)
    cond = " or ".join("(c.agent_a=? and c.agent_b=?) or (c.agent_a=? and c.agent_b=?)" for _ in pairs)
    args = []
    for a, b in pairs:
        a, b = pair_key(a, b)
        args += [a, b, b, a]
    out = {}
    for key, types in (("primary", ("peer_reviewed_primary",)), ("review", ("review_or_meta",)), ("institution", ("institution",))):
        q = ",".join("?" * len(types))
        base = f"""select count(distinct coalesce(s.independence_key, s.url)) n from claims c join sources s using(source_id)
                   where c.{sc}='verified' and c.relation=? and s.source_type in ({q}) and ({cond})"""
        out[key] = con.execute(base, (relation, *types, *args)).fetchone()["n"]
        if key in ("primary", "review"):
            out[key + "_human"] = con.execute(base + " and c.population_type='human'", (relation, *types, *args)).fetchone()["n"]
            out[key + "_nonhuman"] = con.execute(base + " and c.population_type in ('animal','in_vitro')", (relation, *types, *args)).fetchone()["n"]
    return out

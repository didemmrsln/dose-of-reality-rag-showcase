"""core.py — shared parts of the automation: settings, HTTP, PubMed parsing, staging schema, lock.

Rules (AUTOMATION_SPEC.md):
  * The live DB is opened only with `file:...?mode=ro`. corpus_db.connect() is NOT USED (it writes schema/migrations).
  * Everything written is under auto/ (data: auto/data/).
  * No paid API key is read. Only the NCBI_API_KEY and NCBI_EMAIL lines are taken from .env.
"""
import datetime as dt
import os
import re
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True          # do not write __pycache__ into rag2/
HERE = Path(__file__).resolve().parent
RAG2 = HERE.parent
if str(RAG2) not in sys.path:
    sys.path.insert(0, str(RAG2))

import corpus_db            # pair_key only; connect() is not called
import discover             # _get_json (429 exponential backoff pattern), EUTILS
import retraction_check     # parse_pubmed, parse_crossref, combine

EUTILS = discover.EUTILS
CROSSREF = retraction_check.CROSSREF
EUROPEPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
TOOL = "dose_of_reality"
ALLOWED_ENV = ("NCBI_API_KEY", "NCBI_EMAIL")

# --- synonyms: one query --------------------------------------------------------------------------
SYNONYMS = {
    "iron": ["iron", "ferrous", "ferric"],
    "zinc": ["zinc"],
    "magnesium": ["magnesium"],
    "vitamin d": ["vitamin D", "vitamin D3", "cholecalciferol", "ergocalciferol", "25-hydroxyvitamin D"],
    "vitamin k2": ["vitamin K2", "menaquinone", "MK-7"],
    "vitamin b6": ["vitamin B6", "pyridoxine", "pyridoxal"],
}
ALIASES = {"vitamin d3": "vitamin d", "cholecalciferol": "vitamin d", "menaquinone": "vitamin k2",
           "pyridoxine": "vitamin b6"}


def canon(name):
    n = re.sub(r"\s+", " ", (name or "").strip().lower())
    return ALIASES.get(n, n)


def canon_pair(a, b):
    return corpus_db.pair_key(canon(a), canon(b))


def terms_for(name):
    return SYNONYMS.get(canon(name), [name])


def build_query(a, b):
    def grp(n):
        return "(" + " OR ".join(f'"{t}"[Title/Abstract]' for t in terms_for(n)) + ")"
    design = ("(humans[MeSH Terms] OR review[Publication Type] OR meta-analysis[Publication Type] "
              "OR systematic review[Publication Type])")
    return f"({grp(a)} AND {grp(b)} AND {design}) NOT (animals[MeSH Terms] NOT humans[MeSH Terms])"


# --- settings ------------------------------------------------------------------------------------
@dataclass
class Config:
    live_db: Path
    data_dir: Path
    pairs_yaml: Path
    max_new: int = 100
    min_interval: float = 0.34
    page_size: int = 200
    max_results: int = 1000
    batch: int = 20
    today: dt.date = field(default_factory=dt.date.today)

    @property
    def staging(self): return self.data_dir / "staging.sqlite"
    @property
    def lock(self): return self.data_dir / "daily.lock"
    @property
    def reports(self): return self.data_dir / "reports"
    @property
    def logs(self): return self.data_dir / "logs"
    @property
    def frozen(self): return self.data_dir / "frozen"


def load_ncbi_env(path=None):
    """Takes ONLY the two allowed names from .env; other lines are skipped without parsing."""
    path = path or os.environ.get("RAG2_ENV")   # .env is read only when given explicitly; no default path
    if not path:
        return
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    for ln in lines:
        m = re.match(r"\s*(NCBI_API_KEY|NCBI_EMAIL)\s*=\s*(.*?)\s*$", ln)
        if m and not os.environ.get(m.group(1)):
            os.environ[m.group(1)] = m.group(2).strip("'\"")


def config_from_env():
    load_ncbi_env()
    live = Path(os.environ.get("RAG2_LIVE_DB") or Path.home() / "rag2_local/corpus_rag2.sqlite")
    key = bool(os.environ.get("NCBI_API_KEY"))
    return Config(live_db=live, data_dir=HERE / "data", pairs_yaml=HERE / "pairs.yaml",
                  max_new=int(os.environ.get("AUTO_DAILY_MAX_NEW", "100")),
                  min_interval=0.11 if key else 0.34)


def ncbi_params(extra):
    p = {"tool": TOOL, **extra}
    if os.environ.get("NCBI_EMAIL"):
        p["email"] = os.environ["NCBI_EMAIL"]
    return p


# --- HTTP --------------------------------------------------------------------------------------
class Http:
    """Rate-limited (3 or 10 requests/s) wrapper; counts 429s. client: .get(url, params=, timeout=)."""

    def __init__(self, client=None, min_interval=0.34, tries=5):
        if client is None:
            import httpx
            client = httpx.Client(headers={"User-Agent": "dose_of_reality-auto/1.0"}, follow_redirects=True)
        self.client, self.min_interval, self.tries = client, min_interval, tries
        self.n429, self.requests, self._last = 0, 0, 0.0

    def get(self, url, params=None, timeout=30):
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.requests += 1
        r = self.client.get(url, params=params, timeout=timeout)
        if r.status_code == 429:
            self.n429 += 1
        return r

    def get_text(self, url, params=None):
        """200 -> text; 404 -> None; 429/5xx -> retries with exponential backoff; otherwise RuntimeError."""
        last = None
        for i in range(self.tries):
            r = self.get(url, params)
            if r.status_code == 200:
                return r.text
            if r.status_code == 404:
                return None
            last = f"HTTP {r.status_code}"
            time.sleep(1.5 * (2 ** i))
        raise RuntimeError(f"{url.split('?')[0]} did not respond ({last})")


# --- PubMed / Crossref / Europe PMC -------------------------------------------------------------
def esearch(http, query, retstart=0, retmax=200):
    j = discover._get_json(EUTILS + "esearch.fcgi", ncbi_params(
        {"db": "pubmed", "term": query, "retmode": "json", "retmax": retmax, "retstart": retstart}), http)
    r = j.get("esearchresult", {})
    return int(r.get("count", 0)), [str(i) for i in r.get("idlist", [])]


def efetch_xml(http, pmids):
    return http.get_text(EUTILS + "efetch.fcgi", ncbi_params({"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}))


def _txt(el):
    return "".join(el.itertext()).strip() if el is not None else ""


def parse_articles(xml):
    """efetch XML -> [dict(pmid, doi, pmcid, title, abstract, journal, year, pubtypes, pm_status)]."""
    out = []
    if not xml:
        return out
    root = ET.fromstring(xml)
    for art in root.iter("PubmedArticle"):
        pmid = _txt(art.find("MedlineCitation/PMID"))
        ab = []
        for t in art.findall("MedlineCitation/Article/Abstract/AbstractText"):
            lab = t.get("Label")
            ab.append((lab + ": " if lab else "") + _txt(t))
        yr = _txt(art.find("MedlineCitation/Article/Journal/JournalIssue/PubDate/Year"))
        if not yr:
            m = re.search(r"\d{4}", _txt(art.find("MedlineCitation/Article/Journal/JournalIssue/PubDate/MedlineDate")))
            yr = m.group(0) if m else ""
        ids = {a.get("IdType"): _txt(a) for a in art.findall("PubmedData/ArticleIdList/ArticleId")}
        pts = [_txt(p) for p in art.findall("MedlineCitation/Article/PublicationTypeList/PublicationType")]
        out.append(dict(pmid=pmid, doi=ids.get("doi", ""), pmcid=ids.get("pmc", ""),
                        title=_txt(art.find("MedlineCitation/Article/ArticleTitle")), abstract=" ".join(ab),
                        journal=_txt(art.find("MedlineCitation/Article/Journal/Title")), year=yr,
                        pubtypes="; ".join(pts),
                        pm_status=retraction_check.parse_pubmed(ET.tostring(art, encoding="unicode"))))
    return out


def crossref_status(http, doi):
    txt = http.get_text(CROSSREF, {"filter": f"updates:{doi}", "rows": 20, "select": "DOI,update-to,type,title"})
    return retraction_check.parse_crossref(txt, doi)


def europepmc_info(http, pmid):
    """Full-text status from the Europe PMC 'core' record.
    fulltext_status: oa_fulltext (open licence, machine-readable full text) | free_pmc_only (readable on PMC but no OA licence:
    embedded/ viewer) | none (abstract only). Returns: dict(oa, pmcid, fulltext_status, license)."""
    import json
    txt = http.get_text(EUROPEPMC, {"query": f"EXT_ID:{pmid} AND SRC:MED", "format": "json", "resultType": "core"})
    res = (json.loads(txt).get("resultList", {}).get("result") or [{}])[0] if txt else {}
    oa = res.get("isOpenAccess") == "Y"
    free = res.get("inEPMC") == "Y" or res.get("inPMC") == "Y"
    return dict(oa=1 if oa else 0, pmcid=res.get("pmcid", "") or "",
                fulltext_status="oa_fulltext" if oa else ("free_pmc_only" if free else "none"),
                license=res.get("license", "") or "")


def europepmc_oa(http, pmid):
    """-> (is_open_access 0/1, pmcid)"""
    i = europepmc_info(http, pmid)
    return i["oa"], i["pmcid"]


# --- live DB (read-only) ------------------------------------------------------------------------
def open_ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True)


def live_pairs(path):
    con = open_ro(path)
    try:
        rows = con.execute("select distinct agent_a, agent_b from claims").fetchall()
    finally:
        con.close()
    return sorted({canon_pair(a, b) for a, b in rows if a and b})


def live_index(path):
    con = open_ro(path)
    try:
        pm, doi, keys = set(), set(), set()
        for p, d, k in con.execute("select pmid, doi, independence_key from sources"):
            if p: pm.add(str(p).strip())
            if d: doi.add(d.strip().lower())
            if k: keys.add(k.strip().lower())
    finally:
        con.close()
    return pm, doi, keys


def is_live_dup(idx, pmid, doi):
    pm, dois, keys = idx
    d = (doi or "").strip().lower()
    return (pmid in pm or (d and d in dois) or pmid.lower() in keys or f"pmid:{pmid}" in keys
            or (d and d in keys))


# --- staging -----------------------------------------------------------------------------------
STAGING_SCHEMA = """
create table if not exists cand_sources(
  cand_id integer primary key autoincrement,
  pmid text unique, doi text, pmcid text, title text, abstract text, journal text, year text, pubtypes text,
  pair_a text, pair_b text, query_used text, found_at text,
  in_live_corpus integer default 0, is_open_access integer default 0,
  retraction_status text, retraction_checked_at text,
  status text default 'new' check(status in ('new','rejected','reviewed')),
  reject_reason text, review_label text,
  codebook_version text, judge_prompt_version text, judge_model text);      -- the last three are for Phase 2, empty for now
create table if not exists auto_runs(
  run_id integer primary key autoincrement,
  started_at text, finished_at text, pair_count integer, queries integer, fetched integer, new_candidates integer,
  duplicates_live integer, duplicates_staging integer, oa_found integer, retraction_flags integer, errors integer,
  http_429 integer, api_calls_paid integer default 0, notes text,
  codebook_version text, judge_prompt_version text, judge_model text);
create index if not exists ix_cand_doi on cand_sources(doi);
"""


def staging_connect(path):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(STAGING_SCHEMA)
    have = {r[1] for r in con.execute("pragma table_info(cand_sources)")}
    added = False
    for col, typ in (("found_date", "text"), ("run_id", "integer"), ("fulltext_status", "text"),
                     ("license", "text"), ("fulltext_checked_at", "text"),
                     ("prelabel", "text"), ("prelabel_reason", "text"), ("prelabel_by", "text"), ("prelabel_at", "text")):
        if col not in have:
            con.execute(f"alter table cand_sources add column {col} {typ}")
            added = True
    if added:       # older rows: record date from found_at, run number from the time window
        con.execute("update cand_sources set found_date=substr(found_at,1,10) where found_date is null")
        con.execute("""update cand_sources set run_id=(select r.run_id from auto_runs r
                        where cand_sources.found_at>=r.started_at and (r.finished_at is null or cand_sources.found_at<=r.finished_at)
                        order by r.run_id limit 1) where run_id is null""")
    con.commit()
    return con


class Staging:
    """Opens a short-lived connection for each operation. A long-held connection gave 'disk I/O error' on this Mac (under Downloads,
    when a second persistent connection was added during a run); short connections work fine."""

    def __init__(self, path):
        self.path = path
        staging_connect(path).close()          # create the schema

    def execute(self, sql, params=()):
        last = None
        for _ in range(3):
            try:
                con = sqlite3.connect(self.path, timeout=30)
                try:
                    cur = con.execute(sql, params)
                    rows = cur.fetchall() if cur.description else None
                    con.commit()
                    return rows if rows is not None else cur.lastrowid
                finally:
                    con.close()
            except sqlite3.OperationalError as e:
                last = e
                time.sleep(0.5)
        raise last

    def commit(self): pass
    def close(self): pass


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


# --- lock ---------------------------------------------------------------------------------------
class LockBusy(Exception):
    pass


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def acquire_lock(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return
        except FileExistsError:
            try:
                pid = int(path.read_text().strip() or 0)
            except (ValueError, OSError):
                pid = 0
            if pid and _alive(pid):
                raise LockBusy(f"another run is in progress (pid {pid})")
            path.unlink(missing_ok=True)       # stale lock
    raise LockBusy("could not acquire the lock")


def release_lock(path):
    Path(path).unlink(missing_ok=True)

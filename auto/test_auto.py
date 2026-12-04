"""test_auto.py — tests without the network (fake HTTP). Run: python auto/test_auto.py"""
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core
import daily
import weekly_sample


# ---- fake HTTP --------------------------------------------------------------------------------
class Resp:
    def __init__(self, code=200, text=""):
        self.status_code, self.text = code, text

    def json(self):
        return json.loads(self.text)


def article_xml(pmid, doi=None, title="Iron and zinc trial", pubtypes=("Journal Article",), year="2024", retracted_in=False):
    pts = "".join(f"<PublicationType>{p}</PublicationType>" for p in pubtypes)
    cc = '<CommentsCorrectionsList><CommentsCorrections RefType="RetractionIn"/></CommentsCorrectionsList>' if retracted_in else ""
    ids = (f'<ArticleId IdType="doi">{doi}</ArticleId>' if doi else "") + f'<ArticleId IdType="pubmed">{pmid}</ArticleId>'
    return (f"<PubmedArticle><MedlineCitation><PMID>{pmid}</PMID><Article><Journal><Title>J Test</Title><JournalIssue>"
            f"<PubDate><Year>{year}</Year></PubDate></JournalIssue></Journal><ArticleTitle>{title} {pmid}</ArticleTitle>"
            f"<Abstract><AbstractText Label=\"A\">Abstract of {pmid}.</AbstractText></Abstract>"
            f"<PublicationTypeList>{pts}</PublicationTypeList></Article>{cc}</MedlineCitation>"
            f"<PubmedData><ArticleIdList>{ids}</ArticleIdList></PubmedData></PubmedArticle>")


class FakeNet:
    """esearch: pool A if the term contains 'iron', otherwise pool B. fail: {'efetch': 2} -> the first 2 calls return 429."""

    def __init__(self, pool_a, pool_b, articles, crossref_retracted=(), fail=None, always=None):
        self.pool_a, self.pool_b, self.articles = pool_a, pool_b, articles
        self.cr_ret, self.fail, self.always = set(crossref_retracted), dict(fail or {}), always
        self.calls = []

    def get(self, url, params=None, timeout=30):
        params = params or {}
        self.calls.append((url, dict(params)))
        if self.always:
            return Resp(self.always, "")
        kind = ("esearch" if "esearch" in url else "efetch" if "efetch" in url else "crossref" if "crossref" in url
                else "epmc" if "europepmc" in url else "other")
        if self.fail.get(kind, 0) > 0:
            self.fail[kind] -= 1
            return Resp(429, "")
        if kind == "esearch":
            pool = self.pool_a if '"iron"' in params["term"] else self.pool_b
            s, n = int(params.get("retstart", 0)), int(params.get("retmax", 200))
            return Resp(200, json.dumps({"esearchresult": {"count": str(len(pool)), "idlist": pool[s:s + n]}}))
        if kind == "efetch":
            ids = params["id"].split(",")
            return Resp(200, "<PubmedArticleSet>" + "".join(self.articles[i] for i in ids if i in self.articles) + "</PubmedArticleSet>")
        if kind == "crossref":
            doi = params["filter"].split(":", 1)[1]
            if doi in self.cr_ret:
                return Resp(200, json.dumps({"message": {"items": [{"update-to": [{"DOI": doi, "type": "retraction"}]}]}}))
            return Resp(200, json.dumps({"message": {"items": []}}))
        if kind == "epmc":
            pmid = params["query"].split(":")[1].split()[0]
            oa = "Y" if int(pmid) % 2 == 0 else "N"
            return Resp(200, json.dumps({"resultList": {"result": [{"isOpenAccess": oa, "pmcid": f"PMC{pmid}" if oa == "Y" else ""}]}}))
        return Resp(404, "")


def make_live(path, with_dup=()):
    con = sqlite3.connect(path)
    con.executescript("""create table sources(source_id integer primary key, url text, doi text, pmid text, independence_key text);
        create table claims(claim_id integer primary key, agent_a text, agent_b text);""")
    con.executemany("insert into claims(agent_a,agent_b) values(?,?)", [("iron", "zinc"), ("zinc", "iron"), ("magnesium", "vitamin b6")])
    for i, (pm, doi, key) in enumerate(with_dup):
        con.execute("insert into sources(url,doi,pmid,independence_key) values(?,?,?,?)", (f"u{i}", doi, pm, key))
    con.commit()
    con.close()


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = Path(self.tmp.name)
        self.live = self.t / "live.sqlite"
        self.cfg = core.Config(live_db=self.live, data_dir=self.t / "data", pairs_yaml=self.t / "none.yaml",
                               max_new=10, min_interval=0, today=dt.date(2026, 11, 10), batch=5)
        self.sleep = mock.patch("time.sleep", lambda s: None)
        self.sleep.start()
        self.logs = []
        os.environ.pop("NCBI_EMAIL", None)

    def tearDown(self):
        self.sleep.stop()
        self.tmp.cleanup()

    def run_daily(self, net, **kw):
        http = core.Http(net, min_interval=0)
        code, tot = daily.run(self.cfg, http, log=self.logs.append, **kw)
        return code, tot, http

    def staged(self, sql="select * from cand_sources"):
        con = core.staging_connect(self.cfg.staging)
        rows = con.execute(sql).fetchall()
        con.close()
        return rows


class TestAuto(Base):
    def arts(self, ids, **kw):
        return {i: article_xml(i, doi=f"10.1/{i}", **kw) for i in ids}

    def test_interleave_fairness(self):
        out = daily.interleave({("a", "b"): list("123456"), ("c", "d"): ["x"]})
        self.assertEqual([p for _, p in out][:4], ["1", "x", "2", "3"])

    def test_quota_round_robin(self):
        make_live(self.live)
        a = [str(i) for i in range(1000, 1030)]
        b = [str(i) for i in range(2000, 2003)]
        net = FakeNet(a, b, self.arts(a + b))
        code, tot, _ = self.run_daily(net)
        self.assertEqual(code, 0)
        self.assertEqual(tot["new"], 10)                      # quota not exceeded
        by = {r["pair_a"]: 0 for r in self.staged()}
        for r in self.staged():
            by[r["pair_a"]] += 1
        self.assertEqual(by["magnesium"], 3)                  # the small pair got its full share
        self.assertEqual(by["iron"], 7)                       # the big pair did not eat the whole quota
        self.assertTrue(self.cfg.reports.joinpath("2026-11-10.md").exists())

    def test_duplicates_skipped_live_and_staging(self):
        make_live(self.live, with_dup=[("1001", None, None), (None, "10.1/1002", None), (None, None, "10.1/1003"),
                                       (None, None, "pmid:1004")])
        a = ["1001", "1002", "1003", "1004", "1005", "1006"]
        net = FakeNet(a, [], self.arts(a))
        _, tot, _ = self.run_daily(net)
        self.assertEqual(sorted(r["pmid"] for r in self.staged()), ["1005", "1006"])
        self.assertEqual(tot["dup_live"], 4)
        _, tot2, _ = self.run_daily(FakeNet(a, [], self.arts(a)))      # second day: staging duplicate
        self.assertEqual(tot2["new"], 0)
        self.assertEqual(tot2["dup_staging"], 2)
        self.assertEqual(len(self.staged()), 2)

    def test_retracted_rejected(self):
        make_live(self.live)
        arts = {"1": article_xml("1", doi="10.1/1", pubtypes=("Journal Article", "Retracted Publication")),
                "2": article_xml("2", doi="10.1/cr"),
                "3": article_xml("3", doi="10.1/3", retracted_in=True),
                "4": article_xml("4", doi="10.1/4")}
        net = FakeNet(list(arts), [], arts, crossref_retracted=["10.1/cr"])
        _, tot, _ = self.run_daily(net)
        st = {r["pmid"]: (r["status"], r["reject_reason"]) for r in self.staged()}
        self.assertEqual(st["1"][0], "rejected")
        self.assertEqual(st["2"][0], "rejected")
        self.assertEqual(st["3"][0], "rejected")
        self.assertIn("retracted", st["2"][1])
        self.assertEqual(st["4"][0], "new")
        self.assertEqual(tot["flags"], 3)

    def test_429_retry(self):
        make_live(self.live)
        a = ["10", "11", "12"]
        net = FakeNet(a, [], self.arts(a), fail={"esearch": 2, "efetch": 2})
        code, tot, http = self.run_daily(net)
        self.assertEqual(code, 0)
        self.assertEqual(tot["new"], 3)
        self.assertGreaterEqual(http.n429, 4)
        self.assertEqual(self.staged("select http_429 from auto_runs")[0][0], http.n429)

    def test_all_fail_exit_1_and_report(self):
        make_live(self.live)
        code, tot, _ = self.run_daily(FakeNet([], [], {}, always=500))
        self.assertEqual(code, 1)
        self.assertIn("FAILED", self.cfg.reports.joinpath("2026-11-10.md").read_text(encoding="utf-8"))
        self.assertFalse(self.cfg.lock.exists())

    def test_lock(self):
        core.acquire_lock(self.cfg.lock)
        with self.assertRaises(core.LockBusy):
            core.acquire_lock(self.cfg.lock)
        make_live(self.live)
        code, _, _ = self.run_daily(FakeNet([], [], {}))
        self.assertEqual(code, 2)
        self.assertTrue(self.cfg.lock.exists())               # does not touch someone else's lock
        core.release_lock(self.cfg.lock)
        self.cfg.lock.write_text("999999")                    # stale lock (pid that does not exist)
        core.acquire_lock(self.cfg.lock)
        self.assertEqual(self.cfg.lock.read_text(), str(os.getpid()))

    def test_dry_run_writes_nothing(self):
        make_live(self.live)
        a = ["1", "2", "3"]
        net = FakeNet(a, [], self.arts(a))
        code, _, _ = self.run_daily(net, dry_run=True)
        self.assertEqual(code, 0)
        self.assertFalse(self.cfg.data_dir.exists())          # no staging, no report, no lock
        self.assertFalse(any("efetch" in u or "crossref" in u or "europepmc" in u for u, _ in net.calls))

    def test_live_db_hash_unchanged(self):
        make_live(self.live, with_dup=[("1", None, None)])
        before = sha(self.live)
        a = ["1", "2", "3", "4"]
        self.run_daily(FakeNet(a, a, self.arts(a)))
        self.run_daily(FakeNet(a, a, self.arts(a)), dry_run=True)
        self.assertEqual(before, sha(self.live))

    def test_only_pairs_and_no_email_and_tool_param(self):
        make_live(self.live)
        net = FakeNet(["2", "4"], [], self.arts(["2", "4"]))
        self.run_daily(net, only_pairs=["zinc|iron"])
        self.assertEqual({(r["pair_a"], r["pair_b"]) for r in self.staged()}, {("iron", "zinc")})
        ncbi = [p for u, p in net.calls if "ncbi" in u]
        self.assertTrue(ncbi and all(p.get("tool") == "dose_of_reality" and "email" not in p for p in ncbi))
        oa = {r["pmid"]: r["is_open_access"] for r in self.staged()}
        self.assertEqual(oa, {"2": 1, "4": 1})

    def test_date_run_and_fulltext_columns(self):
        make_live(self.live)
        self.run_daily(FakeNet(["2", "3"], [], self.arts(["2", "3"])))
        rows = {r["pmid"]: r for r in self.staged()}
        self.assertEqual(rows["2"]["found_date"], "2026-11-10")
        self.assertEqual(rows["2"]["run_id"], 1)
        self.assertEqual((rows["2"]["fulltext_status"], rows["3"]["fulltext_status"]), ("oa_fulltext", "none"))

    def test_single_bad_candidate_does_not_crash(self):
        make_live(self.live)
        arts = self.arts(["1", "2"])
        arts["2"] = arts["2"].replace("<PMID>2</PMID>", "<PMID>1</PMID>")      # PMID clash -> insert error
        net = FakeNet(["1", "2"], [], arts)
        code, tot, _ = self.run_daily(net)
        self.assertEqual(code, 0)
        self.assertGreaterEqual(tot["new"], 1)

    def test_no_paid_keys_in_source(self):
        pat = re.compile("ANTHRO" + "PIC|OPEN" + "AI|GEM" + "INI|PERPLEX" + "ITY", re.I)
        bad = [p.name for p in Path(__file__).parent.glob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])

    def test_env_loader_reads_only_allowed(self):
        env = self.t / ".env"
        env.write_text("SOME_OTHER_SECRET=zzz\nNCBI_API_KEY='abc'\n", encoding="utf-8")
        for k in ("NCBI_API_KEY", "SOME_OTHER_SECRET"):
            os.environ.pop(k, None)
        core.load_ncbi_env(env)
        self.assertEqual(os.environ.get("NCBI_API_KEY"), "abc")
        self.assertNotIn("SOME_OTHER_SECRET", os.environ)
        os.environ.pop("NCBI_API_KEY", None)

    def test_weekly_sample_deterministic_and_score(self):
        make_live(self.live)
        a = [str(i) for i in range(100, 140)]
        self.cfg.max_new = 40
        self.run_daily(FakeNet(a, [], self.arts(a)))
        out, n = weekly_sample.write_sample(self.cfg)
        self.assertEqual(n, 15)
        first = out.read_text(encoding="utf-8")
        out2, _ = weekly_sample.write_sample(self.cfg, force=True)
        self.assertEqual(first, out2.read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            weekly_sample.write_sample(self.cfg)               # a hand-filled file is never overwritten
        with open(out, encoding="utf-8") as f:
            rows = list(csv.DictReader(f))
        for r, lab in zip(rows, ["relevant"] * 6 + ["not_relevant"] * 2 + ["unsure"]):
            r["review_label"] = lab
        with open(out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=weekly_sample.FIELDS)
            w.writeheader()
            w.writerows(rows)
        s = weekly_sample.score(out)
        self.assertEqual((s["relevant"], s["not_relevant"], s["unsure"], s["unlabeled"]), (6, 2, 1, 6))
        self.assertAlmostEqual(s["hit_rate"], 0.75)


if __name__ == "__main__":
    unittest.main(verbosity=2)

"""embed_corpus.py — embeds verified findings (status='verified') into Chroma.

Two tiers: Detailed = status='verified' (codebook + two judges), Standard = status_std='verified' (one judge). The union is embedded; the tier is filtered by metadata.
Only 'verified' goes in: quarantined and pending findings never reach the RAG.
The collection is rebuilt on every run (the DB is the single source of truth; Chroma is a derived folder).

  RAG2_DB=~/rag2_local/corpus_rag2.sqlite python embed_corpus.py   # RAG2_DB -> ./chroma_rag2 (the DB is only read)
  python embed_corpus.py --db X.sqlite --chroma Y

Embedding model: sentence-transformers all-MiniLM-L6-v2 in stage 1; ONNX in the release (`ONNXMiniLM_L6_V2`, RAG2_EMBED=onnx), the same model.
"""
import argparse
import os

import chromadb

import corpus_db as db

COLLECTION = "supplement_verified"
MODEL_NAME = "all-MiniLM-L6-v2"


def get_embedding_function():
    """MiniLM in a real run; in tests RAG2_FAKE_EMBED=1 gives a fake embedding that needs no network."""
    if os.environ.get("RAG2_FAKE_EMBED") == "1":
        return FakeEmbedding()
    from chromadb.utils import embedding_functions
    if os.environ.get("RAG2_EMBED") == "onnx":      # torch-free build (release); same model, ONNX
        return embedding_functions.ONNXMiniLM_L6_V2()
    return embedding_functions.SentenceTransformerEmbeddingFunction(model_name=MODEL_NAME)


class FakeEmbedding(chromadb.EmbeddingFunction):
    """For tests: a bag-of-words (hash) vector. Not used in production."""
    def __init__(self):
        pass

    def __call__(self, input):
        import hashlib
        out = []
        for t in input:
            v = [0.0] * 64
            for w in t.lower().split():
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 64] += 1.0
            n = sum(x * x for x in v) ** 0.5 or 1.0
            out.append([x / n for x in v])
        return out

    @staticmethod
    def name():
        return "fake-bow-64"

    def get_config(self):
        return {}

    @staticmethod
    def build_from_config(config):
        return FakeEmbedding()


VERIFIED_SQL = """
select c.claim_id, c.agent_a, c.agent_b, c.relation, c.effect, c.effect_on, c.dose_info, c.population_type, c.population_detail, c.quote, c.status, c.status_std, c.ft_a, c.ft_b,
       s.source_id, s.url, s.doi, s.pmid, s.title, s.source_type, s.study_design,
       coalesce(s.independence_key, s.url) as study_key
from claims c join sources s using(source_id)
where (c.status='verified' or c.status_std='verified')   -- union of the two tiers; which one is in the metadata (in_detailed / in_standard)
  and c.relation in ('interaction_reported','no_interaction_reported','combined_effect')   -- mentioned_not_tested is not a finding, does not enter the RAG
  and s.source_type in ('peer_reviewed_primary','review_or_meta','institution')   -- commercial/other sources do not enter the RAG
order by c.claim_id
"""

RELATION_TEXT = {
    "interaction_reported": "reports an interaction",
    "no_interaction_reported": "reports no interaction",
    "mentioned_not_tested": "mentions the pair without testing it",
    "combined_effect": "reports an effect of the pair given together (no single-agent comparison, so not interaction evidence)",
}


def document_text(r):
    parts = [f"{r['agent_a']} and {r['agent_b']}: source {RELATION_TEXT.get(r['relation'], r['relation'])}."]
    if r["effect_on"]:
        parts.append(f"Outcome: {r['effect_on']}.")
    if r["dose_info"]:
        parts.append(f"Dose: {r['dose_info']}.")
    if r["population_detail"]:
        parts.append(f"Population: {r['population_detail']}.")
    parts.append(f"Quote: \"{r['quote']}\"")
    return " ".join(parts)


def metadata(r):
    a, b = db.pair_key(r["agent_a"], r["agent_b"])
    keys = ("claim_id", "relation", "effect", "effect_on", "dose_info", "population_type", "population_detail", "url", "doi", "pmid",
            "title", "source_type", "study_design", "study_key", "quote")
    m = {k: (r[k] if r[k] is not None else "") for k in keys}
    m["pair"] = f"{a}|{b}"
    m["in_detailed"] = 1 if r["status"] == "verified" else 0
    m["in_standard"] = 1 if r["status_std"] == "verified" else 0
    m["level"] = db.verification_level(r["ft_a"], r["ft_b"])
    return m


def build(db_path=None, chroma_path="chroma_rag2", embedding_function=None):
    con = db.connect(db_path, readonly=True)       # read-only; without a path, RAG2_DB
    rows = con.execute(VERIFIED_SQL).fetchall()
    client = chromadb.PersistentClient(path=chroma_path)
    try:
        client.delete_collection(COLLECTION)
    except Exception:
        pass
    col = client.create_collection(COLLECTION, embedding_function=embedding_function or get_embedding_function(),
                                   metadata={"hnsw:space": "cosine"})
    if rows:
        col.add(ids=[f"claim-{r['claim_id']}" for r in rows],
                documents=[document_text(r) for r in rows],
                metadatas=[metadata(r) for r in rows])
    return len(rows)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--chroma", default="chroma_rag2")
    a = ap.parse_args()
    n = build(a.db, a.chroma)
    print(f"{n} verified findings embedded into the '{COLLECTION}' collection ({a.chroma})")

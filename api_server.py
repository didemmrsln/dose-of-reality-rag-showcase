"""api_server.py — the RAG2 contract: GET /health, GET /stats, POST /ask.  Run: uvicorn api_server:app --port 8000

The thin client (app.py) calls only these endpoints. Evidence logic, the embedding model and ANTHROPIC_API_KEY stay here;
no secret goes into the UI. If the contract changes, update api_server.py, app.py and smoke_test.py together.

Environment variables: RAG2_DB, RAG2_CHROMA, RAG2_LOG, RAG2_EMBED=onnx (release), ANTHROPIC_API_KEY (only for the LLM narrative),
RAG2_LLM_DAILY_CAP (default 30: at most this many LLM narratives per day, each up to two model calls; above it, 429).
"""
import datetime as dt
import json
import os
from collections import Counter
from contextlib import asynccontextmanager
from functools import lru_cache
from typing import List, Optional

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

import ask
import corpus_db as db
import embed_corpus as ec
import followup

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("RAG2_DB", os.path.join(HERE, "corpus_rag2.sqlite"))
CHROMA = os.environ.get("RAG2_CHROMA", os.path.join(HERE, "chroma_rag2"))
ask.LOG_PATH = os.environ.get("RAG2_LOG", os.path.join(HERE, "qa_log.jsonl"))
LLM_CAP = int(os.environ.get("RAG2_LLM_DAILY_CAP", "30"))
_llm_count = {"day": None, "n": 0}


@lru_cache(maxsize=1)
def _embed():
    return ec.get_embedding_function()


@asynccontextmanager
async def lifespan(_app):
    # the index is a derived folder (the DB is the single source of truth): build it at startup if missing (no Chroma in the repo on Render/Docker)
    if os.path.exists(DB) and not os.path.exists(CHROMA):
        ec.build(DB, CHROMA, _embed())
    yield


app = FastAPI(title="Dose of Reality RAG2", version="1", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class Turn(BaseModel):
    question: str
    status: Optional[str] = None


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    mode: str = Field(default="detailed", pattern="^(standard|detailed)$")
    use_llm: bool = False
    history: List[Turn] = []          # previous EFFECTIVE questions (oldest first); the API is stateless, follow-up resolution is in followup.py (code)


def _take_llm_slot():
    today = dt.date.today().isoformat()
    if _llm_count["day"] != today:
        _llm_count.update(day=today, n=0)
    if _llm_count["n"] >= LLM_CAP:
        raise HTTPException(429, f"daily narrative limit reached ({LLM_CAP}); the evidence summary and counts keep working without the model")
    _llm_count["n"] += 1


@app.get("/")
def root():
    return {"service": "Dose of Reality RAG2", "endpoints": ["GET /health", "GET /stats", "POST /ask"]}


@app.get("/health")
def health():
    if not os.path.exists(DB):
        raise HTTPException(503, "database not found")
    con = db.connect(DB, readonly=True)
    n = con.execute("select count(*) from claims").fetchone()[0]
    con.close()
    return {"ok": True, "claims": n, "llm_key_set": bool(os.environ.get("ANTHROPIC_API_KEY")),
            "llm_today": _llm_count["n"] if _llm_count["day"] == dt.date.today().isoformat() else 0, "llm_cap": LLM_CAP}


@app.get("/stats")
def stats():
    """Monitoring: totals only (no question text is returned)."""
    rows = []
    if os.path.exists(ask.LOG_PATH):
        for line in open(ask.LOG_PATH, encoding="utf-8"):
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    llm = [r for r in rows if r.get("status") in ("answered", "answered_fallback")]
    return {"questions": len(rows), "by_status": dict(Counter(r.get("status") for r in rows)), "by_tier": dict(Counter(r.get("mode") for r in rows)),
            "by_lang": dict(Counter(r.get("lang") for r in rows)), "llm_answers": len(llm),
            "llm_fallback": sum(r.get("status") == "answered_fallback" for r in llm)}


@app.post("/ask")
def ask_endpoint(req: AskRequest):
    q = req.question.strip()
    if not q:
        raise HTTPException(422, "question is empty")
    if req.use_llm:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise HTTPException(400, "use_llm=true requires ANTHROPIC_API_KEY to be set on the server")
        _take_llm_slot()
    prev = [t.question for t in req.history[-5:]]
    return followup.answer_with_history(q, prev, DB, CHROMA, embedding_function=_embed(), use_llm=req.use_llm, mode=req.mode)

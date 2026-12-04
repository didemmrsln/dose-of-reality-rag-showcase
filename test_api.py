"""test_api.py — API contract, offline (fake embedding; no network or key needed). test_rag.py must have run first (t.sqlite)."""
import os, json
os.environ["RAG2_FAKE_EMBED"] = "1"; os.environ["RAG2_DB"] = "t.sqlite"; os.environ["RAG2_CHROMA"] = "t_chroma"; os.environ["RAG2_LOG"] = "t_qa_log.jsonl"
os.environ.pop("ANTHROPIC_API_KEY", None)
from fastapi.testclient import TestClient
import api_server
c = TestClient(api_server.app)

def check(n, ok):
    print(("OK   " if ok else "FAIL ") + n); assert ok

h = c.get("/health"); check("health 200", h.status_code == 200 and h.json()["claims"] > 0 and h.json()["llm_key_set"] is False)
r = c.post("/ask", json={"question": "Do iron and zinc interact?", "mode": "detailed"}); j = r.json()
check("ask 200 and JSON contract", r.status_code == 200 and all(k in j for k in ("status", "counts", "evidence", "lang", "mode", "pair")))
check("evidence_only for a pair with evidence", j["status"] == "evidence_only" and j["counts"]["interaction_reported"]["primary"] >= 1)
check("empty question 422", c.post("/ask", json={"question": ""}).status_code == 422)
check("whitespace question 422", c.post("/ask", json={"question": "   "}).status_code == 422)
check("invalid tier 422", c.post("/ask", json={"question": "x", "mode": "bogus"}).status_code == 422)
check("500+ characters 422", c.post("/ask", json={"question": "a" * 501}).status_code == 422)
r = c.post("/ask", json={"question": "Do iron and zinc interact?", "use_llm": True})
check("use_llm without a key is a clear error (400)", r.status_code == 400 and "ANTHROPIC_API_KEY" in r.json()["detail"])
r = c.post("/ask", json={"question": "Is aspirin safe with zinc?"})
check("out of scope 200 and out_of_scope", r.status_code == 200 and r.json()["status"] == "out_of_scope")
r = c.post("/ask", json={"question": "what about zinc?", "history": [{"question": "Do iron and magnesium interact?"}]}).json()
check("API follow-up question: iron × zinc", r["pair"] == "iron × zinc" and r["followup"]["kept"] == "iron")
check("history field accepted", c.post("/ask", json={"question": "Do iron and zinc interact?", "history": [{"question": "hi"}]}).status_code == 200)
check("stats returns totals, no question text", c.get("/stats").json()["questions"] >= 1 and '"question"' not in json.dumps(c.get("/stats").json()))
os.environ["ANTHROPIC_API_KEY"] = "x"; api_server.LLM_CAP = 0
r = c.post("/ask", json={"question": "Do iron and zinc interact?", "use_llm": True})
check("429 when the daily LLM cap is reached", r.status_code == 429)
os.environ.pop("ANTHROPIC_API_KEY", None)
print("API tests passed.")

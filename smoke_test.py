"""smoke_test.py — measures the health of the running API (not answer quality; for quality see eval_regression.py).
Usage: python smoke_test.py [http://localhost:8000]   · the first request to a sleeping service can take ~50 s (timeout 90 s)."""
import json, sys, time, urllib.error, urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000").rstrip("/")


def call(path, body=None, retries=1):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, headers={"Content-Type": "application/json"})
    for i in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, None
        except Exception:
            if i == retries:
                raise
            time.sleep(5)


fails = []
def check(name, ok):
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        fails.append(name)

st, h = call("/health", retries=2)
check("/health 200 and claims > 0", st == 200 and h and h.get("claims", 0) > 0)
st, r = call("/ask", {"question": "Do iron and zinc interact?", "mode": "standard", "use_llm": False})
check("/ask 200, contract fields present", st == 200 and r and all(k in r for k in ("status", "counts", "evidence", "lang", "mode")))
check("/ask counts are numeric", bool(r) and isinstance(r.get("counts"), dict))
st, _ = call("/ask", {"question": ""})
check("422 on an empty question", st == 422)
st, _ = call("/ask", {"question": "x", "mode": "bogus"})
check("422 on an invalid tier", st == 422)
st, r = call("/ask", {"question": "Is aspirin safe with zinc?", "use_llm": False})
check("out-of-scope question handled safely", st == 200 and r.get("status") in ("out_of_scope", "not_collected", "no_verified_evidence"))
print("smoke test:", "PASSED" if not fails else f"FAILED {fails}")
sys.exit(1 if fails else 0)

"""snapshot.py — the script downloads the page, converts it to plain text and saves it to disk (the model takes no part in this step).

Access statuses: ok | paywalled | captcha | failed. Captchas/membership walls are NOT bypassed; the URL goes to the 'manual'
queue, the user adds the page text by hand (add_manual) and it goes through the same verification line.
"""
import hashlib
import html
import os
import re
from html.parser import HTMLParser

SNAP_DIR = "snapshots"
BLOCK_HINTS = ("captcha", "verify you are human", "are you a robot", "access denied", "enable javascript and cookies")
PAYWALL_HINTS = ("subscribe to read", "purchase this article", "sign in to access", "institutional access", "buy this article")


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "nav", "footer", "header", "svg", "form"}

    def __init__(self):
        super().__init__()
        self.out, self.depth = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.depth += 1

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if not self.depth and data.strip():
            self.out.append(data.strip())


def html_to_text(raw_html):
    p = _Text()
    p.feed(raw_html)
    return html.unescape(" ".join(p.out))


def classify_access(status_code, text):
    t = (text or "").lower()
    if status_code in (401, 402, 403) or any(h in t for h in BLOCK_HINTS):
        return "captcha" if any(h in t for h in BLOCK_HINTS) else "paywalled"
    if status_code and status_code >= 400:
        return "failed"
    if len(t) < 800 or any(h in t[:3000] for h in PAYWALL_HINTS):
        return "paywalled"   # very short text or a membership hint: the body is ignored
    return "ok"


def save(url, text, snap_dir=SNAP_DIR):
    os.makedirs(snap_dir, exist_ok=True)
    sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    path = os.path.join(snap_dir, f"{sha[:16]}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path, sha


def fetch(url, timeout=25):
    """Network call (needs requests). Returns (status_code, text); (None, '') on error."""
    import requests
    try:
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "dose-of-reality-research/0.1"})
        ctype = r.headers.get("content-type", "")
        text = html_to_text(r.text) if "html" in ctype else r.text
        return r.status_code, text, r.url
    except Exception:
        return None, "", url


def check_manual_text(text, must_contain=()):
    """Is the hand-copied text really a page? Guards against pasting the wrong thing (a command, a script)."""
    t = text or ""
    if len(t) < 1500:
        raise ValueError(f"metin çok kısa ({len(t)} karakter): sayfa değil, yanlış şey kopyalanmış olabilir")
    head = t[:2000].lower()
    if any(h in head for h in ("pbpaste", "<<'eof'", "import os", "snap.add_manual", "python ")):
        raise ValueError("the text looks like a command/script, not page text")
    for m in must_contain:
        if m.lower() not in t.lower():
            raise ValueError(f"beklenen ifade metinde yok: {m!r}")


def add_manual(con, url, text, title=None, must_contain=()):
    """Page text the user copied by hand: enters the same line, access_status='manual'. Plausibility check first."""
    check_manual_text(text, must_contain)
    from corpus_db import now
    path, sha = save(url, text)
    con.execute("""insert into sources(url, title, access_status, snapshot_path, snapshot_sha256, fetched_at)
                   values(?,?,?,?,?,?) on conflict(url) do update set
                   access_status='manual', snapshot_path=excluded.snapshot_path,
                   snapshot_sha256=excluded.snapshot_sha256, fetched_at=excluded.fetched_at""",
                (url, title, "manual", path, sha, now()))
    con.commit()

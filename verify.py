"""verify.py — verification 1: does the quote occur in the page text the script downloaded itself?

A simplified version of the stage 1 (v3b_extract.py) norm() and verify_quote() logic, for the whole page text instead of
chunks. It does not trust model output: the comparison is made against the snapshot the script saved.
"""
import re
import unicodedata

DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
QUOTES = dict.fromkeys(map(ord, "‘’‚‛′"), "'")
QUOTES.update(dict.fromkeys(map(ord, "“”„‟″"), '"'))


def norm(s):
    s = unicodedata.normalize("NFKC", s or "").translate(DASHES).translate(QUOTES)
    return " ".join(s.split()).casefold()


def verify_quote(quote, page_text):
    """exact: the quote occurs in the page without a break. segments: parts split by '…' occur in order.
    not_found: it does not occur (quarantine). Very short quotes (<25 characters) are unreliable and return not_found."""
    q = norm(quote)
    if len(q) < 25:
        return "not_found"
    t = norm(page_text)
    if q in t:
        return "exact"
    # whitespace difference only (e.g. "vitamin D 3" in HTML vs "vitamin D3"): if equal with all whitespace removed, no word changed
    if re.sub(r"\s+", "", q) in re.sub(r"\s+", "", t):
        return "exact"
    parts = [p.strip() for p in re.split(r"\.\.\.|…", q) if len(p.strip()) >= 15]
    if len(parts) >= 2:
        pos = 0
        for p in parts:
            i = t.find(p, pos)
            if i < 0:
                return "not_found"
            pos = i + len(p)
        return "segments"
    return "not_found"


def locate(quote, page_text):
    """Start position of the quote in the normalised page text (context for the judge). Handles whitespace differences and '…' parts."""
    nt, nq = norm(page_text), norm(quote)
    i = nt.find(nq)
    if i >= 0:
        return i
    m = re.search(r"\s*".join(re.escape(ch) for ch in nq.replace(" ", "")), nt)
    if m:
        return m.start()
    parts = [p.strip() for p in re.split(r"\.\.\.|…", nq) if len(p.strip()) >= 15]
    return max(nt.find(parts[0]), 0) if parts else 0

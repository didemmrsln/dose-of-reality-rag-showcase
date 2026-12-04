"""followup.py — multi-turn chat, IN CODE (no language model): turns a short follow-up into a new pair with the previous question's first item.

Rule: the previous (effective) question had exactly two ingredients; the new question is short (<= MAX_WORDS words) and has exactly ONE ingredient,
not in the previous pair, and nothing out of scope -> the previous question's FIRST ingredient + the new one. The reading is shown in the answer
(res["followup"]); the evidence logic (ask.answer) is untouched, it only receives a plain rewritten question.
Whenever unsure, the question goes through as it is (not a follow-up).
"""
import re

import ask

MAX_WORDS = 8
_EN_HINT = re.compile(r"\b(what|about|and|or|how|does|do|is|the|with|together|interact)\b", re.I)


def _lang(question, prev_question):
    lang = ask.detect_language(question)
    if lang == "en" and not _EN_HINT.search(question):
        return ask.detect_language(prev_question)   # ambiguous short question like "çinko?": the previous question's language
    return lang


def resolve(question, history):
    """history: previous EFFECTIVE questions (oldest first). -> (effective_question, info | None)"""
    q = question.strip()
    if not history or len(q.split()) > MAX_WORDS or re.search(ask.OTHER_MENTIONS, q.lower()):
        return q, None
    cur = ask.detect_ingredients(q)
    prev_q = history[-1]
    prev = ask.detect_ingredients(prev_q)
    if len(cur) != 1 or len(prev) != 2 or re.search(ask.OTHER_MENTIONS, prev_q.lower()):
        return q, None
    new = cur[0][0]
    if new in (prev[0][0], prev[1][0]):
        return q, None                                  # ambiguous: which one stays? not a follow-up
    keep = prev[0][0]
    lang = _lang(q, prev_q)
    eff = f"{keep} ve {new} etkileşir mi?" if lang == "tr" else f"Do {keep} and {new} interact?"
    return eff, {"original": q, "pair": f"{keep} × {new}", "kept": keep, "added": new, "carried_from": prev_q}


def answer_with_history(question, history, *args, **kw):
    eff, info = resolve(question, history or [])
    res = ask.answer(eff, *args, **kw)
    res["original_question"] = question.strip()
    res["followup"] = info
    return res

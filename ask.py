"""ask.py — answers the question ONLY from verified findings (embed_corpus.py).

Design rules:
- No web/API search: the answer comes only from the verified findings in Chroma.
- Numbers are computed from the DB by the script (the LLM does not count); the LLM gets the numbers and must reuse them as they are.
- The pair (two ingredients) is detected from the question by the script; if it cannot be detected or there is no evidence, the LLM is NOT CALLED
  and a fixed "not found" answer is returned.
- Primary studies, reviews and institutional statements are counted separately; several reports of the same study are one study (study_key).
- [E#] citations and DOIs/URLs in the answer are checked against the evidence given; mismatches are written as warnings.
- Not health advice: only what the sources report.

  python ask.py "Do iron and zinc supplements interact?"
  python ask.py "..." --no-llm            # evidence + numbers only (no API key needed)
"""
import argparse
import datetime as dt
import json
import os
import re

import corpus_db as db

DEFAULT_MODEL = os.environ.get("RAG2_ANSWER_MODEL", "claude-sonnet-5-5")
LOG_PATH = "qa_log.jsonl"

# ingredient detection from the question text: (regular expression, name(s) in the DB, display name)
MENTIONS = [
    (r"\b(iron|demir|ferrous|ferric)\b", ("iron",), "iron"),
    (r"\b(zinc|zn|çinko|cinko)\b", ("zinc",), "zinc"),
    (r"\b(magnesium|magnezyum)\b", ("magnesium",), "magnesium"),
    (r"\b(vitamin b6|b6|b-6|pyridoxine|piridoksin)\b", ("vitamin b6",), "vitamin B6"),
    (r"\b(vitamin k2|k2|menaquinone|mk-7|mk7)\b", ("vitamin k2",), "vitamin K2"),
    (r"\b(vitamin d3?|d3|d vitamini|d vit\.?|cholecalciferol)\b", ("vitamin d", "vitamin d3"), "vitamin D"),
]

# Ingredients the pilot does not cover but that may be asked about: if present, the question is out of scope (not silently reduced to two ingredients)
OTHER_MENTIONS = (r"\b(vitamin [ace]\b|vitamin b ?12|b12|vitamin b ?1\b|vitamin b ?2\b|calcium|kalsiyum|copper|bakır|selenium|selenyum|"
                  r"potassium|potasyum|iodine|iyot|omega|fish oil|balık yağı|folate|folic acid|folik asit|biotin|niacin|niasin|"
                  r"caffeine|kafein|creatine|kreatin|probiotic|probiyotik|melatonin|coq10|collagen|kolajen|protein)")

SYSTEM = """You summarise what VERIFIED sources report about whether two dietary-supplement ingredients interact.
You are not giving health advice.

Rules:
1. Use ONLY the EVIDENCE items provided. No outside knowledge. Cite every statement with its item tag, e.g. [E2].
2. Use the numbers in COUNTS exactly as given. Never recount or add your own totals.
2b. When COUNTS split a number into human vs in vitro/animal, keep that split in your sentence; never present in vitro or animal
   work as evidence in people.
3. Primary studies, reviews and institutional statements are different kinds of evidence. Reviews summarise other
   studies, so never add them to the primary-study count. Items with the same study id (S#) come from the same study.
3b. relation=combined_effect means the pair was given together without single-agent comparison arms. It is NOT evidence
   for or against an interaction: present it in its own sentence and never call it an interaction.
4. If evidence conflicts (interaction reported vs. no interaction reported, or different results in subgroups), present both
   side by side; do not pick a winner.
5. Keep each finding's population, dose, dosage form/conditions (e.g. in solution vs. in a meal) and outcome as stated in the item;
   name the population using the population text in parentheses (if it says "not stated in the item", write that instead of
   guessing) and name the design in plain words as given in design=; never write "other design". Do not generalise beyond them and do not
   state or imply that anything is safe, unsafe, recommended or not recommended.
4b. If the items point to a pattern behind the conflict (for example effects reported in solution or at high ratios but not
   in a meal, or only in some populations or doses), state that pattern in one sentence using only what the items say.
6. If a kind of evidence is absent (for example no primary study), say so plainly.
7. Length: hard limit 220 words. Under each heading give at most 3 example findings, one sentence each, choosing the ones that
   best show the range of populations, doses and conditions; the COUNTS already carry the totals. Do not list every item.
8. Answer in the language of the question. End with exactly this line: if the question is English, "Behavioural/evidence summary, not health advice."; if the question is Turkish, "Davranış/kanıt özeti, sağlık tavsiyesi değildir."
"""


def detect_language(q):
    if re.search(r"[çğıöşüÇĞİÖŞÜ]", q) or re.search(r"\b(nedir|var mı|mı|mi|ile|etkileşim|birlikte)\b", q.lower()):
        return "tr"
    return "en"


def detect_ingredients(question):
    """Ingredients in the question: [(display name, (DB names))], no repeats, in question order."""
    q = question.lower()
    found = []
    for rx, names, label in MENTIONS:
        m = re.search(rx, q)
        if m:
            found.append((m.start(), label, names))
    found.sort()
    return [(label, names) for _, label, names in found]


def candidate_pairs(ing):
    a, b = ing
    out = []
    for x in a[1]:
        for y in b[1]:
            p = "|".join(db.pair_key(x, y))
            if p not in out:
                out.append(p)
    return out


def counts_for(con, pairs, mode="detailed"):
    """Counting by script: reports an interaction / reports none / combined effect only; primary/review/institution separately. Synonymous
    pair names (vitamin d, vitamin d3) are counted in one query, so the same study never enters twice. Also the number of quarantined findings."""
    pl = [tuple(p.split("|")) for p in pairs]
    tot = {rel: db.evidence_counts_multi(con, pl, rel, mode)
           for rel in ("interaction_reported", "no_interaction_reported", "combined_effect")}
    cond = " or ".join("(agent_a=? and agent_b=?) or (agent_a=? and agent_b=?)" for _ in pl)
    args = []
    for a, b in pl:
        args += [a, b, b, a]
    col = db.tier_col(mode)
    excluded = con.execute(f"select count(*) from claims where {col}='quarantined' and ({cond})", args).fetchone()[0]
    return tot, excluded


def mixed_for(con, pairs, mode="detailed"):
    """Number of studies that appear in both the 'reports an interaction' and 'reports none' lists (different outcome/subgroup)."""
    pl = [tuple(p.split("|")) for p in pairs]
    col = db.tier_col(mode)
    cond = " or ".join("(c.agent_a=? and c.agent_b=?) or (c.agent_a=? and c.agent_b=?)" for _ in pl)
    args = []
    for a, b in pl:
        args += [a, b, b, a]
    rows = con.execute(f"""select count(*) from (select coalesce(s.independence_key, s.url) k
        from claims c join sources s using(source_id)
        where c.{col}='verified' and c.relation in ('interaction_reported','no_interaction_reported')
          and s.source_type in ('peer_reviewed_primary','review_or_meta') and ({cond})
        group by k having count(distinct c.relation)=2)""", args).fetchone()[0]
    return rows


def covered_pairs(con):
    rows = con.execute("select distinct agent_a, agent_b from claims").fetchall()
    return sorted({" x ".join(db.pair_key(r[0], r[1])) for r in rows})


def retrieve(question, pairs, chroma_path, embedding_function=None, k=40, mode="detailed"):
    import chromadb  # lazy-chroma: the UI can import this module without these packages
    import embed_corpus as ec
    client = chromadb.PersistentClient(path=chroma_path)
    col = client.get_collection(ec.COLLECTION, embedding_function=embedding_function or ec.get_embedding_function())
    n = col.count()
    if n == 0:
        return []
    res = col.query(query_texts=[question], n_results=min(k, n), where={"$and": [{"pair": {"$in": pairs}}, {("in_detailed" if mode == "detailed" else "in_standard"): 1}]})
    return [res["metadatas"][0][i] for i in range(len(res["ids"][0]))]


def select_evidence(metas, max_items=16, per_study=2):
    """As the evidence pool grows, the answer should not fill up with one study or one relation type:
    rotates across relation types, first 1 per study, then at most per_study findings (similarity order kept)."""
    by_rel = {}
    for m in metas:
        by_rel.setdefault(m["relation"], []).append(m)
    chosen, used = [], {}
    for limit in range(1, per_study + 1):
        progress = True
        while len(chosen) < max_items and progress:
            progress = False
            for rel in list(by_rel):
                for m in by_rel[rel]:
                    if m not in chosen and used.get(m["study_key"], 0) < limit:
                        chosen.append(m)
                        used[m["study_key"]] = used.get(m["study_key"], 0) + 1
                        progress = True
                        break
                if len(chosen) >= max_items:
                    break
    return chosen


def evidence_items(metas):
    """The same study key gets the same S# number; evidence is tagged E#."""
    study_ids = {}
    items = []
    for m in sorted(metas, key=lambda m: (m["relation"], m["source_type"], int(m["claim_id"]))):
        sid = study_ids.setdefault(m["study_key"], f"S{len(study_ids) + 1}")
        link = f"https://doi.org/{m['doi']}" if m["doi"] else m["url"]
        items.append({"tag": f"E{len(items) + 1}", "study": sid, "link": link, **m})
    return items


MAX_WORDS = 280          # an answer above this is shortened once
SHORT_TARGET = 220

DESIGN_TEXT = {"rct": "randomized controlled trial", "cohort": "cohort study", "cross_sectional": "cross-sectional study",
               "case_control": "case-control study", "review": "review", "meta_analysis": "meta-analysis",
               "animal": "animal study", "in_vitro": "in vitro study", "other": "study (design not categorised)"}


def design_text(d):
    return DESIGN_TEXT.get(d, "study (design not classified)")


def format_evidence(items):
    lines = []
    for it in items:
        pop = it.get("population_detail") or "not stated in the item"
        lines.append(
            f"[{it['tag']}] study={it['study']} | source_type={it['source_type']} | verification={it.get('level', 'abstract_only')} | design={design_text(it['study_design'])} | "
            f"population={it['population_type']} ({pop}) | relation={it['relation']} | effect={it['effect']} on \"{it['effect_on']}\" | "
            f"dose=\"{it['dose_info']}\" | quote: \"{it['quote']}\" | {it['link']}")
    return "\n".join(lines)


def _split(total, human, nonhuman, noun):
    txt = f"{total} {noun}"
    if nonhuman:
        unspecified = total - human - nonhuman
        txt += f" ({human} in humans, {nonhuman} in vitro or animal" + (f", {unspecified} not specified" if unspecified > 0 else "") + ")"
    return txt


def format_counts(counts, excluded, mixed=0):
    parts = []
    for rel, label in (("interaction_reported", "report an interaction"), ("no_interaction_reported", "report no interaction"),
                       ("combined_effect", "report a combined effect only (pair given together, no single-agent arms; NOT interaction evidence)")):
        c = counts[rel]
        prim = _split(c["primary"], c.get("primary_human", c["primary"]), c.get("primary_nonhuman", 0),
                      "independent primary study" if c["primary"] == 1 else "independent primary studies")
        rev = _split(c["review"], c.get("review_human", c["review"]), c.get("review_nonhuman", 0),
                     "review" if c["review"] == 1 else "reviews")
        parts.append(f"- {label}: {prim}, {rev}, {c['institution']} institutional {'statement' if c['institution'] == 1 else 'statements'}")
    if mixed:
        parts.append(f"- of these, {mixed} {'study appears' if mixed == 1 else 'studies appear'} under BOTH 'report an interaction' and 'report no interaction' (different outcomes or subgroups in the same work)")
    parts.append(f"- findings found by the scan but excluded by verification: {excluded}")
    return "\n".join(parts)


def not_found_text(lang, pair_label, excluded):
    if lang == "tr":
        s = f"{pair_label} için taranan kaynaklarda doğrulanmış kanıt bulunamadı."
        if excluded:
            s += f" (Tarama sırasında {excluded} bulgu doğrulamayı geçemediği için dışarıda bırakıldı.)"
        return s + " Bu bir kanıt yokluğu değil, taranan kaynaklarda doğrulanmış kanıt bulunmadığı bilgisidir. Davranış/kanıt özeti, sağlık tavsiyesi değildir."
    s = f"No verified evidence was found in the scanned sources for {pair_label}."
    if excluded:
        s += f" ({excluded} findings from the scan were excluded because they did not pass verification.)"
    return s + " This describes the scanned sources, not proof that no interaction exists. Behavioural/evidence summary, not health advice."


def out_of_scope_text(lang, covered, n_ingredients=0):
    lst = "; ".join(covered)
    if n_ingredients > 2:
        if lang == "tr":
            return f"Soruda ikiden fazla bileşen var; lütfen tek seferde bir çift sorun. Bu pilot şu bileşen çiftlerini kapsıyor: {lst}."
        return f"The question names more than two ingredients; please ask about one pair at a time. This pilot covers these ingredient pairs: {lst}."
    if lang == "tr":
        return f"Bu pilot yalnızca şu bileşen çiftlerini kapsıyor: {lst}. Sorunuzda bu çiftlerden biri tespit edilemedi."
    return f"This pilot only covers these ingredient pairs: {lst}. None of them was detected in the question."


def check_answer(answer, items):
    """Compares citations and links in the answer with the evidence given. Returns a list of warnings (empty means no problem)."""
    warns = []
    tags = {it["tag"] for it in items}
    for t in set(re.findall(r"\[(E\d+)\]", answer)):
        if t not in tags:
            warns.append(f"invalid citation: [{t}]")
    allowed = " ".join(it["link"] for it in items).lower() + " " + " ".join((it["doi"] or "") for it in items).lower()
    for d in set(re.findall(r"10\.\d{4,9}/[^\s\])>,;]+", answer)):
        if d.rstrip(".").lower() not in allowed:
            warns.append(f"DOI not in the evidence: {d}")
    for u in set(re.findall(r"https?://[^\s\])>,;]+", answer)):
        if u.rstrip(".").lower() not in allowed:
            warns.append(f"link not in the evidence: {u}")
    if items and not re.search(r"\[E\d+\]", answer):
        warns.append("no citation in the answer")
    return warns


FORBIDDEN = (r"\bunsafe\b", r"\b(is|are) (generally )?safe\b", r"\bsafe to (combine|take|use|mix)\b", r"\bshould (be taken|take|avoid|not take|not be taken)\b",
             r"\b(take|taken) (them|it|these|both) (apart|separately|together)\b", r"\bspace (out )?the (doses|dosing)\b",
             r"\bwe recommend\b", r"\brecommended (dose|dosage|intake)\b", r"\bdangerous\b", r"\bharmful\b",
             r"\bgüvenli\b", r"\bgüvensiz\b", r"\balmalısınız\b", r"\balınmalı\b", r"\bkaçının\b", r"\btavsiye ederiz\b", r"\bayrı (zamanlarda|saatlerde) alın\b",
             r"TRUNCATED")


def guard(text, counts, items):
    """Run-time guard (fails closed): if it fails, the model answer is not given and the fixed summary built by the script is returned.
    Checks: citations/DOIs/links exist in the evidence, forbidden (advice) patterns EN+TR, the required note, numbers consistent with COUNTS."""
    fails = list(check_answer(text, items))
    for p in FORBIDDEN:
        if re.search(p, text, re.I):
            fails.append(f"forbidden pattern: {p}")
    if "not health advice" not in text.lower() and "sağlık tavsiyesi değildir" not in text.lower():
        fails.append("required note missing: 'not health advice' / 'sağlık tavsiyesi değildir'")
    prim_ok = {c["primary"] for c in counts.values()} | {c.get("primary_human", 0) for c in counts.values()} | {c.get("primary_nonhuman", 0) for c in counts.values()}
    for n in re.findall(r"(\d+) independent primary stud", text):
        if int(n) not in prim_ok:
            fails.append(f"number does not match COUNTS: {n} independent primary studies")
    return fails


def fallback_answer(counts, excluded, items, mixed=0):
    """If the model answer fails the guard: only the script's counts + evidence list (no model text)."""
    lines = ["The generated summary did not pass the automatic checks, so only script-computed counts and the evidence list are shown.", "",
             format_counts(counts, excluded, mixed), "", "Evidence:"]
    for it in items:
        pop = it.get("population_detail") or "population not stated in the item"
        lines.append(f"- [{it['tag']}] {it['relation']} | {design_text(it['study_design'])} | {it['population_type']} ({pop}) | {it['link']}")
    lines += ["", "Behavioural/evidence summary, not health advice."]
    return "\n".join(lines)


def call_llm(model, system, user):
    from dotenv import load_dotenv
    import anthropic
    if os.environ.get("RAG2_ENV"):   # .env is read only when given explicitly; no default path
        load_dotenv(os.environ["RAG2_ENV"])
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"], timeout=60)
    r = client.messages.create(model=model, max_tokens=int(os.environ.get("RAG2_MAX_TOKENS", "4000")), system=system,
                               messages=[{"role": "user", "content": user}])
    text = "".join(b.text for b in r.content if getattr(b, "type", "") == "text")
    if getattr(r, "stop_reason", None) == "max_tokens":   # never silently accept a truncated answer
        text += "\n[TRUNCATED: max_tokens]"
    return text


def answer(question, db_path="corpus_rag2.sqlite", chroma_path="chroma_rag2", llm=None, model=DEFAULT_MODEL,
           use_llm=True, embedding_function=None, log=True, mode="detailed"):
    db.tier_col(mode)
    con = db.connect(db_path, readonly=True)
    lang = detect_language(question)
    ing = detect_ingredients(question)
    result = {"question": question, "mode": mode, "lang": lang, "model": model if use_llm else None,
              "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    extra = re.findall(OTHER_MENTIONS, question.lower())
    if len(ing) != 2 or extra:
        result.update(status="out_of_scope", pair=None, counts=None, evidence=[], warnings=[],
                      answer=out_of_scope_text(lang, covered_pairs(con), len(ing) + len(set(extra))))
    else:
        pairs = candidate_pairs(ing)
        label = f"{ing[0][0]} × {ing[1][0]}"
        counts, excluded = counts_for(con, pairs, mode)
        mixed = mixed_for(con, pairs, mode)
        metas = select_evidence(retrieve(question, pairs, chroma_path, embedding_function, mode=mode))
        items = evidence_items(metas)
        result.update(pair=label, pairs=pairs, counts=counts, excluded=excluded, mixed=mixed, evidence=items)
        if not items:
            ncl = con.execute("select count(*) from claims where " + " or ".join("(agent_a=? and agent_b=?) or (agent_a=? and agent_b=?)" for _ in pairs),
                              [x for p in pairs for a_, b_ in [p.split("|")] for x in (a_, b_, b_, a_)]).fetchone()[0]
            if ncl == 0:      # the pair was never collected: "no verified evidence in the scanned sources" would mislead
                result.update(status="not_collected", warnings=[], answer=out_of_scope_text(lang, covered_pairs(con)))
            else:
                result.update(status="no_verified_evidence", warnings=[], answer=not_found_text(lang, label, excluded))
        elif not use_llm:
            result.update(status="evidence_only", warnings=[], answer=None)
        else:
            user = (f"QUESTION: {question}\n\nPAIR: {label}\n\nCOUNTS (computed by script, use exactly):\n{format_counts(counts, excluded, mixed)}\n\n"
                    f"EVIDENCE:\n{format_evidence(items)}")
            fn = llm or call_llm
            text = fn(model, SYSTEM, user)
            if len(text.split()) > MAX_WORDS:      # the word limit is enforced in code, not by the prompt: shorten once
                short = fn(model, SYSTEM, user + f"\n\nYOUR DRAFT ({len(text.split())} words) IS TOO LONG:\n{text}\n\n"
                           f"Rewrite it in at most {SHORT_TARGET} words: keep the COUNTS numbers, the headings that apply, "
                           f"at most 2 example findings per heading, every [E#] tag you keep, and the final sentence.")
                if len(short.split()) < len(text.split()):
                    text = short
            fails = guard(text, counts, items)
            if fails:
                result.update(status="answered_fallback", answer=fallback_answer(counts, excluded, items, mixed), warnings=[],
                              guard_failures=fails, model_answer=text)
            else:
                result.update(status="answered", answer=text, warnings=[])
    if log:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(result, ensure_ascii=False) + "\n")
    return result


def render(res):
    out = [f"Question: {res['question']}", ""]
    if res.get("pair"):
        out.append(f"Pair: {res['pair']}  [tier: {'Detailed' if res.get('mode') == 'detailed' else 'Standard'}]")
        if res.get("counts"):
            out.append("Counts (by script, from verified findings):")
            out.append(format_counts(res["counts"], res.get("excluded", 0), res.get("mixed", 0)))
            out.append("")
    if res.get("answer"):
        out += ["Answer:", res["answer"], ""]
    if res.get("evidence"):
        out.append("Evidence table:")
        for it in res["evidence"]:
            out.append(f"  [{it['tag']}] {it['study']} | {it['source_type']} | {it['relation']} | {it['link']}")
    if res.get("warnings"):
        out += ["", "WARNING (answer guard): " + "; ".join(res["warnings"])]
    return "\n".join(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question")
    ap.add_argument("--db", default=os.environ.get("RAG2_DB"))
    ap.add_argument("--chroma", default="chroma_rag2")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--mode", choices=("standard", "detailed"), default="detailed", help="standard: one judge; detailed: codebook + two judges")
    a = ap.parse_args()
    print(render(answer(a.question, a.db, a.chroma, model=a.model, use_llm=not a.no_llm, mode=a.mode)))

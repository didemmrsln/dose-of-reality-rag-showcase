"""summary.py — short natural-language summary and detail sections; generated IN CODE from the COUNTS (no language model, so no invented numbers).

plain_summary(res)  -> 3-5 sentences of plain text (in the question's language: res["lang"] 'tr' | 'en')
balance(res)        -> primary-study counts for the evidence balance bar (interaction, no interaction, combined effect)
detail_sections(res)-> sections for 'See details', grouped by relation type
"""
REL_ORDER = ("interaction_reported", "no_interaction_reported", "combined_effect")


def _n(counts, rel, key):
    return int((counts.get(rel) or {}).get(key, 0) or 0)


def balance(res):
    c = res.get("counts") or {}
    return tuple(_n(c, r, "primary") for r in REL_ORDER)


def _study(n, lang):
    return ("çalışma" if lang == "tr" else ("study" if n == 1 else "studies"))


def plain_summary(res):
    lang = res.get("lang", "en")
    c = res.get("counts") or {}
    pair = res.get("pair") or ""
    ir, nr, ce = balance(res)
    irn = _n(c, "interaction_reported", "primary_nonhuman")
    s = []
    if lang == "tr":
        if ir and nr:
            s.append(f"{pair} için doğrulanmış çalışmalar arasında hem etkileşim bildirenler hem de bildirmeyenler var.")
        elif ir:
            s.append(f"{pair} için doğrulanmış çalışmalar yalnızca etkileşim bildiriyor; etkileşim olmadığını bildiren doğrulanmış çalışma yok.")
        elif nr:
            s.append(f"{pair} için doğrulanmış çalışmalar yalnızca etkileşim olmadığını bildiriyor; etkileşim bildiren doğrulanmış çalışma yok.")
        else:
            s.append(f"{pair} için etkileşim ya da etkileşim olmadığını bildiren doğrulanmış birincil çalışma yok.")
        if ir or nr:
            cmp_ = ", yani etkileşim bildirenler çoğunlukta" if ir > nr else (", yani etkileşim olmadığını bildirenler çoğunlukta" if nr > ir else ", yani ikisi yaklaşık eşit")
            if not (ir and nr):
                cmp_ = ""
            s.append(f"{ir} bağımsız birincil çalışma etkileşim, {nr} çalışma etkileşim olmadığını bildirmiş{cmp_}.")
        if ir and irn:
            s.append("Etkileşim bildirenlerin hepsi hücre ya da hayvan çalışması, insan verisi değil." if irn >= ir
                     else f"Etkileşim bildiren {ir} çalışmanın {irn} tanesi hücre ya da hayvan çalışması.")
        if ce:
            s.append(f"{ce} birincil çalışma ise ikisini tek tek karşılaştırma kolları olmadan birlikte vermiş; bu tasarım etkileşimi ne gösterir ne dışlar.")
        s.append("Bu sayılar koleksiyondaki doğrulanmış çalışmaları anlatır; etkileşimin varlığına ya da yokluğuna dair bir hüküm değildir.")
    else:
        if ir and nr:
            s.append(f"For {pair}, the verified studies include both ones that report an interaction and ones that report none.")
        elif ir:
            s.append(f"For {pair}, the verified studies only report an interaction; none report the absence of one.")
        elif nr:
            s.append(f"For {pair}, the verified studies only report no interaction; none report one.")
        else:
            s.append(f"For {pair}, no verified primary study reports an interaction or the absence of one.")
        if ir or nr:
            cmp_ = ", so reports of an interaction are more common here" if ir > nr else (", so reports of no interaction are more common here" if nr > ir else ", so the two are about equally common")
            if not (ir and nr):
                cmp_ = ""
            s.append(f"{ir} independent primary {_study(ir, lang)} reported an interaction and {nr} reported none{cmp_}.")
        if ir and irn:
            s.append("All of the interaction reports come from in vitro or animal work, not from people." if irn >= ir
                     else f"{irn} of the {ir} interaction reports come from in vitro or animal work.")
        if ce:
            s.append(f"{ce} more primary {_study(ce, lang)} gave the two together without single-agent comparison arms, which can show an interaction in neither direction.")
        s.append("These counts describe the verified studies in this collection, not a verdict on whether an interaction exists.")
    return " ".join(s)


def _human_split(c, rel, lang):
    p = _n(c, rel, "primary")
    nh = _n(c, rel, "primary_nonhuman")
    rv = _n(c, rel, "review")
    if lang == "tr":
        t = f"{p} birincil çalışma" + (f" ({p - nh} insan, {nh} hücre/hayvan)" if nh else "")
        return t + (f" · {rv} derleme" if rv else "")
    t = f"{p} primary {_study(p, lang)}" + (f" ({p - nh} in people, {nh} in vitro or animal)" if nh else "")
    return t + (f" · {rv} review{'s' if rv != 1 else ''}" if rv else "")


HEAD = {"en": {"interaction_reported": "Reports an interaction", "no_interaction_reported": "Reports no interaction",
               "combined_effect": "Given together only (not interaction evidence)"},
        "tr": {"interaction_reported": "Etkileşim bildiriyor", "no_interaction_reported": "Etkileşim olmadığını bildiriyor",
               "combined_effect": "Yalnızca birlikte verilmiş (etkileşim kanıtı değil)"}}


def is_review(it):
    return it.get("source_type") == "review_or_meta" or it.get("study_design") in ("review", "meta_analysis")


def review_items(res, design_fn=lambda d: d or ""):
    """Reviews/meta-analyses shown separately: context only, never counted as primary evidence.
    One review can appear under more than one relation (different outcomes); the line lists every relation it was labelled with."""
    lang = res.get("lang", "en")
    rows, idx = [], {}
    for it in (res.get("evidence") or []):
        if not is_review(it):
            continue
        k = it["study"]
        if k not in idx:
            idx[k] = {"study": k, "rels": [], "design": design_fn(it.get("study_design")), "link": it["link"]}
            rows.append(idx[k])
        r = it.get("relation")
        if r in HEAD[lang] and r not in idx[k]["rels"]:
            idx[k]["rels"].append(r)
    for r in rows:
        labels = " + ".join(HEAD[lang][x].lower() if lang == "en" else HEAD[lang][x] for x in sorted(r["rels"], key=REL_ORDER.index))
        r["line"] = r["design"] + (" · " + labels if labels else "")
    return rows


def detail_sections(res, design_fn=lambda d: d or ""):
    """[{rel, head, counts_line, items:[{study, line, link}]}] — only relation types that have evidence."""
    lang = res.get("lang", "en")
    c = res.get("counts") or {}
    out = []
    for rel in REL_ORDER:
        its = [it for it in (res.get("evidence") or []) if it.get("relation") == rel and not is_review(it)]
        if not _n(c, rel, "primary") and not _n(c, rel, "review") and not its:
            continue
        rows = []
        seen = set()
        for it in its:
            key = (it["study"], it.get("effect_on"), it.get("dose_info"))
            if key in seen:
                continue
            seen.add(key)
            pop = it.get("population_detail") or it.get("population_type") or ""
            bits = [x for x in (design_fn(it.get("study_design")), pop, (("doz/form: " if lang == "tr" else "dose/form: ") + it["dose_info"]) if it.get("dose_info") else "",
                                (("sonuç: " if lang == "tr" else "outcome: ") + it["effect_on"]) if it.get("effect_on") else "") if x]
            rows.append({"study": it["study"], "tag": it["tag"], "line": " · ".join(bits), "link": it["link"]})
        out.append({"rel": rel, "head": HEAD[lang][rel], "counts_line": _human_split(c, rel, lang), "items": rows})
    return out

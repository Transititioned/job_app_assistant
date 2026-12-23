"""Draft an application pack. Rules do the work; an AI provider, if chosen, only proposes wording that the guard then checks."""
from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel
from rapidfuzz import fuzz

from .answers import CORE, answer, classify, key_of
from .contracts import (AIUse, ApplicationPack, Assessment, CriterionResponse, EditOp, EvidenceItem, FieldAnswer, JobPosting, LetterParagraph, Profile,
                        ResumeVariant)
from .docx_edit import Para, bullet_groups, open_doc, paragraphs
from .guard import PAST, check_edit, check_prose
from .intake import screening_questions
from .library import section_of
from .llm import Provider, ask
from .text import has_term, named_terms, norm, same_company, sha, terms

RECRUITER = re.compile(r"\b(recruit\w*|talent|search|staffing|personnel|hays|randstad|hudson|michael page|robert half|peoplebank|talenza|paxus)\b", re.I)


def _plain(t: str) -> str:
    return re.sub(r"^\s*[•▪◦‣·]\s*", "", t).strip()


def groups_with_employer(data: bytes, evidence: list[EvidenceItem]) -> list[tuple[str | None, list[Para]]]:
    paras = paragraphs(open_doc(data))
    section, skip = None, set()
    for p in paras:
        section = section_of(p) or section
        if section in ("skip", "qualification", "skill"):
            skip.add(p.index)
    by = {norm(e.claim): e for e in evidence if e.kind == "achievement"}
    out = []
    for g in bullet_groups(paras):
        if g[0].index in skip:
            continue
        emps = [by[k].employer for k in (norm(_plain(p.text)) for p in g) if k in by and by[k].employer]
        out.append((max(set(emps), key=emps.count) if emps else None, g))
    return out


def relevance(text: str, a: Assessment, evidence_id: str | None = None) -> float:
    t, n = terms(text), norm(text)
    s = 0.0
    for r in a.requirements:
        want = terms(r.text)
        hits = len(want & t) + 2 * sum(has_term(x, n) for x in named_terms(r.text))
        if hits >= 2 or evidence_id in r.evidence_ids:
            s += (1.0 if r.kind == "mandatory" else 0.5) * (hits / max(3, len(want)) + (0.5 if evidence_id in r.evidence_ids else 0))
    return s


def _why(text: str, a: Assessment) -> str:
    best = max(a.requirements, key=lambda r: len(terms(r.text) & terms(text)), default=None)
    return best.text[:140] if best and terms(best.text) & terms(text) else ""


def rule_edits(data: bytes, a: Assessment, evidence: list[EvidenceItem], variant: ResumeVariant) -> list[EditOp]:
    """Move the most relevant bullets up, and offer confirmed achievements from your other résumés for the same employer."""
    ev = [e for e in evidence if e.status == "confirmed"]
    ids = {norm(e.claim): e.evidence_id for e in ev}
    out: list[EditOp] = []
    found = groups_with_employer(data, evidence)
    here = [norm(_plain(p.text)) for _, g in found for p in g]
    inserts = []
    for emp, g in found:
        if emp:
            for e in ev:
                if e.kind == "achievement" and same_company(e.employer, emp) and max((fuzz.token_set_ratio(norm(e.claim), h) for h in here), default=0) < 80:
                    s = relevance(e.claim, a, e.evidence_id)
                    if s >= 0.9:
                        inserts.append((s, e, g))
    seen = set()
    for _, e, g in sorted(inserts, key=lambda x: -x[0]):
        if e.evidence_id in seen or len(seen) == 3:
            continue
        seen.add(e.evidence_id)
        out.append(EditOp(edit_id=f"ed-{sha('ins' + e.evidence_id)[:8]}", op="insert", anchor=g[0].anchor, after=e.claim, evidence_ids=[e.evidence_id],
                          reason=f"In your other résumé, and it answers: {_why(e.claim, a)}"))
    moved = 0
    for _, g in found:
        if len(g) < 3 or moved == 3:
            continue
        sc = {p.anchor: relevance(p.text, a, ids.get(norm(_plain(p.text)))) for p in g}
        if len(sc) < len(g):
            continue
        # move a bullet only when it is clearly more relevant than the ones above it
        rank = sorted(g, key=lambda p: (-round(sc[p.anchor] * 2) if sc[p.anchor] >= 0.5 else 0, p.index))
        if [p.index for p in rank] == [p.index for p in g]:
            continue
        up = next(p for p, q in zip(rank, g) if p is not q)
        out.append(EditOp(edit_id=f"ed-{sha('ord' + g[0].anchor)[:8]}", op="reorder", anchor=g[0].anchor, order=[p.anchor for p in rank],
                          before="\n".join(_plain(p.text) for p in g), after="\n".join(_plain(p.text) for p in rank),
                          reason=f"Moves the most relevant points up. The ad asks for: {_why(up.text, a)}"))
        moved += 1
    return out


# ---- letter
def _as_i(claim: str) -> str | None:
    """"Led a rollout." becomes "led a rollout", ready to follow "I". Only for lines that start with a past-tense verb."""
    c = _plain(claim).rstrip(".")
    return c[0].lower() + c[1:] if re.match(rf"(?i:{PAST})\b", c) and len(c) < 260 else None


def rule_letter(p: JobPosting, a: Assessment, evidence: list[EvidenceItem]) -> list[LetterParagraph]:
    by = {e.evidence_id: e for e in evidence if e.status == "confirmed"}
    picks: list[EvidenceItem] = []
    for want in ("met", "partial"):
        for r in sorted(a.requirements, key=lambda r: r.kind != "mandatory"):
            e = next((by[i] for i in r.evidence_ids if r.match == want and i in by and by[i] not in picks and by[i].kind == "achievement" and _as_i(by[i].claim)), None)
            if e and len(picks) < 4:
                picks.append(e)
    recruiter = not p.employer and RECRUITER.search(p.advertiser)
    title = re.sub(r"\s+", " ", p.title)
    company = re.sub(r"(,? (Pty|Ltd|Limited|Inc)\.?)+$", "", p.company)
    where = "" if p.advertiser == "Unknown advertiser" else " with your client" if recruiter else f" at {company}"
    first = [f"I'm applying for the {title} role{where}."]
    lead = next((e for e in picks if e.role and e.employer and e.may_name_client and re.search(r"present|current|now", e.period or "", re.I)), None)
    if lead:
        first.append(f"I'm currently {lead.role} at {lead.employer}, and these examples are the closest match to what you've asked for.")
    out = [LetterParagraph(text=" ".join(first), evidence_ids=[lead.evidence_id] if lead else [])]
    groups: list[list[EvidenceItem]] = []
    for e in picks:
        g = next((g for g in groups if same_company(g[0].employer, e.employer)), None)
        g.append(e) if g else groups.append([e])
    for g in groups:
        e = g[0]
        opening = f"At {e.employer}, I " if e.employer and e.may_name_client else "In an earlier role, I "
        parts = [opening + _as_i(e.claim) + "."] + [("I also " if i == 0 else "I ") + _as_i(x.claim) + "." for i, x in enumerate(g[1:])]
        out.append(LetterParagraph(text=" ".join(parts), evidence_ids=[x.evidence_id for x in g]))
    out.append(LetterParagraph(text="I'd welcome the chance to talk through the role and how I'd approach it."))
    return out


def word_limit(ad: str) -> int | None:
    m = re.search(r"(?:no more than|maximum(?: of)?|up to|limit(?: of|ed to)?|max\.?)\s+(\d{2,4})\s+words|(\d{2,4})[ -]words?\s+(?:max|limit|per)", ad, re.I)
    return int(m[1] or m[2]) if m else None


def rule_criteria(p: JobPosting, a: Assessment, evidence: list[EvidenceItem]) -> list[CriterionResponse]:
    by = {e.evidence_id: e for e in evidence if e.status == "confirmed"}
    cap, out = word_limit(p.description), []
    for r in a.requirements:
        if not r.is_criterion:
            continue
        parts, used, last = [], [], None
        items = [by[i] for i in r.evidence_ids if i in by and by[i].kind == "achievement" and _as_i(by[i].claim)]
        if not items:                                     # only a skills line matched, so look for the closest example of it
            want = terms(r.text)
            near = [(len(want & terms(e.claim)) / max(1, len(want)), e) for e in by.values() if e.kind == "achievement" and _as_i(e.claim)]
            items = [e for s, e in sorted(near, key=lambda x: -x[0]) if s >= 0.25][:2]
        for e in items:
            c = _as_i(e.claim)
            if not c:
                continue
            same = last is not None and same_company(last.employer, e.employer)
            s = (("I also " if len(parts) == 1 else "I ") if same else f"As {e.role} at {e.employer}, I " if e.role and e.employer and e.may_name_client else "In an earlier role, I ") + c + "."
            if cap and len(" ".join([*parts, s]).split()) > cap:
                break
            parts.append(s)
            used.append(e.evidence_id)
            last = e
        out.append(CriterionResponse(criterion=r.text, text=" ".join(parts), evidence_ids=used, max_words=cap))
    return out


def questions_for(p: JobPosting) -> list[str]:
    """Questions the ad lists, then the ones nearly every form asks."""
    ad = screening_questions(p.description)
    topics = {classify(q)[0] for q in ad}
    return list({key_of(q): q for q in [*ad, *(q for q in CORE if classify(q)[0] not in topics)]}.values())


def rule_answers(p: JobPosting, bank, profile: Profile, today: date | None = None) -> list[FieldAnswer]:
    asked = {key_of(q) for q in screening_questions(p.description)}
    out = [answer(q, [], p.company, bank, profile, today) for q in questions_for(p)]
    return [a for a in out if key_of(a.question) in asked or a.state in ("ready", "suggested")]


# ---- optional AI wording
class _Edit(BaseModel):
    line: str
    new_text: str
    evidence_ids: list[str] = []
    reason: str = ""


class _Para(BaseModel):
    text: str
    evidence_ids: list[str] = []


class _Item(BaseModel):
    number: int
    text: str
    evidence_ids: list[str] = []


class _Draft(BaseModel):
    resume_edits: list[_Edit] = []
    letter: list[_Para] = []
    criteria: list[_Item] = []
    answers: list[_Item] = []


def ai_draft(llm: Provider, pack: ApplicationPack, p: JobPosting, a: Assessment, evidence: list[EvidenceItem], profile: Profile, data: bytes | None, resume_text: str,
             log: list[AIUse]) -> None:
    """Add AI wording to a pack that already works without it. Anything the guard blocks is sent back once, then dropped."""
    by = {e.evidence_id: e for e in evidence if e.status == "confirmed"}
    if not by:
        return
    claim_id = {norm(e.claim): i for i, e in by.items()}
    lines: dict[str, tuple[Para, str]] = {}
    if data:                                              # only lines you have confirmed can be reworded
        for q in paragraphs(open_doc(data)):
            t = _plain(q.text)
            if norm(t) in claim_id and not q.textbox and "\t" not in q.text and "\n" not in q.text:
                lines[f"L{q.index}"] = (q, t)
    todo = [(i, x) for i, x in enumerate(pack.answers) if x.state == "needs_answer" and not x.options and classify(x.question)[0] in (None, "why")]
    cap = word_limit(p.description)
    ask_for = ["resume_edits: at most 6 lines worth rewording so the ad's own words appear where the evidence supports them. Use the line labels. Keep each line about as long as it was."]
    if pack.include_letter:
        ask_for.append("letter: 3 to 4 short paragraphs, 180 to 280 words in all, no greeting or sign-off. Be specific to this ad.")
    if pack.criteria:
        ask_for.append(f"criteria: one response per numbered criterion, first person, situation then action then result{f', at most {cap} words each' if cap else ', 150 to 250 words each'}.")
    if todo:
        ask_for.append("answers: one answer per numbered question, 40 to 120 words, only where the evidence supports one.")
    body = "\n".join([f"<job_ad>\n{p.title} at {p.company}\n{p.description[:16000]}\n</job_ad>",
                      "<evidence>", *(f"{i}: {e.claim}" + (f" [{e.role or ''}{' at ' + e.employer if e.employer and e.may_name_client else ''}, {e.period or ''}]" if e.role else "")
                                      for i, e in by.items()), "</evidence>",
                      "<resume>", *(f"{k}: {t}" for k, (_, t) in lines.items()), "</resume>",
                      "<questions>", *(f"Criterion {i}: {c.criterion}" for i, c in enumerate(pack.criteria, 1)), *(f"Question {n}: {x.question}" for n, (_, x) in enumerate(todo, 1)),
                      "</questions>"])
    purpose = "Draft application wording. Return:\n- " + "\n- ".join(ask_for) + "\nCite evidence_ids for every claim."
    prompt = body
    for attempt in range(2):
        d = ask(llm, _Draft, purpose, prompt, log, list(by))
        problems: list[str] = []

        def ok(where: str, findings) -> bool:
            bad = [f.message for f in findings if f.severity == "block"]
            problems.extend(f"{where}: {m}" for m in bad)
            return not bad
        edits, letter_ok, letter = [], bool(d.letter), []
        for e in d.resume_edits[:6]:
            if e.line not in lines:
                continue
            q, old = lines[e.line]
            new = _plain(e.new_text)
            ids = [i for i in dict.fromkeys([claim_id[norm(old)], *e.evidence_ids]) if i in by]
            if norm(new) == norm(old) or "\n" in new:
                continue
            if ok(e.line, check_edit(old, new, [by[i] for i in ids], e.line, True)):
                lead = q.text[: q.text.find(old)] if old in q.text else ""
                edits.append(EditOp(edit_id=f"ed-{sha('ai' + q.anchor)[:8]}", op="replace_text", anchor=q.anchor, before=q.text, after=lead + new, evidence_ids=ids, reason=e.reason[:200]))
        for x in d.letter:
            ids = [i for i in x.evidence_ids if i in by]
            letter_ok &= ok("letter", check_prose(x.text, [by[i] for i in ids], "letter", p, evidence, profile, resume_text))
            letter.append(LetterParagraph(text=x.text.strip(), evidence_ids=ids))
        crit = {}
        for x in d.criteria:
            if 1 <= x.number <= len(pack.criteria):
                ids = [i for i in x.evidence_ids if i in by]
                long = cap and len(x.text.split()) > cap
                if long:
                    problems.append(f"criterion {x.number}: over {cap} words")
                if ok(f"criterion {x.number}", check_prose(x.text, [by[i] for i in ids], "", p, evidence, profile, resume_text)) and ids and not long:
                    crit[x.number - 1] = CriterionResponse(criterion=pack.criteria[x.number - 1].criterion, text=x.text.strip(), evidence_ids=ids, max_words=cap)
        ans = {}
        for x in d.answers:
            if 1 <= x.number <= len(todo) and x.text.strip():
                if ok(f"question {x.number}", check_prose(x.text, [by[i] for i in x.evidence_ids if i in by], "", p, evidence, profile, resume_text)):
                    ans[todo[x.number - 1][0]] = x.text.strip()
        if not problems or attempt:
            break
        prompt = body + "\n\nA fact check rejected parts of your last draft:\n- " + "\n- ".join(problems[:20]) + "\nReturn the whole draft again with these fixed. Cut a claim rather than guess."
    pack.edits += edits
    if pack.include_letter and letter_ok:
        pack.letter = letter
    for i, c in crit.items():
        pack.criteria[i] = c
    for i, t in ans.items():
        pack.answers[i].value, pack.answers[i].source, pack.answers[i].state, pack.answers[i].note = t, "generated", "suggested", "AI draft from your evidence"


def draft(app_id: str, p: JobPosting, a: Assessment, evidence: list[EvidenceItem], bank, profile: Profile, variant: ResumeVariant | None, data: bytes | None,
          resume_text: str, include_letter: bool = True, llm: Provider | None = None) -> ApplicationPack:
    pack = ApplicationPack(application_id=app_id, posting_id=p.posting_id, variant_id=variant.variant_id if variant else None, include_letter=include_letter)
    if variant and data:
        pack.edits = rule_edits(data, a, evidence, variant)
    pack.letter = rule_letter(p, a, evidence) if include_letter else []
    pack.criteria = rule_criteria(p, a, evidence)
    pack.answers = rule_answers(p, bank, profile)
    if llm:
        ai_draft(llm, pack, p, a, evidence, profile, data, resume_text, pack.ai_use)
    return pack

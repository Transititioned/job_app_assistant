"""Truth guard. Blocks claims your confirmed evidence does not support. Rules adapted from OpenApply's truth.ts (MIT)."""
from __future__ import annotations

import re

from .contracts import ApplicationPack, Assessment, EvidenceItem, Finding, JobPosting, Profile
from .text import LIMITERS, figures, has_term, named_terms, norm, terms

CLICHES = ["thrilled", "passionate about", "leverage", "leveraging", "delve", "testament to", "fast-paced environment", "synergy", "proven track record",
           "results-driven", "ever-evolving", "hit the ground running", "tapestry", "seamless", "valuable asset", "thought leader", "honed", "think outside the box",
           "deep dive", "drive impact", "i am confident that", "excited to apply", "unique blend", "perfect fit"]
DEGREES = ["bachelor", "master of", "masters", "mba", "phd", "doctorate", "diploma", "degree", "chartered", "certified"]
LEAD = re.compile(r"\b(led|managed|directed|headed|owned|oversaw|ran)\b", re.I)
PAST = r"(?:\w+ed|led|built|ran|won|wrote|drove|took|made|grew|cut|set|held|gave|brought|taught|oversaw|kept)"
CLAIM = re.compile(rf"\bI(?:'ve| have|'d| had)?\s+(?:\w+ly\s+|also\s+|then\s+)?{PAST}\b|\bmy (?:experience|background|work|time)\b|\bI (?:hold|bring|have|manage|lead|run)\b", re.I)
FIRST = re.compile(r"\b(I|I'm|I've|I'd|my|me)\b")


def _sentences(t: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", t) if s.strip()]


def check_edit(before: str, after: str, cited: list[EvidenceItem], where: str, needs_source: bool) -> list[Finding]:
    out = []
    source = " ".join([before, *(f"{e.claim} {e.role or ''} {e.employer or ''}" for e in cited)])
    n = norm(source)
    if not after.strip():
        return [Finding(severity="block", where=where, message="The new text is empty.")]
    known = set(figures(source))
    out += [Finding(severity="block", where=where, message=f'"{v}" is not in the evidence for this line.') for k, v in figures(after).items() if k not in known]
    out += [Finding(severity="block", where=where, message=f'"{x}" is not in the evidence for this line.') for x in sorted(named_terms(after)) if not has_term(x, n)]
    out += [Finding(severity="block", where=where, message=f'"{d}" is not in the evidence for this line.') for d in DEGREES if d in norm(after) and d not in n]
    out += [Finding(severity="block", where=where, message=f'The change drops "{w}", which limits the claim.') for w in LIMITERS if has_term(norm(w), norm(before)) and not has_term(norm(w), norm(after))]
    if needs_source and not cited:
        out.append(Finding(severity="block", where=where, message="This new claim has no confirmed evidence behind it."))
    if LEAD.search(after) and not LEAD.search(source):
        out.append(Finding(severity="warn", where=where, message="This now says you led or managed the work. Check that it is right."))
    new = terms(after) - terms(source)
    if len(new) >= 5:
        out.append(Finding(severity="warn", where=where, message="Much of this wording is new. Read it closely."))
    return out


def check_prose(text: str, cited: list[EvidenceItem], where: str, posting: JobPosting, evidence: list[EvidenceItem], profile: Profile, resume_text: str = "", human: bool = False) -> list[Finding]:
    """Letters, criteria and written answers."""
    out = []
    ev = [e for e in evidence if e.status == "confirmed"]
    mine = " ".join([resume_text, *(f"{e.claim} {e.role or ''} {e.employer or ''}" for e in ev), *map(str, profile.model_dump().values())])
    mine_n, mine_f = norm(mine), set(figures(mine))
    job = f"{posting.title} {posting.company} {posting.advertiser} {posting.location or ''}"
    ad_n, ad_f = norm(f"{job} {posting.description}"), set(figures(f"{job} {posting.description}"))

    def add(sev, msg):
        f = Finding(severity=sev, where=where, message=msg)
        if f not in out:
            out.append(f)
    for s in _sentences(text):
        first, claim = bool(FIRST.search(s)), bool(CLAIM.search(s))
        for k, v in figures(s).items():
            if k not in mine_f and (k not in ad_f or claim):
                add("block", f'"{v}" is not in your confirmed evidence.')
        for x in named_terms(s):
            if has_term(x, mine_n) or has_term(x, norm(job)):
                continue
            if not has_term(x, ad_n):
                add("block", f'"{x}" is not in your evidence or the ad.')
            elif claim:
                add("block", f'"{x}" comes from the ad, not your evidence, and this sentence claims it.')
            elif first:
                add("warn", f'"{x}" comes from the ad, not your evidence. Check the sentence does not claim it.')
        for d in DEGREES:
            if first and has_term(d, norm(s)) and not has_term(d, mine_n):
                add("block", f'"{d}" is not in your confirmed evidence.')
        if re.search(rf"\bI(?:'ve| have)?\s+(?:\w+ly\s+)?{PAST}\b", s) and not cited:
            add("warn" if human else "block", "No confirmed evidence was found for: " + s.strip()[:90])
    roles = {norm(e.role) for e in ev if e.role}
    for e in ev:
        r = norm(e.role or "")
        lim = next((w for w in LIMITERS if r.startswith(norm(w) + " ")), None)
        if lim:
            bare = r.removeprefix(norm(lim) + " ")
            if bare not in roles and has_term(bare, norm(text)) and not has_term(r, norm(text)) and not has_term(bare, norm(posting.title)):
                add("block", f'Your title was "{e.role}". The text drops "{lim}".')
        if not e.may_name_client and e.employer and has_term(norm(e.employer), norm(text)) and norm(e.employer) != norm(posting.company):
            add("block", f"{e.employer} is marked confidential. Describe the work without the name.")
    if re.search(r"\[[^\]]{2,60}\]|\bTODO\b|\bXX+\b|lorem ipsum", text, re.I):
        add("block", "A placeholder is still in the text.")
    for c in CLICHES:
        if has_term(norm(c), norm(text)):
            add("warn", f'"{c}" reads as boilerplate.')
    if "—" in text:
        add("warn", "Contains an em dash, which many readers take as a sign of AI writing.")
    return out


def check_pack(pack: ApplicationPack, posting: JobPosting, assessment: Assessment | None, evidence: list[EvidenceItem], profile: Profile, resume_text: str,
               ai_restricted: bool = False) -> list[Finding]:
    by = {e.evidence_id: e for e in evidence if e.status == "confirmed"}

    def cite(ids):
        return [by[i] for i in ids if i in by]
    out: list[Finding] = []
    for i, e in enumerate(pack.edits, 1):
        if e.decision != "rejected" and e.op in ("replace_text", "insert"):
            out += check_edit(e.before or "", e.after or "", cite(e.evidence_ids), f"Résumé change {i}", e.op == "insert" or e.decision != "edited")
            for x in cite(e.evidence_ids):
                if not x.may_name_client and x.employer and has_term(norm(x.employer), norm(e.after or "")) and not has_term(norm(x.employer), norm(e.before or "")):
                    out.append(Finding(severity="block", where=f"Résumé change {i}", message=f"{x.employer} is marked confidential."))
    if pack.include_letter:
        if not any(p.text.strip() for p in pack.letter):
            out.append(Finding(severity="block", where="Cover letter", message="The letter is empty. Write one, or turn the letter off."))
        for p in pack.letter:
            out += [f for f in check_prose(p.text, cite(p.evidence_ids), "Cover letter", posting, evidence, profile, resume_text, p.human) if f not in out]
        if not any(p.evidence_ids for p in pack.letter):
            out.append(Finding(severity="warn", where="Cover letter", message="The letter has no example from your work. Add one, or leave the letter out."))
        n = sum(len(p.text.split()) for p in pack.letter)
        if n > 400:
            out.append(Finding(severity="warn", where="Cover letter", message=f"The letter is {n} words. Under 400 is easier to read."))
    for i, c in enumerate(pack.criteria, 1):
        where = f"Criterion {i}"
        if not c.text.strip():
            out.append(Finding(severity="block", where=where, message="No response yet. None of your confirmed evidence fits it."))
        out += check_prose(c.text, cite(c.evidence_ids), where, posting, evidence, profile, resume_text, c.human)
        n = len(c.text.split())
        if c.max_words and n > c.max_words:
            out.append(Finding(severity="block", where=where, message=f"{n} words. The ad allows {c.max_words}."))
    for a in pack.answers:
        where = f"Question: {a.question[:70]}"
        if a.state == "needs_answer" or a.state == "ready" and not (a.value or "").strip():
            out.append(Finding(severity="block", where=where, message="Needs an answer."))
        elif a.state == "suggested":
            out.append(Finding(severity="block", where=where, message="Check the suggested answer, then accept or change it."))
        elif a.source == "generated":
            out += check_prose(a.value or "", list(by.values()), where, posting, evidence, profile, resume_text)
        if a.limit and a.value and len(a.value) > a.limit:
            out.append(Finding(severity="block", where=where, message=f"{len(a.value)} characters. The form allows {a.limit}."))
        if a.options and a.state == "ready" and a.value and norm(a.value) not in {norm(o) for o in a.options}:
            out.append(Finding(severity="block", where=where, message="The answer is not one of the form's options."))
    if ai_restricted and pack.ai_use:
        out.append(Finding(severity="block", where="AI use", message="The ad restricts AI use and this pack used AI. Prepare it again with AI off, or check the rule and write your own text."))
    return out

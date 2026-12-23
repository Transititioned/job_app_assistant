"""Match an ad to confirmed evidence, requirement by requirement, and rank the résumés."""
from __future__ import annotations

import re
from datetime import date

from pydantic import BaseModel

from .contracts import AIUse, Assessment, EvidenceItem, JobPosting, Requirement, ResumeRank, ResumeVariant
from .llm import Provider, ask
from .text import has_term, named_terms, norm, terms, whole_word

HEAD_REQ = re.compile(r"(about you|requirements?|what (you|we)|you('ll| will)? (bring|have|need)|who you are|skills|experience|qualifications|criteria|essential|desirable|"
                      r"must have|nice to have|ideal candidate|to be successful|capabilit)", re.I)
HEAD_OTHER = re.compile(r"(about (us|the (role|company|team|opportunity))|benefits|what we offer|why (join|work|us)|culture|perks|how to apply|the role|"
                        r"(key )?(responsibilities|accountabilities|duties)|what you('ll| will) (do|be doing)|our (values|offer)|your application will|employer questions|report this|next steps|apply now|location|salary)", re.I)
HEAD_WORDS = set("""key essential desirable selection core our your the mandatory minimum skills skill experience requirements requirement qualifications qualification criteria
capabilities competencies attributes about you who are what youll will bring have need we were looking for to be successful must nice haves ideal candidate and in this role knowledge
education of with person expertise preferred technical personal professional highly regarded youre ready applicant position""".split())
DESIRABLE = re.compile(r"\b(desirable|nice to have|preferred|advantageous|highly regarded|a plus|bonus|an advantage|ideally)\b", re.I)
CUE = re.compile(r"\b(experience|demonstrated|proven|ability to|knowledge of|understanding of|qualification|certifi\w+|degree|skills?|background in|familiarity|track record|expertise)\b", re.I)
CHECKS = [(r"citizen(ship)?\b", "Asks about citizenship"), (r"\b(NV1|NV2|baseline|security) clearance|clearance", "Asks about a security clearance"),
          (r"(full |valid |unrestricted )?(working|work) rights|right to work", "Asks about work rights"), (r"police check|criminal history", "Needs a police check"),
          (r"working with children|WWCC|blue card", "Needs a Working with Children Check"), (r"driver'?s? licen[cs]e", "Asks for a driver licence"),
          (r"\b(no sponsorship|sponsorship is not)", "Does not offer sponsorship"), (r"(do not|don't|must not|not to) use (generative )?(AI|artificial intelligence|ChatGPT)|without the use of (AI|artificial)",
           "The ad restricts AI use. Read its rule before you use AI wording")]
ANY_OF = re.compile(r"\b(such as|or|e\.?g\.?|for example|similar|like)\b|/", re.I)


def extract_requirements(ad: str) -> list[Requirement]:
    out, seen, inside, kind, crit, listed = [], set(), False, "mandatory", False, False
    lines = [x.strip() for x in ad.split("\n") if x.strip()]
    for i, line in enumerate(lines):
        bullet = bool(re.match(r"^[•*\-–▪◦‣·]|^\d{1,2}[.)]\s", line))
        t = re.sub(r"^(?:[•*\-–▪◦‣·]\s*|\d{1,2}[.)]\s+)+", "", line).strip()
        heading = not bullet and len(t) < 90 and not t.endswith(".") and (t.endswith(":") or i + 1 < len(lines) and (
            not set(norm(t).split()) - HEAD_WORDS or len(t.split()) <= 7 and bool(HEAD_OTHER.match(t))))
        if heading and (HEAD_REQ.search(t) or HEAD_OTHER.search(t)) and not re.match(r"(?i)\d|\$", t):
            other = HEAD_OTHER.search(t) and not re.search(r"criteria|requirements|about you|you('ll| will)? (bring|need|have)", t, re.I)
            inside, crit = not other, bool(re.search(r"criteria", t, re.I))
            kind, listed = "desirable" if DESIRABLE.search(t) else "mandatory", False
            continue
        if not (12 <= len(t) <= 420) or t.endswith("?") or t in seen:
            continue
        if inside and listed and not bullet:                # a paragraph after the list is about how to apply
            inside = crit = False
        listed = listed or inside and bullet
        if inside and (bullet or crit or CUE.search(t) or len(t) < 160 and not t.endswith(".")) or not inside and not bullet and CUE.search(t) and re.search(r"\byou\b|\bcandidate\b", t, re.I) and len(t) < 260:
            seen.add(t)
            out.append(Requirement(text=t, kind="desirable" if kind == "desirable" or DESIRABLE.search(t) else "mandatory", is_criterion=crit))
    return out[:24]


def match_one(r: Requirement, evidence: list[EvidenceItem], cache: dict) -> None:
    """Named things must appear in the evidence. Related experience is not proof of a named requirement."""
    want, names = terms(r.text), named_terms(r.text)
    scored = []
    for e in evidence:
        t, n = cache[e.evidence_id]
        hit = want & t
        named = {x for x in names if has_term(x, n)}
        s = len(hit) + 2 * len(named)
        if s and (len(hit) >= 2 or named or len(want) <= 2):
            scored.append((s + (0.5 if e.kind == "achievement" else 0), e, hit, named))
    scored.sort(key=lambda x: -x[0])
    top = scored[:3]
    if not top:
        r.match, r.evidence_ids = "gap", []
        return
    named = set().union(*(x[3] for x in top))
    hit = set().union(*(x[2] for x in top))
    names_ok = not names or names <= named or bool(named) and bool(ANY_OF.search(r.text))
    cover = len(hit) / max(1, len(want))
    best = max(len(x[2]) for x in top) / max(1, len(want))        # scraps from several lines do not add up to proof
    r.evidence_ids = [x[1].evidence_id for x in top]
    r.match = "met" if names_ok and (best >= 0.5 or cover >= 0.6 and best >= 0.34 or names and cover >= 0.3) else "partial" if cover >= 0.25 or named else "gap"
    if not names_ok:
        r.note = "Your evidence does not mention " + ", ".join(sorted(names - named)[:4])
    if r.match == "gap":
        r.evidence_ids = []
    if re.search(r"\d+\+?\s*(or more )?years", r.text) and r.match == "met":
        r.note = "Check the number of years yourself"


def rank_resumes(p: JobPosting, reqs: list[Requirement], resumes: list[ResumeVariant], evidence: list[EvidenceItem]) -> list[ResumeRank]:
    """Keyword rules adapted from OpenApply's pickResume (MIT): whole words, and a title match counts most."""
    by = {e.evidence_id: e for e in evidence}
    out = []
    for v in resumes:
        text = norm(" ".join(by[i].claim for i in v.evidence_ids if i in by))
        vt = terms(text)
        why, score = [], 0.0
        in_title = [k for k in v.use_for if whole_word(k, p.title)]
        in_ad = [k for k in v.use_for if k not in in_title and whole_word(k, p.description)]
        if in_title:
            score += 32 + 4 * min(2, len(in_title) - 1)
            why.append(f"use for: {', '.join(in_title)} (in the title)")
        if in_ad:
            score += 8 + 2 * min(3, len(in_ad))
            why.append(f"use for: {', '.join(in_ad[:4])} (in the ad)")
        weights = [(2 if r.kind == "mandatory" else 1, len(terms(r.text) & vt) / max(1, len(terms(r.text))),
                    all(has_term(n, text) for n in named_terms(r.text))) for r in reqs]
        if weights:
            c = sum(w * s * (1 if ok else 0.5) for w, s, ok in weights) / sum(w for w, _, _ in weights)
            score += 50 * c
            why.append(f"covers {sum(1 for _, s, ok in weights if s >= 0.5 and ok)} of {len(weights)} requirements")
        score += 10 * len(terms(p.title) & vt) / max(1, len(terms(p.title)))
        out.append(ResumeRank(variant_id=v.variant_id, score=round(min(100, score)), reasons=why))
    return sorted(out, key=lambda r: -r.score)


class _AIReq(BaseModel):
    text: str
    kind: str = "mandatory"
    is_criterion: bool = False
    evidence_ids: list[str] = []
    match: str = "gap"
    note: str = ""


class _AIAssess(BaseModel):
    requirements: list[_AIReq]


def assess(p: JobPosting, evidence: list[EvidenceItem], resumes: list[ResumeVariant], llm: Provider | None = None, log: list[AIUse] | None = None,
           today: date | None = None) -> Assessment:
    ev = [e for e in evidence if e.status == "confirmed"]
    cache = {e.evidence_id: (terms(f"{e.claim} {e.role or ''}"), norm(f"{e.claim} {e.role or ''} {e.employer or ''}")) for e in ev}
    reqs: list[Requirement] = []
    if llm and ev:
        listing = "\n".join(f"{e.evidence_id}: {e.claim}" for e in ev)
        r = ask(llm, _AIAssess, "List what the job ad asks of the candidate and match each item to evidence. Copy each requirement word for word from the ad. "
                "match is met, partial or gap. Cite the evidence IDs that prove it. is_criterion is true only for items under a selection criteria heading.",
                f"<job_ad>\n{p.description[:16000]}\n</job_ad>\n<evidence>\n{listing}\n</evidence>", log if log is not None else [], [e.evidence_id for e in ev])
        ad = norm(p.description)
        for x in r.requirements[:24]:
            if norm(x.text) not in ad:                    # never accept a requirement the ad does not contain
                continue
            q = Requirement(text=x.text.strip(), kind="desirable" if x.kind == "desirable" else "mandatory", is_criterion=x.is_criterion,
                            evidence_ids=[i for i in x.evidence_ids if i in cache][:3], match=x.match if x.match in ("met", "partial", "gap") else "gap", note=x.note[:200])
            text = " ".join(cache[i][1] for i in q.evidence_ids)
            names = named_terms(q.text)
            missing = {n for n in names if not has_term(n, text)}
            if q.match == "met" and (not q.evidence_ids or missing and not (missing != names and ANY_OF.search(q.text))):
                q.match = "partial" if q.evidence_ids else "gap"
                q.note = q.note or "Your evidence does not mention " + ", ".join(sorted(missing)[:4])
            reqs.append(q)
    if not reqs:
        reqs = extract_requirements(p.description)
        for q in reqs:
            match_one(q, ev, cache)
    checks = [msg for rx, msg in CHECKS if re.search(rx, p.description, re.I)]
    if p.closes_on:
        days = (p.closes_on - (today or date.today())).days
        checks.insert(0, "Applications have closed" if days < 0 else f"Closes {p.closes_on:%d/%m/%Y}" + (f", in {days} days" if days <= 7 else ""))
    w = {"met": 1.0, "partial": 0.5, "gap": 0.0, "unknown": 0.25}
    tot = sum(2 if r.kind == "mandatory" else 1 for r in reqs)
    fit = round(100 * sum((2 if r.kind == "mandatory" else 1) * w[r.match] for r in reqs) / tot) if tot else 0
    closed = bool(p.closes_on and p.closes_on < (today or date.today()))
    return Assessment(posting_id=p.posting_id, requirements=reqs, checks=checks, fit=fit, resume_ranking=rank_resumes(p, reqs, resumes, evidence),
                      recommendation="skip" if closed or tot and fit < 35 else "apply" if fit >= 65 else "consider")

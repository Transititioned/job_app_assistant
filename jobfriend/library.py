"""Résumés and evidence. Claims are quoted from your own documents; only you can confirm one."""
from __future__ import annotations

import re
from collections import defaultdict

from rapidfuzz import fuzz

from .contracts import EvidenceItem, ResumeVariant, SourceQuote
from .docx_edit import Para, open_doc, paragraphs
from .store import Store, UserError
from .text import TITLE_WORDS, figures, norm, same_company, sha, slug, terms, words

_M = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
PERIOD = re.compile(rf"\(?((?:{_M}\s+|\d{{1,2}}/)?(?:19|20)\d{{2}})\s*(?:-|–|—|to)\s*((?:{_M}\s+|\d{{1,2}}/)?(?:19|20)\d{{2}}|present|current|now)\)?", re.I)
SECTIONS = [("experience", r"(professional |career |work |relevant |employment )?(experience|history|employment)( history| summary)?|career history|earlier (career|roles)"),
            ("summary", r"(professional |career |executive )?(summary|profile|overview|statement)|about me|objective"),
            ("achievements", r"(key |career |selected )?(achievements|highlights|accomplishments)|selected projects|projects"),
            ("skill", r"(key |core |technical |professional )?(skills|competencies|capabilities|expertise|strengths)( and .*)?|tools( and .*)?"),
            ("qualification", r"(education|qualifications|certifications?|training|professional development|credentials)( (and|&) .*)?"),
            ("skip", r"referees?|references?|interests|hobbies|personal details|contact( details)?")]


def section_of(p: Para) -> str | None:
    t = re.sub(r"[:\s]+$", "", p.text.strip())
    if not t or len(t) > 48 or p.bullet or PERIOD.search(t):
        return None
    if not ("heading" in p.style.lower() or "title" in p.style.lower() or p.bold or t.isupper() or len(t.split()) <= 3):
        return None
    return next((k for k, rx in SECTIONS if re.fullmatch(rx, norm(t))), None)


def _split_role(line: str) -> tuple[str | None, str | None]:
    line = re.sub(r"\((contract|permanent|temporary|casual|full[ -]time|part[ -]time|fixed[ -]term)\)", " ", line, flags=re.I)
    parts = [x.strip(" ,|–—-()\t") for x in re.split(r"\s*[|\t•]\s*|\s+[–—-]\s+|,\s+|\s+at\s+|\s+@\s+", PERIOD.sub(" ", line))]
    parts = [x for x in parts if x and not re.fullmatch(r"(NSW|VIC|QLD|WA|SA|TAS|ACT|NT|Sydney|Melbourne|Brisbane|Perth|Adelaide|Canberra|Australia|Remote)", x, re.I)]
    role = next((x for x in parts if set(words(x)) & TITLE_WORDS), None)
    return next((x for x in parts if x != role), None), role


def parse(data: bytes) -> tuple[list[dict], list[str], str]:
    """Claims in a résumé, with the section, employer, role and period each one sits under."""
    return parse_paras(paragraphs(open_doc(data)))


def parse_paras(paras: list[Para]) -> tuple[list[dict], list[str], str]:
    full = "\n".join(p.text for p in paras)               # taken first: reading a job's heading blanks it below
    out, warn, section, job = [], [], "summary", (None, None, None)
    if any(p.textbox and p.text.strip() for p in paras):
        warn.append("Some text sits in text boxes. It is read, but not edited.")
    prev = before = None
    for i, p in enumerate(paras):
        t = re.sub(r"^\s*[•▪◦‣·]\s*", "", p.text).strip()
        if not t:
            continue
        s = section_of(p)
        if s:
            section, job, prev, before = s, (None, None, None), None, None
            continue
        if section == "skip" or (len(t) < 200 and re.search(r"[\w.+-]+@[\w-]+\.\w|linkedin\.com/|\b0\d(\s?\d){8}\b|\+61", t)):
            continue
        m = PERIOD.search(t)
        if m and not p.bullet and len(t) < 170 and section not in ("qualification", "skill"):
            emp, role = _split_role(t)
            nxt = next((q for q in paras[i + 1:i + 3] if q.text.strip()), None)
            for q in (prev, before, nxt):                          # employer and title are often on neighbouring lines
                if (emp and role) or q is None or q.bullet or len(q.text) > 110 or PERIOD.search(q.text) or section_of(q) or q.text.strip().endswith("."):
                    continue
                e2, r2 = _split_role(q.text)
                emp, role = emp or e2, role or r2
                q.text = "" if q is nxt else q.text        # consumed as a heading, not a claim
            job, prev, before = (emp, role, f"{m[1]} – {m[2]}"), None, None
            section = "experience" if section != "achievements" else section
            continue
        kind = {"skill": "skill", "qualification": "qualification", "summary": "summary"}.get(section, "achievement")
        if kind == "achievement" and not p.bullet and (len(t) < 60 and not t.endswith(".")):
            before, prev = prev, p
            continue
        if kind == "summary" and len(t) < 60:
            prev = p
            continue
        if len(t) >= 4:
            out.append({"kind": kind, "claim": t, "employer": job[0] if kind == "achievement" else None, "role": job[1] if kind == "achievement" else None,
                        "period": job[2] if kind == "achievement" else None})
        prev = before = None
    if not any(x["kind"] == "achievement" for x in out):
        warn.append("No achievements were found under a work history heading. Check the headings in this résumé.")
    return out, warn, full


def import_resume(store: Store, name: str, data: bytes, label: str = "", use_for: list[str] | None = None) -> ResumeVariant:
    if not name.lower().endswith(".docx"):
        raise UserError(f"{name} is not a Word .docx file. Open it in Word and save it as .docx first.")
    claims, warn, _ = parse(data)
    h = store.put_blob(data)
    label = label.strip() or re.sub(r"\.docx$", "", name, flags=re.I)
    vid = f"cv-{slug(label, 30)}-{h[:6]}"
    old = next((r for r in store.resumes() if r.internal_label == label or r.sha256 == h), None)
    have = {norm(e.claim): e for e in store.evidence()}
    ids = []
    for c in claims:
        e = have.get(norm(c["claim"]))
        if not e:
            e = EvidenceItem(evidence_id=f"ev-{sha(norm(c['claim']))[:12]}", metrics=list(figures(c["claim"]).values()), **c)
            have[norm(c["claim"])] = e
        if not any(s.source == vid for s in e.sources):
            e.sources.append(SourceQuote(source=vid, quote=c["claim"]))
            store.save_evidence(e)
        ids.append(e.evidence_id)
    guess = use_for or (old.use_for if old else None) or guess_keywords(label, words(store.profile.full_name))
    r = ResumeVariant(variant_id=vid, internal_label=label, original_name=name, sha256=h, use_for=guess, evidence_ids=list(dict.fromkeys(ids)), warnings=warn)
    if old and old.variant_id != vid:
        store.delete_resume(old.variant_id)
    store.save_resume(r)
    return r


def guess_keywords(label: str, own: list[str] = ()) -> list[str]:
    drop = {"resume", "cv", "final", "v1", "v2", "v3", "copy", "docx", "base", "new"} | set(own) | {str(y) for y in range(2015, 2035)}
    inside = re.findall(r"\(([^)]+)\)", label)
    return list(dict.fromkeys(w for w in words(" ".join(inside) or label.split(" - ")[-1]) if w not in drop and len(w) > 1))[:6]


def confirm(store: Store, ids: list[str], status: str = "confirmed") -> int:
    todo = [e for e in store.evidence() if e.evidence_id in set(ids) and e.status != status]
    for e in todo:
        e.status = status
        store.save_evidence(e)
    return len(todo)


def add_evidence(store: Store, claim: str, employer: str = "", role: str = "", kind: str = "achievement") -> EvidenceItem:
    """A fact typed by the person is confirmed by the act of typing it."""
    claim = claim.strip()
    if len(claim) < 8:
        raise UserError("Write the fact as a full sentence.")
    e = EvidenceItem(evidence_id=f"ev-{sha(norm(claim))[:12]}", kind=kind, claim=claim, employer=employer.strip() or None, role=role.strip() or None,
                     metrics=list(figures(claim).values()), sources=[SourceQuote(source="human", quote=claim)], status="confirmed")
    store.save_evidence(e)
    return e


def conflicts(items: list[EvidenceItem]) -> list[str]:
    """Differences between résumés that a recruiter could notice. Reported, never merged."""
    out = []
    jobs = [e for e in items if e.employer and e.status != "rejected"]
    groups: list[list[EvidenceItem]] = []
    for e in jobs:
        g = next((g for g in groups if same_company(g[0].employer, e.employer)), None)
        g.append(e) if g else groups.append([e])
    for g in groups:
        by_role = defaultdict(set)
        by_period = defaultdict(set)
        for e in g:
            if e.role and e.period:
                by_role[norm(e.role)].add(e.period)
                by_period[norm(e.period)].add(e.role)
        out += [f"{g[0].employer}: \"{r}\" has different dates: {' and '.join(sorted(p))}." for r, p in by_role.items() if len({norm(x) for x in p}) > 1]
        out += [f"{g[0].employer}, {p}: different titles: {' and '.join(sorted(r))}." for p, r in by_period.items() if len({norm(x) for x in r}) > 1]
        for i, a in enumerate(g):
            for b in g[i + 1:]:
                fa, fb = set(figures(a.claim)), set(figures(b.claim))
                if fa != fb and fa and fb and len(terms(a.claim) & terms(b.claim)) >= 4 and fuzz.token_set_ratio(re.sub(r"[\d$.,%]+", "", a.claim), re.sub(r"[\d$.,%]+", "", b.claim)) >= 92:
                    out.append(f"{g[0].employer}: figures differ between \"{a.claim[:90]}\" and \"{b.claim[:90]}\".")
    return list(dict.fromkeys(out))

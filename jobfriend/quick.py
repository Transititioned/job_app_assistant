"""The short path FormFriend uses: job in, résumé recommended, pack approved, file out. It never calls an AI provider."""
from __future__ import annotations

import base64
import binascii
import json
import re

from rapidfuzz import fuzz

from . import assess, intake, library, rules
from .contracts import ApplicationPack, DocumentRef, JobPosting, Salary
from .service import Service
from .store import UserError, write_atomic
from .text import norm, sha

UNCHANGED = "as_is"
ALERT = re.compile(r"(?mi)^(Title|Company|Suggested résumé|Apply):[ \t]*(.+)$")


# ---- catalogue
def mapping(svc: Service) -> dict[str, str]:
    f = svc.store.home / "library/resume_map.json"
    return json.loads(f.read_text("utf-8")) if f.exists() else {}


def _save_map(svc: Service, m: dict[str, str]) -> None:
    write_atomic(svc.store.home / "library/resume_map.json", json.dumps(m, indent=1, ensure_ascii=False))


def _file_key(name: str) -> str:
    return name.lower().removesuffix(".docx").strip()


def resolve(svc: Service, name: str) -> str | None:
    """The catalogue ID for a JobAlerter résumé name: your own choice first, then an identical file name. Never a near match."""
    have = {r.variant_id: r for r in svc.store.resumes()}
    vid = mapping(svc).get(name)
    if vid in have:
        return vid
    same = [r.variant_id for r in have.values() if _file_key(r.original_name) == _file_key(name)]
    return same[0] if len(same) == 1 else None


def set_mapping(svc: Service, name: str, variant_id: str) -> None:
    svc.store.resume(variant_id)
    if name not in rules.load(svc.store).resume_names:
        raise UserError("JobAlerter has no résumé with that name.")
    _save_map(svc, mapping(svc) | {name: variant_id})


def catalogue(svc: Service) -> list[dict]:
    return [{"variant_id": r.variant_id, "label": r.internal_label, "file": r.original_name, "sha256": r.sha256} for r in svc.store.resumes()]


def add_resume(svc: Service, name: str, data_b64: str) -> dict:
    try:
        data = base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise UserError("That file didn't arrive in one piece. Try again.") from e
    old = {r.variant_id: r for r in svc.store.resumes()}
    r = library.import_resume(svc.store, name, data)
    gone = set(old) - {x.variant_id for x in svc.store.resumes()}
    _save_map(svc, {k: r.variant_id if v in gone else v for k, v in mapping(svc).items()})     # a newer version keeps its place
    return {"variant_id": r.variant_id, "label": r.internal_label, "file": r.original_name, "sha256": r.sha256}


# ---- job
def add_job(svc: Service, title: str, company: str, description: str = "", url: str | None = None, salary_text: str | None = None, location: str | None = None,
            external_id: str | None = None) -> tuple[str, str]:
    """A title and company are enough to choose a résumé. The ad text is optional. A pasted ad or JobAlerter alert can supply them."""
    title, company, text, said = title.strip(), company.strip(), description.strip(), None
    alert = dict((k.lower(), v.strip()) for k, v in ALERT.findall(text))
    if {"title", "company"} <= alert.keys():
        if len(re.findall(r"(?mi)^title:", text)) > 1:
            raise UserError("That has more than one job in it. Paste one job at a time.")
        title, company, said, url = title or alert["title"], company or alert["company"], alert.get("suggested résumé"), url or alert.get("apply")
        text = ""                                         # an alert isn't the ad
    elif text and not (title and company):
        p = intake.from_text(text, url)
        title, company, url = title or p.title, company or ("" if p.company == "Unknown advertiser" else p.company), url or p.source_url
        salary_text, location = salary_text or p.salary_text, location or p.location
    if not title or not company:
        raise UserError("Add the job title and the company.")
    url = intake.clean_url(url) if url and url.startswith(("http://", "https://")) else None
    h = sha(norm(text)) if len(text) >= 40 else sha(norm(f"{title}|{company}|{url or ''}"))      # empty ads must not look alike
    p = JobPosting(posting_id=f"job-{sha((url or '') + title + company + h)[:12]}", title=title[:200], advertiser=company[:160], employer=company[:160], description=text,
                   description_sha256=h, source_url=url, apply_url=url, platform=intake.platform_of(url), salary_text=(salary_text or "").strip()[:200] or None,
                   location=location, external_ids={k: v for k, v in (("job_id", external_id), ("alert_resume", said)) if v})
    return svc.add(p)


def job_json(svc: Service, app_id: str) -> dict:
    p, r = svc.store.need(app_id, JobPosting), svc.store.row(app_id)
    return {"application_id": app_id, "title": p.title, "company": p.company, "location": p.location, "salary_text": p.salary_text, "apply_url": p.apply_url,
            "state": r["state"], "outcome": r["outcome"], "duplicate": svc.duplicate_block(app_id)}


def job_info(svc: Service, app_id: str) -> dict:
    """The job, with the choices made so far."""
    pack = svc.store.get(app_id, ApplicationPack)
    return {"job": job_json(svc, app_id), "variant_id": pack.variant_id if pack else None, "salary": pack.salary.model_dump() if pack and pack.salary else None}


def recommend(svc: Service, app_id: str, feed: str | None = None, alert_resume: str | None = None) -> dict:
    p = svc.store.need(app_id, JobPosting)
    rs = rules.load(svc.store)
    s = rules.suggest(rs, p.title, feed)
    reason, alert_resume = s.reason, alert_resume or p.external_ids.get("alert_resume")
    if alert_resume and alert_resume != s.resume_name:
        reason += f' The alert said "{alert_resume}".'
    vid, resumes = resolve(svc, s.resume_name), svc.store.resumes()
    score = {}
    if len(p.description) >= 200 and svc.store.evidence(True):          # extra detail only. It never changes the recommendation
        a = assess.assess(p, svc.store.evidence(), resumes)
        score = {x.variant_id: "; ".join(x.reasons) for x in a.resume_ranking}
    options = [c | {"detail": score.get(c["variant_id"], "")} for c in catalogue(svc)]
    options.sort(key=lambda c: (c["variant_id"] != vid, -fuzz.token_set_ratio(norm(c["file"]), norm(s.resume_name)), c["label"].lower()))
    return {"job": job_json(svc, app_id), "resume_name": s.resume_name, "variant_id": vid, "family": s.family, "score": s.score, "priority": s.priority,
            "reason": reason, "options": options, "rules_source": rs.source}


# ---- pack
def prepare(svc: Service, app_id: str, variant_id: str, salary: Salary | None, applicant_name: str, file_format: str = "docx", duplicate_reason: str = "") -> dict:
    """An application pack that sends the chosen résumé unchanged."""
    with svc._lock:
        if svc.store.row(app_id)["outcome"] in ("confirmed", "unconfirmed"):
            raise UserError("You have already sent this application.")
        svc.store.resume(variant_id)
        name = applicant_name.strip() or svc.store.profile.full_name
        if not name:
            raise UserError("Add your first and last name to your FormFriend profile. The file name uses them.")
        if duplicate_reason.strip():
            svc.override_duplicate(app_id, duplicate_reason)
        old = svc.store.get(app_id, ApplicationPack)
        p = svc.store.need(app_id, JobPosting)
        try:
            suggested = resolve(svc, rules.suggest(rules.load(svc.store), p.title).resume_name)
        except UserError:                                 # a hand-picked résumé still works without the rules
            suggested = None
        if old and old.state == "frozen":
            svc._save(app_id, old)                        # reopens it and removes the approval
        pack = ApplicationPack(application_id=app_id, posting_id=p.posting_id, variant_id=variant_id, include_letter=False, mode=UNCHANGED, salary=salary,
                               applicant_name=name, file_format=file_format, recommended_variant_id=suggested, duplicate_override=old.duplicate_override if old else "")
        svc._save(app_id, pack)
        svc.store.index(app_id, state="draft", note="")
        svc.store.event(app_id, "prepared", variant=variant_id, overridden=bool(suggested and suggested != variant_id), ai=False)
        return review(svc, app_id)


def review(svc: Service, app_id: str) -> dict:
    """Exactly what an approval would cover."""
    pack = svc.pack(app_id)
    v = svc.store.resume(pack.variant_id)
    docs = svc.build(app_id)
    return {"job": job_json(svc, app_id), "pack_sha256": svc.digest(pack), "blockers": svc.blockers(app_id), "resume": {"variant_id": v.variant_id, "label": v.internal_label, "file": v.original_name},
            "overridden": bool(pack.recommended_variant_id and pack.recommended_variant_id != pack.variant_id),
            "files": [{"role": r, "name": n if pack.file_format != "pdf" else n[:-5] + ".pdf", "unchanged": sha(b) == v.sha256, "format": pack.file_format or "docx"} for r, n, b in docs],
            "salary": pack.salary.model_dump() if pack.salary else None, "ai_calls": len(pack.ai_use)}


def approve(svc: Service, app_id: str, seen_sha256: str) -> dict:
    """Approve only the pack that was on screen."""
    with svc._lock:
        pack = svc.pack(app_id)
        if pack.state == "draft" and svc.digest(pack) != seen_sha256:
            raise UserError("This pack changed after you opened it. Prepare it again, then approve.")
        pack = svc.approve(app_id)
        svc.set_active(app_id)
        return {"application_id": app_id, "pack_sha256": svc.digest(pack), "files": files(pack)}


def files(pack: ApplicationPack) -> list[dict]:
    return [_doc(d) for d in pack.documents]


def _doc(d: DocumentRef) -> dict:
    return {"role": d.role, "name": d.employer_filename, "sha256": d.sha256}


def status(svc: Service) -> dict:
    try:
        r = rules.load(svc.store)
        have = {n: resolve(svc, n) for n in r.resume_names}
        info = {"ok": True, "source": r.source, "count": len(r.rules), "unmapped": [n for n, v in have.items() if not v], "error": ""}
    except UserError as e:
        info = {"ok": False, "source": "", "count": 0, "unmapped": [], "error": str(e)}
    return {"service": "jobfriend", "api": 1, "resumes": catalogue(svc), "rules": info, "active": svc.active}

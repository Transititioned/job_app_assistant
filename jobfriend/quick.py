"""The short path FormFriend uses: job in, résumé recommended, pack approved, file out. It never calls an AI provider."""
from __future__ import annotations

import base64
import binascii
import json
import re
from pathlib import Path

from rapidfuzz import fuzz

from . import assess, intake, library, rules
from .contracts import ApplicationPack, DocumentRef, JobPosting, Salary
from .service import Service
from .store import UserError, write_atomic
from .text import UNKNOWN_COMPANY, norm, sha

UNCHANGED = "as_is"
ALERT = re.compile(r"(?mi)^[ \t]*(Title|Company|Suggested r\S*sum\S*|Priority|Apply):[ \t]*(.+)$")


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
        return current(svc, vid)
    for key in (_file_key, _loose_key):
        same = [r.variant_id for r in have.values() if key(r.original_name) == key(name)]
        if same:
            return current(svc, same[0]) if len(same) == 1 else None
        same = [d for d in svc.library.docs() if d["format"] == "docx" and any(key(Path(p["path"]).name) == key(name) for p in d["places"])]
        if same:                                          # two different files with one name is a question for you
            return next((r.variant_id for r in have.values() if r.sha256 == same[0]["sha256"]), same[0]["id"]) if len(same) == 1 else None
    return None


def current(svc: Service, vid: str) -> str:
    """A catalogue résumé, or the newer version of it if you've edited the file in its folder since."""
    h = svc.library.newest(svc.store.resume(vid).sha256)
    return f"lib-{h[:20]}" if h else vid


def take(svc: Service, rid: str) -> str:
    """The catalogue ID to use for a choice. A résumé from your folders is copied in, unchanged, the first time it's used."""
    with svc._lock:
        if not rid.startswith("lib-"):
            svc.store.resume(rid)
            rid = current(svc, rid)
            if not rid.startswith("lib-"):
                return rid
        d = svc.library.doc(rid)
        have = svc.store.resumes()
        same = next((r.variant_id for r in have if r.sha256 == d["sha256"]), None)
        if same:
            return same
        if d["format"] != "docx":
            raise UserError(f"{d['file']} is a PDF. It can be searched and compared, but choose the Word version to send.")
        data = svc.library.bytes_of(d)
        earlier = next((r for r in have if svc.library.newest(r.sha256) == d["sha256"]), None)
        return _adopt(svc, d["file"], data, d["places"][0]["folder"], earlier.internal_label if earlier else "")


def _adopt(svc: Service, name: str, data: bytes, folder: str, label: str = "") -> str:
    """Add to the catalogue without pushing out a different résumé that happens to have the same file name."""
    have = {r.internal_label: r for r in svc.store.resumes()}
    label = label or re.sub(r"(?i)\.docx$", "", name)
    if label in have and not svc.library.newest(have[label].sha256):
        label = f"{label} ({folder})"
        if label in have:
            label += f" {sha(data)[:6]}"
    return _import(svc, name, data, label)


def _import(svc: Service, name: str, data: bytes, label: str = "") -> str:
    old = {r.variant_id for r in svc.store.resumes()}
    r = library.import_resume(svc.store, name, data, label)
    gone = old - {x.variant_id for x in svc.store.resumes()}
    _save_map(svc, {k: r.variant_id if v in gone else v for k, v in mapping(svc).items()})     # a newer version keeps its place
    return r.variant_id


def take_file(svc: Service, path: str) -> dict:
    """A résumé chosen by hand, from anywhere on this computer."""
    p = Path(path)
    if p.suffix.lower() != ".docx":
        raise UserError(f"{p.name} is not a Word .docx file. Open it in Word and save it as .docx first.")
    try:
        data = p.read_bytes()
    except OSError as e:
        raise UserError(f"{p.name} couldn't be read. Close it in Word, and check OneDrive is running: {e.strerror}.") from e
    with svc._lock:
        vid = next((r.variant_id for r in svc.store.resumes() if r.sha256 == sha(data)), None) or _adopt(svc, p.name, data, p.parent.name)
    return entry(svc, vid)


def _loose_key(name: str) -> str:
    """The same name after Windows, Drive or a browser has had it: underscores, brackets, spacing, "Copy of" and "(1)"."""
    return norm(re.sub(r"(?i)^copy of |( - copy)?( ?\(\d\))?$", "", _file_key(name)).replace("_", " "))


def likely(svc: Service, name: str) -> dict | None:
    """The closest file name, offered for the person to confirm. Never used on its own."""
    files = catalogue(svc)
    held = {c["sha256"] for c in files}
    files += [_entry(d) for d in svc.library.docs() if d["format"] == "docx" and d["sha256"] not in held]
    groups = [[set(_loose_key(x).split()) for x in xs] for xs in ((c["file"] for c in files), rules.load(svc.store).resume_names)]
    common = {w for g in groups if len(g) > 1 for n in g for w in n if sum(w in m for m in g) > len(g) / 2} | {"resume", "cv"}       # your name is in all of them, so it says nothing
    want = set(_loose_key(name).split()) - common
    best = sorted(((fuzz.token_set_ratio(" ".join(sorted(want)), " ".join(sorted(set(_loose_key(c["file"]).split()) - common))), c) for c in files if want), key=lambda x: -x[0])
    clear = best and best[0][0] >= 80 and (len(best) == 1 or best[0][0] - best[1][0] >= 15)
    return best[0][1] if clear else None


def set_mapping(svc: Service, name: str, variant_id: str) -> None:
    variant_id = take(svc, variant_id)
    if name not in rules.load(svc.store).resume_names:
        raise UserError("JobAlerter has no résumé with that name.")
    _save_map(svc, mapping(svc) | {name: variant_id})


def _entry(d: dict, was: str | None = None) -> dict:
    return {"variant_id": d["id"], "label": d["file"], "file": d["file"], "sha256": d["sha256"], "folder": d["places"][0]["folder"], "was": was}


def catalogue(svc: Service) -> list[dict]:
    """Résumés you've added or used. One edited since in its folder is offered as it is now; `was` is the ID it had."""
    out, places = [], {d["sha256"]: d["places"][0]["folder"] for d in svc.library.docs()}
    for r in svc.store.resumes():
        now = current(svc, r.variant_id)
        out.append(_entry(svc.library.doc(now), r.variant_id) if now != r.variant_id else
                   {"variant_id": r.variant_id, "label": r.internal_label, "file": r.original_name, "sha256": r.sha256, "folder": places.get(r.sha256, ""), "was": None})
    return out


def entry(svc: Service, rid: str) -> dict:
    """One option for the résumé list, whether or not it has been used before."""
    c = next((c for c in catalogue(svc) if rid in (c["variant_id"], c["was"])), None)
    if c:
        return c
    d = svc.library.doc(rid)
    return next((c for c in catalogue(svc) if c["sha256"] == d["sha256"]), None) or _entry(d)


def choices(svc: Service, name: str, *ids: str | None) -> list[dict]:
    """The catalogue, your base résumés, files with the recommended name, and any others asked for. Everything else is a search away."""
    out = {c["sha256"]: c for c in catalogue(svc)}
    for d in svc.library.docs():
        if d["format"] == "docx" and (d["base"] or d["id"] in ids or name and _loose_key(d["file"]) == _loose_key(name)):
            out.setdefault(d["sha256"], _entry(d))
    return list(out.values())


def unpack(data_b64: str) -> bytes:
    try:
        return base64.b64decode(data_b64, validate=True)
    except (binascii.Error, ValueError) as e:
        raise UserError("That file didn't arrive in one piece. Try again.") from e


def add_resume(svc: Service, name: str, data_b64: str) -> dict:
    data = unpack(data_b64)
    with svc._lock:
        r = svc.store.resume(_import(svc, name, data))
    return {"variant_id": r.variant_id, "label": r.internal_label, "file": r.original_name, "sha256": r.sha256}


# ---- job
def add_job(svc: Service, title: str, company: str, description: str = "", url: str | None = None, salary_text: str | None = None, location: str | None = None,
            external_id: str | None = None, work_type: str | None = None, company_optional: bool = False, said: str | None = None) -> tuple[str, str]:
    """A title and company are enough to choose a résumé. The ad text is optional. A pasted ad or JobAlerter alert can supply them."""
    title, company, text = title.strip(), company.strip(), description.strip()
    found = [] if said is not None else alerts(text)
    if found:
        if len(found) > 1:
            raise UserError("That has more than one job in it. Paste one job at a time.")
        title, company, said, url = title or found[0]["title"], company or found[0]["company"], found[0]["resume_name"], url or found[0]["url"]
        text = ""                                         # an alert isn't the ad
    elif text and not (title and company) and not company_optional:
        p = intake.from_text(text, url)
        title, company, url = title or p.title, company or ("" if p.company == UNKNOWN_COMPANY else p.company), url or p.source_url
        salary_text, location = salary_text or p.salary_text, location or p.location
    if not title or not (company or company_optional):
        raise UserError("Add the job title and the company." if not company_optional else "Add the job title.")
    company = company or UNKNOWN_COMPANY
    url = intake.clean_url(url) if url and url.startswith(("http://", "https://")) else None
    h = sha(norm(text)) if len(text) >= 40 else sha(norm(f"{title}|{company}|{url or ''}"))      # empty ads must not look alike
    p = JobPosting(posting_id=f"job-{sha((url or '') + title + company + h)[:12]}", title=title[:200], advertiser=company[:160], employer=company[:160], description=text,
                   description_sha256=h, source_url=url, apply_url=url, platform=intake.platform_of(url), salary_text=(salary_text or "").strip()[:200] or None,
                   location=location, work_type=work_type or None, external_ids={k: v for k, v in (("job_id", external_id), ("alert_resume", said)) if v})
    return svc.add(p)


def job_json(svc: Service, app_id: str) -> dict:
    p, r = svc.store.need(app_id, JobPosting), svc.store.row(app_id)
    return {"application_id": app_id, "title": p.title, "company": "" if p.company == UNKNOWN_COMPANY else p.company, "location": p.location, "salary_text": p.salary_text,
            "work_type": p.work_type, "description": p.description, "apply_url": p.apply_url,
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
    near = None if vid else likely(svc, s.resume_name)
    score = {}
    if len(p.description) >= 200 and svc.store.evidence(True):          # extra detail only. It never changes the recommendation
        a = assess.assess(p, svc.store.evidence(), resumes)
        score = {x.variant_id: "; ".join(x.reasons) for x in a.resume_ranking}
    options = [c | {"detail": score.get(c["variant_id"], "")} for c in choices(svc, s.resume_name, vid, *[x["variant_id"] for x in [near] if x])]
    options.sort(key=lambda c: (c["variant_id"] != vid, -fuzz.token_set_ratio(norm(c["file"]), norm(s.resume_name)), c["label"].lower()))
    return {"job": job_json(svc, app_id), "resume_name": s.resume_name, "variant_id": vid, "family": s.family, "score": s.score, "priority": s.priority,
            "reason": reason, "options": options, "rules_source": rs.source, "default_rule": s.family == rs.default.family, "likely": near}


# ---- one press: the whole ad in, the job's details and a résumé out
def alerts(text: str) -> list[dict]:
    """The jobs in a pasted JobAlerter email. Its labels are fixed by JobAlerter's sendEmailAlert.gs."""
    out: list[dict] = []
    for k, v in ALERT.findall(text):
        k, v = k.lower(), v.strip()
        if k == "title":
            out.append({"title": v, "company": "", "resume_name": None, "priority": "", "url": None})
        elif not out:
            continue
        elif k == "company":
            out[-1]["company"] = "" if v.lower() == "not supplied" else v
        elif k == "apply":
            out[-1]["url"] = v if v.startswith(("http://", "https://")) else None
        else:
            out[-1]["priority" if k == "priority" else "resume_name"] = v
    return [x for x in out if x["resume_name"] or x["priority"]]          # an ordinary ad can say "Title:" too


def analyse(svc: Service, text: str, url: str | None = None, pick: int | None = None, given: dict | None = None, application_id: str | None = None) -> dict:
    """Recognise the job and recommend a résumé. `given` holds fields the person typed, which always win."""
    found = alerts(text)
    if len(found) > 1 and pick is None:
        return {"status": "choose", "jobs": found}
    alert = found[pick or 0] if found and (pick or 0) < len(found) else None
    ad = {"title": alert["title"], "company": alert["company"], "url": alert["url"] or ""} if alert else intake.parse_ad(text)
    job = {k: ad.get(k, "") for k, _ in intake.FIELDS} | {k: v.strip() for k, v in (given or {}).items() if v is not None}
    missing = [label for k, label in intake.FIELDS if not job.get(k)]
    if not job["title"]:
        return {"status": "incomplete", "job": job, "missing": missing, "alert": bool(alert)}
    with svc._lock:
        if application_id:
            correct(svc, application_id, job)
        else:
            application_id, _ = add_job(svc, job["title"], job["company"], job["description"], url or ad.get("url") or None, job["salary_text"], job["location"] or None,
                                        work_type=job["work_type"], company_optional=True, said=(alert["resume_name"] or "") if alert else "")
            if given:
                correct(svc, application_id, job)
    out = {"status": "ok", "application_id": application_id, "missing": missing, "alert": bool(alert), "recommendation": None, "error": "", "resumes": len(catalogue(svc)) + svc.library.state()["resumes"]}
    try:
        out["recommendation"] = recommend(svc, application_id)
    except UserError as e:                                # no rules: the person can still choose
        out["error"] = str(e)
    return out | {"job": job_json(svc, application_id), "options": out["recommendation"]["options"] if out["recommendation"] else choices(svc, "")}


def correct(svc: Service, app_id: str, job: dict) -> None:
    """Change what was recognised, on the same application. A prepared pack is reopened, so an old approval can't cover the new details."""
    p, outcome = svc.store.need(app_id, JobPosting), svc.store.row(app_id)["outcome"]
    company = job["company"] or UNKNOWN_COMPANY
    new = p.model_copy(update={"title": job["title"][:200], "employer": company[:160], "advertiser": company[:160], "location": job["location"] or None,
                               "salary_text": job["salary_text"][:200] or None, "work_type": job["work_type"] or None, "description": job["description"]})
    if new == p:
        return
    if outcome in ("confirmed", "unconfirmed"):
        raise UserError("You have already sent this application, so its details can't be changed.")
    svc.store.put(app_id, new)
    svc.store.index(app_id, title=new.title, company=new.company)
    pack = svc.store.get(app_id, ApplicationPack)
    if pack:
        svc._save(app_id, pack)


# ---- pack
def prepare(svc: Service, app_id: str, variant_id: str, salary: Salary | None, applicant_name: str, file_format: str = "docx", duplicate_reason: str = "") -> dict:
    """An application pack that sends the chosen résumé unchanged."""
    with svc._lock:
        if svc.store.row(app_id)["outcome"] in ("confirmed", "unconfirmed"):
            raise UserError("You have already sent this application.")
        variant_id = take(svc, variant_id)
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
        info = {"ok": True, "source": r.source, "count": len(r.rules), "unmapped": [n for n, v in have.items() if not v], "names": have, "error": ""}
    except UserError as e:
        info = {"ok": False, "source": "", "count": 0, "unmapped": [], "names": {}, "error": str(e)}
    return {"service": "jobfriend", "api": 1, "resumes": catalogue(svc), "library": summary(svc), "rules": info, "active": svc.active}


# ---- the library behind it
def summary(svc: Service) -> dict:
    st = svc.library.state()
    return {"resumes": st["resumes"], "folders": len(st["folders"]), "running": st["running"]}


def compare(svc: Service, app_id: str) -> dict:
    """The whole library against this job. Extra detail for choosing: it never changes the recommendation."""
    out = svc.library.compare(svc.store.need(app_id, JobPosting))
    held = {c["sha256"]: c["variant_id"] for c in catalogue(svc)}
    return out | {"resumes": [r | {"variant_id": held.get(r["sha256"], r["id"])} for r in out["resumes"]]}

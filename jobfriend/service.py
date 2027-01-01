"""Everything the interface, the command line and the browser helper can do. Only approve() freezes a pack, one at a time."""
from __future__ import annotations

import json
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from . import answers as qa
from . import assess, draft, duplicates, guard, intake, library, sheet
from .contracts import (ApplicationHandoff, ApplicationPack, Approval, Assessment, DocumentRef, EditOp, FieldAnswer, JobPosting, LetterParagraph,
                        ResumeVariant, SubmissionRecord, now)
from .docx_edit import apply_edits, letter_docx, open_doc, page_count, paragraphs, to_pdf
from .llm import get_provider
from .people import People
from .resume_index import ResumeIndex
from .store import Store, UserError, write_atomic
from .text import norm, safe_filename, sha, slug, terms

STATES = {"new": "New", "draft": "To review", "approved": "Ready to apply", "done": "Applied", "unconfirmed": "Check if sent", "closed": "Closed"}


class Service:
    def __init__(self, store: Store, provider=get_provider, pdf=to_pdf, allow_local_fetch: bool = False):
        self.store, self._provider, self._pdf, self._local = store, provider, pdf, allow_local_fetch
        self._lock = threading.RLock()
        self.library = ResumeIndex(store)
        self.people = People(store)

    # ---- 01 intake
    def add(self, p: JobPosting) -> tuple[str, str]:
        with self._lock:
            found = duplicates.find(self.store, p)
            if found and found[0].level == 1:
                return found[0].application_id, f"Not added. {found[0].message}"
            app_id = f"{slug(p.company, 24)}-{slug(p.title, 30)}-{p.posting_id[-6:]}"
            self.store.put(app_id, p)
            self.store.index(app_id, title=p.title, company=p.company, state="new", outcome="", fit=0, recommendation="")
            self.store.event(app_id, "added", source=p.source)
            return app_id, f"Added {p.title}, {p.company}." + (f" {found[0].message}" if found else "")

    def add_text(self, text: str) -> list[tuple[str | None, str]]:
        """Paste one ad or many. Each block that is only a link is read from the employer's page."""
        out = []
        for b in intake.split_batch(text):
            try:
                p = intake.fetch(b, self._local) if intake._URL.fullmatch(b) else intake.from_json(b) if b[0] in "[{" else intake.from_text(b)
                out += [self.add(x) for x in (p if isinstance(p, list) else [p])]
            except (UserError, ValidationError) as e:
                out.append((None, f"{b.splitlines()[0][:60]}: {self._msg(e)}"))
        return out

    def add_file(self, path: str | Path) -> list[tuple[str | None, str]]:
        path = Path(path)
        try:
            ext, data = path.suffix.lower(), path.read_bytes()
            if ext == ".docx":
                return self.add_text("\n".join(p.text for p in paragraphs(open_doc(data))))
            text = data.decode("utf-8-sig", "replace")
            if ext in (".html", ".htm", ".mhtml"):
                return [self.add(intake.from_html(text))]
            if ext == ".json":
                return [self.add(p) for p in intake.from_json(text)]
            if ext in (".txt", ".md"):
                return self.add_text(text)
            raise UserError("Use a .txt, .html, .json or .docx file.")
        except (UserError, ValidationError) as e:
            return [(None, f"{path.name}: {self._msg(e)}")]

    def read_inbox(self) -> list[tuple[str | None, str]]:
        """Files the Career Website Monitor, or you, drop into the inbox folder."""
        out = []
        for f in sorted((self.store.home / "inbox").glob("*.*")):
            r = self.add_file(f)
            out += r
            if any(i for i, _ in r):
                d = self.store.home / "inbox" / "read"
                d.mkdir(exist_ok=True)
                f.replace(d / f.name)
        return out

    @staticmethod
    def _msg(e: Exception) -> str:
        return str(e) if isinstance(e, UserError) else "; ".join(str(x["msg"]) for x in e.errors()[:3]) if isinstance(e, ValidationError) else str(e)

    # ---- 02 to 04 prepare
    def _resume(self, v: ResumeVariant | None) -> tuple[bytes | None, str]:
        data = self.store.blob(v.sha256) if v else None
        return data, "\n".join(p.text for p in paragraphs(open_doc(data))) if data else ""

    def ready_to_prepare(self) -> None:
        if not self.store.resumes():
            raise UserError("Add at least one résumé under My material first.")
        if not self.store.evidence(True):
            raise UserError("Confirm your résumé facts under My material first. Drafts only use facts you have confirmed.")

    def prepare(self, app_id: str, variant_id: str | None = None, letter: bool = True) -> ApplicationPack:
        self.ready_to_prepare()
        row = self.store.row(app_id)
        if row["outcome"] in ("confirmed", "unconfirmed"):
            raise UserError("You have already sent this application.")
        p = self.store.need(app_id, JobPosting)
        block = self.duplicate_block(app_id)
        old = self.store.get(app_id, ApplicationPack)
        if block and not (old and old.duplicate_override):
            raise UserError(f"{block} Open it in Review and give a reason to go ahead.")
        llm, log, note = None, [], ""
        restricted = self._ai_restricted(p)
        if not restricted:
            llm = self._provider(self.store.settings)
        ev, resumes = self.store.evidence(), self.store.resumes()
        try:
            a = assess.assess(p, ev, resumes, llm, log)
        except UserError as e:
            if not llm:
                raise
            llm, note = None, f"AI was not used: {e}"
            a = assess.assess(p, ev, resumes)
        prev = self.store.get(app_id, Assessment)
        a.priority = prev.priority if prev else 0
        v = self.store.resume(variant_id or a.resume_ranking[0].variant_id)
        data, text = self._resume(v)
        args = (app_id, p, a, ev, self.store.answers(), self.store.profile, v, data, text, letter)
        try:
            pack = draft.draft(*args, llm)
        except UserError as e:
            if not llm:
                raise
            note = f"AI was not used for this draft: {e}"
            pack = draft.draft(*args)
        pack.ai_use = log + pack.ai_use
        pack.duplicate_override = old.duplicate_override if old else ""
        if old:                                           # answers a person gave stay put
            kept = {(qa.key_of(x.question), qa.options_hash(x.options)): x for x in old.answers if x.source == "human" and x.state == "ready"}
            pack.answers = [kept.get((qa.key_of(x.question), qa.options_hash(x.options)), x) for x in pack.answers]
        with self._lock:
            self.store.put(app_id, a)
            self._save(app_id, pack)
            self.store.index(app_id, state="draft", fit=a.fit, recommendation=a.recommendation, note=note)
            self.store.event(app_id, "prepared", variant=v.variant_id, ai=bool(pack.ai_use), note=note)
        return pack

    def prepare_batch(self, ids: list[str], progress=None) -> list[tuple[str, str]]:
        """Prepare many. This never approves anything."""
        self.ready_to_prepare()
        done: dict[str, str] = {}

        def one(i):
            try:
                self.prepare(i)
                return ""
            except Exception as e:
                return self._msg(e) if isinstance(e, (UserError, ValidationError)) else f"Something went wrong ({type(e).__name__}: {e})."
        with ThreadPoolExecutor(3 if self.store.settings.provider != "none" else 1) as ex:
            jobs = {ex.submit(one, i): i for i in dict.fromkeys(ids)}
            for n, f in enumerate(as_completed(jobs), 1):
                i = jobs[f]
                done[i] = f.result()
                if done[i]:
                    self.store.index(i, note=done[i])
                if progress:
                    progress(n, len(jobs), self.store.row(i)["title"])
        return [(i, done[i]) for i in dict.fromkeys(ids)]

    def _ai_restricted(self, p: JobPosting) -> bool:
        return bool(re.search(assess.CHECKS[-1][0], p.description, re.I))

    # ---- 05 and 06 review
    def _save(self, app_id: str, pack: ApplicationPack) -> ApplicationPack:
        """Every change re-runs the guard. A change to a frozen pack reopens it and removes the approval."""
        if pack.state == "frozen":
            pack.state, pack.documents = "draft", []
            self.store.drop(app_id, Approval)
            self.store.index(app_id, state="draft")
            self.store.event(app_id, "reopened")
            if self.active == app_id:
                self.set_active(None)
        p = self.store.need(app_id, JobPosting)
        _, text = self._resume(self.store.resume(pack.variant_id) if pack.variant_id else None)
        pack.guard_findings = guard.check_pack(pack, p, self.store.get(app_id, Assessment), self.store.evidence(), self.store.profile, text, self._ai_restricted(p))
        block = self.duplicate_block(app_id)
        if block and not pack.duplicate_override:
            pack.guard_findings.insert(0, guard.Finding(severity="block", where="Duplicate", message=block))
        self.store.put(app_id, pack)
        return pack

    def pack(self, app_id: str) -> ApplicationPack:
        return self.store.need(app_id, ApplicationPack)

    def _change(self, app_id: str) -> ApplicationPack:
        if self.store.row(app_id)["outcome"] in ("confirmed", "unconfirmed"):
            raise UserError("This application has been sent, so its record can't change.")
        return self.pack(app_id)

    def duplicate_block(self, app_id: str) -> str:
        """The earlier application goes ahead; the later one needs a reason."""
        p = self.store.need(app_id, JobPosting)
        me = self.store.row(app_id)
        for d in duplicates.find(self.store, p, ignore=app_id):
            o = self.store.row(d.application_id)
            if d.blocks and (o["outcome"] or o["created_at"] < me["created_at"] or o["created_at"] == me["created_at"] and o["id"] < me["id"]):
                return d.message
        return ""

    def override_duplicate(self, app_id: str, reason: str) -> None:
        if len(reason.strip()) < 8:
            raise UserError("Say in a few words why this is not a duplicate, or why you're applying again.")
        with self._lock:
            pack = self.store.get(app_id, ApplicationPack) or ApplicationPack(application_id=app_id, posting_id=self.store.need(app_id, JobPosting).posting_id)
            pack.duplicate_override = reason.strip()
            self._save(app_id, pack)
            self.store.event(app_id, "duplicate_override", reason=reason.strip())

    def decide(self, app_id: str, edit_id: str, decision: str, text: str | None = None) -> ApplicationPack:
        with self._lock:
            pack = self._change(app_id)
            e = next((x for x in pack.edits if x.edit_id == edit_id), None)
            if not e:
                raise UserError("That change is no longer in this draft.")
            if text is not None and text.strip() != (e.after or "").strip() and e.op != "reorder":
                e.after, e.decision = text.strip(), "edited"
                e.evidence_ids = list(dict.fromkeys(e.evidence_ids + self.cite(text)))
            else:
                e.decision = decision
            return self._save(app_id, pack)

    def accept_all(self, app_id: str) -> tuple[int, int]:
        """Accept every undecided change in this one application, except those the guard blocks."""
        with self._lock:
            pack = self._change(app_id)
            bad = {f.where for f in pack.guard_findings if f.severity == "block"}
            n = left = 0
            for i, e in enumerate(pack.edits, 1):
                if e.decision == "pending":
                    if f"Résumé change {i}" in bad:
                        left += 1
                    else:
                        e.decision = "accepted"
                        n += 1
            self._save(app_id, pack)
            return n, left

    def add_own_edit(self, app_id: str, anchor: str, new: str) -> None:
        """Change any line of the résumé yourself, in place, with its formatting kept."""
        with self._lock:
            pack = self._change(app_id)
            old = next((t for a, t in self.resume_lines(app_id) if a == anchor), None)
            if old is None:
                raise UserError("Choose a line to change.")
            if new.strip() == old.strip():
                return
            pack.edits = [e for e in pack.edits if not (e.op == "replace_text" and e.anchor == anchor)]
            pack.edits.append(EditOp(edit_id=f"ed-{sha('own' + anchor)[:8]}", op="replace_text", anchor=anchor, before=old, after=new.strip(), decision="edited",
                                     reason="Your change", evidence_ids=self.cite(new)))
            self._save(app_id, pack)

    def resume_lines(self, app_id: str) -> list[tuple[str, str]]:
        pack = self.pack(app_id)
        if not pack.variant_id:
            return []
        data, _ = self._resume(self.store.resume(pack.variant_id))
        return [(p.anchor, p.text) for p in paragraphs(open_doc(data)) if p.text.strip() and not p.textbox]

    def cite(self, text: str) -> list[str]:
        """Confirmed evidence that a passage draws on."""
        t, out = terms(text), []
        for e in self.store.evidence(True):
            c = terms(e.claim)
            if len(c & t) >= max(3, 0.4 * len(c)):
                out.append(e.evidence_id)
        return out

    def set_letter(self, app_id: str, text: str | None = None, include: bool | None = None) -> ApplicationPack:
        with self._lock:
            pack = self._change(app_id)
            if include is not None:
                if include and not pack.letter:
                    pack.letter = draft.rule_letter(self.store.need(app_id, JobPosting), self.store.need(app_id, Assessment), self.store.evidence())
                pack.include_letter = include
            if text is not None:
                same = {norm(x.text): x for x in pack.letter}
                pack.letter = [same.get(norm(x)) or LetterParagraph(text=x, human=True, evidence_ids=self.cite(x)) for x in
                               (re.sub(r"\s*\n\s*", " ", b).strip() for b in re.split(r"\n\s*\n", text)) if x]
            return self._save(app_id, pack)

    def set_criterion(self, app_id: str, i: int, text: str) -> ApplicationPack:
        with self._lock:
            pack = self._change(app_id)
            c = pack.criteria[i]
            if text.strip() != c.text:
                c.text, c.human, c.evidence_ids = text.strip(), True, self.cite(text)
            return self._save(app_id, pack)

    def drop_criterion(self, app_id: str, i: int) -> None:
        with self._lock:
            pack = self._change(app_id)
            pack.criteria.pop(i)
            self._save(app_id, pack)

    def set_priority(self, app_id: str, n: int) -> None:
        with self._lock:
            a = self.store.get(app_id, Assessment)
            if a:
                a.priority = n
                self.store.put(app_id, a)
            self.store.index(app_id, priority=n)

    def add_fact(self, app_id: str | None, claim: str, employer: str = "", role: str = "") -> None:
        """Fill a gap with a real fact. It is saved for later jobs too, and this draft's gaps are checked again."""
        library.add_evidence(self.store, claim, employer, role)
        if app_id:
            self.refresh(app_id)

    def refresh(self, app_id: str) -> None:
        """Match again after new evidence, without touching wording a person has already reviewed."""
        with self._lock:
            p, old = self.store.need(app_id, JobPosting), self.store.need(app_id, Assessment)
            a = assess.assess(p, self.store.evidence(), self.store.resumes())
            a.priority = old.priority
            self.store.put(app_id, a)
            pack = self.pack(app_id)
            fresh = {c.criterion: c for c in draft.rule_criteria(p, a, self.store.evidence())}
            pack.criteria = [fresh.get(c.criterion, c) if not c.text else c for c in pack.criteria]
            self.store.index(app_id, fit=a.fit, recommendation=a.recommendation)
            if pack.state == "draft":
                self._save(app_id, pack)

    # ---- questions
    def _form(self, app_id: str) -> list[FieldAnswer]:
        """Questions met on the live form after approval."""
        f = self.store.run_dir(app_id) / "07-fill/form_answers.json"
        return [FieldAnswer.model_validate(x) for x in json.loads(f.read_text("utf-8"))] if f.exists() else []

    def _save_form(self, app_id: str, items: list[FieldAnswer]) -> None:
        write_atomic(self.store.run_dir(app_id) / "07-fill/form_answers.json", json.dumps([x.model_dump() for x in items], indent=1, ensure_ascii=False))

    def pending_questions(self) -> list[dict]:
        """One entry per distinct question, however many applications ask it. Company-specific questions stay separate."""
        out: dict[tuple, dict] = {}
        for r in self.store.rows():
            if r["state"] not in ("draft", "approved"):
                continue
            pack = self.store.get(r["id"], ApplicationPack)
            for a in [*(pack.answers if pack and pack.state == "draft" else []), *self._form(r["id"])]:
                if a.state not in ("needs_answer", "suggested"):
                    continue
                scope = r["id"] if a.reuse in ("employer", "role") else ""
                q = out.setdefault((qa.key_of(a.question), qa.options_hash(a.options), scope), {"question": a.question, "options": a.options, "value": a.value or "", "note": a.note,
                                                                                               "limit": a.limit, "reuse": a.reuse, "apps": []})
                q["apps"].append({"id": r["id"], "title": r["title"], "company": r["company"]})
        return sorted(out.values(), key=lambda q: (-len(q["apps"]), q["question"]))

    def starter_questions(self) -> list[str]:
        have = {qa.classify(a.question)[0] for a in self.store.answers()}
        return [q for q in qa.SETUP if qa.classify(q)[0] not in have]

    def answer(self, question: str, value: str, options: list[str] | None = None, app_ids: list[str] | None = None, save: bool = True) -> int:
        """Answer once. Every waiting application that asks the same thing gets it, still subject to its own review."""
        value, options = (value or "").strip(), options or []
        if not value:
            raise UserError("Type or choose an answer.")
        if options:
            pick = qa.pick_option(value, options)
            if not pick:
                raise UserError("Choose one of the form's options.")
            value = pick
        _, cls = qa.classify(question)
        k, oh, n = qa.key_of(question), qa.options_hash(options), 0
        wide = cls in ("stable", "time_bound", "profile")
        with self._lock:
            if save and cls != "sensitive":
                company = self.store.row(app_ids[0])["company"] if app_ids else None
                if cls != "employer" or company:
                    qa.remember(self.store, question, value, options, company)
            for r in self.store.rows():
                if r["state"] not in ("draft", "approved") or not wide and r["id"] not in (app_ids or []):
                    continue

                def fill(items):
                    hit = [a for a in items if qa.key_of(a.question) == k and qa.options_hash(a.options) == oh and (a.state in ("needs_answer", "suggested") or r["id"] in (app_ids or []))]
                    for a in hit:
                        a.value, a.state, a.source, a.note = value, "ready", "human", ""
                    return len(hit)
                pack, form = self.store.get(r["id"], ApplicationPack), self._form(r["id"])
                if pack and pack.state == "draft" and fill(pack.answers):
                    self._save(r["id"], pack)
                    n += 1
                if fill(form):
                    self._save_form(r["id"], form)
                    n += 1
        return n

    def set_answer(self, app_id: str, question: str, value: str, save: bool = False) -> None:
        """Change an answer for one application. Approved packs reopen."""
        with self._lock:
            pack = self._change(app_id)
            a = next((x for x in pack.answers if qa.key_of(x.question) == qa.key_of(question)), None)
            if not a:
                raise UserError("That question is not in this application.")
            value = (value or "").strip()
            if a.options:
                value = qa.pick_option(value, a.options) or ""
            a.value, a.source, a.state, a.note = value, "human", "ready" if value else "needs_answer", ""
            if save and value:
                qa.remember(self.store, question, value, a.options, self.store.row(app_id)["company"])
            self._save(app_id, pack)

    def drop_question(self, app_id: str, question: str) -> None:
        with self._lock:
            pack = self._change(app_id)
            pack.answers = [a for a in pack.answers if qa.key_of(a.question) != qa.key_of(question)]
            self._save(app_id, pack)

    def add_question(self, app_id: str, question: str, options: list[str] | None = None, limit: int | None = None) -> FieldAnswer:
        with self._lock:
            pack = self._change(app_id)
            company = self.store.need(app_id, JobPosting).company
            a = qa.answer(question, options or [], company, self.store.answers(), self.store.profile, limit=limit)
            if qa.key_of(question) not in {qa.key_of(x.question) for x in pack.answers}:
                pack.answers.append(a)
                self._save(app_id, pack)
            return a

    # ---- documents
    def letter_text(self, app_id: str) -> str:
        pack = self.pack(app_id)
        if not pack.include_letter:
            return ""
        pr = self.store.profile
        return "\n\n".join(["Dear Hiring Manager,", *(p.text for p in pack.letter), f"{pr.letter_sign_off}\n{pr.full_name}"])

    def build(self, app_id: str) -> list[tuple[str, str, bytes]]:
        """(role, filename without type, docx bytes) for each document in the pack."""
        pack, p, pr = self.pack(app_id), self.store.need(app_id, JobPosting), self.store.profile
        if pack.applicant_name:
            pr = pr.model_copy(update={"full_name": pack.applicant_name})
        pat = self.store.settings.filename_pattern
        out, src = [], None
        if pack.variant_id:
            src, _ = self._resume(self.store.resume(pack.variant_id))
            out.append(("resume", sheet.file_name(pat, pr, p, "Resume", "docx"), apply_edits(src, pack.edits)))
        contact = " | ".join(x for x in (pr.location, pr.phone, pr.email) if x)
        if pack.include_letter and pack.letter:
            blocks = [("name", pr.full_name), ("contact", contact), ("text", f"{now().astimezone():%d %B %Y}".lstrip("0")), ("text", "Dear Hiring Manager,"),
                      *(("text", x.text) for x in pack.letter), ("text", pr.letter_sign_off), ("text", pr.full_name)]
            out.append(("cover_letter", sheet.file_name(pat, pr, p, "Cover Letter", "docx"), letter_docx(src, blocks)))
        if pack.criteria:
            blocks = [("name", pr.full_name), ("contact", contact), ("heading", f"Response to selection criteria: {p.title}")]
            for i, c in enumerate(pack.criteria, 1):
                blocks += [("heading", f"{i}. {c.criterion}"), *(("text", t.strip()) for t in c.text.split("\n") if t.strip())]
            out.append(("criteria", sheet.file_name(pat, pr, p, "Selection Criteria", "docx"), letter_docx(src, blocks)))
        return out

    def preview(self, app_id: str) -> dict:
        """PDFs of the current draft, with page counts, and a warning when edits push the résumé onto another page."""
        d = self.store.run_dir(app_id) / "06-review"
        out = {"files": [], "warnings": []}
        for f in d.glob("preview-*"):
            f.unlink()
        for role, name, data in self.build(app_id):
            pdf = self._pdf(data)
            write_atomic(d / f"preview-{role}.docx", data)
            if pdf:
                write_atomic(d / f"preview-{role}.pdf", pdf)
            out["files"].append({"role": role, "name": name, "pages": page_count(pdf) if pdf else None})
            if role == "resume" and pdf:
                src = self.store.blob(self.store.resume(self.pack(app_id).variant_id).sha256)
                if src != data:
                    was = self._pdf(src)
                    if was and page_count(was) < page_count(pdf):
                        out["warnings"].append(f"Your résumé grows from {page_count(was)} to {page_count(pdf)} pages. Reject a change or remove a line to bring it back.")
            if role == "cover_letter" and pdf and page_count(pdf) > 1:
                out["warnings"].append("The letter runs over one page.")
        if any(f["pages"] is None for f in out["files"]):
            out["warnings"].append("PDFs need Microsoft Word or LibreOffice on this computer. Word files are ready instead.")
        return out

    # ---- 06 approve
    @staticmethod
    def digest(pack: ApplicationPack) -> str:
        new = {k for k in ("mode", "salary", "applicant_name", "file_format", "recommended_variant_id") if getattr(pack, k) is None}
        return sha(json.dumps(pack.model_dump(mode="json", exclude={"produced_at", "guard_findings"} | new), sort_keys=True, ensure_ascii=False))

    def blockers(self, app_id: str) -> list[str]:
        pack = self.pack(app_id)
        out = [f"{f.where}: {f.message}" for f in pack.guard_findings if f.severity == "block"]
        n = sum(e.decision == "pending" for e in pack.edits)
        if n:
            out.append(f"Accept or reject {n} résumé change{'s' if n > 1 else ''}.")
        if not (pack.applicant_name or self.store.profile.full_name):
            out.append("Add your name under My material.")
        return out

    def approve(self, app_id: str) -> ApplicationPack:
        with self._lock:
            if self.store.row(app_id)["outcome"] in ("confirmed", "unconfirmed"):
                raise UserError("This application has already been sent.")
            pack = self.pack(app_id)
            if pack.state == "frozen" and self.approved(app_id):
                return pack
            pack = self._save(app_id, pack)               # check again with today's evidence
            stop = self.blockers(app_id)
            if stop:
                raise UserError("Before you approve: " + " ".join(stop[:4]))
            p, docs, files = self.store.need(app_id, JobPosting), [], []
            label = self.store.resume(pack.variant_id).internal_label if pack.variant_id else ""
            for role, name, data in self.build(app_id):
                pdf = self._pdf(data) if pack.file_format != "docx" else None
                if pack.file_format == "pdf" and not pdf:
                    raise UserError("A PDF needs Microsoft Word or LibreOffice on this computer. Choose the Word file instead.")
                pages = page_count(pdf) if pdf else None
                for ext, b in (("pdf", pdf), ("docx", data if pack.file_format != "pdf" else None)):
                    if b:
                        n = re.sub(r"docx$", ext, name)
                        docs.append(DocumentRef(role=role, employer_filename=n, sha256=self.store.put_blob(b), pages=pages, internal_label=label if role == "resume" else ""))
                        files.append((n, b))
            pack.documents, pack.state = docs, "frozen"
            self.store.put(app_id, pack)
            self.store.put(app_id, Approval(application_id=app_id, pack_sha256=self.digest(pack), approved_by=pack.applicant_name or self.store.profile.full_name))
            folder = self.ready_folder(app_id)
            shutil.rmtree(folder, ignore_errors=True)
            for n, b in files:
                write_atomic(folder / n, b)
            write_atomic(folder / "Copy sheet.html", sheet.render(pack, p, self.store.profile, self.letter_text(app_id)))
            self.store.index(app_id, state="approved", note="")
            self.store.event(app_id, "approved", pack_sha256=self.digest(pack))
            return pack

    def ready_folder(self, app_id: str) -> Path:
        p = self.store.need(app_id, JobPosting)
        return self.store.home / "ready" / f"{safe_filename(f'{p.company} - {p.title}')[:80].strip(' .')} {app_id[-6:]}"

    def approved(self, app_id: str) -> bool:
        """True only while the pack and its files are exactly what was approved."""
        pack, ok = self.store.get(app_id, ApplicationPack), self.store.get(app_id, Approval)
        if not pack or not ok or pack.state != "frozen" or ok.pack_sha256 != self.digest(pack):
            return False
        try:
            return all(self.store.blob(d.sha256) for d in pack.documents)
        except UserError:
            return False

    def reopen(self, app_id: str) -> None:
        with self._lock:
            self._save(app_id, self._change(app_id))

    # ---- 07 apply
    @property
    def active(self) -> str | None:
        f = self.store.home / "library/active.txt"
        return (f.read_text("utf-8").strip() or None) if f.exists() else None

    def set_active(self, app_id: str | None) -> None:
        if app_id and not self.approved(app_id):
            raise UserError("Approve this application first.")
        write_atomic(self.store.home / "library/active.txt", app_id or "")

    def form_answers(self, app_id: str, asked: list[dict]) -> list[FieldAnswer]:
        """Match questions on a live form. Approved answers first, then exact saved ones. The rest join the queue."""
        if not self.approved(app_id):
            raise UserError("Approve this application first.")
        with self._lock:
            pack, form, bank = self.pack(app_id), self._form(app_id), self.store.answers()
            company = self.store.need(app_id, JobPosting).company
            out, changed = [], False
            for x in asked[:80]:
                q, opts = str(x.get("question", "")).strip()[:500], [str(o)[:300] for o in (x.get("options") or [])][:300]
                lim = x.get("limit") if isinstance(x.get("limit"), int) and x.get("limit") > 0 else None
                if not q:
                    out.append(FieldAnswer(question=""))
                    continue
                k, oh = qa.key_of(q), qa.options_hash(opts)
                hit = next((a for a in form if qa.key_of(a.question) == k and qa.options_hash(a.options) == oh), None)
                if hit is None:
                    base = next((a for a in pack.answers if qa.key_of(a.question) == k and a.state == "ready"), None)
                    v = (qa.pick_option(base.value or "", opts) if opts else base.value) if base else None
                    if v:
                        hit = base.model_copy(update={"question": q, "options": opts, "value": v, "limit": lim})
                    else:
                        hit = qa.answer(q, opts, company, bank, self.store.profile, limit=lim)
                        if base:
                            hit.note = f"Your approved answer was \"{base.value}\". Choose the matching option."
                    if lim and hit.value and len(hit.value) > lim:
                        hit.state, hit.note = "needs_answer", f"Your answer is {len(hit.value)} characters. The form allows {lim}."
                    if hit.state in ("needs_answer", "suggested") and x.get("required", True):
                        form.append(hit)
                        changed = True
                out.append(hit)
            if changed:
                self._save_form(app_id, form)
            return out

    def log_insert(self, app_id: str, question: str, value: str) -> None:
        """What was actually put on the form, for the record."""
        self.store.event(app_id, "inserted", question=question[:300], value=value[:2000])

    def file(self, app_id: str, role: str) -> tuple[DocumentRef, bytes]:
        if not self.approved(app_id):
            raise UserError("Approve this application first.")
        docs = [d for d in self.pack(app_id).documents if d.role == role]
        want = self.pack(app_id).file_format or self.store.settings.attach
        d = next((d for d in docs if d.employer_filename.endswith(want)), docs[0] if docs else None)
        if not d:
            raise UserError("This application has no such file.")
        return d, self.store.blob(d.sha256)

    # ---- 08 record and hand off
    def retry_check(self, app_id: str) -> str:
        r = self.store.get(app_id, SubmissionRecord)
        if r and r.outcome == "confirmed":
            return "You already have a confirmation for this application. Don't send it again."
        if r and r.outcome == "unconfirmed":
            return "You may have sent this already. Check your email and the employer's site before you try again."
        return ""

    def record(self, app_id: str, outcome: str, ref: str = "", deviations: str = "", at: datetime | None = None) -> ApplicationHandoff | None:
        with self._lock:
            if outcome not in ("confirmed", "unconfirmed", "not_submitted", "abandoned"):
                raise UserError("Choose what happened.")
            prev = self.store.get(app_id, SubmissionRecord)
            if prev and prev.outcome == "confirmed":
                if outcome == "confirmed":
                    return self._handoff(app_id, prev)    # a repeat writes the same event again, never a second one
                raise UserError("This application is already confirmed.")
            if outcome == "confirmed" and len(ref.strip()) < 4:
                raise UserError("Add what confirmed it: a reference number, or \"thank-you page\" or \"email\". Without that, choose Not sure it was sent.")
            if outcome == "abandoned" and not self.approved(app_id):
                self.store.index(app_id, state="closed", outcome="abandoned")
                self.store.event(app_id, "abandoned")
                return None
            if not self.approved(app_id):
                raise UserError("Approve this application first.")
            pack = self.pack(app_id)
            changed = [x.strip() for x in deviations.splitlines() if x.strip()]
            known = {qa.key_of(a.question): norm(a.value or "") for a in pack.answers}
            for e in self.store.events(app_id):
                if e["kind"] == "inserted":
                    d = json.loads(e["detail"])
                    line = f"On the form: {d['question']} = {d['value'][:300]}"
                    if known.get(qa.key_of(d["question"])) != norm(d["value"]) and qa.classify(d["question"])[1] != "profile" and line not in changed:
                        changed.append(line)
            r = SubmissionRecord(application_id=app_id, outcome=outcome, submitted_at=(at or now()) if outcome in ("confirmed", "unconfirmed") else None,
                                 pack_sha256=self.digest(pack), confirmation_ref=ref.strip() or None, deviations=changed)
            self.store.put(app_id, r)
            self.store.event(app_id, "recorded", outcome=outcome, ref=ref.strip())
            state = {"confirmed": "done", "unconfirmed": "unconfirmed", "not_submitted": "approved", "abandoned": "closed"}[outcome]
            self.store.index(app_id, state=state, outcome="" if outcome == "not_submitted" else outcome)
            if self.active == app_id and outcome != "not_submitted":
                self.set_active(None)
            return self._handoff(app_id, r) if outcome != "not_submitted" else None

    def _handoff(self, app_id: str, r: SubmissionRecord) -> ApplicationHandoff:
        """One immutable file per event for the Application Pipeline Manager."""
        kind = {"confirmed": "application.submitted", "unconfirmed": "application.unconfirmed", "abandoned": "application.abandoned"}[r.outcome]
        eid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"jobfriend:{app_id}:{kind}:{r.pack_sha256}"))
        path = self.store.home / "outbox" / f"{eid}.json"
        if path.exists():
            return ApplicationHandoff.model_validate_json(path.read_text("utf-8"))
        ev = ApplicationHandoff(event_id=eid, event_type=kind, application_id=app_id, posting=self.store.need(app_id, JobPosting), submission=r,
                                documents=self.pack(app_id).documents if self.store.get(app_id, ApplicationPack) else [],
                                follow_up_on=(r.submitted_at + timedelta(days=10)).date() if r.submitted_at and r.outcome == "confirmed" else None)
        write_atomic(path, ev.model_dump_json(indent=1))
        return ev

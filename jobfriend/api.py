"""Local web server: the Gradio interface, the copy sheets and a small bridge for the browser helper."""
from __future__ import annotations

import hmac
import re
from datetime import date
from typing import Any, Literal
from urllib.parse import quote, urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import choose, intake, quick, sheet
from .contracts import ApplicationPack, JobPosting, Salary
from .service import Service
from .store import UserError

MIME = {"pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
LOCAL = {"127.0.0.1", "localhost"}


class LocalOnly:
    """Refuse other hosts (DNS rebinding) and requests sent by other web pages."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            hd = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
            host, origin, path = hd.get("host", ""), hd.get("origin"), scope["path"]
            bridge = path.startswith("/bridge/")
            ok = (urlsplit(f"//{host}").hostname or "") in LOCAL
            if origin and ok:
                ext = re.fullmatch(r"chrome-extension://[a-p]{32}", origin)
                ok = bool(ext) if bridge else origin in (f"http://{host}",)
            if bridge and not origin:                     # a browser always sends an Origin on POST
                ok = False
            if ok and hd.get("sec-fetch-site") == "cross-site" and not bridge and hd.get("sec-fetch-mode") != "navigate":
                ok = False
            if not ok:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                    return
                await JSONResponse({"detail": "Only this computer can use JobFriend."}, 403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


class Asked(BaseModel):
    question: str = Field(max_length=2000)
    options: list[str] = Field(default_factory=list, max_length=400)
    limit: int | None = None
    required: bool = True


class Form(BaseModel):
    application_id: str
    questions: list[Asked] = Field(max_length=100)


class Inserted(BaseModel):
    application_id: str
    question: str = Field(max_length=2000)
    value: str = Field(max_length=10000)


class Capture(BaseModel):
    url: str = Field(max_length=4000)
    html: str = Field(max_length=4_000_000)


class FileAsk(BaseModel):
    application_id: str
    role: str


class Empty(BaseModel):
    pass


class App(BaseModel):
    application_id: str = Field(max_length=100)


class NewJob(BaseModel):
    title: str = Field("", max_length=300)
    company: str = Field("", max_length=300)
    description: str = Field("", max_length=100_000)
    url: str | None = Field(None, max_length=4000)
    salary_text: str | None = Field(None, max_length=300)
    location: str | None = Field(None, max_length=200)
    external_id: str | None = Field(None, max_length=200)


class Fields(BaseModel):
    title: str | None = Field(None, max_length=200)
    company: str | None = Field(None, max_length=160)
    location: str | None = Field(None, max_length=200)
    salary_text: str | None = Field(None, max_length=200)
    work_type: str | None = Field(None, max_length=80)
    description: str | None = Field(None, max_length=100_000)


class Analyse(BaseModel):
    text: str = Field(max_length=200_000)
    url: str | None = Field(None, max_length=4000)
    pick: int | None = Field(None, ge=0, le=500)
    given: Fields | None = None
    application_id: str | None = Field(None, max_length=100)


class Recommend(App):
    feed: Literal["AI", "PM", "GRC"] | None = None
    alert_resume: str | None = Field(None, max_length=300)


class MapResume(BaseModel):
    resume_name: str = Field(max_length=300)
    variant_id: str = Field(max_length=100)


class AddResume(BaseModel):
    name: str = Field(max_length=260)
    data_b64: str = Field(max_length=20_000_000)


class Folders(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=50)
    remove: str | None = Field(None, max_length=20)
    browse_root: str | None = Field(None, max_length=1000)


class Refresh(BaseModel):
    download: bool = False                                # read files that are only in OneDrive, which downloads them
    manual: bool = False                                  # you pressed the button, so an empty folder is taken at its word


class Search(BaseModel):
    query: str = Field("", max_length=300)
    folder: str | None = Field(None, max_length=20)
    role: str | None = Field(None, max_length=60)
    base: bool = False
    limit: int = Field(50, ge=1, le=500)


class Mark(BaseModel):
    id: str = Field(max_length=40)
    base: bool | None = None
    include: bool | None = None


class Named(BaseModel):
    name: str = Field(max_length=300)


class Chosen(BaseModel):
    id: str = Field(max_length=100)


class Person(App):
    person_id: str = Field(max_length=40)
    follow_up_on: date


class MessageUpdate(BaseModel):
    n: int = Field(ge=1)
    what: Literal["replied", "closed", "again"]


class Prepare(App):
    variant_id: str = Field(max_length=100)
    salary: Salary | None = None
    applicant_name: str = Field("", max_length=200)
    file_format: Literal["docx", "pdf"] = "docx"
    duplicate_reason: str = Field("", max_length=500)


class Approve(App):
    pack_sha256: str = Field(pattern="^[0-9a-f]{64}$")


def create_app(svc: Service, ui: bool = True) -> FastAPI:
    app = FastAPI(title="JobFriend", docs_url=None, redoc_url=None, openapi_url=None)
    store = svc.store

    @app.exception_handler(UserError)
    async def _user(_, e: UserError):
        return JSONResponse({"detail": str(e)}, 400)

    def paired(authorization: str = Header(""), origin: str = Header("")) -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {store.token}".encode()):
            raise HTTPException(401, "Wrong pairing code. Copy it again from JobFriend, under My material, or run: companion.cmd pair")
        if not store.trusts(origin):
            raise HTTPException(403, "Another extension is already paired. To switch to this one, run: companion.cmd pair")

    def mine(app_id: str) -> None:
        if app_id != svc.active:
            raise HTTPException(409, "You've switched to another application in JobFriend. Refresh the helper.")

    # ---- pages for this computer's own browser
    @app.get("/sheet/{app_id}", response_class=HTMLResponse)
    def copy_sheet(app_id: str):
        if not svc.approved(app_id):
            raise UserError("Approve this application first.")
        pack, p = store.need(app_id, ApplicationPack), store.need(app_id, JobPosting)
        return HTMLResponse(sheet.render(pack, p, store.profile, svc.letter_text(app_id), lambda d: f"/document/{app_id}/{d.sha256}"),
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    @app.get("/document/{app_id}/{digest}")
    def document(app_id: str, digest: str):
        d = next((d for d in store.need(app_id, ApplicationPack).documents if d.sha256 == digest), None)
        if not d:
            raise UserError("That file is not part of this application.")
        return _file(store.blob(digest), d.employer_filename, "attachment")

    @app.get("/preview/{app_id}/{role}")
    def preview(app_id: str, role: str):
        if role not in ("resume", "cover_letter", "criteria"):
            raise UserError("No such document.")
        d = store.run_dir(app_id) / "06-review"
        f = next((d / f"preview-{role}.{x}" for x in ("pdf", "docx") if (d / f"preview-{role}.{x}").exists()), None)
        if not f:
            raise UserError("Press Build preview first.")
        return _file(f.read_bytes(), f.name, "inline")

    def _file(data: bytes, name: str, how: str) -> Response:
        return Response(data, media_type=MIME.get(name.rsplit(".", 1)[-1], "application/octet-stream"),
                        headers={"Content-Disposition": f"{how}; filename*=UTF-8''{quote(name)}", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})

    # ---- browser helper. POST only, paired, and limited to the one approved application you are working on
    def pack_json() -> dict[str, Any]:
        i = svc.active
        if not i or not svc.approved(i):
            return {"active": False}
        pack, p, pr = store.need(i, ApplicationPack), store.need(i, JobPosting), store.profile
        first, _, last = pr.full_name.partition(" ")
        prof = [("Full name", pr.full_name), ("First name", first), ("Last name", last), ("Email", pr.email), ("Phone", pr.phone), ("Location", pr.location), ("LinkedIn", pr.linkedin)]
        items = [{"group": "This job", "question": a.question, "value": a.value} for a in pack.answers if a.state == "ready" and not a.common]
        items += [{"group": "This job", "question": a.question, "value": a.value} for a in svc._form(i) if a.state == "ready"]
        items += [{"group": "Criteria", "question": c.criterion, "value": c.text} for c in pack.criteria]
        if pack.include_letter:
            items.append({"group": "This job", "question": "Cover letter", "value": svc.letter_text(i)})
        items += [{"group": "Common", "question": a.question, "value": a.value} for a in pack.answers if a.state == "ready" and a.common]
        items += [{"group": "Your details", "question": k, "value": v} for k, v in prof if v]
        want = store.settings.attach
        files = {}
        for d in pack.documents:
            if d.role not in files or d.employer_filename.endswith(want):
                files[d.role] = d.employer_filename
        return {"active": True, "application_id": i, "title": p.title, "company": p.company, "apply_url": p.apply_url, "items": items,
                "files": [{"role": r, "name": n} for r, n in files.items()], "warning": svc.retry_check(i), "mode": pack.mode, "salary": pack.salary.model_dump() if pack.salary else None, "pack_sha256": svc.digest(pack),
                "documents": quick.files(pack)}

    @app.post("/bridge/pack", dependencies=[Depends(paired)])
    def bridge_pack(_: Empty):
        return pack_json()

    @app.post("/bridge/match", dependencies=[Depends(paired)])
    def bridge_match(f: Form):
        mine(f.application_id)
        return [{"question": a.question, "value": a.value if a.state == "ready" else None, "state": a.state, "note": a.note} for a in
                svc.form_answers(f.application_id, [q.model_dump() for q in f.questions])]

    @app.post("/bridge/file", dependencies=[Depends(paired)])
    def bridge_file(f: FileAsk):
        mine(f.application_id)
        d, data = svc.file(f.application_id, f.role)
        r = _file(data, d.employer_filename, "attachment")
        r.headers["X-JobFriend-SHA256"] = d.sha256
        return r

    @app.post("/bridge/inserted", dependencies=[Depends(paired)])
    def bridge_inserted(x: Inserted):
        mine(x.application_id)
        svc.log_insert(x.application_id, x.question, x.value)
        return {"ok": True}

    @app.post("/bridge/capture", dependencies=[Depends(paired)])
    def bridge_capture(c: Capture):
        if intake.platform_of(c.url) in intake.HANDS_OFF:
            raise UserError("SEEK and LinkedIn don't allow automated access. Copy the ad and paste it into JobFriend.")
        if not c.url.startswith(("http://", "https://")):
            raise UserError("That is not a web page.")
        i, message = svc.add(intake.from_html(c.html, c.url))
        return {"message": message, "application_id": i, "job": quick.job_json(svc, i)}

    # ---- FormFriend's short path. Each route only checks the request and calls quick.py
    @app.post("/bridge/status", dependencies=[Depends(paired)])
    def bridge_status(_: Empty):
        return quick.status(svc)

    @app.post("/bridge/job", dependencies=[Depends(paired)])
    def bridge_job(j: NewJob):
        i, message = quick.add_job(svc, **j.model_dump())
        return {"message": message, "application_id": i, "job": quick.job_json(svc, i)}

    @app.post("/bridge/analyse", dependencies=[Depends(paired)])
    def bridge_analyse(a: Analyse):
        return quick.analyse(svc, a.text, a.url, a.pick, a.given.model_dump(exclude_none=True) if a.given else None, a.application_id)

    @app.post("/bridge/job-info", dependencies=[Depends(paired)])
    def bridge_job_info(a: App):
        return quick.job_info(svc, a.application_id)

    @app.post("/bridge/recommend", dependencies=[Depends(paired)])
    def bridge_recommend(r: Recommend):
        return quick.recommend(svc, r.application_id, r.feed, r.alert_resume)

    @app.post("/bridge/map-resume", dependencies=[Depends(paired)])
    def bridge_map(m: MapResume):
        quick.set_mapping(svc, m.resume_name, m.variant_id)
        return quick.status(svc)

    @app.post("/bridge/add-resume", dependencies=[Depends(paired)])
    def bridge_add_resume(r: AddResume):
        return quick.add_resume(svc, r.name, r.data_b64)

    # ---- the résumé library. Paths come from you, through the paired extension, and only folders you add are read
    @app.post("/bridge/library", dependencies=[Depends(paired)])
    def bridge_library(_: Empty):
        return svc.library.state()

    @app.post("/bridge/library-refresh", dependencies=[Depends(paired)])
    def bridge_library_refresh(r: Refresh):
        return {"started": svc.library.start(r.download, r.manual), "library": svc.library.state()}

    @app.post("/bridge/library-folders", dependencies=[Depends(paired)])
    def bridge_library_folders(f: Folders):
        for p in f.add:
            svc.library.add_folder(p)
        if f.remove:
            svc.library.remove_folder(f.remove)
        if f.browse_root is not None:
            svc.library.set_browse_root(f.browse_root)
        if f.add:
            svc.library.start()
        return svc.library.state()

    @app.post("/bridge/library-search", dependencies=[Depends(paired)])
    def bridge_library_search(s: Search):
        return svc.library.search(**s.model_dump())

    @app.post("/bridge/library-text", dependencies=[Depends(paired)])
    def bridge_library_text(c: Chosen):
        return svc.library.text(c.id)

    @app.post("/bridge/library-mark", dependencies=[Depends(paired)])
    def bridge_library_mark(m: Mark):
        svc.library.mark(m.id, m.base, m.include)
        return svc.library.state()

    @app.post("/bridge/library-forget-base", dependencies=[Depends(paired)])
    def bridge_library_forget(n: Named):
        svc.library.forget_base(n.name)
        return svc.library.state()

    @app.post("/bridge/library-compare", dependencies=[Depends(paired)])
    def bridge_library_compare(a: App):
        return quick.compare(svc, a.application_id)

    @app.post("/bridge/resume-option", dependencies=[Depends(paired)])
    def bridge_resume_option(c: Chosen):
        return quick.entry(svc, c.id)

    @app.post("/bridge/choose-file", dependencies=[Depends(paired)])
    def bridge_choose_file(_: Empty):
        path = choose.choose("file", svc.library.browse_root())
        return {"resume": quick.take_file(svc, path) if path else None}

    @app.post("/bridge/choose-folder", dependencies=[Depends(paired)])
    def bridge_choose_folder(_: Empty):
        return {"path": choose.choose("folder", svc.library.browse_root())}

    # ---- who you know. Nothing here sends a message or contacts LinkedIn
    @app.post("/bridge/people", dependencies=[Depends(paired)])
    def bridge_people(_: Empty):
        return svc.people.state()

    @app.post("/bridge/people-load", dependencies=[Depends(paired)])
    def bridge_people_load(r: AddResume):
        return svc.people.load(r.name, quick.unpack(r.data_b64))

    @app.post("/bridge/people-known", dependencies=[Depends(paired)])
    def bridge_people_known(a: App):
        return svc.people.known(a.application_id, store.need(a.application_id, JobPosting))

    @app.post("/bridge/people-sent", dependencies=[Depends(paired)])
    def bridge_people_sent(p: Person):
        return svc.people.record(p.application_id, store.need(p.application_id, JobPosting), p.person_id, p.follow_up_on)

    @app.post("/bridge/people-update", dependencies=[Depends(paired)])
    def bridge_people_update(m: MessageUpdate):
        return svc.people.update(m.n, m.what)

    @app.post("/bridge/people-forget", dependencies=[Depends(paired)])
    def bridge_people_forget(_: Empty):
        return svc.people.forget()

    @app.post("/bridge/prepare", dependencies=[Depends(paired)])
    def bridge_prepare(r: Prepare):
        return quick.prepare(svc, r.application_id, r.variant_id, r.salary, r.applicant_name, r.file_format, r.duplicate_reason)

    @app.post("/bridge/approve", dependencies=[Depends(paired)])
    def bridge_approve(r: Approve):
        return quick.approve(svc, r.application_id, r.pack_sha256)

    if not ui:
        @app.get("/", response_class=HTMLResponse)
        def running():
            return "<!doctype html><title>JobFriend</title><p>JobFriend is running. Open FormFriend in your browser's side panel.</p>"

    if ui:
        import gradio as gr

        from .ui import CSS, build, theme
        app = gr.mount_gradio_app(app, build(svc), path="/", css=CSS, theme=theme(), footer_links=[], show_error=True, ssr_mode=False)
    app.add_middleware(LocalOnly)
    return app

"""Local web server: the Gradio interface, the copy sheets and a small bridge for the browser helper."""
from __future__ import annotations

import hmac
import re
from typing import Any
from urllib.parse import quote, urlsplit

import gradio as gr
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from . import intake, sheet
from .contracts import ApplicationPack, JobPosting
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


def create_app(svc: Service, ui: bool = True) -> FastAPI:
    app = FastAPI(title="JobFriend", docs_url=None, redoc_url=None, openapi_url=None)
    store = svc.store

    @app.exception_handler(UserError)
    async def _user(_, e: UserError):
        return JSONResponse({"detail": str(e)}, 400)

    def paired(authorization: str = Header("")) -> None:
        if not hmac.compare_digest(authorization.encode(), f"Bearer {store.token}".encode()):
            raise HTTPException(401, "Wrong pairing code. Copy it again from JobFriend, under My material.")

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
                "files": [{"role": r, "name": n} for r, n in files.items()], "warning": svc.retry_check(i)}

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
        return _file(data, d.employer_filename, "attachment")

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
        return {"message": svc.add(intake.from_html(c.html, c.url))[1]}

    if ui:
        from .ui import CSS, build, theme
        app = gr.mount_gradio_app(app, build(svc), path="/", css=CSS, theme=theme(), footer_links=[], show_error=True, ssr_mode=False)
    app.add_middleware(LocalOnly)
    return app

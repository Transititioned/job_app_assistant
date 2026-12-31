"""Command line: python -m jobfriend [serve|demo|doctor|...]"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import threading
import webbrowser
from pathlib import Path


def _utf8() -> None:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")


def _serve(svc, port: int, open_browser: bool, headless: bool = False) -> None:
    os.environ.setdefault("GRADIO_ANALYTICS_ENABLED", "False")
    os.environ.setdefault("GRADIO_TEMP_DIR", str(svc.store.home / "tmp"))       # uploads stay in your own folder
    import socket

    import uvicorn

    from .api import create_app
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", port)) == 0:
            sys.exit(f"Port {port} is in use. JobFriend may already be open at http://127.0.0.1:{port}. Otherwise choose another with --port.")
    url = f"http://127.0.0.1:{port}"
    print(f"JobFriend is running at {url}\nYour files: {svc.store.home}\nPress Ctrl+C to stop.")
    if headless:
        from . import quick
        r = quick.status(svc)["rules"]
        print(f"Résumé rules: {r['source'] if r['ok'] else r['error']}\nPairing code for FormFriend: {svc.store.token}")
    if open_browser:
        threading.Timer(1.5, webbrowser.open, [url]).start()
    uvicorn.run(create_app(svc, ui=not headless), host="127.0.0.1", port=port, log_level="warning")


def seed_demo(svc, prepare: bool = False) -> None:
    from . import answers, demo, library
    st = svc.store
    st.save_profile(demo.PROFILE)
    for name, d, label, use in demo.RESUMES:
        library.import_resume(st, name, demo.resume(d), label, use)
    library.confirm(st, [e.evidence_id for e in st.evidence()])
    for q, v, r in demo.ANSWERS:
        answers.remember(st, q, v, reuse=r)
    ids = [i for i, _ in svc.add_text(demo.ADS) if i]
    if prepare:
        svc.prepare_batch(ids)


def doctor(svc) -> int:
    from .docx_edit import find_office
    from .llm import get_provider
    st = svc.store
    office = find_office()
    word = os.name == "nt" and any(Path(os.environ.get(v, "C:\\"), "Microsoft Office", "root", "Office16", "WINWORD.EXE").exists() for v in ("ProgramFiles", "ProgramFiles(x86)"))
    rows = [("Your files", str(st.home), True), ("Python", sys.version.split()[0], sys.version_info >= (3, 11)),
            ("PDF maker", "Microsoft Word" if word else office or "none found. Install LibreOffice, or send Word files", bool(word or office)),
            ("Résumés", str(len(st.resumes())), bool(st.resumes())), ("Confirmed facts", str(len(st.evidence(True))), bool(st.evidence(True)))]
    try:
        p = get_provider(st.settings)
        rows.append(("AI wording", f"{p.name}, {p.model}" if p else "off", True))
    except Exception as e:
        rows.append(("AI wording", str(e), False))
    for k, v, ok in rows:
        print(f"{'ok  ' if ok else 'todo'}  {k}: {v}")
    return 0


def main(argv: list[str] | None = None) -> int:
    _utf8()
    from .contracts import CONTRACTS
    from .service import STATES, Service
    from .store import Store, UserError
    a = argparse.ArgumentParser(prog="jobfriend", description="Prepare job applications on your own computer.")
    a.add_argument("--home", help="folder for your files (default: JOBFRIEND_HOME, or JobFriend in your home folder)")
    sub = a.add_subparsers(dest="cmd")
    for n, t in (("serve", "open the app (default)"), ("demo", "open the app with fictional data in a separate folder")):
        s = sub.add_parser(n, help=t)
        s.add_argument("--port", type=int, default=7865)
        s.add_argument("--no-browser", action="store_true")
        if n == "demo":
            s.add_argument("--reset", action="store_true", help="start the demo data again")
    s = sub.add_parser("companion", help="run in the background for FormFriend, with no page of its own")
    s.add_argument("--port", type=int, default=7865)
    sub.add_parser("pair", help="make a new pairing code and forget the paired extension")
    s = sub.add_parser("use-rules", help="read the résumé rules from your job_alerter folder")
    s.add_argument("folder")
    sub.add_parser("doctor", help="check the set-up")
    sub.add_parser("list", help="list applications")
    s = sub.add_parser("import-resume", help="add Word résumés")
    s.add_argument("files", nargs="+")
    s = sub.add_parser("add", help="add ads from files, or from the inbox folder")
    s.add_argument("files", nargs="*")
    s = sub.add_parser("prepare", help="prepare every new job, or the IDs given")
    s.add_argument("ids", nargs="*")
    s = sub.add_parser("schemas", help="write the JSON schemas for the contracts")
    s.add_argument("folder")
    o = a.parse_args(argv)
    cmd = o.cmd or "serve"
    try:
        if cmd == "schemas":
            Path(o.folder).mkdir(parents=True, exist_ok=True)
            for c in CONTRACTS:
                Path(o.folder, f"{c.SCHEMA}-{c.VERSION}.json").write_text(json.dumps(c.model_json_schema(), indent=1) + "\n", "utf-8")
            return 0
        if cmd == "demo":
            home = Path(o.home or Path.home() / "JobFriend-demo")
            if o.reset and (home / ".demo").exists():
                shutil.rmtree(home)
            if home.exists() and any(home.iterdir()) and not (home / ".demo").exists():
                raise UserError(f"{home} has other files in it. Choose another folder with --home.")
            svc = Service(Store(home))
            if not (home / ".demo").exists():
                seed_demo(svc)
                (home / ".demo").write_text("fictional data", "utf-8")
            _serve(svc, o.port, not o.no_browser)
            return 0
        svc = Service(Store(o.home))
        if cmd == "serve":
            _serve(svc, getattr(o, "port", 7865), not getattr(o, "no_browser", False))
        elif cmd == "companion":
            _serve(svc, o.port, False, headless=True)
        elif cmd == "pair":
            print(f"New pairing code for FormFriend: {svc.store.reset_token()}")
        elif cmd == "use-rules":
            from . import quick, rules
            r = rules.connect(svc.store, o.folder)
            print(f"Using {len(r.rules)} résumé rules from {r.source}")
            for n in r.resume_names:
                v = quick.resolve(svc, n)
                print(f"  {n}: {svc.store.resume(v).original_name if v else 'not in the catalogue yet. Add it, or choose a match, in FormFriend'}")
        elif cmd == "doctor":
            return doctor(svc)
        elif cmd == "import-resume":
            from .library import import_resume
            for f in o.files:
                r = import_resume(svc.store, Path(f).name, Path(f).read_bytes())
                print(f"{r.internal_label}: {len(r.evidence_ids)} facts. Confirm them in the app.")
        elif cmd == "add":
            for _, m in ([x for f in o.files for x in svc.add_file(f)] if o.files else svc.read_inbox()) or [(None, "No new files in the inbox.")]:
                print(m)
        elif cmd == "prepare":
            ids = o.ids or [r["id"] for r in svc.store.rows() if r["state"] == "new"]
            for i, m in svc.prepare_batch(ids):
                print(f"{i}: {m or 'ready to review'}")
        elif cmd == "list":
            for r in svc.store.rows():
                print(f"{STATES.get(r['state'], r['state']):16}{r['fit'] or 0:>4}%  {r['title']}, {r['company']}  [{r['id']}]")
    except UserError as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

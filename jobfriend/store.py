"""Local storage. JSON contracts on disk, a small SQLite index, and an archive keyed by file hash."""
from __future__ import annotations

import json
import os
import re
import secrets
import sqlite3
import tempfile
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel

from .contracts import (AnswerBankEntry, ApplicationPack, Approval, Assessment, EvidenceItem, JobPosting, Profile, ResumeVariant,
                        Settings, SubmissionRecord, now)
from .text import sha

M = TypeVar("M", bound=BaseModel)
REPO = Path(__file__).resolve().parents[1]
STAGE = {JobPosting: "01-intake/posting.json", Assessment: "02-assess/assessment.json", ApplicationPack: "04-draft/pack.json",
         Approval: "06-review/approval.json", SubmissionRecord: "08-archive/submission.json"}


class UserError(Exception):
    """A message that is safe and useful to show to the person."""


def default_home() -> Path:
    return Path(os.environ.get("JOBFRIEND_HOME") or Path.home() / "JobFriend")


def write_atomic(path: Path, data: str | bytes) -> None:
    """A crash leaves the old file, never half a file. Pattern from process_mapper's Store."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data.encode("utf-8") if isinstance(data, str) else data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Store:
    def __init__(self, home: Path | str | None = None):
        self.home = Path(home or default_home()).expanduser().resolve()
        if (REPO / ".git").exists() and (self.home == REPO or REPO in self.home.parents):
            raise UserError(f"JOBFRIEND_HOME ({self.home}) is inside the public repository. Choose a folder outside {REPO}.")
        for d in ("library/evidence", "library/resumes", "library/answers", "runs", "archive", "outbox", "inbox", "ready"):
            (self.home / d).mkdir(parents=True, exist_ok=True)
        if os.name == "posix":
            os.chmod(self.home, 0o700)
        with self._db() as db:
            db.executescript("""PRAGMA journal_mode=WAL;
              CREATE TABLE IF NOT EXISTS applications(id TEXT PRIMARY KEY, title TEXT, company TEXT, state TEXT, outcome TEXT,
                fit INTEGER, recommendation TEXT, priority INTEGER DEFAULT 0, note TEXT DEFAULT '', created_at TEXT, updated_at TEXT);
              CREATE TABLE IF NOT EXISTS events(n INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT, at TEXT, kind TEXT, detail TEXT);""")

    def _db(self) -> sqlite3.Connection:
        class Conn(sqlite3.Connection):
            def __exit__(self, *a):                       # close as well as commit, so Windows can move the file
                super().__exit__(*a)
                self.close()
        c = sqlite3.connect(self.home / "ledger.db", timeout=15, factory=Conn)
        c.row_factory = sqlite3.Row
        return c

    # ---- small files
    def _load(self, path: Path, cls: type[M]) -> M | None:
        return cls.model_validate_json(path.read_text("utf-8")) if path.exists() else None

    def _save(self, path: Path, model: BaseModel) -> None:
        write_atomic(path, model.model_dump_json(indent=1))

    @property
    def profile(self) -> Profile:
        return self._load(self.home / "library/profile.json", Profile) or Profile()

    def save_profile(self, p: Profile) -> None:
        self._save(self.home / "library/profile.json", p)

    @property
    def settings(self) -> Settings:
        return self._load(self.home / "library/settings.json", Settings) or Settings()

    def save_settings(self, s: Settings) -> None:
        self._save(self.home / "library/settings.json", s)

    @property
    def token(self) -> str:
        p = self.home / "library/pairing.txt"
        if not p.exists():
            write_atomic(p, secrets.token_urlsafe(24))
        return p.read_text("utf-8").strip()

    def reset_token(self) -> str:
        """A new code also forgets the paired extension, so the next one to use the code becomes the trusted one."""
        for f in ("pairing.txt", "extension.txt"):
            (self.home / "library" / f).unlink(missing_ok=True)
        return self.token

    def trusts(self, origin: str) -> bool:
        """The first extension that shows the right code is trusted. Any other is refused, even with the code."""
        p = self.home / "library/extension.txt"
        if not p.exists():
            write_atomic(p, origin)
        return p.read_text("utf-8").strip() == origin

    # ---- library
    def _all(self, sub: str, cls: type[M]) -> list[M]:
        return [cls.model_validate_json(p.read_text("utf-8")) for p in sorted((self.home / "library" / sub).glob("*.json"))]

    def evidence(self, confirmed_only: bool = False) -> list[EvidenceItem]:
        return [e for e in self._all("evidence", EvidenceItem) if not confirmed_only or e.status == "confirmed"]

    def save_evidence(self, e: EvidenceItem) -> None:
        self._save(self.home / "library/evidence" / f"{self._id(e.evidence_id)}.json", e)

    def resumes(self) -> list[ResumeVariant]:
        return self._all("resumes", ResumeVariant)

    def resume(self, vid: str) -> ResumeVariant:
        r = self._load(self.home / "library/resumes" / f"{self._id(vid)}.json", ResumeVariant)
        if not r:
            raise UserError(f"Résumé {vid} is not in the library.")
        return r

    def save_resume(self, r: ResumeVariant) -> None:
        self._save(self.home / "library/resumes" / f"{self._id(r.variant_id)}.json", r)

    def delete_resume(self, vid: str) -> None:
        (self.home / "library/resumes" / f"{self._id(vid)}.json").unlink(missing_ok=True)

    def answers(self) -> list[AnswerBankEntry]:
        return self._all("answers", AnswerBankEntry)

    def save_answer(self, a: AnswerBankEntry) -> None:
        self._save(self.home / "library/answers" / f"{self._id(a.answer_id)}.json", a)

    def delete_answer(self, aid: str) -> None:
        (self.home / "library/answers" / f"{self._id(aid)}.json").unlink(missing_ok=True)

    # ---- archive
    def put_blob(self, data: bytes) -> str:
        h = sha(data)
        p = self.home / "archive" / h
        if not p.exists():
            write_atomic(p, data)
        return h

    def blob(self, h: str) -> bytes:
        if not re.fullmatch(r"[0-9a-f]{64}", h):
            raise UserError("Not an archive ID.")
        p = self.home / "archive" / h
        if not p.exists():
            raise UserError("That file is not in the archive.")
        data = p.read_bytes()
        if sha(data) != h:
            raise UserError(f"Archived file {h[:12]} has changed on disk.")
        return data

    # ---- applications
    @staticmethod
    def _id(i: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,90}", i):
            raise UserError(f"Bad ID {i!r}.")
        return i

    def run_dir(self, app_id: str) -> Path:
        return self.home / "runs" / self._id(app_id)

    def get(self, app_id: str, cls: type[M]) -> M | None:
        return self._load(self.run_dir(app_id) / STAGE[cls], cls)

    def need(self, app_id: str, cls: type[M]) -> M:
        m = self.get(app_id, cls)
        if m is None:
            raise UserError("That application has not reached this step yet.")
        return m

    def put(self, app_id: str, model: BaseModel) -> None:
        self._save(self.run_dir(app_id) / STAGE[type(model)], model)

    def drop(self, app_id: str, cls: type[BaseModel]) -> None:
        (self.run_dir(app_id) / STAGE[cls]).unlink(missing_ok=True)

    def index(self, app_id: str, **fields) -> None:
        with self._db() as db:
            t = now().isoformat()
            db.execute("INSERT OR IGNORE INTO applications(id, created_at, updated_at) VALUES(?,?,?)", (app_id, t, t))
            fields["updated_at"] = t
            db.execute(f"UPDATE applications SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), app_id))

    def rows(self) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM applications ORDER BY priority DESC, created_at DESC, rowid DESC")]

    def row(self, app_id: str) -> dict:
        with self._db() as db:
            r = db.execute("SELECT * FROM applications WHERE id=?", (app_id,)).fetchone()
        if not r:
            raise UserError("No such application.")
        return dict(r)

    def event(self, app_id: str, kind: str, **detail) -> None:
        with self._db() as db:
            db.execute("INSERT INTO events(application_id, at, kind, detail) VALUES(?,?,?,?)",
                       (app_id, now().isoformat(), kind, json.dumps(detail, ensure_ascii=False)))

    def events(self, app_id: str) -> list[dict]:
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT * FROM events WHERE application_id=? ORDER BY n", (app_id,))]

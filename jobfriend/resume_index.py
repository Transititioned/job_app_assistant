"""Your résumé folders, indexed on this computer. Rules and hashes only: no AI, and nothing is ever written to your folders.

One database in JobFriend's own folder holds a separate index for each résumé folder, so a folder can be refreshed, fail or be removed without
touching the others. What a document says is stored once per file hash, however many copies there are. Parsing is library.py's, matching is
assess.py's, and role families come from JobAlerter's rules.
"""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path

from rapidfuzz import fuzz

from . import assess, rules
from .contracts import EvidenceItem, JobPosting, ResumeVariant, now
from .docx_edit import Para, open_doc, paragraphs
from .library import PERIOD, guess_keywords, parse_paras, section_of
from .store import Store, UserError
from .text import TECH, TITLE_WORDS, norm, sha, terms, words

VERSION = 1                                               # raise it when reading or classifying changes: every file is then read again
READS = (".docx", ".pdf")
OLD = (".doc", ".docm", ".dot", ".dotx", ".rtf", ".odt")
TEMP = re.compile(r"(?i)^(~|\.)|\.(tmp|wbk|asd|lnk)$|^desktop\.ini$")
BIGGEST = 25_000_000
ONLINE = 0x1000 | 0x40000 | 0x400000                      # Windows: offline, or downloaded when opened
# Only for titles JobAlerter's rules have no family for.
MORE_ROLES = (("PROGRAM_MANAGER", ("program manager", "programme manager", "program director", "program")), ("PROJECT_MANAGER", ("project manager", "project lead", "project director", "pm")),
              ("BUSINESS_ANALYST", ("business analyst", "ba")), ("DELIVERY", ("delivery manager", "delivery lead", "scrum master", "agile coach")))
CV_NAME = re.compile(r"\b(resume|resumes|cv|curriculum vitae)\b")
LETTER_NAME = re.compile(r"\b(cover|covering) ?(letter|let|note)?\b|\bexpression of interest\b|\beoi\b")
OTHER_NAME = re.compile(r"\b(position description|job description|role description|pd|jd|selection criteria|statement of claims|ksc|references?|referees?|certificate|transcript|contract|invoice|"
                        r"offer|interview|checklist|job ad)\b")
SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS folders(n INTEGER PRIMARY KEY, id TEXT UNIQUE, path TEXT, state TEXT DEFAULT 'new', error TEXT DEFAULT '', refreshed_at TEXT);
CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, folder_id TEXT, rel TEXT, name TEXT, size INTEGER, mtime INTEGER, sha TEXT, present INTEGER DEFAULT 1, online INTEGER DEFAULT 0,
  problem TEXT DEFAULT '', include INTEGER, base INTEGER DEFAULT 0, UNIQUE(folder_id, rel));
CREATE INDEX IF NOT EXISTS files_sha ON files(sha);
CREATE TABLE IF NOT EXISTS docs(sha TEXT PRIMARY KEY, version INTEGER, kind TEXT, why TEXT, format TEXT, text TEXT, titles TEXT, roles TEXT DEFAULT '[]', skills TEXT, warnings TEXT);
CREATE TABLE IF NOT EXISTS passages(sha TEXT, n INTEGER, kind TEXT, text TEXT, employer TEXT, role TEXT, period TEXT, PRIMARY KEY(sha, n));
CREATE TABLE IF NOT EXISTS newer(old TEXT PRIMARY KEY, new TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(sha UNINDEXED, name, roles, skills, body, tokenize='porter unicode61 remove_diacritics 2');
CREATE VIEW IF NOT EXISTS resumes AS SELECT f.*, d.kind, d.why, d.format, d.roles, d.skills, o.n AS folder_n, o.path AS folder FROM files f JOIN docs d ON d.sha=f.sha JOIN folders o ON o.id=f.folder_id
  WHERE f.present=1 AND coalesce(f.include, d.kind='resume');
"""


@dataclass
class Seen:
    path: str
    name: str
    size: int
    mtime: int
    online: bool


def _long(p: str) -> str:
    """Windows refuses ordinary paths past about 260 characters, which OneDrive folders reach."""
    if os.name != "nt" or len(p) < 240 or p.startswith("\\\\?\\"):
        return p
    return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p


def _why(e: OSError) -> str:
    if 358 <= (getattr(e, "winerror", None) or 0) <= 404:
        return "OneDrive couldn't supply this file. Check that OneDrive is running and signed in"
    if isinstance(e, PermissionError):
        return "Windows wouldn't let this file be read. It may be open in another program"
    return f"Couldn't be read: {e.strerror or e}"


# ---- reading one document
def _pdf_paras(data: bytes) -> list[Para]:
    from pypdf import PdfReader
    try:
        lines = [x.strip() for p in PdfReader(io.BytesIO(data)).pages for x in (p.extract_text() or "").split("\n")]
    except Exception as e:
        raise UserError("This PDF couldn't be opened. It may be damaged or locked with a password") from e
    out: list[Para] = []
    for t in filter(None, lines):
        bullet = bool(re.match(r"[•▪◦‣·\-–]\s", t))
        last = out[-1] if out else None
        if last and not bullet and not last.text.endswith((".", ":")) and (last.bullet or len(last.text) > 70) and not PERIOD.search(t) and not section_of(Para(0, None, t, False, 0, "", t.isupper(), 0, False)):
            last.text += " " + t                          # a wrapped line
        else:
            out.append(Para(len(out), None, t, bullet, 0, "", False, 0, False))
    return out


def kind_of(name: str, paras: list[Para]) -> tuple[str, str]:
    """resume, cover_letter or other, and why. Structure decides; the file name only tips the balance."""
    n = norm(os.path.splitext(name)[0].replace("_", " "))
    text = [p.text.strip() for p in paras if p.text.strip()]
    if sum(map(len, text)) < 80:
        return "other", "No readable text. It may be a scan or an empty document"
    jobs = sum(1 for p in paras if not p.bullet and len(p.text) < 170 and PERIOD.search(p.text))
    sections = {s for s in map(section_of, paras) if s and s != "skip"}
    contact = any(re.search(r"[\w.+-]+@[\w-]+\.\w|\b0\d(\s?\d){8}\b|\+61", t) for t in text[:15] + text[-5:])
    letter = any(re.match(r"(?i)(dear|to whom)\b", t) for t in text[:40])
    named, letter_named = bool(CV_NAME.search(n)), bool(LETTER_NAME.search(n))
    cv = jobs >= 2 and (len(sections) >= 2 or contact) or named and (jobs >= 1 or len(sections) >= 2)
    if (letter and not (jobs >= 2 and len(sections) >= 2)) or letter_named and not cv:
        return "cover_letter", "Cover letter"
    if OTHER_NAME.search(n) and not named:
        return "other", "The file name says it's something else"
    if cv:
        return "resume", ""
    return "other", "No work history found, so it doesn't read as a résumé"


def _skills(claims: list[dict], text: str) -> list[str]:
    out = {}
    for c in claims:
        if c["kind"] == "skill":
            for s in re.split(r"[,;|•\t/]|\s[–-]\s|:\s", c["claim"]):
                s = s.strip(" .")
                if 1 < len(s) and len(s.split()) <= 5:
                    out.setdefault(norm(s), s)
    for w in sorted(set(words(text)) & TECH):
        out.setdefault(w, w)
    return [v for k, v in out.items() if k][:80]


def _titles(paras: list[Para], claims: list[dict]) -> list[str]:
    """The headline under your name, then your two latest job titles. Older jobs don't decide what a résumé is for."""
    top = [p.text.strip() for p in [p for p in paras if p.text.strip()][:6] if len(p.text) < 100 and set(words(p.text)) & TITLE_WORDS and not PERIOD.search(p.text)]
    return list(dict.fromkeys(top[:2] + list(dict.fromkeys(c["role"] for c in claims if c["role"]))[:2]))


def read(name: str, data: bytes) -> dict:
    paras = _pdf_paras(data) if name.lower().endswith(".pdf") else paragraphs(open_doc(data))
    kind, why = kind_of(name, paras)
    claims, warn, text = parse_paras(paras)
    return {"kind": kind, "why": why, "format": name.rsplit(".", 1)[-1].lower(), "text": text, "titles": _titles([p for p in paras], claims), "skills": _skills(claims, text), "warnings": warn, "passages": claims}


def roles_of(rs: rules.Rules | None, names: list[str], titles: list[str]) -> list[str]:
    stems = [re.sub(r"[_.-]+", " ", os.path.splitext(n)[0]) for n in names]
    out = [r.family for r in rs.rules if any(norm(r.resume.removesuffix(".docx")) == norm(s) for s in stems)] if rs else []
    for t in stems + titles:
        family = rules.suggest(rs, t).family if rs else ""
        if rs and family != rs.default.family:
            out.append(family)
        else:
            out += [f for f, keys in MORE_ROLES if rules._hits(t, list(keys))][:2]
    return list(dict.fromkeys(out))[:6]


class ResumeIndex:
    def __init__(self, store: Store):
        self.store, self._run, self.running, self._next, self._cache = store, threading.Lock(), None, None, {}
        with self._db() as db:
            db.executescript(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        class Conn(sqlite3.Connection):
            def __exit__(self, *a):
                super().__exit__(*a)
                self.close()
        c = sqlite3.connect(self.store.home / "library/index.db", timeout=30, factory=Conn)
        c.row_factory = sqlite3.Row
        return c

    def _meta(self, db, key: str, default=None):
        r = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return json.loads(r[0]) if r else default

    def _set(self, db, key: str, value) -> None:
        db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, json.dumps(value, ensure_ascii=False)))

    # ---- folders
    def add_folder(self, path: str) -> None:
        raw = path.strip().strip('"').strip()
        if not raw:
            return
        p = os.path.normpath(os.path.expanduser(raw))
        if not os.path.isabs(p):
            raise UserError(f'"{raw}" isn\'t a full path. Start it with the drive, for example C:\\')
        if os.path.dirname(p) == p:
            raise UserError("Choose a folder, not a whole drive.")
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO folders(id, path) VALUES(?,?)", (sha(os.path.normcase(p))[:12], p))

    def remove_folder(self, fid: str) -> None:
        """Forgets the folder's index. The folder itself isn't touched."""
        with self._db() as db:
            touched = {r[0] for r in db.execute("SELECT sha FROM files WHERE folder_id=? AND sha IS NOT NULL", (fid,))}
            db.execute("DELETE FROM files WHERE folder_id=?", (fid,))
            db.execute("DELETE FROM folders WHERE id=?", (fid,))
            self._settle(db, touched)

    def set_browse_root(self, path: str) -> None:
        with self._db() as db:
            self._set(db, "browse_root", os.path.normpath(path.strip().strip('"')) if path.strip() else "")

    def browse_root(self, db=None) -> str:
        """Where a file chooser opens: your setting, or the folder your résumé folders share."""
        if db is None:
            with self._db() as d:
                return self.browse_root(d)
        return self._meta(db, "browse_root") or self._shared(db)

    def _shared(self, db) -> str:
        paths = [r[0] for r in db.execute("SELECT path FROM folders ORDER BY n")]
        try:
            shared = os.path.commonpath(paths) if paths else ""
        except ValueError:                                # different drives
            shared = ""
        return shared if shared and os.path.dirname(shared) != shared else paths[0] if paths else ""

    def _short(self, db) -> dict[str, str]:
        """A name for each folder that tells them apart: its path below the folder they all share."""
        paths, top = [r[0] for r in db.execute("SELECT path FROM folders")], self._shared(db)
        return {p: os.path.relpath(p, top) if p != top and p.startswith(top + os.sep) else os.path.basename(p) for p in paths}

    # ---- refresh
    def start(self, download: bool = False, accept_empty: bool = False) -> bool:
        """Refresh in the background. When one is already running, a fuller refresh follows it."""
        if self._run.locked():
            self._next = (download, accept_empty) if download or accept_empty else self._next
            return False
        self.running = self.running or {"folder": "", "done": 0, "total": 0}
        threading.Thread(target=self.refresh, args=(download, accept_empty), daemon=True, name="resume-index").start()
        return True

    def refresh(self, download: bool = False, accept_empty: bool = False) -> dict | None:
        if not self._run.acquire(blocking=False):
            return None
        last = {"new": 0, "changed": 0, "renamed": 0, "removed": 0, "error": ""}
        try:
            self.running = {"folder": "", "done": 0, "total": 0}
            self._refresh(last, download, accept_empty)
        except Exception as e:                            # shown in the panel, never lost in a thread
            last["error"] = f"The refresh stopped early: {type(e).__name__}: {e}"
        finally:
            last["at"] = now().isoformat()
            try:
                with self._db() as db:
                    self._set(db, "last", last)
            finally:
                self.running = None
                self._run.release()
        again, self._next = self._next, None
        return self.refresh(*again) if again else last

    def _scan(self, root: str, skip: set[str]) -> tuple[dict[str, Seen], list[str]]:
        """Every file below a folder, and the subfolders that couldn't be opened. Links aren't followed."""
        out, bad, todo = {}, [], [(root, 0)]
        home = os.path.normcase(str(self.store.home))
        while todo:
            d, depth = todo.pop()
            try:
                with os.scandir(_long(d)) as it:
                    entries = sorted(it, key=lambda e: e.name)
            except OSError:
                if d == root:
                    raise
                bad.append(os.path.relpath(d, root))
                continue
            for e in entries:
                p = os.path.join(d, e.name)
                if TEMP.search(e.name) or e.is_symlink() or getattr(e, "is_junction", lambda: False)():
                    continue
                try:
                    if e.is_dir():
                        if depth < 30 and os.path.normcase(p) not in skip and os.path.normcase(p) != home:
                            todo.append((p, depth + 1))
                    elif e.name.lower().endswith(READS + OLD):
                        s = e.stat()
                        out[os.path.relpath(p, root)] = Seen(p, e.name, s.st_size, s.st_mtime_ns, bool(getattr(s, "st_file_attributes", 0) & ONLINE))
                except OSError:
                    bad.append(os.path.relpath(p, root))  # its entry is kept as it was
        return dict(sorted(out.items())), bad

    def _refresh(self, last: dict, download: bool, accept_empty: bool) -> None:
        with self._db() as db:
            folders = [dict(r) for r in db.execute("SELECT * FROM folders ORDER BY n")]
            todo: list[tuple[dict, str, Seen, dict | None]] = []
            missing: dict[int, dict] = {r["id"]: dict(r) for r in db.execute("SELECT * FROM files WHERE present=0")}
            roots = {os.path.normcase(f["path"]) for f in folders}
            for f in folders:
                self.running["folder"] = f["path"]
                have = {r["rel"]: dict(r) for r in db.execute("SELECT * FROM files WHERE folder_id=?", (f["id"],))}
                held = [r for r in have.values() if r["present"]]
                try:
                    seen, bad = self._scan(f["path"], roots - {os.path.normcase(f["path"])})
                    error = f"{len(bad)} subfolders or files couldn't be opened. What was known about them is kept" if bad else ""
                    if held and not seen and not bad and not accept_empty:
                        raise UserError(f"The folder looks empty, but {len(held)} files were here last time. They're kept in case OneDrive is still catching up. If you emptied it, press Refresh now")
                except (OSError, UserError) as e:
                    error = str(e) if isinstance(e, UserError) else "Folder not found. Check the path, and that OneDrive is running" if isinstance(e, FileNotFoundError) else _why(e)
                    db.execute("UPDATE folders SET state='unavailable', error=? WHERE id=?", (error, f["id"]))
                    db.commit()
                    continue
                db.execute("UPDATE folders SET state='ok', error=?, refreshed_at=? WHERE id=?", (error, now().isoformat(), f["id"]))
                db.commit()
                for r in held:
                    if r["rel"] not in seen and not any(r["rel"] == b or r["rel"].startswith(b + os.sep) for b in bad):
                        missing[r["id"]] = r
                todo += [(f, rel, s, have.get(rel)) for rel, s in seen.items()]
            fresh = {r[0] for r in db.execute("SELECT sha FROM docs WHERE version=?", (VERSION,))}
            again = self._meta(db, "version") != VERSION  # a file that couldn't be read has a size and date here that never match, so it's always tried again

            def done(s: Seen, r: dict | None) -> bool:
                return bool(r and r["present"] and (r["size"], r["mtime"], r["online"]) == (s.size, s.mtime, s.online) and
                            (r["sha"] in fresh or r["problem"] and not again and not r["online"] or s.online and not download))
            todo = [t for t in todo if not done(t[2], t[3])]
            self.running["total"] = len(todo)
            touched: set[str] = set()
            for i, (f, rel, s, row) in enumerate(todo):
                self.running.update(folder=f["path"], done=i)
                if not db.execute("SELECT 1 FROM folders WHERE id=?", (f["id"],)).fetchone():
                    continue                              # removed while this was running
                self._one(db, last, missing, touched, f["id"], rel, s, row, download)
                db.commit()
            for r in missing.values():                    # gone. A base or a choice of yours is remembered in case the file comes back
                if r["present"]:
                    last["removed"] += 1
                    touched.add(r["sha"])
                    db.execute("DELETE FROM files WHERE id=? AND base=0 AND include IS NULL", (r["id"],))
                    db.execute("UPDATE files SET present=0 WHERE id=?", (r["id"],))
            try:
                rs = rules.load(self.store)
            except UserError:
                rs = None
            stamp = [VERSION, rs.files_sha256 if rs else ""]
            if self._meta(db, "roles_from") != stamp:     # the rules changed, so every résumé's role families may have
                touched |= {r[0] for r in db.execute("SELECT sha FROM docs")}
                self._set(db, "roles_from", stamp)
            self._set(db, "version", VERSION)
            self._settle(db, touched - {None}, rs)

    def _one(self, db, last: dict, missing: dict, touched: set, fid: str, rel: str, s: Seen, row: dict | None, download: bool) -> None:
        same = bool(row and row["size"] == s.size and row["mtime"] == s.mtime)
        facts = {"name": s.name, "size": s.size, "mtime": s.mtime, "online": int(s.online), "present": 1, "problem": ""}

        def put(**more) -> None:
            v = facts | more
            if row:
                db.execute(f"UPDATE files SET {', '.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), row["id"]))
                missing.pop(row["id"], None)
            else:
                db.execute(f"INSERT INTO files(folder_id, rel, {', '.join(v)}) VALUES(?,?{',?' * len(v)})", (fid, rel, *v.values()))

        def move(old: dict, h: str) -> None:
            """The same document under another name or in another folder keeps its entry."""
            missing.pop(old["id"])
            if row:
                db.execute("DELETE FROM files WHERE id=?", (row["id"],))
                missing.pop(row["id"], None)
            v = facts | {"folder_id": fid, "rel": rel, "sha": h}
            db.execute(f"UPDATE files SET {', '.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), old["id"]))
            last["renamed"] += 1
            touched.add(h)

        if s.name.lower().endswith(OLD):
            return put(problem="Old or unsupported format. Open it in Word and save it as .docx to include it")
        if s.size > BIGGEST:
            return put(problem="Too big to be a résumé (over 25 MB)")
        if s.online and not download:
            if same and row["sha"]:
                return put()                              # already read, then freed up by OneDrive
            twin = [m for m in missing.values() if m["sha"] and m["size"] == s.size and m["mtime"] == s.mtime] if not row else []
            if len(twin) == 1:
                return move(twin[0], twin[0]["sha"])
            return put(problem="Changed, but the new version is only in OneDrive. Your index has the earlier one" if row and row["sha"] else "", **({"size": row["size"], "mtime": row["mtime"]} if row and row["sha"] else {}))
        try:
            was = os.stat(_long(s.path))                  # not the listing's own figures: Windows can be slow to update those
            with open(_long(s.path), "rb") as fh:
                data = fh.read(BIGGEST + 1)
            st = os.stat(_long(s.path))
            if (st.st_size, st.st_mtime_ns) != (was.st_size, was.st_mtime_ns) or len(data) != st.st_size:
                return put(problem="It was being saved while it was read. The next refresh will pick it up", mtime=0)
        except OSError as e:
            return put(problem=_why(e), **({"size": row["size"], "mtime": row["mtime"]} if row else {"mtime": 0}))
        h = sha(data)
        facts["online"] = int(bool(getattr(st, "st_file_attributes", 0) & ONLINE))
        if not db.execute("SELECT 1 FROM docs WHERE sha=? AND version=?", (h, VERSION)).fetchone():
            try:
                self._keep(db, h, read(s.name, data))
            except Exception as e:                        # one odd file must not stop the rest
                return put(problem=str(e) if isinstance(e, UserError) else f"Couldn't be understood ({type(e).__name__})")
        if not (row and row["present"]):
            twins = sorted((m for m in missing.values() if m["sha"] == h and m["id"] != (row or {}).get("id")), key=lambda m: (m["name"] != s.name, not m["present"], m["id"]))
            if twins:
                return move(twins[0], h)
        old = row["sha"] if row else None
        put(sha=h)
        touched |= {h, old}
        if not old or not row["present"]:
            last["new"] += 1
        elif old != h:
            last["changed"] += 1
            if all(r[0] in missing for r in db.execute("SELECT id FROM files WHERE sha=? AND present=1", (old,))):
                db.execute("DELETE FROM newer WHERE old=?", (h,))          # an edit that was undone
                db.execute("INSERT OR REPLACE INTO newer VALUES(?,?)", (old, h))

    def _keep(self, db, h: str, d: dict) -> None:
        db.execute("INSERT OR REPLACE INTO docs(sha, version, kind, why, format, text, titles, skills, warnings) VALUES(?,?,?,?,?,?,?,?,?)",
                   (h, VERSION, d["kind"], d["why"], d["format"], d["text"], *(json.dumps(d[k], ensure_ascii=False) for k in ("titles", "skills", "warnings"))))
        db.execute("DELETE FROM passages WHERE sha=?", (h,))
        db.executemany("INSERT INTO passages VALUES(?,?,?,?,?,?,?)", [(h, n, c["kind"], c["claim"], c["employer"], c["role"], c["period"]) for n, c in enumerate(d["passages"])])

    def _settle(self, db, touched: set, rs: rules.Rules | None = None) -> None:
        """Bring search and role families in line with the files that are there now, and forget documents that aren't."""
        if rs is None:
            try:
                rs = rules.load(self.store)
            except UserError:
                pass
        for h in sorted(x for x in touched if x):
            db.execute("DELETE FROM search WHERE sha=?", (h,))
            self._cache.pop(h, None)
            d = db.execute("SELECT * FROM docs WHERE sha=?", (h,)).fetchone()
            if not db.execute("SELECT 1 FROM files WHERE sha=? AND present=1", (h,)).fetchone():
                db.execute("DELETE FROM docs WHERE sha=?", (h,))
                db.execute("DELETE FROM passages WHERE sha=?", (h,))
                continue
            names = [r[0] for r in db.execute("SELECT DISTINCT name FROM resumes WHERE sha=? ORDER BY folder_n, rel", (h,))]
            if d and names:
                roles = roles_of(rs, names, json.loads(d["titles"]))
                db.execute("UPDATE docs SET roles=? WHERE sha=?", (json.dumps(roles), h))
                db.execute("INSERT INTO search VALUES(?,?,?,?,?)", (h, " ".join(re.sub(r"[_.]+", " ", n) for n in names), " ".join(roles).replace("_", " "), ", ".join(json.loads(d["skills"])), d["text"]))

    # ---- what's there
    def _docs(self, db, where: str = "", args: tuple = ()) -> list[dict]:
        """One entry per document, with every place it's kept."""
        out: dict[str, dict] = {}
        short = self._short(db)
        for r in db.execute(f"SELECT * FROM resumes {where} ORDER BY folder_n, rel", args):
            d = out.setdefault(r["sha"], {"id": f"lib-{r['sha'][:20]}", "sha256": r["sha"], "file": r["name"], "format": r["format"], "roles": json.loads(r["roles"]), "skills": json.loads(r["skills"])[:12], "base": False, "places": []})
            d["base"] = d["base"] or bool(r["base"])
            d["places"].append({"folder_id": r["folder_id"], "folder": short[r["folder"]], "path": os.path.join(r["folder"], r["rel"]), "online": bool(r["online"])})
        return list(out.values())

    def docs(self, base: bool = False) -> list[dict]:
        with self._db() as db:
            return [d for d in self._docs(db) if d["base"] or not base]

    def doc(self, doc_id: str) -> dict:
        if not re.fullmatch(r"lib-[0-9a-f]{20}", doc_id):
            raise UserError("That isn't a résumé in your library.")
        with self._db() as db:
            d = self._docs(db, "WHERE sha LIKE ?", (doc_id[4:] + "%",))
        if not d:
            raise UserError("That résumé isn't in your library any more. Refresh, then choose again.")
        return d[0]

    def newest(self, h: str) -> str | None:
        """The hash a document has now, if the file it came from has been edited since."""
        with self._db() as db:
            seen: set[str] = set()
            while not (r := db.execute("SELECT format FROM resumes WHERE sha=?", (h,)).fetchone()):
                seen.add(h)
                n = db.execute("SELECT new FROM newer WHERE old=?", (h,)).fetchone()
                if not n or n[0] in seen:
                    return None
                h = n[0]
            return h if seen and r["format"] == "docx" else None

    def bytes_of(self, d: dict) -> bytes:
        """The document itself, from whichever copy can be read. It must still be what was indexed."""
        error, changed = "", False
        for p in sorted(d["places"], key=lambda p: p["online"]):
            try:
                data = Path(_long(p["path"])).read_bytes()
            except OSError as e:
                error = _why(e)
                continue
            if sha(data) == d["sha256"]:
                return data
            changed = True
        if changed:
            self.start()
            raise UserError(f"{d['file']} has changed since it was indexed. It's being read again now. Choose it again in a moment.")
        raise UserError(f"{d['file']}: {error}.")

    def mark(self, doc_id: str, base: bool | None = None, include: bool | None = None) -> None:
        if not re.fullmatch(r"lib-[0-9a-f]{20}", doc_id):
            raise UserError("That isn't a document in your library.")
        with self._db() as db:
            rows = db.execute("SELECT f.id, f.sha, d.format FROM files f JOIN docs d ON d.sha=f.sha JOIN folders o ON o.id=f.folder_id WHERE f.present=1 AND f.sha LIKE ? ORDER BY o.n, f.rel", (doc_id[4:] + "%",)).fetchall()
            if not rows:
                raise UserError("That document isn't in your library any more.")
            ids = [r["id"] for r in rows]
            if include is not None:
                db.execute(f"UPDATE files SET include=?, base=CASE WHEN ? THEN base ELSE 0 END WHERE id IN ({','.join('?' * len(ids))})", (int(include), int(include), *ids))
                self._settle(db, {rows[0]["sha"]})
            if base is not None:
                if base and rows[0]["format"] != "docx":
                    raise UserError("A base résumé has to be a Word .docx file.")
                db.execute(f"UPDATE files SET base=0 WHERE id IN ({','.join('?' * len(ids))})", ids)
                if base:
                    db.execute("UPDATE files SET base=1 WHERE id=?", (ids[0],))

    def forget_base(self, name: str) -> None:
        with self._db() as db:
            db.execute("DELETE FROM files WHERE present=0 AND name=?", (name,))

    def state(self) -> dict:
        running = dict(self.running) if self.running else None
        with self._db() as db:
            short = self._short(db)
            one = lambda q, *a: db.execute(q, a).fetchone()[0]                                            # noqa: E731
            folders = [{"id": f["id"], "path": f["path"], "name": short[f["path"]], "state": f["state"], "error": f["error"], "refreshed_at": f["refreshed_at"],
                        "resumes": one("SELECT count(DISTINCT sha) FROM resumes WHERE folder_id=?", f["id"]), "online": one("SELECT count(*) FROM files WHERE folder_id=? AND present=1 AND online=1 AND sha IS NULL", f["id"])}
                       for f in db.execute("SELECT * FROM folders ORDER BY n")]
            problems = [{"file": r["name"], "path": os.path.join(r["path"], r["rel"]), "problem": r["problem"]} for r in
                        db.execute("SELECT f.*, o.path FROM files f JOIN folders o ON o.id=f.folder_id WHERE f.present=1 AND f.problem<>'' ORDER BY o.n, f.rel")]
            out = [{"id": f"lib-{r['sha'][:20]}", "file": r["name"], "path": os.path.join(r["path"], r["rel"]), "why": "You left it out" if r["include"] == 0 else r["why"], "kind": r["kind"]} for r in
                   db.execute("SELECT f.*, d.kind, d.why, o.path FROM files f JOIN docs d ON d.sha=f.sha JOIN folders o ON o.id=f.folder_id WHERE f.present=1 AND NOT coalesce(f.include, d.kind='resume') GROUP BY f.sha ORDER BY o.n, f.rel")]
            return {"running": running, "last": self._meta(db, "last"), "folders": folders, "resumes": one("SELECT count(DISTINCT sha) FROM resumes"), "copies": one("SELECT count(*) - count(DISTINCT sha) FROM resumes"),
                    "online": sum(f["online"] for f in folders), "problems": problems, "left_out": out, "bases": [d for d in self._docs(db) if d["base"]],
                    "lost_bases": [r[0] for r in db.execute("SELECT name FROM files WHERE present=0 AND base=1 ORDER BY name")],
                    "roles": sorted({x for r in db.execute("SELECT DISTINCT roles FROM resumes") for x in json.loads(r[0])}), "browse_root": self.browse_root(db), "browse_root_set": bool(self._meta(db, "browse_root"))}

    # ---- search and comparison
    def search(self, query: str = "", folder: str | None = None, role: str | None = None, base: bool = False, limit: int = 50) -> dict:
        """Every word must be in the résumé, its name, roles or skills. "Quoted words" must be together."""
        asked = [norm(a or b) for a, b in re.findall(r'"([^"]+)"|(\S+)', query)]
        asked = [a for a in asked if re.search(r"[a-z0-9]", a)]
        with self._db() as db:
            docs = {d["sha256"]: d for d in self._docs(db)}
            order = list(docs)
            if asked:
                q = " AND ".join(f'"{a}"' if " " in a else f'"{a}"*' for a in asked)
                order = [r[0] for r in db.execute("SELECT sha FROM search WHERE search MATCH ? ORDER BY bm25(search, 0, 8, 4, 3, 1), sha", (q,))]
            elif query.strip():
                order = []
            hits = [docs[h] for h in order if h in docs and (not folder or any(p["folder_id"] == folder for p in docs[h]["places"])) and (not role or role in docs[h]["roles"]) and (docs[h]["base"] or not base)]
            want = set().union(*(terms(a) or set(a.split()) for a in asked)) if asked else set()
            for d in hits[:limit]:
                found = []
                for n, p in enumerate(self._passages(db, d["sha256"]) if want else []):
                    have = terms(p["text"]) | set(words(p["text"]))
                    score = sum(any(t.startswith(w) for t in have) for w in want)
                    if score:
                        found.append((-score, n, p))
                d["passages"] = [p for _, _, p in sorted(found, key=lambda x: x[:2])[:3]]
        return {"total": len(hits), "resumes": hits[:limit]}

    def _passages(self, db, h: str) -> list[dict]:
        return [dict(r) for r in db.execute("SELECT kind, text, employer, role, period FROM passages WHERE sha=? ORDER BY n", (h,))]

    def text(self, doc_id: str) -> dict:
        d = self.doc(doc_id)
        with self._db() as db:
            return d | {"text": db.execute("SELECT text FROM docs WHERE sha=?", (d["sha256"],)).fetchone()[0], "passages": self._passages(db, d["sha256"])}

    def compare(self, p: JobPosting, limit: int = 8) -> dict:
        """Every résumé against the ad, with assess.py's own matching, and your best passages for each thing it asks for."""
        own = words(self.store.profile.full_name)
        reqs = assess.extract_requirements(p.description)
        variants, evidence, where, cache = [], {}, {}, {}
        with self._db() as db:
            docs = {d["sha256"]: d for d in self._docs(db)}
            for h, d in docs.items():
                if h not in self._cache:                  # a résumé's words don't change, so they're worked out once
                    self._cache[h] = [(e := EvidenceItem(evidence_id=f"p-{sha(norm(x['text']))[:16]}", kind=x["kind"], claim=x["text"], employer=x["employer"], role=x["role"], period=x["period"]),
                                       (terms(f"{e.claim} {e.role or ''}"), norm(f"{e.claim} {e.role or ''} {e.employer or ''}"))) for x in self._passages(db, h)]
                for e, t in self._cache[h]:
                    evidence.setdefault(e.evidence_id, e)
                    cache.setdefault(e.evidence_id, t)
                    where.setdefault(e.evidence_id, []).append(d["file"])
                variants.append(ResumeVariant(variant_id=d["id"], internal_label=d["file"], original_name=d["file"], sha256=h, evidence_ids=[e.evidence_id for e, _ in self._cache[h]],
                                              use_for=guess_keywords(re.sub(r"[_]+", " ", os.path.splitext(d["file"])[0]), own)))
        for q in reqs:
            assess.match_one(q, list(evidence.values()), cache)
        by = {d["id"]: d for d in docs.values()}
        ranked = assess.rank_resumes(p, reqs, variants, list(evidence.values()))
        ranked.sort(key=lambda r: (-r.score, -fuzz.token_set_ratio(norm(by[r.variant_id]["file"]), norm(p.title)), by[r.variant_id]["file"]))
        return {"compared": len(docs), "resumes": [by[r.variant_id] | {"score": r.score, "reasons": r.reasons} for r in ranked[:limit]],
                "requirements": [{"text": q.text, "kind": q.kind, "match": q.match, "passages": [{"text": (e := evidence[i]).claim, "employer": e.employer, "role": e.role, "files": list(dict.fromkeys(where[i]))[:4]} for i in q.evidence_ids]} for q in reqs]}

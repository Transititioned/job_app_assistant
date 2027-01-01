"""Who you know at an employer, from LinkedIn's own export of your connections. Matched on this computer, with no AI and no contact with LinkedIn.

Nothing here sends anything. It finds people, drafts a message for you to edit and send yourself, and remembers when to follow up.
"""
from __future__ import annotations

import csv
import io
import re
import sqlite3
import zipfile
from datetime import date, datetime, timedelta
from pathlib import PurePosixPath

from .contracts import JobPosting, now
from .store import Store, UserError
from .text import _SUFFIXES, TITLE_WORDS, UNKNOWN_COMPANY, norm, same_company, sha, terms, words

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS people(id TEXT PRIMARY KEY, first TEXT, last TEXT, url TEXT, company TEXT, position TEXT, connected_on TEXT);
CREATE TABLE IF NOT EXISTS messages(n INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT, person_id TEXT, name TEXT, first TEXT, url TEXT, company TEXT, title TEXT,
  sent_on TEXT, follow_up_on TEXT, sent INTEGER DEFAULT 1, state TEXT DEFAULT 'waiting');
"""
COLUMNS = {"first": "first name", "last": "last name", "url": "url", "company": "company", "position": "position", "connected_on": "connected on"}
HIRES = re.compile(r"\b(recruit\w*|talent|resourcing|people (and|partner|operations)|human resources|hr|headhunter|staffing)\b")
LEADS = re.compile(r"\b(chief|cio|cto|ciso|cfo|coo|ceo|head|director|vp|vice president|general manager|gm|executive|partner|owner|founder|president)\b")
TECHNOLOGY = re.compile(r"\b(it|ict|technology|digital|systems|information|data|cyber|security|erp|sap|software|engineering|transformation|pmo|projects?|programs?|delivery|change|architect\w*)\b")
# One-word names too ordinary to say that "Global" and "Global Foods" are the same firm.
ORDINARY = set("the national australian state city first global general united new royal central pacific southern northern eastern western department government university bank health".split())
BIGGEST = 20_000_000


# ---- the export
def read_export(name: str, data: bytes) -> list[dict]:
    """Connections.csv, or the .zip LinkedIn sends with that file inside. Email addresses in it are ignored."""
    if zipfile.is_zipfile(io.BytesIO(data)):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                inside = next((i for i in z.infolist() if PurePosixPath(i.filename).name.lower() == "connections.csv"), None)
                if not inside:
                    raise UserError("That LinkedIn download has no Connections.csv in it. Ask LinkedIn for your data again, and tick Connections.")
                if inside.file_size > BIGGEST:
                    raise UserError("The Connections.csv in that download is too big to be a list of connections.")
                data = z.read(inside)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError) as e:
            raise UserError("That .zip couldn't be opened. Download it from LinkedIn again.") from e
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", "replace")
    rows = list(csv.reader(io.StringIO(text.replace("\0", ""))))
    top = next((i for i, r in enumerate(rows[:30]) if {"first name", "last name", "company"} <= {c.strip().lower() for c in r}), None)
    if top is None:
        raise UserError(f"{name} isn't LinkedIn's Connections.csv. It needs columns called First Name, Last Name and Company.")
    head = [c.strip().lower() for c in rows[top]]
    at = {k: head.index(v) for k, v in COLUMNS.items() if v in head}
    out = {}
    for r in rows[top + 1:]:
        p = {k: r[at[k]].strip()[:300] if k in at and at[k] < len(r) else "" for k in COLUMNS}
        if not (p["first"] or p["last"]):
            continue                                      # people who've left LinkedIn come through blank
        p["url"] = p["url"] if re.match(r"https://([a-z]+\.)?linkedin\.com/", p["url"]) else ""
        p["connected_on"] = _day(p["connected_on"])
        p["id"] = f"p-{sha(p['url'] or norm(p['first'] + ' ' + p['last'] + '|' + p['company']))[:16]}"
        out[p["id"]] = p
    if not out:
        raise UserError("That file has no connections in it.")
    return list(out.values())


def _day(s: str) -> str:
    for f in ("%d %b %Y", "%d %B %Y", "%Y-%m-%d", "%d/%m/%Y", "%m/%d/%y"):
        try:
            return datetime.strptime(s, f).date().isoformat()
        except ValueError:
            pass
    return ""


# ---- matching
def _core(name: str) -> list[str]:
    t = words(re.sub(r"\([^)]*\)", " ", name or ""))
    t = t[1:] if len(t) > 1 and t[0] == "the" else t
    while len(t) > 1 and t[-1] in _SUFFIXES:
        t.pop()
    return t


def _initials(name: str) -> set[str]:
    """ANZ for Australia and New Zealand Banking Group, whether or not the small words and the ending count."""
    w = [x for x in words(re.sub(r"\([^)]*\)", " ", name or "")) if x not in ("the", "pty", "ltd", "limited")]
    short = [x for x in w if x not in ("and", "of", "for")]
    out = {"".join(x[0] for x in v[:n]) for v in (w, short) for n in range(2, len(v) + 1)}
    return out | {x + "a" for x in out}                   # CBA for Commonwealth Bank: the Australia is often left off


def company_match(job: str, theirs: str) -> str:
    """"same", "possible" or "". A possible match is shown with both names, for you to judge."""
    if not job or not theirs or job == UNKNOWN_COMPANY:
        return ""
    if same_company(job, theirs) or _core(job) == _core(theirs) != []:
        return "same"
    a, b = sorted((_core(job), _core(theirs)), key=len)
    if not a:
        return ""
    if b[:len(a)] == a and (len(a) > 1 and not set(a) <= ORDINARY | {"of"} or len(a[0]) >= 3 and a[0] not in ORDINARY):
        return "possible"
    for short, long in ((job, theirs), (theirs, job)):
        s = _core(short)
        if len(s) == 1 and 3 <= len(s[0]) <= 6 and len(_core(long)) > 1 and s[0] in _initials(long):
            return "possible"
    return ""


def _kind(position: str, title: str) -> tuple[int, str]:
    """How useful someone is likely to be for this job, and why. From their job title alone."""
    p = norm(position)
    near = terms(position) & terms(title) - {t for w in TITLE_WORDS for t in terms(w)}
    tech = bool(TECHNOLOGY.search(p))
    if LEADS.search(p) and (tech or near):
        return 0, "Leads in this area"
    if HIRES.search(p):
        return 1, "Works in hiring"
    if near:
        return 2, "Works in the same field"
    if tech:
        return 3, "Works in technology or projects"
    if LEADS.search(p):
        return 4, "Senior there"
    return 5, ""


# ---- messages. Plain templates: they claim nothing about you or how well you know each other
def _said(company: str) -> str:
    """The name as you'd say it: nobody writes Pty Ltd in a message."""
    return re.sub(r"(?i)[\s,]+(\(?(pty|proprietary)\)?\.?[\s,]*)?(ltd|limited|inc|llc)\.?\s*$", "", company).strip() or company


def first_message(first: str, position: str, title: str, company: str) -> str:
    company = _said(company)
    if HIRES.search(norm(position)):
        return (f"Hi {first}, I'm applying for the {title} role at {company} and would like to make sure it reaches the right person. "
                "Is this one of yours? If not, could you tell me who's looking after it?")
    return (f"Hi {first}, I noticed {company} is advertising the {title} role and I'm putting an application in. "
            "As you're there, I'd value your take on what the team really needs. Would you have ten minutes this week? If it's not your area, a pointer to whoever's hiring would be a big help.")


def follow_up(first: str, title: str, company: str) -> str:
    return (f"Hi {first}, I know things get busy, so I'm following up on my note about the {title} role at {_said(company)}. "
            "If you can point me to whoever's hiring, that'd be a real help. If it's not one for you, no problem at all.")


def working_days(start: date, n: int) -> date:
    while n:
        start += timedelta(days=1)
        n -= start.weekday() < 5
    return start


class People:
    def __init__(self, store: Store, today=date.today):
        self.store, self.today = store, today
        with self._db() as db:
            db.executescript(SCHEMA)

    def _db(self) -> sqlite3.Connection:
        class Conn(sqlite3.Connection):
            def __exit__(self, *a):
                super().__exit__(*a)
                self.close()
        c = sqlite3.connect(self.store.home / "library/people.db", timeout=15, factory=Conn)
        c.row_factory = sqlite3.Row
        return c

    def load(self, name: str, data: bytes) -> dict:
        """Each export is complete, so it replaces the last one. Messages you've recorded are kept."""
        people = read_export(name, data)
        with self._db() as db:
            db.execute("DELETE FROM people")
            db.executemany("INSERT INTO people VALUES(:id, :first, :last, :url, :company, :position, :connected_on)", people)
            db.execute("INSERT OR REPLACE INTO meta VALUES('loaded_at', ?)", (now().isoformat(),))
        return self.state()

    def forget(self) -> dict:
        with self._db() as db:
            for t in ("people", "messages", "meta"):
                db.execute(f"DELETE FROM {t}")
        return self.state()

    def state(self) -> dict:
        today = self.today().isoformat()
        with self._db() as db:
            loaded = db.execute("SELECT value FROM meta WHERE key='loaded_at'").fetchone()
            waiting = [self._message(r, today) for r in db.execute("SELECT * FROM messages WHERE state='waiting' ORDER BY follow_up_on, n")]
            return {"people": db.execute("SELECT count(*) FROM people").fetchone()[0], "loaded_at": loaded[0] if loaded else None, "waiting": waiting,
                    "due": sum(m["due"] for m in waiting), "replied": db.execute("SELECT count(*) FROM messages WHERE state='replied'").fetchone()[0],
                    "asked": db.execute("SELECT count(*) FROM messages").fetchone()[0]}

    def _message(self, r: sqlite3.Row, today: str) -> dict:
        return {k: r[k] for k in ("n", "application_id", "person_id", "name", "url", "company", "title", "sent_on", "follow_up_on", "sent", "state")} | {
            "due": r["state"] == "waiting" and r["follow_up_on"] <= today, "draft": follow_up(r["first"], r["title"], r["company"])}

    def known(self, app_id: str, p: JobPosting) -> dict:
        """Your connections at this job's employer, the most useful first."""
        employer = "" if p.company == UNKNOWN_COMPANY else p.company
        found, today = [], self.today().isoformat()
        with self._db() as db:
            total = db.execute("SELECT count(*) FROM people").fetchone()[0]
            past = {}
            for r in db.execute("SELECT * FROM messages WHERE application_id=? ORDER BY n", (app_id,)):
                past[r["person_id"]] = self._message(r, today)
            matched = {c: company_match(employer, c) for (c,) in db.execute("SELECT DISTINCT company FROM people")} if employer else {}
            for r in db.execute("SELECT * FROM people"):
                m = matched.get(r["company"])
                if m:
                    rank, why = _kind(r["position"], p.title)
                    found.append((m != "same", rank, _newest_first(r["connected_on"]), r["last"], r["id"], dict(r) | {
                        "name": f"{r['first']} {r['last']}".strip(), "match": m, "why": why, "message": past.get(r["id"]), "draft": first_message(r["first"] or r["last"], r["position"], p.title, employer)}))
        found.sort(key=lambda x: x[:5])
        return {"application_id": app_id, "employer": employer, "people": total, "total": len(found), "matches": [x[5] for x in found[:30]], "follow_up_on": working_days(self.today(), 5).isoformat()}

    def record(self, app_id: str, p: JobPosting, person_id: str, follow_up_on: date) -> dict:
        """You've sent a message yourself. This only remembers it."""
        if follow_up_on < self.today():
            raise UserError("The follow-up date has already passed. Choose a later one.")
        with self._db() as db:
            r = db.execute("SELECT * FROM people WHERE id=?", (person_id,)).fetchone()
            if not r:
                raise UserError("That person isn't in your connections any more. Load your LinkedIn export again.")
            if db.execute("SELECT 1 FROM messages WHERE application_id=? AND person_id=? AND state='waiting'", (app_id, person_id)).fetchone():
                raise UserError("You've already recorded a message to them about this job.")
            db.execute("INSERT INTO messages(application_id, person_id, name, first, url, company, title, sent_on, follow_up_on) VALUES(?,?,?,?,?,?,?,?,?)",
                       (app_id, person_id, f"{r['first']} {r['last']}".strip(), r["first"] or r["last"], r["url"], p.company if p.company != UNKNOWN_COMPANY else r["company"], p.title, self.today().isoformat(), follow_up_on.isoformat()))
        return self.state()

    def update(self, n: int, what: str) -> dict:
        """replied, closed, or again: you've followed up, so the next reminder moves on five working days."""
        with self._db() as db:
            if not db.execute("SELECT 1 FROM messages WHERE n=?", (n,)).fetchone():
                raise UserError("That message isn't on your list any more.")
            if what == "again":
                db.execute("UPDATE messages SET sent=sent+1, follow_up_on=? WHERE n=?", (working_days(self.today(), 5).isoformat(), n))
            else:
                db.execute("UPDATE messages SET state=? WHERE n=?", (what, n))
        return self.state()


def _newest_first(day: str) -> int:
    return -int(day.replace("-", "")) if day else 0

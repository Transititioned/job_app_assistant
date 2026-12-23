"""Reusable screening answers with Australian rules. Only an exact, current match fills itself in."""
from __future__ import annotations

import re
from datetime import date, timedelta

from rapidfuzz import fuzz

from .contracts import AnswerBankEntry, FieldAnswer, Profile
from .store import Store, UserError
from .text import norm, same_company, sha

# topic, pattern, reuse class, days until it must be checked again
TOPICS = [
    ("sensitive", r"gender|pronoun|ethnic|\brace\b|aboriginal|torres strait|indigenous|disabilit|medical|health condition|injur|workers.? comp|sexual|religio|criminal|convict|"
                  r"marital|veteran|date of birth|\bage\b|vaccin|tax file|\btfn\b|passport n|bank|licen[cs]e n|password", "sensitive", None),
    ("why", r"why (do|are|would) you|why (this|our)|what (attracts|interests|excites|draws)|motivat|interest(ed)? in (this|the|joining|working)", "employer", None),
    ("referees", r"\breferees?\b|\breferences?\b", "sensitive", None),
    ("sponsorship", r"sponsor", "stable", None),
    ("work_rights", r"right to work|work(ing)? rights|legally (able|entitled|work)|entitled to work|eligib\w+ to work|citizen|permanent resident|visa", "stable", None),
    ("notice", r"notice|when (can|could) you (start|commence)|start date|availab\w+ to (start|commence)|earliest", "time_bound", 90),
    ("day_rate", r"(day|daily|hourly) rate", "time_bound", 90),
    ("salary", r"salary|remuneration|package|pay expect|compensation", "time_bound", 90),
    ("clearance", r"clearance|\bnv ?[12]\b|baseline", "time_bound", 365),
    ("wwcc", r"working with children|wwcc|blue card", "time_bound", 365),
    ("police", r"police (check|clearance)|background check|national police", "time_bound", 365),
    ("licence", r"driver.?s? licen[cs]e|licen[cs]e to drive", "stable", None),
    ("relocate", r"relocat|willing to travel|commut|days (a|per) week in", "role", None),
    ("years", r"how many years|years.? experience", "role", None),
    ("linkedin", r"linked ?in", "profile", None),
    ("email", r"e ?mail", "profile", None),
    ("phone", r"phone|mobile", "profile", None),
    ("first_name", r"^(first|given|preferred)( first)? name", "profile", None),
    ("last_name", r"^(last|family) name|^surname", "profile", None),
    ("name", r"^(full |your |legal )?name$|^full (legal )?name", "profile", None),
    ("location", r"^(current )?(location|city|suburb|address)|where (are you|do you live)", "profile", None),
]
# Asked so often that every pack carries them. Wording follows Australian forms.
CORE = ["Do you have the right to work in Australia?", "How much notice do you need to give your current employer?", "What is your expected annual base salary, excluding super?"]
SETUP = CORE + ["What is your expected daily rate, excluding super?", "Do you hold a current Australian security clearance?", "Do you have a current police check?",
                "Do you hold a current driver licence?"]


def key_of(q: str) -> str:
    return norm(re.sub(r"\((optional|required)\)|\*", " ", q, flags=re.I))


def options_hash(options: list[str]) -> str:
    return sha("|".join(sorted(norm(o) for o in options)))[:12] if options else ""


def classify(q: str) -> tuple[str | None, str]:
    k = key_of(q)
    for topic, rx, reuse, _ in TOPICS:
        if re.search(rx, k):
            return topic, reuse
    return None, "role"


def review_date(q: str, today: date) -> date | None:
    t, _ = classify(q)
    days = next((d for n, _, _, d in TOPICS if n == t), None)
    return today + timedelta(days=days) if days else None


def from_profile(topic: str | None, p: Profile) -> str:
    first, _, last = p.full_name.strip().partition(" ")
    return {"email": p.email, "phone": p.phone, "linkedin": p.linkedin, "name": p.full_name, "first_name": first, "last_name": last, "location": p.location}.get(topic or "", "")


def pick_option(value: str, options: list[str]) -> str | None:
    """The option that says the same thing, or nothing. Never the nearest guess."""
    v = norm(value)
    exact = next((o for o in options if norm(o) == v), None)
    if exact:
        return exact
    lead = re.match(r"(yes|no)\b", v)
    if lead:
        c = [o for o in options if re.match(rf"{lead.group(1)}\b", norm(o))]
        return c[0] if len(c) == 1 else None
    return None


def answer(q: str, options: list[str], company: str, bank: list[AnswerBankEntry], profile: Profile, today: date | None = None, limit: int | None = None) -> FieldAnswer:
    today = today or date.today()
    topic, reuse = classify(q)
    k, oh = key_of(q), options_hash(options)
    fa = FieldAnswer(question=q.strip(), options=options, limit=limit, reuse="role" if reuse == "profile" else reuse, common=topic is not None and reuse in ("stable", "time_bound", "profile"))
    if reuse == "sensitive":
        fa.state, fa.note = "on_form", "Personal. Answer it yourself on the form. It is not stored."
        return fa
    if reuse == "profile":
        v = from_profile(topic, profile)
        if v:
            fa.value, fa.source, fa.state, fa.reuse = v, "profile", "ready", "stable"
        else:
            fa.note = "Missing from your profile"
        return fa
    mine = [e for e in bank if not e.employer_scope or same_company(e.employer_scope, company)]
    exact = next((e for e in mine if e.key == k and e.options_hash == oh), None)
    if exact and exact.reuse in ("stable", "time_bound") and (not exact.review_on or exact.review_on >= today):
        fa.value, fa.source, fa.state, fa.reuse = exact.value, "bank", "ready", exact.reuse
        return fa
    near = exact or next((e for e in mine if topic and e.reuse != "employer" and classify(e.question)[0] == topic), None) or \
        max((e for e in mine if e.reuse != "employer" and fuzz.token_sort_ratio(e.key, k) >= 86), key=lambda e: fuzz.token_sort_ratio(e.key, k), default=None)
    if near:
        v = pick_option(near.value, options) if options else near.value
        if v:
            expired = near.review_on and near.review_on < today
            fa.value, fa.source, fa.state = v, "bank", "suggested"
            fa.note = f"Saved {near.confirmed_on:%d/%m/%Y} and due for a check" if expired else f"From a similar question: {near.question}" if near is not exact else "Saved from another application"
    return fa


def remember(store: Store, q: str, value: str, options: list[str] | None = None, company: str | None = None, reuse: str | None = None, today: date | None = None) -> AnswerBankEntry:
    today = today or date.today()
    cls = classify(q)[1]
    if cls == "sensitive":
        raise UserError("That is a personal question. Answer it on the form. It is not stored.")
    if not value.strip():
        raise UserError("The answer is empty.")
    r = reuse if reuse in ("stable", "time_bound", "role", "employer") else cls if cls != "profile" else "stable"
    if cls == "employer":
        r = "employer"                                    # a "why us" answer never travels
    k, oh = key_of(q), options_hash(options or [])
    scope = company if r == "employer" else None
    e = AnswerBankEntry(answer_id=f"an-{sha(k + oh + (norm(scope) if scope else ''))[:12]}", question=q.strip(), key=k, options_hash=oh, value=value.strip(), reuse=r,
                        employer_scope=scope, confirmed_on=today, review_on=review_date(q, today) or (today + timedelta(days=180) if r == "time_bound" else None))
    store.save_answer(e)
    return e


def parse_au_date(s: str, today: date | None = None) -> date | None:
    """Day first, always: 03/04/2026 is 3 April."""
    s = s.strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        d, mo, y = int(m[3]), int(m[2]), int(m[1])
    else:
        m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?[ /.-]+([A-Za-z]{3,9}|\d{1,2})[ /.,-]+(\d{4})", s)
        if not m:
            return None
        from .intake import MONTHS
        mo = int(m[2]) if m[2].isdigit() else MONTHS.index(m[2][:3].lower()) + 1 if m[2][:3].lower() in MONTHS else 0
        d, y = int(m[1]), int(m[3])
    try:
        return date(y, mo, d)
    except ValueError:
        return None

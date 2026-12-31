"""Duplicate checks, strongest first. Never a blanket block on a company."""
from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from .contracts import JobPosting
from .intake import clean_url
from .store import Store
from .text import norm, same_company, titles_similar


@dataclass
class Duplicate:
    level: int            # 1 same ad, 2 same role: both block. 3 similar ad elsewhere: warn. 4 same company: information.
    application_id: str
    message: str

    @property
    def blocks(self) -> bool:
        return self.level <= 2


def find(store: Store, p: JobPosting, ignore: str | None = None) -> list[Duplicate]:
    out = []
    for row in store.rows():
        if row["id"] == ignore or row["outcome"] in ("not_submitted", "abandoned"):
            continue
        q = store.get(row["id"], JobPosting)
        if not q:
            continue
        applied = {"confirmed": "You applied", "unconfirmed": "You may have applied"}.get(row["outcome"], "Already on your list")
        what = f"{applied}: {q.title}, {q.company}."
        urls = {clean_url(u) for u in (p.source_url, p.apply_url) if u} & {clean_url(u) for u in (q.source_url, q.apply_url) if u}
        ids = {x for x in p.external_ids.items() if x[0] != "alert_resume"} & set(q.external_ids.items()) if p.platform == q.platform else set()
        if urls or ids or p.description_sha256 == q.description_sha256:
            out.append(Duplicate(1, row["id"], f"Same ad. {what}"))
        elif same_company(p.company, q.company) and titles_similar(p.title, q.title):
            out.append(Duplicate(2, row["id"], f"Same company and a similar title. {what}"))
        elif min(len(p.description), len(q.description)) > 200 and fuzz.token_set_ratio(norm(p.description), norm(q.description)) >= 88:
            out.append(Duplicate(3, row["id"], f"Nearly the same ad from another advertiser. {what}"))
        elif same_company(p.company, q.company):
            out.append(Duplicate(4, row["id"], f"Another role at the same company. {what}"))
    return sorted(out, key=lambda d: d.level)

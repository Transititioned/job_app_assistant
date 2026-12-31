"""JobAlerter's résumé rules, read from JobAlerter itself.

JobAlerter's getJobMetadata.gs stays the only place the rules are edited. This module reads its tables, applies them the same way, and
reads them again whenever the file changes. If JobAlerter's matching code (not just its tables) changes, it stops and says so, because the
copy of that logic below would no longer be known to agree. tests/test_rules.py compares the two by running the real script.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .store import UserError, write_atomic
from .text import sha

FILES = ("getJobMetadata.gs", "applyGrcJobsFilter.gs")
FUNCTIONS = (("getJobMetadata.gs", "getJobMetadata"), ("getJobMetadata.gs", "matchesJobRule_"), ("getJobMetadata.gs", "hasAnyKeyword"),
             ("applyGrcJobsFilter.gs", "getFirstMatchedGrcGroup"))
KNOWN_LOGIC = {"eb48c02894028b2723d9c853fcfbfd7ee061b4aa19130566694398478a89886d"}
_TOKEN = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z_$][\w$]*|-?\d+(?:\.\d+)?|[\[\]{}:,]|\s+|.""", re.S)


class Rule(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="ignore")
    family: str
    any_: list[str] = Field(default_factory=list, alias="any")
    all_: list[list[str]] = Field(default_factory=list, alias="all")
    not_: list[str] = Field(default_factory=list, alias="not")
    score: int
    priority: int
    resume: str


class Rules(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    source: str
    files_sha256: str
    rules: list[Rule]
    default: Rule
    grc_groups: dict[str, list[str]]
    grc_resumes: dict[str, str]
    grc_out: list[str]

    @property
    def resume_names(self) -> list[str]:
        return list(dict.fromkeys([*(r.resume for r in self.rules), self.default.resume, *self.grc_resumes.values()]))


class Suggestion(BaseModel):
    resume_name: str
    family: str
    score: int
    priority: int
    matched: list[str] = Field(default_factory=list)
    reason: str


def has_keyword(text: str, keyword: str) -> bool:
    """hasAnyKeyword in getJobMetadata.gs: whole words, optional plural s, spaces and hyphens alike."""
    pat = r"[\s-]+".join(re.escape(x) for x in re.split(r"[\s-]+", keyword.lower()))
    return bool(re.search(rf"(^|[^a-z0-9]){pat}s?(\Z|[^a-z0-9])", (text or "").lower()))


def _hits(text: str, words: list[str]) -> list[str]:
    return [w for w in words if has_keyword(text, w)]


def suggest(rules: Rules, title: str, feed: str | None = None) -> Suggestion:
    """What JobAlerter would put in Suggested_Resume. The first matching rule wins.

    JobAlerter only falls back to its GRC groups for jobs from its GRC feed. With no feed known, the groups are still used when no rule
    matched, because that is the only case JobAlerter uses them for.
    """
    for r in rules.rules:
        if r.not_ and _hits(title, r.not_):
            continue
        found = [_hits(title, xs) for xs in r.all_] if r.all_ else [_hits(title, r.any_)]
        if all(found):
            words = [f[0] for f in found]
            return Suggestion(resume_name=r.resume, family=r.family, score=r.score, priority=r.priority, matched=words,
                              reason=f"The title has {' and '.join(chr(34) + w + chr(34) for w in words)} (JobAlerter rule {r.family}).")
    d = rules.default
    if (feed or "GRC").upper() == "GRC" and not _hits(title, rules.grc_out):
        for g, words in rules.grc_groups.items():
            hit = _hits(title, words)
            if hit and rules.grc_resumes.get(g):
                return Suggestion(resume_name=rules.grc_resumes[g], family=f"GRC_{g}", score=d.score, priority=d.priority, matched=hit[:1],
                                  reason=f'The title has "{hit[0]}" (JobAlerter GRC group {g}).')
    return Suggestion(resume_name=d.resume, family=d.family, score=d.score, priority=d.priority, reason="No JobAlerter rule fits this title, so this is its default résumé.")


# ---- reading the .gs files
def _literal(js: str, name: str):
    """The value of `const NAME = [...]` or `{...}`, as data. Nothing is executed."""
    m = re.search(rf"\bconst\s+{name}\s*=\s*", js)
    if not m:
        return None
    out, depth = [], 0
    for t in _TOKEN.finditer(js, m.end()):
        x = t.group()
        if x.isspace() or x.startswith(("//", "/*")):
            continue
        if x in "[{":
            depth += 1
        elif x in "]}":
            depth -= 1
            if out and out[-1] == ",":
                out.pop()
        elif x[0] == "'":
            x = json.dumps(re.sub(r"\\(['\"\\])", r"\1", x[1:-1]))
        elif re.match(r"[A-Za-z_$]", x):
            x = x if x in ("true", "false", "null") else json.dumps(x)
        elif not (x in ":," or x[0] == '"' or re.match(r"-?\d", x)):
            raise UserError(f"JobAlerter's {name} table has something this can't read ({x!r}). Nothing was changed.")
        out.append(x)
        if depth == 0:
            break
    try:
        return json.loads("".join(out))
    except ValueError as e:
        raise UserError(f"JobAlerter's {name} table could not be read. Nothing was changed.") from e


def _function(js: str, name: str) -> str:
    m = re.search(rf"\bfunction\s+{name}\s*\(", js)
    if not m:
        return ""
    out, depth, started = [], 0, False
    for t in _TOKEN.finditer(js, m.start()):
        x = t.group()
        if x.isspace() or x.startswith(("//", "/*")):
            continue
        depth += (x == "{") - (x == "}")
        started = started or x == "{"
        out.append(x)
        if started and depth == 0:
            break
    return " ".join(out)


def logic_sha(texts: dict[str, str]) -> str:
    return sha("\n".join(_function(texts[f], n) for f, n in FUNCTIONS))


def _folder(path: Path) -> Path:
    path = path.expanduser()
    path = path.parent if path.is_file() else path
    for d in (path, path / "src"):
        if (d / FILES[0]).is_file():
            return d.resolve()
    raise UserError(f"{path} has no {FILES[0]}. Give the folder of your job_alerter copy.")


def read(path: Path | str) -> Rules:
    d = _folder(Path(path))
    texts = {f: (d / f).read_text("utf-8") if (d / f).is_file() else "" for f in FILES}
    rows, default = _literal(texts[FILES[0]], "JOB_RULES"), _literal(texts[FILES[0]], "DEFAULT_JOB_RULE")
    if not rows or not default:
        raise UserError("This copy of JobAlerter has no JOB_RULES table, so it's the version from before the matching repair. Switch it to the repair/alerts-and-matching branch.")
    if logic_sha(texts) not in KNOWN_LOGIC:
        raise UserError("JobAlerter's matching code has changed, not just its tables. JobFriend's copy needs checking against it before it can recommend a résumé.")
    return Rules(source=str(d), files_sha256=sha("\0".join(texts.values())), rules=rows, default=default, grc_groups=_literal(texts[FILES[1]], "GRC_KEYWORD_GROUPS") or {},
                 grc_resumes=_literal(texts[FILES[1]], "GRC_RESUME_BY_GROUP") or {}, grc_out=_literal(texts[FILES[1]], "GRC_OUT_KEYWORDS") or [])


def connect(store, path: Path | str) -> Rules:
    r = read(path)
    write_atomic(store.home / "library/resume_rules.json", r.model_dump_json(by_alias=True, indent=1))
    return r


def load(store) -> Rules:
    """The current rules. Reads JobAlerter again if its files changed; uses the last good copy if the folder is away."""
    f = store.home / "library/resume_rules.json"
    if not f.exists():
        near = Path(__file__).resolve().parents[2] / "job_alerter"        # cloned side by side
        if near.is_dir():
            return connect(store, near)
        raise UserError("JobFriend doesn't know where JobAlerter is. Run once: companion.cmd use-rules <your job_alerter folder>")
    r = Rules.model_validate_json(f.read_text("utf-8"))
    d = Path(r.source)
    if (d / FILES[0]).is_file():
        now = sha("\0".join((d / x).read_text("utf-8") if (d / x).is_file() else "" for x in FILES))
        if now != r.files_sha256:
            return connect(store, d)
    return r

"""Turn a pasted ad, saved page, JSON file or employer link into a JobPosting."""
from __future__ import annotations

import html as htmllib
import ipaddress
import json
import re
import socket
import urllib.request
from datetime import date, datetime
from urllib.parse import urlsplit, urlunsplit

from .contracts import JobPosting
from .store import UserError
from .text import TITLE_WORDS, norm, sha, words

PLATFORMS = {"seek": r"(^|\.)seek\.(com(\.au)?|co\.nz)$", "linkedin": r"(^|\.)linkedin\.com$", "greenhouse": r"(^|\.)greenhouse\.io$",
             "lever": r"(^|\.)lever\.co$", "ashby": r"(^|\.)ashbyhq\.com$", "workday": r"(^|\.)(myworkdayjobs|myworkdaysite)\.com$",
             "pageup": r"(^|\.)(pageuppeople|dc\d+\.pageuppeople)\.com$", "smartrecruiters": r"(^|\.)smartrecruiters\.com$",
             "successfactors": r"(^|\.)(successfactors|sapsf)\.(com|eu)$", "jobadder": r"(^|\.)jobadder\.com$", "livehire": r"(^|\.)livehire\.com$",
             "oracle": r"(^|\.)(oraclecloud|taleo)\.(com|net)$"}
HANDS_OFF = {"seek", "linkedin"}                         # their terms prohibit automated access
_URL = re.compile(r"https?://[^\s<>\"')\]]+")
_STATE = r"(?:NSW|VIC|QLD|WA|SA|TAS|ACT|NT|Sydney|Melbourne|Brisbane|Perth|Adelaide|Canberra|Hobart|Darwin|Remote)"
_WORK = re.compile(r"\b(full[ -]time|part[ -]time|contract(?:/temp)?|casual|fixed[ -]term|permanent|temporary)\b", re.I)
_DATE = re.compile(r"(?:clos(?:es|ing)|applications? close|apply by)[^\n]{0,30}?(\d{1,2})(?:st|nd|rd|th)?[ /.-]([A-Za-z]{3,9}|\d{1,2})[ /.,-]+(\d{4})", re.I)
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


def platform_of(url: str | None) -> str | None:
    host = (urlsplit(url or "").hostname or "").lower()
    return next((n for n, rx in PLATFORMS.items() if re.search(rx, host)), "employer site" if host else None)


def clean_url(url: str) -> str:
    """Same posting, same address: drop tracking parameters and fragments."""
    u = urlsplit(url.strip().rstrip(".,;"))
    keep = [q for q in u.query.split("&") if re.match(r"(gh_jid|jobid|job|id|jid|reqid|currentjobid)=", q, re.I)]
    return urlunsplit((u.scheme.lower(), (u.hostname or "").removeprefix("www.") + (f":{u.port}" if u.port else ""), u.path.rstrip("/"), "&".join(keep), ""))


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<li[^>]*>", "\n• ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|h\d|li|ul|ol|tr|section|article)>", "\n", raw)
    t = htmllib.unescape(re.sub(r"<[^>]+>", " ", raw)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n\n", "\n".join(re.sub(r"[ \t]+", " ", x).strip() for x in t.splitlines())).strip()


def _json_ld(raw: str) -> dict | None:
    for m in re.finditer(r'(?is)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', raw):
        try:
            d = json.loads(m.group(1).strip())
        except ValueError:
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(x, dict) and x.get("@type") in ("JobPosting", ["JobPosting"]):
                return x
    return None


def _date(s) -> date | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def make(title: str, advertiser: str, description: str, url: str | None = None, **kw) -> JobPosting:
    if not title.strip() or len(description.strip()) < 40:
        raise UserError("That does not look like a full job ad. Paste the title, the company and the whole description.")
    url = clean_url(url) if url else None
    h = sha(norm(description))
    return JobPosting(posting_id=f"job-{sha((url or '') + title + advertiser + h)[:12]}", title=title.strip()[:200], advertiser=advertiser.strip()[:160] or
                      "Unknown advertiser", description=description.strip(), description_sha256=h, source_url=url, platform=kw.pop("platform", None) or
                      platform_of(url), apply_url=kw.pop("apply_url", None) or url, **kw)


def from_html(raw: str, url: str | None = None, source: str = "manual") -> JobPosting:
    if not url:
        m = re.search(r'(?i)<link[^>]+rel=["\']canonical["\'][^>]+href=["\'](https?://[^"\']+)', raw)
        url = m.group(1) if m else None
    d = _json_ld(raw)
    if d:
        org = d.get("hiringOrganization") or {}
        loc = d.get("jobLocation") or {}
        addr = ((loc[0] if isinstance(loc, list) and loc else loc) or {}).get("address") or {} if isinstance(loc, (dict, list)) else {}
        where = ", ".join(str(addr[k]) for k in ("addressLocality", "addressRegion") if addr.get(k)) if isinstance(addr, dict) else str(addr)
        et = d.get("employmentType")
        name = org.get("name", "") if isinstance(org, dict) else str(org)
        return make(str(d.get("title", "")), name, html_to_text(htmllib.unescape(str(d.get("description", "")))), url or d.get("url"), employer=name or None,
                    location=where or None, work_type=", ".join(et) if isinstance(et, list) else et, closes_on=_date(d.get("validThrough")), source=source)
    return from_text(html_to_text(raw), url, source)


def from_text(text: str, url: str | None = None, source: str = "manual") -> JobPosting:
    lines = [x.strip() for x in text.replace("\r", "").split("\n")]
    lines = [x for x in lines if x and not re.fullmatch(r"(view all jobs|save|share|apply|quick apply|job details|\d(\.\d)?|\d+ reviews?|posted .*ago.*|more jobs.*)", x, re.I)]
    label = {}
    for x in lines[:12]:
        m = re.match(r"(title|role|position|company|employer|advertiser|location|salary|work type|url|link|apply)\s*[:\-]\s*(.+)", x, re.I)
        if m:
            label[m.group(1).lower()] = m.group(2).strip()
    url = url or label.get("url") or label.get("link") or label.get("apply")
    if not url:
        m = _URL.search(text)
        url = m.group() if m else None
    head = [x for x in lines[:8] if not _URL.fullmatch(x) and not re.match(r"(title|role|position|company|employer|advertiser|location|salary|work type|url|link|apply)\s*[:\-]", x, re.I)]
    title = label.get("title") or label.get("role") or label.get("position")
    if not title:
        title = next((x for x in head if len(x) < 110 and set(words(x)) & TITLE_WORDS), head[0] if head else "")
    rest = head[head.index(title) + 1:] if title in head else head
    adv = label.get("company") or label.get("employer") or label.get("advertiser")
    if not adv:
        adv = rest[0] if rest and len(rest[0]) < 80 and not rest[0].endswith((".", ":")) and not re.search(_STATE, rest[0]) else ""
        m = re.match(r"(.{4,80}?)\s+(?:at|@|\|)\s+(.{2,60})$", title)
        if not adv and m:
            title, adv = m.groups()
    loc = label.get("location") or next((x for x in lines[:10] if len(x) < 90 and re.search(rf"\b{_STATE}\b", x) and x != title), None)
    m = _DATE.search(text)
    closes = None
    if m:
        mon = int(m[2]) if m[2].isdigit() else MONTHS.index(m[2][:3].lower()) + 1 if m[2][:3].lower() in MONTHS else 0
        try:
            closes = date(int(m[3]), mon, int(m[1]))
        except ValueError:
            pass
    sal = label.get("salary") or next((x for x in lines[:14] if len(x) < 90 and re.search(r"\$\s?\d", x)), None)
    work = _WORK.search("\n".join(lines[:14]))
    return make(title, adv, "\n".join(lines), url, location=loc, salary_text=sal, work_type=label.get("work type") or (work.group() if work else None),
                closes_on=closes, source=source)


def from_json(raw: str) -> list[JobPosting]:
    """JobPosting contracts from the Career Website Monitor, or rows shaped like the ats-scrapers Job model."""
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise UserError("That JSON file could not be read.") from e
    out = []
    for x in d if isinstance(d, list) else [d]:
        if not isinstance(x, dict):
            raise UserError("Expected a job posting, or a list of them.")
        if x.get("schema_id"):
            p = JobPosting.model_validate(x)
            p.description_sha256 = p.description_sha256 or sha(norm(p.description))
            out.append(p)
        else:
            out.append(make(str(x.get("title", "")), str(x.get("company", "")), html_to_text(str(x.get("description") or "")), x.get("url"), source="ats",
                            employer=x.get("company"), apply_url=x.get("apply_url"), platform=x.get("ats_type"), location=x.get("location"),
                            salary_text=x.get("salary_summary"), work_type=x.get("employment_type"), closes_on=_date(x.get("application_deadline")),
                            external_ids={"ats_id": str(x["ats_id"])} if x.get("ats_id") else {}))
    return out


def fetch(url: str, allow_local: bool = False) -> JobPosting:
    """Read one employer page the person asked for. SEEK and LinkedIn are never requested."""
    p = platform_of(url)
    if p in HANDS_OFF:
        raise UserError(f"{'SEEK' if p == 'seek' else 'LinkedIn'} does not allow automated access. Open the ad, copy the text and paste it here.")
    u = urlsplit(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise UserError("That is not a web address.")

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            check(newurl)
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    def check(link: str) -> None:
        if platform_of(link) in HANDS_OFF:
            raise UserError("That link leads to a site that does not allow automated access. Paste the ad instead.")
        if allow_local:
            return
        try:
            infos = socket.getaddrinfo(urlsplit(link).hostname, None)
        except (OSError, UnicodeError) as e:
            raise UserError("That address could not be found. Paste the ad instead.") from e
        if not all(ipaddress.ip_address(i[4][0]).is_global for i in infos):
            raise UserError("That address is not on the public internet.")
    check(url)
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JobFriend/0.1 (personal job application assistant)", "Accept": "text/html"})
        with urllib.request.build_opener(Redirect).open(req, timeout=20) as r:
            raw = r.read(4_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    except UserError:
        raise
    except Exception as e:
        raise UserError(f"The page could not be read ({type(e).__name__}). Open it and paste the ad instead.") from e
    try:
        return from_html(raw, url)
    except UserError as e:
        raise UserError("That page loads its ad with scripts, so the text was not there. Paste the ad instead.") from e


def split_batch(text: str) -> list[str]:
    """Ads separated by a line of three or more = signs. Lines that are only links are separate items."""
    out = []
    for block in re.split(r"(?m)^\s*={3,}\s*$", text or ""):
        block = block.strip()
        ls = [x.strip() for x in block.splitlines() if x.strip()]
        out += ls if ls and all(_URL.fullmatch(x) for x in ls) else [block] if block else []
    return out


def screening_questions(text: str) -> list[str]:
    """Questions an ad says the application form will ask."""
    m = re.search(r"(?i)(?:application will include|following questions|screening questions|employer questions)[^\n]*\n(.{10,3000})", text, re.S)
    if not m:
        return []
    out = []
    for x in m.group(1).split("\n"):
        x = re.sub(r"^\s*(?:[•*\-–]\s*|\d{1,2}[.)]\s+)*", "", x).strip()
        if x.endswith("?") and len(x) < 300:
            out.append(x)
        elif out and x:
            break
    return out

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


# ---- pasted text. Rules only: nothing here asks an AI
NOISE = re.compile(r"""(?ix)
  skip\ to\ .*|\d*\ ?notifications?|home|my\ network|jobs|messaging|me|for\ business|try\ premium.*|inbox|to\ me|sign\ in|log\ ?in|register|menu|search|seek|profile|careers?|career\ advice|explore\ companies|community
 |search\ (for\ )?jobs|search\ for\ jobs|job\ search|employer\ site|what|where|any\ time|enter\ keywords|au|nz|about\ us|contact(\ us)?|privacy.*|follow\ us|powered\ by\ .*|back\ to\ .*|cookie.*|(.{1,40}\s[>›»]\s).*
 |(view|see|show)\ (all|more|match).*|save[d]?|save\ .{3,80}\ at\ .*|share|print|apply(\ now|\ for\ this\ job)?|quick\ apply|easy\ apply|job\ details|verified|more\ jobs.*|\d(\.\d)?|[·•|-]+|\d+\ reviews?|·?\s*\d+\ reviews?\s*·?
 |(re)?posted(\ on)?(\ .*ago.*)?|(high|low)\ application\ volume|\d+\ applicants?|promoted.*|responses\ managed.*|be\ an\ early\ applicant|actively\ (hiring|recruiting|reviewing).*
 |how\ you\ match|how\ your\ profile.*|\d+\ skills.*match.*|get\ ai-powered.*|tailor\ my\ resume.*|people\ you\ can\ reach.*|meet\ the\ .*team|add\ expected\ salary.*|banner\ image|©.*
 |(current\ )?(vacancies|opportunities|openings)|join\ our\ team|.{3,80}\ \((information\ &|consulting\ &|banking\ &|government\ &|administration\ &|human\ resources\ &|ceo\ &|healthcare\ &)[^)]*\)
""")
TAIL = re.compile(r"(?i)(report this job( ad(vert)?)?|be careful|similar jobs|set alert for.*|people also viewed|more jobs (like|from).*|what can i earn.*|see more jobs.*|salary match.*|this is an automated.*|unsubscribe.*)")
SECTION = re.compile(r"(?i)(about (the|this) (job|role|position|opportunity|business|company|team)|about (us|you)|job (description|summary|purpose)|(position|role) (description|summary|overview|purpose)|description|overview|the (role|opportunity|position|company)"
                     r"|what (you|we).*|your (role|responsibilities|new role|opportunity).*|(key )?(responsibilities|duties|requirements|accountabilities)|who (we|you) are|why join.*|selection criteria)\s*:?")
LABELS = {"title": "job title|position title|role title|title|role|position", "company": "client|company( name)?|employer|advertiser|organisation|organization|hiring company",
          "location": "locations?|work location|job location", "salary": "rate|salary( range)?|remuneration|pay( rate)?|package|advertised salary|daily rate",
          "work_type": "work type|employment type|job type|time type|contract type|employment status", "url": "url|link|apply", "skip": r"job (no|number|id|requisition id)\.?|reference( number)?|categor(y|ies)|classification|priority|suggested r.sum.|posted on|advertised|closing date|applications close"}
_LABEL = {k: re.compile(rf"(?i)(?:{v})\s*[:\-–]\s*(?P<v>\S.*)") for k, v in LABELS.items()}
_ALONE = {k: re.compile(rf"(?i)(?:{v})\s*:") for k, v in LABELS.items()}
_BARE = {"locations": "location", "time type": "work_type", "job requisition id": "skip", "posted on": "skip"}      # Workday puts the value underneath
_LONG_STATE = r"(?:New South Wales|Victoria|Queensland|Western Australia|South Australia|Tasmania|Australian Capital Territory|Northern Territory|Gold Coast|Newcastle|Wollongong|Geelong|Australia)"
_ORG = re.compile(r"(?i)\b(pty|ltd|limited|group|university|council|department|bank|hospital|health|government|city of|services|institute|association|inc|college|holdings|solutions|partners|recruitment|consulting)\b")
_JUNK_NAME = re.compile(r"(?i)us|you|the\b.*|this\b.*|our\b.*|me|your\b.*")
_MONEY = r"(?:A?\$|AUD\s?\$?)\s?(\d[\d,]*(?:\.\d+)?)\s?([kK]\b|[mM](?:illion)?\b|[bB](?:illion)?\b)?"
_RANGE = re.compile(rf"{_MONEY}(?:\s?(?:/|per |p\.?)\s?(?:yr|year|hr|hour|day|a\.?)\b)?(?:\s*(?:-|–|—|to)\s*(?:A?\$|AUD\s?)?\s?\d[\d,]*(?:\.\d+)?\s?[kK]?)?[^.;\n]{{0,70}}")
_PAY = re.compile(r"(?i)\b(per|p\.?a|p\.?d|annum|super\w*|package|salary|base|daily|day|hour|hourly|rate|yr|hr|ote|k)\b|\+")
FIELDS = [("title", "Job title"), ("company", "Employer"), ("location", "Location"), ("salary_text", "Advertised salary"), ("work_type", "Employment type"), ("description", "Job description")]


def _is_place(x: str) -> bool:
    return len(x) < 110 and bool(re.search(rf"\b(?:{_STATE}|{_LONG_STATE})\b", x)) and not _ORG.search(x) and not x.endswith(".")


def _pay(x: str) -> str | None:
    """A rate or salary, not a program budget or a company's turnover."""
    for m in _RANGE.finditer(x):
        n, unit = float(m[1].replace(",", "")), (m[2] or "").lower()
        n *= 1000 if unit == "k" else 1
        if unit[:1] in ("m", "b") or not 25 <= n <= 900_000 or not (_PAY.search(m.group()) or _PAY.search(x[:m.start()][-25:]) or n >= 40_000):
            continue
        return x if len(x) < 100 and not re.search(r"[.!?]\s+[A-Z]|[a-z]{3}\.$", x) else re.split(r"[!?]\s", m.group())[0].strip(" ,")
    m = re.search(r"(?i)\b\d{2,3}k\s*(?:-|–|to)\s*\d{2,3}k\b[^.;\n]{0,40}", x)
    return m.group().strip() if m else None


def _name_ok(x: str) -> bool:
    return 1 < len(x) < 80 and not x.endswith((".", ":", "?", "!")) and not (_is_place(x) or _pay(x) or _WORK.fullmatch(x) or SECTION.fullmatch(x) or _JUNK_NAME.fullmatch(x)) and \
        not re.search(r"(?i)\(information|\bago\b|·|https?:|^(hybrid|remote|on-?site)\b|^\d", x) and len(x.split()) <= 9


def _titleish(x: str) -> bool:
    return 3 < len(x) < 110 and bool(set(words(x)) & (TITLE_WORDS | {"pmo", "recruiter", "strategist", "auditor", "accountant"})) and not x.endswith((".", "?", "!", ":")) and \
        not re.match(r"(?i)(we|you|our|as|this|join|about|what|reporting|experience|strong)\b", x) and not _pay(x) and len(x.split()) <= 14


def parse_ad(text: str) -> dict:
    """The fields of one pasted ad. A field that can't be recognised is left empty, never guessed from a menu or a heading."""
    raw = [re.sub(r"[\u200b-\u200f\u2060\ufeff]", "", x).replace("\xa0", " ").strip() for x in re.split(r"[\r\n\v\f\u2028]+", text)]
    raw = [y.strip() for x in raw if x for y in (x.split("|") if x.count("|") > 1 else [x]) if y.strip()]
    cut = next((i for i, x in enumerate(raw) if i > 3 and TAIL.fullmatch(x)), len(raw))
    raw = raw[:cut]
    got: dict[str, str] = {}
    lines, logo, skip = [], "", False
    for i, x in enumerate(raw):
        if skip:
            skip = False
            continue
        nxt = raw[i + 1] if i + 1 < len(raw) else ""
        alone = next((k for k, rx in _ALONE.items() if rx.fullmatch(x)), None) or _BARE.get(x.lower())
        if alone and nxt and len(nxt) < 140 and not SECTION.fullmatch(nxt) and not any(rx.fullmatch(nxt) for rx in _ALONE.values()):
            got.setdefault(alone, nxt)
            skip = True
            lines.append(f"{x.rstrip(':')}: {nxt}")
            continue
        hit = next(((k, m["v"]) for k, rx in _LABEL.items() if (m := rx.fullmatch(x)) and len(m["v"]) < 140), None) if len(lines) < 30 else None
        if hit and (":" in x[:30] or hit[0] in ("salary", "location")):
            got.setdefault(hit[0], hit[1])
            lines.append(x)
            continue
        m = re.fullmatch(r"(?i)(?:company )?(?:logo (?:for|of),? )?(.{2,60}?)(?:'s)?,?( company)? logo\.?|logo (?:for|of) (.{2,60})", x)
        if m:
            logo = logo or (m[1] or m[3]).strip()
            continue
        m = re.fullmatch(r"(?i)(?:careers|jobs|working) (?:at|with) ([^.]{2,60})", x) if not got.get("company") and len(lines) < 8 else None
        if m:
            logo = logo or m[1].strip()
        elif not NOISE.fullmatch(x):
            lines.append(x)
    start = next((i for i, x in enumerate(lines) if SECTION.fullmatch(x)), min(len(lines), 25))
    head = [x for x in lines[:start] if not any(rx.fullmatch(x) for rx in _LABEL.values()) and not _URL.fullmatch(x)]
    title = got.get("title", "")
    at = next((i for i, x in enumerate(head) if x == title), None)
    if not title:
        at = next((i for i, x in enumerate(head[:14]) if _titleish(x) and x != logo), None)
        if at is None and len(head) > 1 and _name_ok(head[0]) and len(head[0].split()) > 1 and (_is_place(head[1]) or logo == head[1] or _ORG.search(head[1])):
            at = 0                                        # an unusual title, in the place a title goes
        title = head[at] if at is not None else ""
    company, near = got.get("company", "") or logo, False
    if logo:
        company = next((x for x in head if x.lower().startswith(logo.lower()) and _name_ok(x) and x != title), company)
    if re.fullmatch(r"(?i)not supplied|unknown|n/?a", company):
        company = ""
    m = re.match(r"(.{4,80}?)\s+(?:at|@)\s+([A-Z].{1,60})$", title) or re.match(r"(.{4,80}?)\s+\|\s+(.{2,60})$", title)
    if m and _titleish(m[1]) and not _is_place(m[2]):
        title, company = m[1], company or m[2]
    if not company and at is not None:
        after, before = head[at + 1] if at + 1 < len(head) else "", head[at - 1] if at else ""
        if after and _name_ok(after) and not _titleish(after):
            company, near = after, True
        elif before and _name_ok(before):                  # LinkedIn and many employer pages put the name first
            company, near = before, True
    body = "\n".join(lines)
    if not company:
        for rx in (r"(?m)^About (?!(?i:us|you|the|this|our)\b)([A-Z][\w&.'-]*(?: [A-Z&][\w&.'-]*){0,5})\s*:?$",
                   r"(?:[Jj]oin|[Aa]t|[Jj]oin us at|[Ww]ork (?:for|at|with)) (?!(?i:us|our|the|a|an|this)\b)([A-Z][\w&'-]*(?: (?:[A-Z][\w&'-]*|&|and(?= [A-Z]))){0,5})",
                   r"(?m)^(?!(?i:the|this|our|we|you|it)\b)([A-Z][\w&'-]+(?: [A-Z&][\w&'-]*){0,4}) (?:is|are|has) (?:a|an|one of|the|looking|seeking|hiring|changing|replacing|moving)\b"):
            m = re.search(rx, body)
            if m:
                company = m[1]
                break
    if not title:
        m = re.search(r"(?:looking for|seeking|recruiting|hiring|need|role of|opportunity for)(?: an?| our next| the)?(?: (?:experienced|talented|skilled|motivated|new|dynamic))* ((?:[A-Z][\w/&-]*|of|and|for)(?: (?:[A-Z][\w/&-]*|of|and|for)){0,6})", body)
        if m and _titleish(re.sub(r"( of| and| for)+$", "", m[1])):
            title = re.sub(r"( of| and| for)+$", "", m[1])
    front = [x for x in lines[:max(start, 25)] if x not in (title, company)]
    place = got.get("location") or next((x for x in front[:25] if _is_place(x)), "")
    if not place:
        m = re.search(rf"\b(?:in|based in|at) ((?:[A-Z][a-z]+,? )?{_STATE}(?:,? (?:NSW|VIC|QLD|WA|SA|TAS|ACT|NT))?)\b", body)
        place = m[1] if m else ""
    place = re.split(r"\s+·\s+", place)[0].strip()
    pay = got.get("salary", "") if re.search(r"\d|negotiable|competitive", got.get("salary", ""), re.I) else ""
    pay = pay or next((p for x in lines if x != title and (p := _pay(x))), "")
    kind = got.get("work_type", "")
    if not kind:
        m = next((m for x in front if len(x) < 60 and (m := _WORK.search(x))), None) or _WORK.search(body)
        kind = m.group() if m else ""
    url = got.get("url", "")
    if not _URL.fullmatch(url):
        m = _URL.search(text)
        url = m.group() if m else ""
    used = {title, company} if near else {title}
    first = lines.index(head[at]) + 1 if at is not None and head[at] in lines else 0
    start = next((i for i, x in enumerate(lines) if i >= first and (SECTION.fullmatch(x) or len(x) > 60 and not (_is_place(x) or _pay(x) or _titleish(x)))), start)
    job = "\n".join(x for x in lines[start:] if x not in used).strip()
    if len(job) < 40:
        job = "\n".join(x for x in lines if x not in used and not (_is_place(x) or any(rx.fullmatch(x) for rx in _LABEL.values()) or _URL.fullmatch(x))).strip()
    return {"title": re.sub(r"\s+", " ", title).strip(" -–|")[:200], "company": re.sub(r"\s+", " ", company).strip(" -–|,")[:160], "location": place[:200], "salary_text": pay[:200], "work_type": kind[:80],
            "description": job if len(job) >= 40 else "", "url": url, "text": body}


def missing(ad: dict) -> list[str]:
    return [label for key, label in FIELDS if not ad.get(key)]


def from_text(text: str, url: str | None = None, source: str = "manual") -> JobPosting:
    ad = parse_ad(text)
    m = _DATE.search(text)
    closes = None
    if m:
        mon = int(m[2]) if m[2].isdigit() else MONTHS.index(m[2][:3].lower()) + 1 if m[2][:3].lower() in MONTHS else 0
        try:
            closes = date(int(m[3]), mon, int(m[1]))
        except ValueError:
            pass
    return make(ad["title"], ad["company"], ad["text"], url or ad["url"] or None, location=ad["location"] or None, salary_text=ad["salary_text"] or None, work_type=ad["work_type"] or None,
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

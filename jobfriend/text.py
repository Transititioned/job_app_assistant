"""Deterministic text helpers.

The figure, company and title rules are ported from OpenApply (nturl/openapply 20f2dfb, src/truth.ts and
src/prior.ts), MIT licence, (c) 2026 Noel Turlington. See THIRD_PARTY_NOTICES.md.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata

STOP = set("""a an the and or of in on for to at by with from as is are be been was were will would can could should this that these
those it its you your we our us they their i my me who which what when where how if any all more most other such not no than then into across
within over under per via also both either etc eg ie have has had do does did about up out so but""".split())
GENERIC = set("""experience experienced ability able skill skills demonstrated demonstrate proven strong excellent solid extensive knowledge
understanding work working role team teams including include required requirement requirements essential desirable preferred highly regarded
years year minimum least good great high level relevant similar environment environments background exposure familiarity track record
successful successfully effective effectively plus advantage advantageous ideally must need looking join opportunity candidate previous
deliver delivering manage manages managed managing management manager provide providing using use well new key complex large business""".split())
TECH = set("""python java javascript typescript sql azure aws gcp sap oracle salesforce servicenow jira confluence power excel tableau
snowflake databricks kubernetes docker terraform react linux windows dynamics workday pronto agile scrum kanban itil prince2 visio
sharepoint github gitlab jenkins graphql""".split())
TITLE_WORDS = set("""manager lead leader director analyst consultant engineer head officer architect coordinator specialist developer
administrator advisor adviser owner master partner principal executive chief supervisor associate scientist designer tester trainer
president founder contractor pm cio cto ciso""".split())
LIMITERS = ["acting", "assistant", "associate", "interim", "deputy", "contract", "junior", "trainee", "intern", "vice", "part-time", "co-lead"]
_SUFFIXES = {"inc", "llc", "ltd", "pty", "limited", "corp", "co", "group", "australia", "holdings", "technologies", "external"}
_LEVEL = {"senior", "sr", "staff", "principal", "lead", "junior", "jr", "associate", "intern"}
FIGURE = re.compile(r"\$?\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b|million\b|billion\b|[kmb]\b|x\b)?\+?", re.I)
NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_WORDS |= {"thirty": "30", "forty": "40", "fifty": "50", "hundred": "100"}
_WORD_FIGURE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b(?=[\s-]+(?:years?|months?|weeks?|people|staff|million|billion|percent|"
                          r"direct|sites?|projects?|teams?|countries|states|clients?|users?|vendors?|person))", re.I)


def sha(data: bytes | str) -> str:
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower().replace("’", "").replace("'", "").replace("&", " and ")
    return re.sub(r"[^a-z0-9+#]+", " ", s).strip()


def stem(w: str) -> str:
    while True:
        for suf in ("ement", "ment", "ing", "ies", "ed", "er", "or", "es", "s", "e", "y"):
            if w.endswith(suf) and len(w) - len(suf) >= 4 and not (suf == "s" and w.endswith("ss")):
                w = w[: -len(suf)]
                break
        else:
            return w


def words(s: str) -> list[str]:
    return norm(s).split()


def terms(s: str) -> set[str]:
    """Stems that carry meaning."""
    return {stem(w) for w in words(s) if w not in STOP and w not in GENERIC and (len(w) > 1)}


def named_terms(s: str) -> set[str]:
    """Named things (products, standards, certifications): acronyms, names with digits, and capitals inside a sentence."""
    out = set()
    for sentence in re.split(r"(?<=[.!?:;])\s+|\n+", s or ""):
        for i, m in enumerate(re.finditer(r"[A-Za-z0-9][A-Za-z0-9+#.\-]*", sentence)):
            w = m.group().strip(".-")
            low = w.lower()
            if not w or low in STOP or low in GENERIC or len(w) < 2:
                continue
            acronym = sum(c.isupper() for c in w) >= 2
            digits = any(c.isdigit() for c in w) and any(c.isalpha() for c in w) and not re.fullmatch(r"\d+(st|nd|rd|th|k|m|b|x)", low)
            capital = i > 0 and w[0].isupper() and low not in TITLE_WORDS
            if acronym or digits or capital or low in TECH:
                out.add(norm(w))
    return {x for x in out if x}


def has_term(term: str, text_norm: str) -> bool:
    return f" {term} " in f" {text_norm} "


def whole_word(keyword: str, text: str) -> bool:
    """Whole words only, so "AI" never matches "Retail"."""
    k = norm(keyword)
    return bool(k) and has_term(k, norm(text))


def figure_key(f: str) -> str:
    f = f.lower().replace("percent", "%").replace("million", "m").replace("billion", "b")
    return re.sub(r"[\s,$+]", "", f)


def figures(s: str) -> dict[str, str]:
    """Normalised figure -> how it was written. "$4.2M" and "4.2 million" are the same figure."""
    out = {figure_key(m.group()): m.group().strip() for m in FIGURE.finditer(s or "")}
    for m in _WORD_FIGURE.finditer(s or ""):
        out.setdefault(NUMBER_WORDS[m.group(1).lower()], m.group())
    return {k: v for k, v in out.items() if k}


def company_key(name: str) -> str:
    t = words(re.sub(r"\([^)]*\)", " ", name or ""))
    while len(t) > 1 and t[-1] in _SUFFIXES:
        t.pop()
    return "".join(t)


UNKNOWN_COMPANY = "Unknown advertiser"


def same_company(a: str | None, b: str | None) -> bool:
    return bool(a and b) and UNKNOWN_COMPANY not in (a, b) and company_key(a) == company_key(b) != ""


def title_terms(t: str) -> set[str]:
    return {stem(w) for w in words(t) if w not in _LEVEL and w not in STOP}


def titles_similar(a: str, b: str) -> bool:
    x, y = title_terms(a), title_terms(b)
    return bool(x and y) and len(x & y) / len(x | y) >= 0.6


def slug(s: str, n: int = 40) -> str:
    return re.sub(r"\s+", "-", norm(s))[:n].strip("-") or "item"


def safe_filename(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r'[^\w\s().-]', " ", s)).strip(" .")[:120] or "Document"

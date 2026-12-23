"""The copy sheet: one local page with everything a form asks for, each part one click to copy."""
from __future__ import annotations

from html import escape as h

from .contracts import ApplicationPack, FieldAnswer, JobPosting, Profile
from .text import safe_filename

CSS = """body{font:16px/1.5 system-ui,Segoe UI,sans-serif;max-width:820px;margin:0 auto;padding:20px;color:#17212b;background:#fff}
h1{font-size:22px;margin:0 0 2px}h2{font-size:16px;margin:26px 0 8px;border-bottom:1px solid #cfd8de;padding-bottom:4px}
.row{display:grid;grid-template-columns:1fr auto;gap:4px 14px;align-items:start;padding:9px 0;border-bottom:1px solid #e9eef1}
.q{font-size:14px;color:#50606d}.v{white-space:pre-wrap;overflow-wrap:anywhere}.n{font-size:13px;color:#7a4b00}
button,a.b{font:600 14px system-ui,Segoe UI,sans-serif;background:#0b5c5c;color:#fff;border:0;border-radius:6px;padding:7px 14px;cursor:pointer;text-decoration:none;display:inline-block;min-width:64px;text-align:center}
button:focus-visible,a.b:focus-visible{outline:3px solid #f0a500;outline-offset:2px}button.done{background:#3d7a3d}
@media(prefers-color-scheme:dark){body{background:#12181d;color:#e6edf1}h2,.row{border-color:#2d3a43}.q{color:#a3b3be}.n{color:#f0c674}}"""
JS = """document.addEventListener('click',async e=>{const b=e.target.closest('button[data-c]');if(!b)return;
const t=document.getElementById(b.dataset.c).textContent;try{await navigator.clipboard.writeText(t)}catch(_){const a=document.createElement('textarea');a.value=t;
document.body.append(a);a.select();document.execCommand('copy');a.remove()}b.textContent='Copied';b.classList.add('done');setTimeout(()=>{b.textContent='Copy'},1600)})"""


def render(pack: ApplicationPack, p: JobPosting, profile: Profile, letter: str, file_url=None) -> str:
    n = 0

    def row(q: str, v: str, note: str = "") -> str:
        nonlocal n
        n += 1
        return (f'<div class="row"><div><div class="q">{h(q)}</div><div class="v" id="c{n}">{h(v)}</div>' + (f'<div class="n">{h(note)}</div>' if note else "") +
                f'</div><button type="button" data-c="c{n}" aria-label="Copy {h(q[:80], quote=True)}">Copy</button></div>')

    def qs(items: list[FieldAnswer]) -> str:
        return "".join(row(a.question, a.value or "") if a.state != "on_form" else f'<div class="row"><div><div class="q">{h(a.question)}</div><div class="n">Answer this one yourself on the form.</div></div></div>'
                       for a in items)
    first, _, last = profile.full_name.partition(" ")
    you = [(k, v) for k, v in (("Full name", profile.full_name), ("First name", first), ("Last name", last), ("Email", profile.email), ("Phone", profile.phone),
                               ("Location", profile.location), ("LinkedIn", profile.linkedin)) if v]
    link = p.apply_url or p.source_url
    out = [f'<!doctype html><html lang="en-AU"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{h(p.title)}, {h(p.company)}</title><style>{CSS}</style>',
           f'<h1>{h(p.title)}</h1><div class="q">{h(p.company)}{h(", " + p.location if p.location else "")}</div>']
    if link and link.startswith(("http://", "https://")):
        out.append(f'<p><a class="b" href="{h(link, quote=True)}" target="_blank" rel="noopener noreferrer">Open the application page</a></p>')
    if pack.documents:
        out.append("<h2>Files to attach</h2>" + "".join(
            f'<div class="row"><div class="v">{h(d.employer_filename)}<div class="q">{h(d.role.replace("_", " ").capitalize())}{f", {d.pages} page" + ("s" if d.pages != 1 else "") if d.pages else ""}</div></div>'
            + (f'<a class="b" href="{h(file_url(d), quote=True)}" download="{h(d.employer_filename, quote=True)}">Save</a>' if file_url else "") + "</div>" for d in pack.documents))
    uniq, common = [a for a in pack.answers if not a.common], [a for a in pack.answers if a.common]
    if uniq:
        out.append("<h2>Answers for this job</h2>" + qs(uniq))
    if pack.criteria:
        out.append("<h2>Selection criteria</h2>" + "".join(row(c.criterion, c.text, f"{len(c.text.split())} words") for c in pack.criteria))
    if common:
        out.append("<h2>Common answers</h2>" + qs(common))
    if letter:
        out.append("<h2>Cover letter</h2>" + row("Whole letter", letter))
    out.append("<h2>Your details</h2>" + "".join(row(k, v) for k, v in you) + f"<script>{JS}</script></html>")
    return "".join(out)


def file_name(pattern: str, profile: Profile, p: JobPosting, document: str, ext: str) -> str:
    """The name an employer sees. It never includes your own résumé label."""
    try:
        s = pattern.format(name=profile.full_name or "Resume", document=document, title=p.title, company=p.company)
    except (KeyError, IndexError, ValueError):
        s = f"{profile.full_name} - {document}"
    return f"{safe_filename(s)}.{ext}"

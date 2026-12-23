"""Read and edit Word résumés in place, so fonts, spacing, bullets and layout stay as they were."""
from __future__ import annotations

import copy
import io
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt

from .contracts import EditOp
from .store import UserError
from .text import sha

_MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


@dataclass
class Para:
    index: int
    el: object
    text: str
    bullet: bool
    level: int
    style: str
    bold: bool
    size: float
    textbox: bool

    @property
    def anchor(self) -> str:
        return f"p{self.index}-{sha(self.text)[:8]}"


def _nodes(p) -> list[tuple[object | None, str]]:
    """Text nodes in order. A tab or line break has no text node to edit, so it comes back as (None, char)."""
    out = []
    for n in p.iter(qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr"), qn("w:noBreakHyphen")):
        if n.tag == qn("w:tab") and n.getparent().tag != qn("w:r"):
            continue                                      # a tab stop definition, not a tab
        if next((a for a in n.iterancestors() if a.tag == qn("w:p")), None) is not p:
            continue                                      # belongs to a text box inside this paragraph
        out.append((n, n.text or "") if n.tag == qn("w:t") else (None, "-" if n.tag == qn("w:noBreakHyphen") else "\t" if n.tag == qn("w:tab") else "\n"))
    return out


def text_of(p) -> str:
    return "".join(t for _, t in _nodes(p))


def paragraphs(doc) -> list[Para]:
    styles = {s.style_id: s for s in doc.styles}
    out = []
    for el in doc.element.body.iter(qn("w:p")):
        anc = [a.tag for a in el.iterancestors()]
        if _MC_FALLBACK in anc:
            continue                                      # duplicate copy of a text box for old Word versions
        ppr = el.find(qn("w:pPr"))
        sid = ppr.find(qn("w:pStyle")).get(qn("w:val")) if ppr is not None and ppr.find(qn("w:pStyle")) is not None else None
        st = styles.get(sid) if sid else None
        num = ppr.find(qn("w:numPr")) if ppr is not None else None
        s = st
        while num is None and s is not None:
            sp = s.element.find(qn("w:pPr"))
            num = sp.find(qn("w:numPr")) if sp is not None else None
            s = getattr(s, "base_style", None)
        lvl = num.find(qn("w:ilvl")) if num is not None else None
        text = text_of(el)
        runs = [r for r in el.iter(qn("w:r")) if "".join(t.text or "" for t in r.iter(qn("w:t"))).strip()]

        def rp(r, tag):
            x = r.find(qn("w:rPr"))
            return x.find(qn(tag)) if x is not None else None
        name = st.name if st is not None else "Normal"
        bold = bool(runs) and all(rp(r, "w:b") is not None and rp(r, "w:b").get(qn("w:val")) not in ("0", "false") for r in runs)
        size = max([int(float(rp(r, "w:sz").get(qn("w:val")))) / 2 for r in runs if rp(r, "w:sz") is not None] or [0])
        out.append(Para(len(out), el, text, num is not None and "heading" not in name.lower() or bool(re.match(r"\s*[•▪◦‣·]\s*", text)),
                        int(lvl.get(qn("w:val"))) if lvl is not None else 0, name, bold, size, qn("w:txbxContent") in anc))
    return out


def open_doc(data: bytes):
    try:
        return Document(io.BytesIO(data))
    except Exception as e:
        raise UserError("That file could not be opened as a Word .docx document.") from e


def bullet_groups(paras: list[Para]) -> list[list[Para]]:
    """Runs of neighbouring bullets at one level, which can be reordered or added to."""
    groups, cur = [], []
    for p in paras:
        joined = cur and p.el.getprevious() is cur[-1].el and p.level == cur[-1].level
        if p.bullet and p.text.strip() and not p.textbox and (not cur or joined):
            cur.append(p)
        else:
            if cur:
                groups.append(cur)
            cur = [p] if p.bullet and p.text.strip() and not p.textbox else []
    return groups + ([cur] if cur else [])


def replace_text(el, new: str) -> None:
    """Change only the characters that differ. New characters take the formatting of the text they replace."""
    nodes = _nodes(el)
    old = "".join(t for _, t in nodes)
    if old == new:
        return
    a = len(os.path.commonprefix([old, new]))
    b = len(os.path.commonprefix([old[a:][::-1], new[a:][::-1]]))
    lo, hi, mid = a, len(old) - b, new[a:len(new) - b]
    if "\n" in mid or "\t" in mid:
        raise UserError("An edit cannot add line breaks or tabs.")
    pos, done, last = 0, False, None
    for node, t in nodes:
        s, e = pos, pos + len(t)
        pos = e
        if node is None:
            if s < hi and e > lo:
                raise UserError("That line contains a tab or line break where the change falls. Edit it in Word instead.")
            continue
        last = node
        x, y = max(lo, s), min(hi, e)
        touches = x < y or (lo == hi and s <= lo <= e and not done)
        if not touches:
            continue
        node.text = t[: x - s] + ("" if done else mid) + t[max(y, x) - s:]
        node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        done = True
    if not done:
        if last is None:
            raise UserError("That line has no editable text.")
        last.text = (last.text or "") + mid


def _clone_bullet(el, text: str):
    new = copy.deepcopy(el)
    for tag in ("w:bookmarkStart", "w:bookmarkEnd", "w:proofErr", "w:hyperlink", "w:ins", "w:del", "w:commentRangeStart", "w:commentRangeEnd"):
        for x in list(new.iter(qn(tag))):
            x.getparent().remove(x)
    runs = [r for r in new.iter(qn("w:r")) if any((t.text or "").strip() for t in r.iter(qn("w:t")))]
    if not runs:
        raise UserError("No bullet to copy the formatting from.")
    keep = max(runs, key=lambda r: len("".join(t.text or "" for t in r.iter(qn("w:t")))))
    for r in list(new.iter(qn("w:r"))):
        if r is not keep:
            r.getparent().remove(r)
    ts = list(keep.iter(qn("w:t")))
    lead = re.match(r"\s*[•▪◦‣·]\s*", text_of(el))
    ts[0].text = (lead.group() if lead else "") + text
    ts[0].set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    for t in ts[1:]:
        t.getparent().remove(t)
    return new


def apply_edits(data: bytes, edits: list[EditOp]) -> bytes:
    """Apply accepted edits to a copy. Rejected and pending edits leave the original untouched, byte for byte."""
    live = [e for e in edits if e.decision in ("accepted", "edited")]
    if not live:
        return data
    doc = open_doc(data)
    by = {p.anchor: p for p in paragraphs(doc)}

    def at(anchor: str) -> Para:
        if anchor not in by:
            raise UserError("The résumé has changed since this edit was suggested. Prepare the application again.")
        return by[anchor]
    for e in live:
        if e.op == "replace_text":
            replace_text(at(e.anchor).el, e.after or "")
    for e in live:
        if e.op == "reorder":
            els = [at(a).el for a in e.order]
            slots = sorted((at(a) for a in e.order), key=lambda p: p.index)
            parent, start = slots[0].el.getparent(), slots[0].el.getparent().index(slots[0].el)
            pprs = [copy.deepcopy(p.el.find(qn("w:pPr"))) for p in slots]     # spacing belongs to the position
            for el in els:
                parent.remove(el)
            for i, el in enumerate(els):
                old = el.find(qn("w:pPr"))
                if old is not None:
                    el.remove(old)
                if pprs[i] is not None:
                    el.insert(0, pprs[i])
                parent.insert(start + i, el)
    for e in reversed(live):
        if e.op == "insert":
            el = at(e.anchor).el
            el.addnext(_clone_bullet(el, e.after or ""))
    for e in live:
        if e.op == "remove":
            el = at(e.anchor).el
            el.getparent().remove(el)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def letter_docx(resume: bytes | None, blocks: list[tuple[str, str]]) -> bytes:
    """A plain letter in the résumé's own font. Blocks are (kind, text): name, contact, text, heading."""
    font, size = "Calibri", 11.0
    if resume:
        paras = [p for p in paragraphs(open_doc(resume)) if len(p.text) > 40]
        src = open_doc(resume)
        normal = src.styles["Normal"].font
        run_fonts = [f.get(qn("w:ascii")) for p in paras for f in p.el.iter(qn("w:rFonts")) if f.get(qn("w:ascii"))]
        font = normal.name or (max(set(run_fonts), key=run_fonts.count) if run_fonts else font)
        size = min(12.0, max(10.5, normal.size.pt if normal.size else 11.0))
    d = Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = 7560310, 10692130                       # A4
    sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = 914400
    st = d.styles["Normal"]
    st.font.name, st.font.size = font, Pt(size)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), font)
    st.paragraph_format.space_after = Pt(9)
    st.paragraph_format.line_spacing = 1.1
    for kind, text in blocks:
        p = d.add_paragraph()
        r = p.add_run(text)
        if kind == "name":
            r.bold, r.font.size = True, Pt(size + 4)
            p.paragraph_format.space_after = Pt(0)
        elif kind == "contact":
            p.paragraph_format.space_after = Pt(18)
        elif kind == "heading":
            r.bold = True
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.keep_with_next = True
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def find_office() -> str | None:
    for c in (os.environ.get("JOBFRIEND_SOFFICE"), shutil.which("soffice"), shutil.which("libreoffice"),
              r"C:\Program Files\LibreOffice\program\soffice.exe", "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if c and Path(c).exists():
            return c
    return None


_WORD = """$ErrorActionPreference='Stop'; $w=New-Object -ComObject Word.Application; $w.Visible=$false
try { $d=$w.Documents.Open($env:JF_IN,$false,$true); $d.ExportAsFixedFormat($env:JF_OUT,17); $d.Close(0) } finally { $w.Quit() }"""


def to_pdf(data: bytes) -> bytes | None:
    """PDF through Microsoft Word on Windows when it is installed, otherwise LibreOffice. None when neither is available."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        src, dst = Path(tmp) / "document.docx", Path(tmp) / "document.pdf"
        src.write_bytes(data)
        if os.name == "nt":
            try:
                subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _WORD], timeout=90, capture_output=True,
                               env={**os.environ, "JF_IN": str(src), "JF_OUT": str(dst)})
            except (OSError, subprocess.TimeoutExpired):
                pass
        office = find_office()
        if not dst.exists() and office:
            try:
                subprocess.run([office, f"-env:UserInstallation={(Path(tmp) / 'profile').as_uri()}", "--headless", "--convert-to", "pdf",
                                "--outdir", tmp, str(src)], timeout=120, capture_output=True)
            except (OSError, subprocess.TimeoutExpired):
                pass
        return dst.read_bytes() if dst.exists() else None


def page_count(pdf: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(pdf)).pages)

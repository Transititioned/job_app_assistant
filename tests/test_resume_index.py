"""The résumé folders and their index. Every document here is fictional and made by the test."""
import copy
import io
import os
import shutil
import time
from pathlib import Path

import pytest
from docx import Document
from test_quick import ff  # noqa: F401

from jobfriend import choose, demo, resume_index
from jobfriend.resume_index import ResumeIndex
from jobfriend.store import UserError
from jobfriend.text import sha

LETTER = ["Morgan Tester", "morgan.tester@example.com", "Dear Hiring Manager", "I am applying for the ERP Project Manager role at Example Foods. I have led ERP upgrades since 2015 and would bring calm delivery.",
          "I led a cutover across six sites and kept the executive informed each week.", "Kind regards", "Morgan Tester"]
ADVERT = ["Position Description", "Project Manager", "About the role", "You will lead projects across the group and report to the PMO. You will manage budgets, vendors and risk.", "Skills", "PRINCE2 or similar."]


def word(lines):
    d = Document()
    for x in lines:
        d.add_paragraph(x)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


def cv(base=demo.ERP, **change):
    return ERP if base is demo.ERP and not change else demo.resume(copy.deepcopy(base) | change)


ERP = demo.resume(demo.ERP)                               # one file, so copies of it are copies


def pdf(lines):
    """The smallest PDF with real text in it."""
    text = "BT /F1 10 Tf 40 800 Td 14 TL " + " ".join(f"({x.translate({40: '[', 41: ']', 92: '/'})}) Tj T*" for x in lines) + " ET"
    objs = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>", "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
            f"<</Length {len(text)}>>stream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = "%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{i} 0 obj{o}endobj\n"
    x = len(out)
    return (out + "xref\n0 6\n0000000000 65535 f \n" + "".join(f"{a:010} 00000 n \n" for a in at) + f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{x}\n%%EOF").encode("latin-1")


BA = cv(summary="Senior business analyst who turns messy requirements into working systems for insurers.", jobs=[
    ("Senior Business Analyst", "Example Insurance", "Mar 2020 – Present", ["Mapped 42 claims processes and wrote the requirements for a new claims platform."]),
    ("Business Analyst", "Sample Bank", "Jan 2016 – Feb 2020", ["Ran requirements workshops for a lending system used by 300 staff."])], skills=["BPMN, Visio, SQL, user stories"])


@pytest.fixture
def tree(tmp_path):
    """Two folders with the sort of thing that collects in them."""
    top = tmp_path / "Resumes & Cover Letters"
    files = {"PM resume/Morgan Tester - ERP.docx": cv(), "PM resume/2024/old/Morgan Tester - AI.docx": cv(demo.AI), "PM resume/Cover letter Example Foods.docx": word(LETTER),
             "PM resume/~$rgan Tester - ERP.docx": b"lock", "PM resume/PD Project Manager.docx": word(ADVERT), "PM resume/notes.txt": b"hello", "PM resume/~WRL0001.tmp": b"x",
             "BA resume/Custom/Morgan_Tester_BA.docx": BA, "BA resume/Custom/Copy of ERP.docx": cv(), "BA resume/Custom/Letter for bank.docx": word(LETTER), "BA resume/Custom/ancient.doc": b"\xd0\xcf",
             "BA resume/Custom/broken.docx": b"not a zip"}
    for n, b in files.items():
        (top / n).parent.mkdir(parents=True, exist_ok=True)
        (top / n).write_bytes(b)
    return top


@pytest.fixture
def lib(store, tree):
    x = ResumeIndex(store)
    x.add_folder(str(tree / "PM resume"))
    x.add_folder(f'"{tree / "BA resume/Custom"}"')
    return x


def names(x):
    return sorted(d["file"] for d in x.docs())


def snapshot(top):
    return {str(p): (p.stat().st_mtime_ns, sha(p.read_bytes())) for p in sorted(top.rglob("*")) if p.is_file()}


def test_finds_resumes_and_leaves_the_rest_out(lib, tree):
    before = snapshot(tree)
    last = lib.refresh()
    st = lib.state()
    assert names(lib) == ["Morgan Tester - AI.docx", "Morgan Tester - ERP.docx", "Morgan_Tester_BA.docx"] and not last["error"] and st["resumes"] == 3
    erp = next(d for d in lib.docs() if "ERP" in d["file"])
    assert [Path(p["path"]).name for p in erp["places"]] == ["Morgan Tester - ERP.docx", "Copy of ERP.docx"] and st["copies"] == 1, "one document, both places"
    assert [p["folder"] for p in erp["places"]] == ["PM resume", os.path.join("BA resume", "Custom")]
    assert {x["file"]: x["kind"] for x in st["left_out"]} == {"Cover letter Example Foods.docx": "cover_letter", "PD Project Manager.docx": "other"}, "the same letter twice is listed once"
    assert {x["file"] for x in st["problems"]} == {"ancient.doc", "broken.docx"} and all(x["problem"] for x in st["problems"])
    assert not any("~" in str(x) for x in (st["problems"], st["left_out"]))
    assert snapshot(tree) == before, "your files are only ever read"
    assert st["browse_root"] == str(tree), "the chooser opens in the folder they share"


def test_second_refresh_reads_nothing(lib, monkeypatch):
    lib.refresh()
    monkeypatch.setattr(resume_index, "read", lambda *a: pytest.fail("nothing changed, so nothing is parsed"))
    (Path(lib.state()["folders"][1]["path"]) / "broken.docx").unlink()
    last = lib.refresh()
    assert [last[k] for k in ("new", "changed", "renamed", "removed", "error")] == [0, 0, 0, 1, ""]


def test_new_changed_renamed_moved_deleted(lib, tree):
    lib.refresh()
    erp = lib.search("ERP Bluegum")["resumes"][0]
    lib.mark(erp["id"], base=True)
    (tree / "BA resume/Custom/Copy of ERP.docx").unlink()
    (tree / "PM resume/Morgan Tester - ERP.docx").rename(tree / "BA resume/Custom/ERP renamed.docx")          # another name and another folder
    (tree / "PM resume/2024/old/Morgan Tester - AI.docx").write_bytes(cv(demo.AI, skills=["Copilot, Quantumleap"]))
    (tree / "PM resume/New one.docx").write_bytes(cv(summary="Senior project manager for water utilities, with calm delivery in regulated places."))
    last = lib.refresh()
    assert [last[k] for k in ("new", "changed", "renamed")] == [1, 1, 1]
    assert names(lib) == ["ERP renamed.docx", "Morgan Tester - AI.docx", "Morgan_Tester_BA.docx", "New one.docx"]
    assert [b["file"] for b in lib.state()["bases"]] == ["ERP renamed.docx"], "a base stays a base when it's renamed"
    assert lib.search("Quantumleap")["total"] == 1 and lib.search("renamed")["total"] == 1
    (tree / "BA resume/Custom/ERP renamed.docx").unlink()
    (tree / "PM resume/New one.docx").unlink()
    assert lib.refresh()["removed"] == 2 and lib.search("water utilities")["total"] == 0
    assert lib.state()["lost_bases"] == ["ERP renamed.docx"], "a base that disappears is reported"
    (tree / "PM resume/Back again.docx").write_bytes(cv())
    lib.refresh()
    assert [b["file"] for b in lib.state()["bases"]] == ["Back again.docx"] and not lib.state()["lost_bases"]


def test_an_edit_is_followed_but_a_name_swap_is_not(lib, tree):
    lib.refresh()
    a, b = tree / "PM resume/Morgan Tester - ERP.docx", tree / "PM resume/2024/old/Morgan Tester - AI.docx"
    old = sha(b.read_bytes())
    b.write_bytes(cv(demo.AI, skills=["Copilot"]))
    lib.refresh()
    assert lib.newest(old) == sha(b.read_bytes())
    (tree / "BA resume/Custom/Copy of ERP.docx").unlink()
    x, y = a.read_bytes(), b.read_bytes()
    a.write_bytes(y)
    b.write_bytes(x)
    lib.refresh()
    assert lib.newest(sha(x)) is None and lib.newest(sha(y)) is None and lib.newest(old) == sha(y)


def test_an_unavailable_folder_keeps_its_index(lib, tree):
    lib.refresh()
    shutil.move(tree / "PM resume", tree / "away")
    last = lib.refresh()
    pm = lib.state()["folders"][0]
    assert last["removed"] == 0 and pm["state"] == "unavailable" and "OneDrive" in pm["error"] and pm["resumes"] == 2 and len(names(lib)) == 3
    (tree / "PM resume").mkdir()                          # it's back, but OneDrive hasn't filled it yet
    assert lib.refresh()["removed"] == 0 and "looks empty" in lib.state()["folders"][0]["error"]
    assert lib.refresh(accept_empty=True)["removed"] == 4 and len(names(lib)) == 2, "the button means you meant it. ERP is still there as a copy"
    (tree / "PM resume").rmdir()
    shutil.move(tree / "away", tree / "PM resume")
    lib.refresh()
    assert len(names(lib)) == 3 and lib.state()["folders"][0]["state"] == "ok"


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="needs a folder this user can't open")
def test_a_locked_subfolder_keeps_its_entries(lib, tree):
    lib.refresh()
    (tree / "PM resume/2024").chmod(0)
    last = lib.refresh()
    (tree / "PM resume/2024").chmod(0o755)
    assert last["removed"] == 0


def test_subfolder_errors_keep_entries(lib, monkeypatch):
    lib.refresh()
    real = os.scandir
    monkeypatch.setattr(resume_index.os, "scandir", lambda p: (_ for _ in ()).throw(PermissionError(13, "no")) if str(p).endswith("2024") else real(p))
    assert lib.refresh()["removed"] == 0 and len(names(lib)) == 3 and "couldn't be opened" in lib.state()["folders"][0]["error"]


def test_online_only_files_are_never_downloaded_unasked(lib, tree, monkeypatch):
    lib.refresh()
    real, online = lib._scan, set()

    def scan(root, skip):
        seen, bad = real(root, skip)
        for s in seen.values():
            s.online = s.name in online
        return seen, bad
    monkeypatch.setattr(lib, "_scan", scan)
    real_read = resume_index.read
    monkeypatch.setattr(resume_index, "read", lambda *a: pytest.fail("reading it would download it"))
    online |= {"Morgan Tester - AI.docx", "AI moved.docx", "Cloud only.docx"}
    lib.refresh()                                         # "Free up space" on a file already read: still fully searchable
    assert lib.search("Azure OpenAI")["resumes"][0]["places"][0]["online"] and lib.state()["online"] == 0
    (tree / "PM resume/2024/old/Morgan Tester - AI.docx").rename(tree / "PM resume/AI moved.docx")
    (tree / "PM resume/Cloud only.docx").write_bytes(cv(summary="Senior project manager for antarctic logistics, with calm delivery in hard places."))
    last = lib.refresh()
    assert last["renamed"] == 1 and lib.state()["online"] == 1 and lib.search("antarctic")["total"] == 0
    (tree / "PM resume/AI moved.docx").write_bytes(cv(demo.AI, skills=["Quantumleap"]))
    lib.refresh()
    assert lib.search("Azure OpenAI")["total"] == 1 and any("only in OneDrive" in p["problem"] for p in lib.state()["problems"])
    monkeypatch.setattr(resume_index, "read", real_read)
    lib.refresh(download=True)
    assert lib.state()["online"] == 0 and lib.search("antarctic")["total"] == 1 and lib.search("Quantumleap")["total"] == 1


def test_a_file_that_wont_open_is_reported_and_retried(lib, tree, monkeypatch):
    real = open

    def locked(p, *a, **k):
        if str(p).endswith("BA.docx"):
            raise PermissionError(13, "Permission denied")
        return real(p, *a, **k)
    monkeypatch.setattr(resume_index, "open", locked, raising=False)
    lib.refresh()
    assert any("open in another program" in p["problem"] and "BA" in p["file"] for p in lib.state()["problems"]) and len(names(lib)) == 2
    monkeypatch.undo()
    lib.refresh()
    assert len(names(lib)) == 3 and not any("BA" in p["file"] for p in lib.state()["problems"])


def test_a_crash_part_way_is_reported_and_finished_next_time(lib, monkeypatch):
    real, n = lib._one, []

    def dies(*a):
        n.append(1)
        if len(n) == 3:
            raise RuntimeError("power cut")
        return real(*a)
    monkeypatch.setattr(lib, "_one", dies)
    assert "power cut" in lib.refresh()["error"] and "power cut" in lib.state()["last"]["error"] and lib.state()["running"] is None
    monkeypatch.undo()
    lib.refresh()
    assert len(names(lib)) == 3 and lib.search("claims platform")["total"] == 1 and lib.search("Azure OpenAI")["total"] == 1, "what was read before the crash is searchable too"


def test_same_folders_same_index(lib, tree, store, tmp_path):
    from jobfriend.store import Store
    other = ResumeIndex(Store(tmp_path / "home2"))
    for p in ("PM resume", "BA resume/Custom"):
        other.add_folder(str(tree / p))
    for x in (lib, other):
        x.refresh()

    def content(x):
        with x._db() as db:
            return [[tuple(r) for r in db.execute(q)] for q in ("SELECT * FROM docs ORDER BY sha", "SELECT * FROM passages ORDER BY sha, n", "SELECT folder_id, rel, sha, problem FROM files ORDER BY 1, 2", "SELECT * FROM search ORDER BY sha")]
    assert content(lib) == content(other)


def test_search(lib):
    lib.refresh()
    hit = lib.search("requirements lending")
    assert hit["total"] == 1 and "lending system" in hit["resumes"][0]["passages"][0]["text"] and hit["resumes"][0]["passages"][0]["employer"] == "Sample Bank"
    assert lib.search("visio")["resumes"][0]["file"] == "Morgan_Tester_BA.docx" and "BPMN" in lib.search("visio")["resumes"][0]["skills"]
    assert lib.search("requir")["total"] == 1 and lib.search("zebra")["total"] == 0 and lib.search("!!")["total"] == 0 and lib.search()["total"] == 3
    assert lib.search('"claims platform"')["total"] == 1 and lib.search('"platform claims"')["total"] == 0
    for odd in ('"', "AND", "a OR", "NEAR(", "col:x", "*", "C++", "résumé", "50%"):
        lib.search(odd)
    ba = lib.state()["folders"][1]["id"]
    assert lib.search(folder=ba)["total"] == 2 and lib.search(role="BUSINESS_ANALYST")["total"] == 1 and "passages" in lib.text(hit["resumes"][0]["id"])


def test_pdfs_are_read_and_scans_are_explained(lib, tree):
    (tree / "PM resume/Morgan GRC CV.pdf").write_bytes(pdf(["Morgan Tester", "GRC Manager", "morgan.tester@example.com", "PROFESSIONAL EXPERIENCE", "GRC Manager, Example Energy, Jan 2019 - Present",
                                                          "- Built the control library for ISO 27001 and closed 31 audit findings", "across three states.", "Risk Analyst, Sample Water, Jan 2014 - Dec 2018", "- Ran the risk register.", "SKILLS", "ISO 27001, Archer"]))
    (tree / "PM resume/Scan.pdf").write_bytes(pdf([]))
    lib.refresh()
    r = lib.search("archer findings")["resumes"][0]
    assert r["format"] == "pdf" and r["passages"][0]["text"].endswith("across three states.") and r["passages"][0]["employer"] == "Example Energy"
    assert "scan" in next(x["why"] for x in lib.state()["left_out"] if x["file"] == "Scan.pdf")
    with pytest.raises(UserError, match="Word"):
        lib.mark(r["id"], base=True)


def test_you_can_overrule_what_counts(lib):
    lib.refresh()
    pd = next(x for x in lib.state()["left_out"] if "PD" in x["file"])
    lib.mark(pd["id"], include=True)
    assert "PD Project Manager.docx" in names(lib) and lib.search("PMO")["total"]
    lib.refresh()
    assert "PD Project Manager.docx" in names(lib)
    lib.mark(pd["id"], include=False)
    assert next(x["why"] for x in lib.state()["left_out"] if x["id"] == pd["id"]) == "You left it out"


def test_folder_rules(lib, tree, store):
    lib.add_folder(str(tree / "PM resume"))               # twice is once
    lib.add_folder(str(tree / "PM resume/2024"))          # inside another: each file is counted in one of them
    lib.refresh()
    assert [f["resumes"] for f in lib.state()["folders"]] == [1, 2, 1] and lib.state()["resumes"] == 3
    lib.remove_folder(lib.state()["folders"][1]["id"])
    assert names(lib) == ["Morgan Tester - AI.docx", "Morgan Tester - ERP.docx"] and lib.search("Visio")["total"] == 0 and (tree / "BA resume/Custom/Morgan_Tester_BA.docx").exists()
    for bad in ("relative/folder", os.path.abspath(os.sep)):
        with pytest.raises(UserError):
            lib.add_folder(bad)
    lib.add_folder(str(tree / "not there yet"))
    lib.refresh()
    assert lib.state()["folders"][-1]["state"] == "unavailable"
    lib.set_browse_root(str(tree / "PM resume"))
    assert lib.state()["browse_root"] == str(tree / "PM resume")


# ---- through the bridge, as FormFriend uses it
def settle(ff):  # noqa: F811
    for _ in range(400):
        st = ff("library")
        if not st["running"]:
            return st
        time.sleep(0.02)
    raise AssertionError("still running")


@pytest.fixture
def linked(ff, tree):  # noqa: F811
    ff("library-folders", add=[str(tree / "PM resume"), str(tree / "BA resume/Custom")])
    settle(ff)
    return ff


def test_recommended_from_the_folders_and_sent_unchanged(linked, tree):
    ff = linked  # noqa: F811
    st = ff("status")
    assert st["resumes"] == [] and st["library"]["resumes"] == 3 and st["rules"]["names"]["Morgan Tester - ERP.docx"].startswith("lib-")
    i = ff("job", title="ERP Project Manager", company="Example Foods")["application_id"]
    r = ff("recommend", application_id=i)
    assert r["variant_id"].startswith("lib-") and r["options"][0]["file"] == "Morgan Tester - ERP.docx" and r["options"][0]["folder"] == "PM resume"
    p = ff("prepare", application_id=i, variant_id=r["variant_id"], applicant_name="Jo Example")
    assert p["files"][0]["unchanged"] and not p["overridden"] and p["resume"]["variant_id"].startswith("cv-")
    ff("approve", application_id=i, pack_sha256=p["pack_sha256"])
    assert ff("file", application_id=i, role="resume").content == (tree / "PM resume/Morgan Tester - ERP.docx").read_bytes()
    # edited in Word afterwards: the approved file stays as approved, and the next job gets the new version
    new = cv(skills=["Pronto Xi, Quantumleap"])
    old = (tree / "PM resume/Morgan Tester - ERP.docx").read_bytes()
    (tree / "PM resume/Morgan Tester - ERP.docx").write_bytes(new)
    (tree / "BA resume/Custom/Copy of ERP.docx").unlink()
    ff("library-refresh", manual=True)
    settle(ff)
    assert ff("file", application_id=i, role="resume").content == old
    j = ff("job", title="ERP Project Manager", company="Another Example")["application_id"]
    r2 = ff("recommend", application_id=j)
    assert r2["options"][0]["sha256"] == sha(new) and r2["options"][0]["was"] == p["resume"]["variant_id"] and len(r2["options"]) == 1
    p2 = ff("prepare", application_id=j, variant_id=p["resume"]["variant_id"], applicant_name="Jo Example")          # a panel still holding the earlier ID
    ff("approve", application_id=j, pack_sha256=p2["pack_sha256"])
    assert ff("file", application_id=j, role="resume").content == new


def test_two_files_with_one_name_are_a_question_not_a_guess(linked, tree):
    ff = linked  # noqa: F811
    (tree / "PM resume/2024/Morgan Tester - ERP.docx").write_bytes(cv(skills=["Older skills"]))
    ff("library-refresh")
    settle(ff)
    i = ff("job", title="ERP Project Manager", company="Example Foods")["application_id"]
    r = ff("recommend", application_id=i)
    both = [o for o in r["options"] if o["file"] == "Morgan Tester - ERP.docx"]
    assert r["variant_id"] is None and len(both) == 2
    for o in both:                                        # using one must not push the other out
        ff("prepare", application_id=i, variant_id=o["variant_id"], applicant_name="Jo Example")
    assert len(ff("status")["resumes"]) == 2
    ff("map-resume", resume_name="Morgan Tester - ERP.docx", variant_id=both[1]["variant_id"])
    assert next(o for o in ff("recommend", application_id=i)["options"] if o["variant_id"] == ff("recommend", application_id=i)["variant_id"])["sha256"] == both[1]["sha256"]


def test_compare_ranks_the_library_and_quotes_it(linked):
    ff = linked  # noqa: F811
    ad = "About you\n• Experience mapping claims processes\n• Strong BPMN and Visio skills\n• Experience with Kubernetes clusters\n"
    i = ff("job", title="Senior Business Analyst", company="Example Insurance", description=ad)["application_id"]
    c = ff("library-compare", application_id=i)
    assert c["compared"] == 3 and c["resumes"][0]["file"] == "Morgan_Tester_BA.docx" and c["resumes"][0]["score"] > c["resumes"][1]["score"] and c["resumes"][0]["reasons"]
    claims, _, k8s = c["requirements"]
    assert claims["match"] == "met" and "42 claims processes" in claims["passages"][0]["text"] and claims["passages"][0]["files"] == ["Morgan_Tester_BA.docx"] and k8s["match"] == "gap" and not k8s["passages"]
    assert ff("resume-option", id=c["resumes"][0]["variant_id"])["file"] == "Morgan_Tester_BA.docx"


def test_choosing_by_hand_opens_in_the_shared_folder(linked, tree, tmp_path, monkeypatch):
    ff, asked = linked, []  # noqa: F811
    picked = tmp_path / "elsewhere.docx"
    picked.write_bytes(cv(skills=["Somewhere else"]))

    def chooser(what, start):
        asked.append((what, start))
        return str(picked)
    monkeypatch.setattr(choose, "choose", chooser)
    r = ff("choose-file")["resume"]
    assert asked == [("file", str(tree))] and r["file"] == "elsewhere.docx" and r["variant_id"].startswith("cv-")
    picked = tree / "PM resume/Morgan Tester - ERP.docx"
    assert ff("choose-file")["resume"]["folder"] == "PM resume"
    monkeypatch.setattr(choose, "choose", lambda *a: "")
    assert ff("choose-file")["resume"] is None
    assert choose.nearest(str(tree / "gone/further")) == str(tree)


def test_library_routes_need_pairing_and_stay_in_bounds(linked, store):
    for path in ("library", "library-refresh", "library-folders", "library-search", "library-text", "library-mark", "library-compare", "choose-file", "choose-folder", "resume-option"):
        assert linked.client.post(f"/bridge/{path}", json={}, headers=linked.headers | {"Authorization": "Bearer no"}).status_code == 401
    linked("library-text", code=400, id="../../etc/passwd")
    linked("library-text", code=400, id="lib-" + "%" * 20)
    assert (store.home / "library/index.db").exists()


def test_a_file_being_saved_is_left_for_next_time(lib, tree, monkeypatch):
    real, n = os.stat, []

    def stat(p, *a, **k):
        if str(p).endswith("BA.docx") and "Morgan" in str(p):
            n.append(1)
            if len(n) == 2:
                os.utime(p, (1, 1))
        return real(p, *a, **k)
    monkeypatch.setattr(resume_index.os, "stat", stat)
    lib.refresh()
    assert any("being saved" in p["problem"] for p in lib.state()["problems"])
    monkeypatch.undo()
    lib.refresh()
    assert len(names(lib)) == 3


def test_long_windows_paths(monkeypatch):
    class Nt:
        name = "nt"
    monkeypatch.setattr(resume_index, "os", Nt)
    far = "C:\\OneDrive\\" + "x" * 250
    assert resume_index._long(far) == "\\\\?\\" + far and resume_index._long("C:\\a") == "C:\\a" and resume_index._long("\\\\srv\\" + "y" * 250).startswith("\\\\?\\UNC\\srv")

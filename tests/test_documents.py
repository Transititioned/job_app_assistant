"""Word edits keep formatting. The guard blocks what the evidence does not support."""
import io
import json
import zipfile

import pytest
from docx import Document

from jobfriend import answers, demo, docx_edit, draft, guard, intake, library
from jobfriend.contracts import EditOp, EvidenceItem, Settings
from jobfriend.docx_edit import apply_edits, open_doc, paragraphs
from jobfriend.service import Service
from jobfriend.store import UserError

DATA = demo.resume(demo.ERP)


def parts(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    return {n: z.read(n) for n in z.namelist()}


def para(data, start):
    return next(p for p in paragraphs(open_doc(data)) if p.text.startswith(start))


def edit(op="replace_text", decision="accepted", **k):
    return EditOp(edit_id="e1", op=op, decision=decision, **k)


def shape(p):
    from lxml import etree
    return [etree.tostring(r.find(docx_edit.qn("w:rPr"))) if r.find(docx_edit.qn("w:rPr")) is not None else b"" for r in p.el.iter(docx_edit.qn("w:r"))]


def test_rejecting_every_change_returns_the_original_bytes():
    p = para(DATA, "Ran weekly")
    assert apply_edits(DATA, [edit(decision="rejected", anchor=p.anchor, after="x"), edit(decision="pending", anchor=p.anchor, after="y")]) == DATA


def test_one_line_edit_changes_nothing_else():
    p = para(DATA, "Ran weekly")
    new = p.text.replace("Ran weekly", "Ran fortnightly")
    out = apply_edits(DATA, [edit(anchor=p.anchor, after=new)])
    a, b = paragraphs(open_doc(DATA)), paragraphs(open_doc(out))
    assert [x.text for x in b] == [new if x.anchor == p.anchor else x.text for x in a]
    assert [shape(x) for x in a] == [shape(x) for x in b]
    x, y = parts(DATA), parts(out)
    assert {n for n in x if x[n] != y.get(n)} <= {"word/document.xml", "docProps/core.xml", "[Content_Types].xml", "_rels/.rels", "word/_rels/document.xml.rels"}
    assert x["word/styles.xml"] == y["word/styles.xml"] and x["word/numbering.xml"] == y["word/numbering.xml"]


def test_reorder_and_insert_keep_bullets():
    g = docx_edit.bullet_groups(paragraphs(open_doc(DATA)))[0]
    order = [g[2].anchor, g[0].anchor, g[1].anchor, g[3].anchor, g[4].anchor]
    out = apply_edits(DATA, [edit("reorder", anchor=g[0].anchor, order=order), edit("insert", anchor=g[2].anchor, after="Added a new line.")])
    h = docx_edit.bullet_groups(paragraphs(open_doc(out)))[0]
    assert [p.text for p in h] == [g[2].text, "Added a new line.", g[0].text, g[1].text, g[3].text, g[4].text] and {p.style for p in h} == {"List Bullet"}


def test_stale_edit_is_refused():
    with pytest.raises(UserError, match="changed"):
        apply_edits(DATA, [edit(anchor="p3-deadbeef", after="x")])


def test_tabs_are_protected_and_tables_are_read():
    p = para(DATA, "Senior Project Manager | ")
    with pytest.raises(UserError):
        apply_edits(DATA, [edit(anchor=p.anchor, after="Boss")])
    d = Document()
    d.add_table(1, 1).cell(0, 0).text = "Led a table based rollout"
    b = io.BytesIO()
    d.save(b)
    q = para(b.getvalue(), "Led a table")
    assert "small" in para(apply_edits(b.getvalue(), [edit(anchor=q.anchor, after="Led a small table based rollout")]), "Led a").text


EV = EvidenceItem(evidence_id="ev1", claim="Coordinated 5 project managers delivering a point of sale replacement in 120 stores.", employer="Harbour Retail Group", role="Acting Program Manager",
                  period="2019 – 2022", status="confirmed")
CV = "Program delivery. PRINCE2 Practitioner."
JOB = intake.make("Delivery Lead", "Banksia Mutual", "We use Snowflake and need 10 years of experience. " * 3)


@pytest.mark.parametrize("text", [
    "I led a $9M program at Harbour Retail Group.",                       # figure
    "I ran the Kubernetes platform at Harbour Retail Group.",             # tool
    "I have 10 years of experience in delivery.",                         # the ad's own figure, claimed
    "I've used Snowflake on two projects.",                               # the ad's own tool, claimed
    "I hold a Master of Business Administration.",                        # degree
    "I was Program Manager at Harbour Retail Group.",                     # dropped "Acting"
    "I managed 5 project managers at Contoso.",                           # employer
    "I'm keen to discuss [insert project].",                              # placeholder
])
def test_guard_blocks_seeded_falsehoods(text):
    f = guard.check_prose(text, [EV], "Letter", JOB, [EV], demo.PROFILE, CV)
    assert any(x.severity == "block" for x in f), text


def test_guard_allows_true_statements_and_flags_style():
    ok = guard.check_prose("As Acting Program Manager at Harbour Retail Group, I coordinated 5 project managers across 120 stores.", [EV], "", JOB, [EV], demo.PROFILE, CV)
    assert not [x for x in ok if x.severity == "block"]
    style = guard.check_prose("I'm thrilled by this fast-paced environment — truly.", [EV], "", JOB, [EV], demo.PROFILE, CV)
    assert len([x for x in style if x.severity == "warn"]) == 3


def test_guard_resume_edits_and_confidential_names():
    def bad(before, after, ev=(EV,), src=True):
        return [f.message for f in guard.check_edit(before, after, list(ev), "", src) if f.severity == "block"]
    assert bad("Acting Program Manager for stores", "Program Manager for stores")
    assert bad("Delivered a rollout", "Delivered a rollout in 130 stores") and not bad("Delivered a rollout", "Delivered a rollout in 120 stores")
    assert bad("", "Delivered a rollout", ())
    hidden = EV.model_copy(update={"may_name_client": False})
    assert any("confidential" in f.message for f in guard.check_prose("I worked at Harbour Retail Group.", [hidden], "", JOB, [hidden], demo.PROFILE))
    letter = draft.rule_letter(JOB, __import__("jobfriend.assess", fromlist=["x"]).assess(intake.make("Lead", "X", "About you\n• Experience delivering point of sale replacement in stores\n" + "word " * 20), [hidden], []), [hidden])
    assert "Harbour" not in " ".join(p.text for p in letter)


def test_rule_drafts_pass_their_own_guard(svc, jobs):
    for i in jobs.values():
        f = [x for x in svc.pack(i).guard_findings if x.severity == "block" and not x.where.startswith("Question")]
        assert not f


def test_criteria_respect_word_limit(svc, jobs):
    c = svc.pack(jobs["gov"]).criteria
    assert len(c) == 3 and all(x.text and x.max_words == 150 and len(x.text.split()) <= 150 for x in c)
    svc.set_criterion(jobs["gov"], 0, "word " * 151)
    assert any("allows 150" in b for b in svc.blockers(jobs["gov"]))


class Fake:
    name, model = "fake", "fake-1"

    def __init__(self, reply):
        self.reply, self.prompts = reply, []

    def complete(self, system, user):
        self.prompts.append((system, user))
        return self.reply(system, user, len(self.prompts))


def ai_service(svc, reply):
    f = Fake(reply)
    s = Service(svc.store, provider=lambda _: f, pdf=lambda _: None)
    return s, f


def test_ai_output_is_checked_repaired_then_dropped(svc, jobs):
    ev = next(e for e in svc.store.evidence() if "invoice processing pilot" in e.claim)

    def reply(system, user, n):
        if "List what the job ad asks" in system:
            return json.dumps({"requirements": [{"text": "Azure OpenAI or similar platforms", "evidence_ids": [ev.evidence_id, "ev-made-up"], "match": "met"},
                                                {"text": "Ten years as a neurosurgeon", "evidence_ids": [ev.evidence_id], "match": "met"}]})
        line = next(x.split(":")[0] for x in user.split("<resume>")[1].splitlines() if "invoice processing pilot" in x)
        return "Here you go " + json.dumps({"resume_edits": [{"line": line, "new_text": "Led an Azure OpenAI pilot that cut manual handling by 83% across two finance teams.", "evidence_ids": [ev.evidence_id]}],
                                            "letter": [{"text": "I led an invoice pilot using Azure OpenAI that cut manual handling by 38%.", "evidence_ids": [ev.evidence_id]}]})
    s, f = ai_service(svc, reply)
    p = s.prepare(jobs["ai"])
    assert not [e for e in p.edits if e.op == "replace_text"], "an invented figure must never reach the résumé"
    assert "83%" in f.prompts[-1][1] and "fact check" in f.prompts[-1][1], "the problem is sent back once"
    assert p.letter[0].text.startswith("I led an invoice pilot") and len(p.ai_use) == 3
    from jobfriend.contracts import Assessment
    assert [r.text for r in s.store.need(jobs["ai"], Assessment).requirements] == ["Azure OpenAI or similar platforms"]
    sent = " ".join(u for _, u in f.prompts)
    assert demo.PROFILE.phone not in sent and demo.PROFILE.email not in sent and demo.PROFILE.full_name not in sent


def test_ai_failure_falls_back_to_rules(svc, jobs):
    s, _ = ai_service(svc, lambda *a: "sorry")
    assert s.prepare(jobs["ai"]).letter and "AI was not used" in svc.store.row(jobs["ai"])["note"]


def test_ai_is_not_used_when_the_ad_forbids_it(svc):
    s, f = ai_service(svc, lambda *a: "{}")
    i, _ = s.add(intake.make("Analyst", "Quoll Example", "You must not use AI to write your application. About you: experience with reporting and risk. " * 2))
    s.prepare(i)
    assert not f.prompts


def test_providers_switch_by_settings(monkeypatch, tmp_path):
    import os
    import stat

    from jobfriend.llm import get_provider
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    assert get_provider(Settings()) is None
    pytest.importorskip("openai")
    pytest.importorskip("anthropic")
    assert get_provider(Settings(provider="openai", model="m", base_url="http://localhost:1/v1")).model == "m"
    assert get_provider(Settings(provider="anthropic")).name == "anthropic"
    if os.name == "posix":
        stub = tmp_path / "claude"
        stub.write_text('#!/bin/sh\necho "$@" > "$0.args"; cat > "$0.in"; echo \'{"ok":1}\'\n')
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setenv("JOBFRIEND_CLAUDE", str(stub))
        assert "ok" in get_provider(Settings(provider="claude-cli")).complete("sys", "ad text")
        args = (tmp_path / "claude.args").read_text()
        assert "--tools  --strict-mcp-config" in args and "ad text" not in args


def test_answers_reuse_rules(store):
    from datetime import date
    t = date(2026, 12, 23)
    pr = demo.PROFILE

    def ask(q, options=(), company="Acme", today=t, **k):
        return answers.answer(q, list(options), company, store.answers(), pr, today, **k)
    answers.remember(store, "Do you have the right to work in Australia?", "Yes, I'm a citizen", today=t)
    answers.remember(store, "What is your expected annual base salary, excluding super?", "$170,000", today=t)
    answers.remember(store, "Why do you want to work here?", "Your 8-site program", company="Acme", today=t)
    assert ask("Do you have the right to work in Australia? *").state == "ready"
    q = ask("Are you legally entitled to work in Australia?", ["Yes", "No"])
    assert (q.state, q.value) == ("suggested", "Yes"), "similar wording is a suggestion, never automatic"
    assert ask("Do you have the right to work in Australia?", ["Yes, citizen", "Yes, visa", "No"]).state == "needs_answer", "ambiguous options go to the person"
    assert ask("What is your expected annual base salary, excluding super?").state == "ready"
    assert ask("What is your expected annual base salary, excluding super?", today=date(2027, 6, 1)).state == "suggested", "an expired answer always asks"
    assert ask("What is your total salary package including super?").state != "ready"
    assert ask("What is your expected daily rate?").state == "needs_answer"
    assert ask("Why do you want to work here?", company="Rival Example").state == "needs_answer", "a reason never moves between employers"
    assert ask("Do you identify as Aboriginal or Torres Strait Islander?").state == "on_form"
    assert ask("Email address").value == pr.email
    with pytest.raises(UserError):
        answers.remember(store, "Do you have a disability?", "No")
    assert answers.parse_au_date("03/04/2026") == date(2026, 4, 3) and answers.parse_au_date("31/02/2026") is None and answers.parse_au_date("3 April 2026") == date(2026, 4, 3)


@pytest.mark.office
def test_pdf_and_page_growth(svc, jobs):
    if not docx_edit.find_office():
        pytest.skip("LibreOffice is not installed")
    s = Service(svc.store)
    r = s.preview(jobs["erp"])
    assert [f["pages"] for f in r["files"]] == [1, 1]
    pack = s.pack(jobs["erp"])
    anchor = docx_edit.bullet_groups(paragraphs(open_doc(svc.store.blob(svc.store.resume(pack.variant_id).sha256))))[0][0].anchor
    pack.edits = [EditOp(edit_id=f"x{n}", op="insert", anchor=anchor, after="Led a long rollout. " * 12, decision="accepted") for n in range(12)]
    s.store.put(jobs["erp"], pack)
    assert any("grows from 1 to 2" in w for w in s.preview(jobs["erp"])["warnings"])


def test_library_labels_never_reach_employers(svc, approved):
    for d in svc.pack(approved).documents:
        assert "AI delivery" not in d.employer_filename and d.employer_filename.startswith("Morgan Tester - ")
    assert library.guess_keywords("Jo - Resume (AI, GRC)") == ["ai", "grc"]

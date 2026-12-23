"""Batch, review, approval, archive, handoff and the local server's security."""
import json

import pytest
from conftest import finish
from fastapi.testclient import TestClient

from jobfriend.api import create_app
from jobfriend.contracts import Approval, SubmissionRecord
from jobfriend.store import UserError

EXT = "chrome-extension://" + "a" * 32


def test_batch_prepares_but_never_approves(svc, jobs):
    assert {r["state"] for r in svc.store.rows()} == {"draft"} and not any(svc.approved(i) for i in jobs.values())
    svc.approve(finish(svc, jobs["ai"]))
    assert [svc.approved(i) for i in jobs.values()] == [False, True, False, False]


def test_answer_once_reaches_every_application(svc, jobs):
    for i in (jobs["erp"], jobs["gov"]):
        svc.add_question(i, "Do you hold a current driver licence?")
    q = next(q for q in svc.pending_questions() if "driver" in q["question"])
    assert len(q["apps"]) == 2 and svc.answer(q["question"], "Yes") == 2
    why = next(q for q in svc.pending_questions() if q["question"].startswith("Why"))
    assert len(why["apps"]) == 1
    svc.answer(why["question"], "The 8-site program", app_ids=[why["apps"][0]["id"]])
    assert next(a for a in svc.store.answers() if a.question.startswith("Why")).employer_scope == "Kookaburra Logistics Pty Ltd"


def test_undecided_changes_and_questions_stop_approval(svc, jobs):
    with pytest.raises(UserError, match="Before you approve"):
        svc.approve(jobs["erp"])
    finish(svc, jobs["erp"])
    svc.set_letter(jobs["erp"], "I ran a $900M program at Bluegum Foods.")
    with pytest.raises(UserError, match="900M"):
        svc.approve(jobs["erp"])


def test_accept_all_skips_blocked_changes(svc, jobs):
    i = jobs["erp"]
    n = len(svc.pack(i).edits)
    line = next(a for a, t in svc.resume_lines(i) if t.startswith("Ran weekly"))
    svc.add_own_edit(i, line, "Ran weekly steering committee reporting for 90 executives.")
    p = svc.pack(i)
    p.edits[-1].decision = "pending"
    svc._save(i, p)
    assert svc.accept_all(i) == (n, 1) and svc.pack(i).edits[-1].decision == "pending"


def test_any_change_voids_approval(svc, approved):
    assert svc.approved(approved)
    svc.set_answer(approved, "Are you willing to relocate to Sydney?", "Yes")
    assert not svc.approved(approved) and svc.store.get(approved, Approval) is None and svc.active is None
    svc.approve(approved)
    d = svc.pack(approved).documents[0]
    (svc.store.home / "archive" / d.sha256).write_bytes(b"changed")
    assert not svc.approved(approved)


def test_files_match_the_approval(svc, approved):
    folder = svc.ready_folder(approved)
    from jobfriend.text import sha
    for d in svc.pack(approved).documents:
        assert sha((folder / d.employer_filename).read_bytes()) == d.sha256
    assert (folder / "Copy sheet.html").exists()


def test_outcomes_and_handoff(svc, approved):
    with pytest.raises(UserError):
        svc.record(approved, "confirmed")
    h = svc.record(approved, "unconfirmed", deviations="Salary: typed 180000")
    assert h.event_type == "application.unconfirmed" and "Check your email" in svc.retry_check(approved)
    with pytest.raises(UserError):
        svc.approve(approved)
    with pytest.raises(UserError):
        svc.prepare(approved)
    a = svc.record(approved, "confirmed", "REF-1234", deviations="Salary: typed 180000")
    b = svc.record(approved, "confirmed", "REF-1234")
    assert a.event_id == b.event_id and len(list((svc.store.home / "outbox").glob("*.json"))) == 2
    assert a.submission.deviations == ["Salary: typed 180000"] and a.follow_up_on
    with pytest.raises(UserError):
        svc.record(approved, "abandoned")
    with pytest.raises(UserError):
        svc.set_answer(approved, "Are you willing to relocate to Sydney?", "No")


def test_unsent_application_can_be_reopened(svc, approved):
    assert svc.record(approved, "not_submitted") is None and svc.approved(approved)
    svc.reopen(approved)
    assert svc.store.row(approved)["state"] == "draft"


def test_preparing_again_keeps_your_answers(svc, jobs):
    svc.answer("Are you willing to relocate to Sydney?", "Each fortnight", app_ids=[jobs["ai"]])
    svc.prepare(jobs["ai"])
    assert next(a for a in svc.pack(jobs["ai"]).answers if "relocate" in a.question).value == "Each fortnight"


def test_gap_fact_updates_the_match(svc, jobs):
    before = svc.store.row(jobs["retail"])["fit"]
    svc.add_fact(jobs["retail"], "Managed rostering and wage cost control for 40 staff in two stores.", "Example Stores", "Store Manager")
    assert svc.store.row(jobs["retail"])["fit"] > before


@pytest.fixture
def web(svc, approved):
    c = TestClient(create_app(svc, ui=False), base_url="http://127.0.0.1:7865")
    c.good = {"Origin": EXT, "Authorization": f"Bearer {svc.store.token}"}
    return c


def test_bridge_refuses_everyone_else(web, svc, approved):
    assert web.post("/bridge/pack", json={}, headers=web.good).json()["active"]
    for h in ({}, {"Origin": EXT}, {"Origin": EXT, "Authorization": "Bearer x"}, web.good | {"Origin": "https://evil.example"}, web.good | {"Origin": "http://127.0.0.1:7865"},
              web.good | {"Host": "evil.example"}, {"Authorization": web.good["Authorization"]}):
        assert web.post("/bridge/pack", json={}, headers=h).status_code in (401, 403), h
    assert web.get("/bridge/pack", headers=web.good).status_code in (404, 405)
    assert web.get(f"/sheet/{approved}", headers={"Host": "evil.example"}).status_code == 403
    assert web.get(f"/sheet/{approved}", headers={"Origin": "https://evil.example"}).status_code == 403
    assert web.get(f"/sheet/{approved}", headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "no-cors"}).status_code == 403


def test_bridge_only_serves_the_active_approved_pack(web, svc, jobs, approved):
    assert web.post("/bridge/match", json={"application_id": jobs["erp"], "questions": []}, headers=web.good).status_code == 409
    r = web.post("/bridge/file", json={"application_id": approved, "role": "resume"}, headers=web.good)
    assert r.content == svc.file(approved, "resume")[1] and "Resume.docx" in r.headers["content-disposition"].replace("%20", " ")
    svc.reopen(approved)
    assert web.post("/bridge/pack", json={}, headers=web.good).json() == {"active": False}


def test_live_form_questions_join_the_queue(web, svc, approved):
    def match():
        return web.post("/bridge/match", headers=web.good, json={"application_id": approved, "questions": [
            {"question": "Do you have the right to work in Australia? *", "options": ["Yes", "No"]}, {"question": "Which AI tools have you rolled out?"}, {"question": "Gender"}]}).json()
    a = match()
    assert [(x["value"], x["state"]) for x in a] == [("Yes", "ready"), (None, "needs_answer"), (None, "on_form")]
    assert any(q["question"].startswith("Which AI") for q in svc.pending_questions())
    svc.answer("Which AI tools have you rolled out?", "Copilot", app_ids=[approved])
    assert match()[1]["value"] == "Copilot" and svc.approved(approved)
    web.post("/bridge/inserted", headers=web.good, json={"application_id": approved, "question": "Which AI tools have you rolled out?", "value": "Copilot"})
    svc.record(approved, "confirmed", "thank-you page")
    assert svc.store.need(approved, SubmissionRecord).deviations == ["On the form: Which AI tools have you rolled out? = Copilot"]


def test_capture_refuses_seek(web):
    r = web.post("/bridge/capture", headers=web.good, json={"url": "https://www.seek.com.au/job/1", "html": "<p>x</p>"})
    assert r.status_code == 400 and "SEEK" in r.json()["detail"]


def test_copy_sheet_escapes_ad_text(svc, web, approved):
    from jobfriend.contracts import JobPosting
    p = svc.store.need(approved, JobPosting)
    p.title, p.apply_url = "<script>alert(1)</script>", "javascript:alert(1)"
    svc.store.put(approved, p)
    t = web.get(f"/sheet/{approved}").text
    assert "<script>alert" not in t and "javascript:" not in t


def test_inbox_and_schemas(svc, tmp_path):
    from jobfriend import intake
    from jobfriend.__main__ import main
    p = intake.make("Analyst", "Numbat Example", "Reporting and analysis for a national program of work. " * 3)
    (svc.store.home / "inbox/a.json").write_text(p.model_dump_json(), "utf-8")
    assert svc.read_inbox()[0][1].startswith("Added") and svc.read_inbox() == []
    assert main(["schemas", str(tmp_path / "s")]) == 0
    assert len([json.loads(f.read_text("utf-8")) for f in (tmp_path / "s").glob("*.json")]) == 9

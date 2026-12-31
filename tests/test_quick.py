"""The FormFriend path through the real local server: job, recommendation, override, approval, file."""
import base64

import pytest
from fastapi.testclient import TestClient
from test_rules import FIXTURE

from jobfriend import demo, rules
from jobfriend.api import create_app
from jobfriend.contracts import ApplicationPack, Settings
from jobfriend.service import Service
from jobfriend.text import sha

FF = "chrome-extension://" + "b" * 32
CV = {n: demo.resume(d) for n, d in (("Morgan Tester - ERP.docx", demo.ERP), ("Morgan Tester - AI.docx", demo.AI))}


def no_ai(_):
    raise AssertionError("this path must never ask for an AI provider")


@pytest.fixture
def ff(store):
    rules.connect(store, FIXTURE)
    store.save_settings(Settings(provider="anthropic"))          # even when AI is switched on elsewhere
    svc = Service(store, provider=no_ai, pdf=no_ai)
    c = TestClient(create_app(svc, ui=False), base_url="http://127.0.0.1:7865")
    h = {"Origin": FF, "Authorization": f"Bearer {store.token}"}

    def call(path, code=200, **body):
        r = c.post(f"/bridge/{path}", json=body, headers=h)
        assert r.status_code == code, r.text
        return r if path == "file" else r.json()
    call.svc, call.client, call.headers = svc, c, h
    return call


@pytest.fixture
def job(ff):
    for n, b in CV.items():
        ff("add-resume", name=n, data_b64=base64.b64encode(b).decode())
    return ff("job", title="ERP Project Manager", company="Example Foods", url="https://example.wd3.myworkdayjobs.com/x/job/1", salary_text="$1,100 per day plus super")["application_id"]


SALARY = {"amount": 150000, "currency": "AUD", "period": "annual"}


def test_title_only_job_to_unchanged_file(ff, job):
    r = ff("recommend", application_id=job)
    assert (r["resume_name"], r["family"]) == ("Morgan Tester - ERP.docx", "ERP_PM") and r["options"][0]["variant_id"] == r["variant_id"] and "erp" in r["reason"]
    assert r["job"]["salary_text"] == "$1,100 per day plus super", "the ad's own salary is shown as it was written"
    p = ff("prepare", application_id=job, variant_id=r["variant_id"], salary=SALARY, applicant_name="Jo Example")
    assert p["files"] == [{"role": "resume", "name": "Jo Example - Resume.docx", "unchanged": True, "format": "docx"}] and not p["blockers"] and not p["overridden"] and p["ai_calls"] == 0
    a = ff("approve", application_id=job, pack_sha256=p["pack_sha256"])
    f = ff("file", application_id=job, role="resume")
    assert f.content == CV["Morgan Tester - ERP.docx"] and f.headers["x-jobfriend-sha256"] == sha(f.content) == a["files"][0]["sha256"]
    active = ff("pack")
    assert active["active"] and active["salary"]["amount"] == 150000 and active["documents"] == a["files"]
    assert not list((ff.svc.store.home / "outbox").glob("*")), "approving never records a submission"


def test_override_applies_to_one_job_only(ff, job):
    ai = next(o for o in ff("recommend", application_id=job)["options"] if "AI" in o["file"])
    p = ff("prepare", application_id=job, variant_id=ai["variant_id"], applicant_name="Jo Example")
    assert p["overridden"] and p["resume"]["file"] == "Morgan Tester - AI.docx"
    ff("approve", application_id=job, pack_sha256=p["pack_sha256"])
    assert ff("file", application_id=job, role="resume").content == CV["Morgan Tester - AI.docx"]
    other = ff("job", title="SAP Project Manager", company="Another Example")["application_id"]
    assert ff("recommend", application_id=other)["resume_name"] == "Morgan Tester - ERP.docx"


def test_any_change_removes_the_approval(ff, job):
    r = ff("recommend", application_id=job)
    p = ff("prepare", application_id=job, variant_id=r["variant_id"], salary=SALARY, applicant_name="Jo Example")
    ff("approve", application_id=job, pack_sha256=p["pack_sha256"])
    q = ff("prepare", application_id=job, variant_id=r["variant_id"], salary=SALARY | {"amount": 160000}, applicant_name="Jo Example")
    assert not ff("pack")["active"] and q["pack_sha256"] != p["pack_sha256"]
    ff("file", 409, application_id=job, role="resume")
    assert "changed after you opened it" in ff("approve", 400, application_id=job, pack_sha256=p["pack_sha256"])["detail"]
    ff("approve", application_id=job, pack_sha256=q["pack_sha256"])
    d = ff("pack")["documents"][0]
    (ff.svc.store.home / "archive" / d["sha256"]).write_bytes(b"changed on disk")
    assert not ff("pack")["active"]


def test_unknown_resume_names_are_asked_about_never_guessed(ff, job):
    i = ff("job", title="Risk Lead", company="Example Bank")["application_id"]
    r = ff("recommend", application_id=i)
    assert r["resume_name"] == "Risk Example.docx" and r["variant_id"] is None
    assert "Risk Example.docx" in ff("status")["rules"]["unmapped"]
    pick = r["options"][0]
    ff("map-resume", resume_name="Risk Example.docx", variant_id=pick["variant_id"])
    assert ff("recommend", application_id=i)["variant_id"] == pick["variant_id"]
    ff("map-resume", 400, resume_name="Made up.docx", variant_id=pick["variant_id"])
    newer = demo.resume(demo.ERP | {"summary": "A newer version of the same résumé, with a different summary line."})
    v = ff("add-resume", name=pick["file"], data_b64=base64.b64encode(newer).decode())
    assert v["variant_id"] != pick["variant_id"] and ff("recommend", application_id=i)["variant_id"] == v["variant_id"], "a newer version keeps its place"


def test_duplicates_and_bad_input_are_explicit(ff, job):
    assert ff("job", title="ERP Project Manager", company="Example Foods", url="https://example.wd3.myworkdayjobs.com/x/job/1")["application_id"] == job
    empty = [ff("job", title=t, company=c)["application_id"] for t, c in (("Analyst", "One Example"), ("Planner", "Two Example"))]
    assert len(set(empty)) == 2, "two ads without text are not the same ad"
    d = ff("job", title="Senior ERP Project Manager", company="Example Foods Pty Ltd")
    assert "Same company" in d["job"]["duplicate"]
    v = ff("recommend", application_id=d["application_id"])["variant_id"]
    p = ff("prepare", application_id=d["application_id"], variant_id=v, applicant_name="Jo Example")
    assert p["blockers"]
    ff("approve", 400, application_id=d["application_id"], pack_sha256=p["pack_sha256"])
    p = ff("prepare", application_id=d["application_id"], variant_id=v, applicant_name="Jo Example", duplicate_reason="Different team and requisition")
    ff("approve", application_id=d["application_id"], pack_sha256=p["pack_sha256"])
    ff("job", 400, title="", company="x")
    ff("add-resume", 400, name="cv.docx", data_b64="%%%")
    ff("add-resume", 400, name="cv.pdf", data_b64="aGk=")
    ff("prepare", 422, application_id=job, variant_id=v, salary={"amount": -1})
    assert "profile" in ff("prepare", 400, application_id=job, variant_id=v)["detail"]


def test_missing_rules_are_reported_but_do_not_stop_you(ff, job, monkeypatch, tmp_path):
    (ff.svc.store.home / "library/resume_rules.json").unlink()
    monkeypatch.setattr(rules, "__file__", str(tmp_path / "a/b/rules.py"))
    assert not ff("status")["rules"]["ok"] and "use-rules" in ff("recommend", 400, application_id=job)["detail"]
    v = ff("status")["resumes"][0]["variant_id"]
    assert ff("prepare", application_id=job, variant_id=v, applicant_name="Jo Example")["pack_sha256"]


def test_only_the_paired_extension_gets_in(ff):
    ff("status")
    post = ff.client.post
    other = ff.headers | {"Origin": "chrome-extension://" + "c" * 32}
    assert post("/bridge/status", json={}, headers=other).status_code == 403
    for path in ("status", "job", "recommend", "map-resume", "add-resume", "prepare", "approve"):
        assert post(f"/bridge/{path}", json={}, headers={"Origin": FF, "Authorization": "Bearer wrong"}).status_code == 401
        assert post(f"/bridge/{path}", json={}, headers=ff.headers | {"Origin": "https://evil.example"}).status_code == 403
    ff.svc.store.reset_token()
    assert post("/bridge/status", json={}, headers=ff.headers).status_code == 401
    assert post("/bridge/status", json={}, headers=other | {"Authorization": f"Bearer {ff.svc.store.token}"}).status_code == 200


def test_approvals_made_before_this_version_still_hold(svc, approved):
    old = {"mode", "salary", "applicant_name", "file_format", "recommended_variant_id"}
    import json
    pack = svc.store.need(approved, ApplicationPack)
    before = sha(json.dumps(pack.model_dump(mode="json", exclude={"produced_at", "guard_findings"} | old), sort_keys=True, ensure_ascii=False))
    assert svc.digest(pack) == before and svc.approved(approved)


def test_companion_starts_without_the_interface():
    import subprocess
    import sys
    code = "import sys, tempfile; from jobfriend.api import create_app; from jobfriend.service import Service; from jobfriend.store import Store; create_app(Service(Store(tempfile.mkdtemp())), ui=False); print('gradio' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.strip() == "False"


@pytest.mark.office
def test_a_pdf_can_be_sent_instead(store):
    from jobfriend import docx_edit, quick
    if not docx_edit.find_office():
        pytest.skip("LibreOffice is not installed")
    rules.connect(store, FIXTURE)
    svc = Service(store, provider=no_ai)
    v = quick.add_resume(svc, "Morgan Tester - ERP.docx", base64.b64encode(CV["Morgan Tester - ERP.docx"]).decode())
    i, _ = quick.add_job(svc, "ERP Project Manager", "Example Foods")
    p = quick.prepare(svc, i, v["variant_id"], None, "Jo Example", "pdf")
    a = quick.approve(svc, i, p["pack_sha256"])
    d, data = svc.file(i, "resume")
    assert [f["name"] for f in a["files"]] == ["Jo Example - Resume.pdf"] and data.startswith(b"%PDF") and d.sha256 == a["files"][0]["sha256"]


def test_pasted_alert_and_pasted_ad(ff, job):
    alert = "Title: AI Program Lead\nCompany: Example Mutual\nSuggested résumé: Old name\nPriority: 1 (score 80)\nApply: https://www.seek.com.au/job/9"
    i = ff("job", description=alert)
    assert (i["job"]["title"], i["job"]["company"], i["job"]["apply_url"]) == ("AI Program Lead", "Example Mutual", "https://seek.com.au/job/9")
    assert 'The alert said "Old name"' in ff("recommend", application_id=i["application_id"])["reason"]
    ff("job", 400, description=f"{alert}\n\n{alert}")
    a = ff("job", description=demo.ADS.split("===")[1])
    assert a["job"]["title"] == "AI Delivery Lead" and a["job"]["company"] == "Banksia Mutual"

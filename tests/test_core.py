"""Contracts, storage, intake, duplicates, evidence and matching."""
import json
from datetime import date

import pytest
from pydantic import ValidationError

from jobfriend import assess, demo, duplicates, intake, library
from jobfriend.contracts import EvidenceItem, JobPosting, ResumeVariant
from jobfriend.store import REPO, Store, UserError
from jobfriend.text import figures, named_terms, titles_similar, whole_word

ADS = intake.split_batch(demo.ADS)
LONG = "We need someone to run delivery of finance systems. " * 8


def job(title="Project Manager", company="Acme Example", text=LONG, url=None, **k):
    return intake.make(title, company, text, url, **k)


def test_contract_versions_and_unknown_fields():
    p = json.loads(job().model_dump_json())
    p["new_field"] = 1
    assert JobPosting.model_validate(p | {"schema_version": "1.9.0"}).model_dump()["new_field"] == 1
    with pytest.raises(ValidationError):
        JobPosting.model_validate(p | {"schema_version": "2.0.0"})
    with pytest.raises(ValidationError):
        JobPosting.model_validate(p | {"schema_id": "jobfriend.pack"})


def test_private_files_cannot_live_in_the_repository():
    with pytest.raises(UserError):
        Store(REPO / "data")


def test_archive_detects_changes(store):
    h = store.put_blob(b"one")
    (store.home / "archive" / h).write_bytes(b"two")
    with pytest.raises(UserError):
        store.blob(h)
    with pytest.raises(UserError):
        store.blob("../library/profile.json")
    with pytest.raises(UserError):
        store.run_dir("../../etc")


def test_pasted_ads_are_read():
    a = [intake.from_text(x) for x in ADS]
    assert [(p.title, p.company) for p in a] == [("Senior ERP Project Manager", "Kookaburra Logistics Pty Ltd"), ("AI Delivery Lead", "Banksia Mutual"),
                                                 ("Program Manager, Finance Systems", "Department of Example Services"), ("Retail Operations Manager", "Lyrebird Homewares")]
    assert a[0].salary_text.startswith("$165,000") and a[1].platform == "greenhouse" and a[0].location == "Melbourne VIC"
    assert len(intake.screening_questions(a[0].description)) == 4
    assert intake.from_text(ADS[0] + "\nApplications close 03/04/2027").closes_on == date(2027, 4, 3)


def test_structured_page_and_ats_json():
    ld = {"@type": "JobPosting", "title": "Delivery Lead", "description": f"<p>{LONG}</p><ul><li>Python</li></ul>", "hiringOrganization": {"name": "Acme Example"},
          "jobLocation": {"address": {"addressLocality": "Perth", "addressRegion": "WA"}}, "validThrough": "2027-01-31T00:00:00Z"}
    p = intake.from_html(f'<html><script type="application/ld+json">{json.dumps(ld)}</script></html>', "https://jobs.lever.co/acme/1?utm_source=x")
    assert (p.title, p.location, p.closes_on, p.platform, p.source_url) == ("Delivery Lead", "Perth, WA", date(2027, 1, 31), "lever", "https://jobs.lever.co/acme/1")
    q = intake.from_json(json.dumps([{"title": "PM", "company": "Acme Example", "url": "https://x.example/1", "description": LONG, "ats_id": 9, "ats_type": "greenhouse"}]))[0]
    assert q.external_ids == {"ats_id": "9"}


@pytest.mark.parametrize("url", ["https://www.seek.com.au/job/1", "https://au.linkedin.com/jobs/view/1", "http://127.0.0.1:7865/", "http://169.254.169.254/latest", "file:///etc/passwd"])
def test_links_that_are_never_fetched(url):
    with pytest.raises(UserError):
        intake.fetch(url)


def test_four_duplicate_levels(svc):
    svc.add(job(url="https://acme.example/jobs/1"))

    def level(p):
        return [d.level for d in duplicates.find(svc.store, p)]
    assert level(job(text=LONG + "x", url="https://www.acme.example/jobs/1/?utm_source=seek")) == [1]
    assert level(job("Senior Project Manager", "ACME Example Pty Ltd", "A different ad with other words in it, long enough to count.")) == [2]
    assert level(job(company="Example Recruitment", text=LONG + " Apply now.")) == [3]
    assert level(job("Warehouse Analyst", text="Stock counts and reporting for our main distribution centre, every week.")) == [4]
    assert level(job("Warehouse Analyst", "Other Example", "Stock counts and reporting for our main distribution centre, every week.")) == []


def test_duplicate_needs_a_reason(svc):
    svc.add(job())
    i, _ = svc.add(job("Senior Project Manager", text="A second ad for much the same job, with different words. " * 4))
    with pytest.raises(UserError, match="reason"):
        svc.prepare(i)
    with pytest.raises(UserError):
        svc.override_duplicate(i, "ok")
    svc.override_duplicate(i, "Different team and requisition")
    assert svc.prepare(i).duplicate_override


def test_import_keeps_the_original_and_waits_for_confirmation(store):
    data = demo.resume(demo.ERP)
    r = library.import_resume(store, "Morgan Tester - ERP.docx", data)
    ev = store.evidence()
    assert store.blob(r.sha256) == data and {e.status for e in ev} == {"stated"} and not store.evidence(True)
    text = " ".join(e.claim for e in ev)
    assert "0400" not in text and "example.com" not in text and "Available on request" not in text
    e = next(e for e in ev if "$4.2M" in e.claim)
    assert (e.employer, e.role, e.sources[0].quote) == ("Bluegum Foods", "Senior Project Manager", e.claim)
    with pytest.raises(UserError):
        library.import_resume(store, "cv.pdf", b"")
    with pytest.raises(UserError):
        library.import_resume(store, "cv.docx", b"not a document")


def test_conflicting_resumes_are_reported():
    def e(i, claim, period="2019 – 2021"):
        return EvidenceItem(evidence_id=f"e{i}", claim=claim, employer="Acme", role="Manager", period=period)
    out = library.conflicts([e(1, "Cut invoice processing time by 30% for the finance team."), e(2, "Cut invoice processing time by 45% for the finance team.", "2019 – 2022")])
    assert any("different dates" in x for x in out) and any("figures differ" in x for x in out)


def test_named_requirement_needs_named_evidence(svc):
    ev = svc.store.evidence()
    p = job("SAP Project Manager", text="About you\n• Experience leading SAP S/4HANA upgrades across distribution sites\n• Experience with Azure OpenAI or similar\n" + LONG)
    a = assess.assess(p, ev, svc.store.resumes())
    assert a.requirements[0].match != "met" and "sap" in a.requirements[0].note.lower()
    assert a.requirements[1].match == "met"
    none = assess.assess(p, [e.model_copy(update={"status": "stated"}) for e in ev], [])
    assert {r.match for r in none.requirements} == {"gap"}


def test_resume_choice_uses_whole_words(svc):
    def best(title):
        r = assess.assess(job(title, text="About you\n• Rostering and stock control in stores\n" + LONG), svc.store.evidence(), svc.store.resumes()).resume_ranking
        return {svc.store.resume(x.variant_id).internal_label: x.score for x in r}
    assert best("AI Delivery Lead")["AI delivery"] > best("AI Delivery Lead")["ERP delivery"]
    retail = best("Retail Operations Manager")
    assert retail["AI delivery"] < 20
    assert not whole_word("AI", "Retail and email") and whole_word("AI", "AI Risk Manager")


def test_blockers_and_closed_ads(svc):
    p = job(text="Australian citizenship and a Baseline security clearance are required. Do not use AI to write your application. " + LONG, closes_on=date(2026, 1, 1))
    a = assess.assess(p, svc.store.evidence(), svc.store.resumes(), today=date(2026, 12, 23))
    assert a.recommendation == "skip" and len(a.checks) == 4


def test_text_helpers():
    assert set(figures("$4.2M over twelve years")) == {"4.2m", "12"} and set(figures("4.2 million")) == {"4.2m"}
    assert named_terms("Experience with SAP and Power BI") >= {"sap", "bi"}
    assert titles_similar("Senior Project Manager", "Project Manager") and not titles_similar("Project Manager", "Account Manager, Retail")
    assert isinstance(ResumeVariant(variant_id="a", internal_label="b", original_name="c", sha256="d").use_for, list)


SEEK = """Skip to content
Senior Project Manager - ERP
Quokka Foods Pty Ltd
3.8
12 reviews
View all jobs
Dandenong South, Melbourne VIC
Contract/Temp
$1,100 - $1,250 p.d. + super
Posted 2d ago
Quick apply
How you match
About the Company
We're one of the largest food distributors in Australia, with an established team.
What you'll be doing:
Lead delivery of the ERP upgrade
Manage vendors and budget
Skills & Experience:
Proven experience delivering ERP projects end to end
10+ years in project management
Pronto Xi experience highly regarded
Strong stakeholder engagement
Employer questions
Your application will include the following questions:
Which of the following statements best describes your right to work in Australia?
What's your expected daily rate?
Report this job ad"""


def test_text_copied_from_a_job_board_loses_its_bullets():
    p = intake.from_text(SEEK)
    assert (p.title, p.company, p.work_type) == ("Senior Project Manager - ERP", "Quokka Foods Pty Ltd", "Contract/Temp")
    r = assess.extract_requirements(p.description)
    assert [x.text for x in r] == ["Proven experience delivering ERP projects end to end", "10+ years in project management", "Pronto Xi experience highly regarded", "Strong stakeholder engagement"]
    assert r[2].kind == "desirable" and len(intake.screening_questions(p.description)) == 2


def test_other_resume_layouts():
    import io

    from docx import Document
    d = Document()
    for style, t in [("Title", "Jo Tester"), ("Heading 1", "Experience"), ("Heading 2", "Acme Bank"), ("Normal", "Senior Delivery Manager"), ("Normal", "January 2020 - Present"), ("List Bullet", "Delivered 4 releases"),
                     ("Heading 2", "Delivery Manager, Beta Health (Contract)"), ("Normal", "03/2017 to 12/2019"), ("List Bullet", "Managed the rollout of 12 clinics"),
                     ("Normal", "Project Officer – Gamma Council – 2012 – 2016"), ("List Bullet", "Kept project records"), ("Heading 1", "Referees"), ("Normal", "Pat Example, Gamma Council")]:
        d.add_paragraph(t, style=style)
    b = io.BytesIO()
    d.save(b)
    got = [(c["employer"], c["role"], c["claim"]) for c in library.parse(b.getvalue())[0]]
    assert got == [("Acme Bank", "Senior Delivery Manager", "Delivered 4 releases"), ("Beta Health", "Delivery Manager", "Managed the rollout of 12 clinics"), ("Gamma Council", "Project Officer", "Kept project records")]

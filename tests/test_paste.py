"""Paste a whole ad, get its details and a résumé. The ads are invented, in the layouts people really copy."""
import base64
from pathlib import Path

import pytest
from test_quick import CV, FF, ff, no_ai  # noqa: F401

from jobfriend import intake

ADS = Path(__file__).parent / "fixtures/ads"
#       file                     title                                     employer                                   location                       salary                     type
WANT = {"seek": ("ERP Program Manager", "Northgate Foods Pty Ltd", "Sydney NSW (Hybrid)", "$180,000 – $200,000 per year + super", "Full time"),
        "seek_no_salary_agency": ("Senior Business Analyst - Dynamics 365", "Kookaburra Talent Partners", "Parramatta, Sydney NSW", "", "Contract/Temp"),
        "seek_cyber": ("Cyber GRC Specialist", "Quoll Energy Limited", "Brisbane QLD", "$155k + super + bonus", "Full time"),
        "seek_director": ("Transformation Director (AI & Automation)", "Bilby Health", "Melbourne VIC", "$240k - $260k p.a. + super + car park", "Full time"),
        "linkedin": ("Technology Risk Manager", "Banksia Mutual", "Melbourne, Victoria, Australia", "$170K/yr - $190K/yr", "Full-time"),
        "linkedin_plain": ("Senior Change Manager", "Wallaby Water", "Greater Brisbane Area", "", "Contract"),
        "linkedin_repeated": ("ERP Delivery Lead – Oracle Fusion", "Magpie Payments", "Sydney, New South Wales, Australia (Hybrid)", "", "Contract"),
        "careers_labels": ("Cyber Security Governance Lead", "Department of Example Services", "Canberra ACT", "$142,300 - $158,900 per annum plus 15.4% superannuation", "Full time - Fixed term"),
        "careers_workday": ("Program Manager, Finance Systems", "Lyrebird Logistics", "Adelaide, SA", "", "Full time"),
        "careers_capitals": ("HEAD OF TECHNOLOGY RISK", "PLATYPUS SUPER", "HOBART TAS", "$210,000 + 12% SUPER", "PERMANENT, FULL TIME"),
        "careers_one_line": ("Release and Environments Manager", "Wombat Water", "Newcastle, NSW", "", "Permanent"),
        "university": ("ERP Project Manager", "University of Melbourne (Example Campus)", "Parkville VIC", "UOM 9 - $135,000 - $140,000 p.a. plus 17% super", "Full-time"),
        "recruiter_email": ("Programme Manager - ERP", "Large retailer (confidential)", "Macquarie Park", "$1,300 - $1,400 per day inc super", ""),
        "prose_only": ("Delivery Lead", "Quokka Digital", "Perth WA", "$1,150 per day plus super", "contract"),
        "unusual_title": ("Scrum Ninja", "Echidna Labs Pty Ltd", "Adelaide SA", "", "")}


def read(name):
    return (ADS / f"{name}.txt").read_text("utf-8")


@pytest.mark.parametrize("name", WANT)
def test_layouts(name):
    for text in (read(name), read(name).replace("\n", "\r\n"), read(name).replace("\n", "\n\n\n")):
        a = intake.parse_ad(text)
        assert (a["title"], a["company"], a["location"], a["salary_text"], a["work_type"]) == WANT[name]
        assert len(a["description"]) >= 40 and "Report this job" not in a["description"] and "Similar jobs" not in a["description"]


def test_budgets_and_menus_are_not_mistaken_for_details():
    a = intake.parse_ad(read("careers_one_line"))
    assert a["salary_text"] == "" and "$85 million" in a["description"]
    a = intake.parse_ad("Skip to content\nHome\nCareers\nSign in\nWe are hiring. Great culture and benefits for the right person. Please send your details.")
    assert a["title"] == a["company"] == "" and intake.missing(a) == ["Job title", "Employer", "Location", "Advertised salary", "Employment type"]


@pytest.fixture
def both(ff):  # noqa: F811
    for n, b in CV.items():
        ff("add-resume", name=n, data_b64=base64.b64encode(b).decode())
    return ff


@pytest.mark.parametrize("name,file,default", [("seek", "ERP", True), ("seek_director", "AI", False), ("university", "ERP", False), ("recruiter_email", "ERP", True)])
def test_one_press_recommends(both, name, file, default):
    r = both("analyse", text=read(name))
    assert r["status"] == "ok" and r["recommendation"]["variant_id"] == r["options"][0]["variant_id"]
    assert r["options"][0]["file"] == f"Morgan Tester - {file}.docx" and r["recommendation"]["default_rule"] == default, "the test rules have no Program Manager rule, so those get the default, and say so"
    assert r["job"]["title"] == WANT[name][0] and r["job"]["work_type"] == (WANT[name][4] or None)


def test_missing_details_never_stop_it(both):
    r = both("analyse", text="ERP Project Manager\nWe need someone to lead our ERP upgrade across six sites and manage vendors.")
    assert r["status"] == "ok" and r["job"]["company"] == "" and r["missing"] == ["Employer", "Location", "Advertised salary", "Employment type"]
    other = both("analyse", text="ERP Project Manager\nA completely different organisation needs help with cutover planning and reporting.")
    assert other["application_id"] != r["application_id"] and not other["job"]["duplicate"], "two unnamed employers aren't the same employer"
    p = both("prepare", application_id=r["application_id"], variant_id=r["recommendation"]["variant_id"], applicant_name="Jo Example")
    both("approve", application_id=r["application_id"], pack_sha256=p["pack_sha256"])


def test_failure_says_what_was_not_recognised_and_can_be_corrected(both):
    text = "We are hiring. Great culture and benefits for the right person. Please send your details."
    r = both("analyse", text=text)
    assert r["status"] == "incomplete" and r["missing"][0] == "Job title"
    r = both("analyse", text=text, given={"title": "AI Program Lead"})
    assert r["status"] == "ok" and r["recommendation"]["resume_name"] == "Morgan Tester - AI"
    fixed = both("analyse", text=text, application_id=r["application_id"], given={"title": "SAP Project Manager", "company": "Example Foods", "salary_text": "$1,200 per day"})
    assert fixed["application_id"] == r["application_id"] and fixed["recommendation"]["resume_name"] == "Morgan Tester - ERP.docx"
    assert (fixed["job"]["company"], fixed["job"]["salary_text"]) == ("Example Foods", "$1,200 per day")


def test_correcting_a_detail_removes_an_old_approval(both):
    r = both("analyse", text=read("seek"))
    p = both("prepare", application_id=r["application_id"], variant_id=r["recommendation"]["variant_id"], applicant_name="Jo Example")
    both("approve", application_id=r["application_id"], pack_sha256=p["pack_sha256"])
    assert both("analyse", text=read("seek"))["application_id"] == r["application_id"] and both("pack")["active"], "pasting the same ad again changes nothing"
    both("analyse", text=read("seek"), application_id=r["application_id"], given={"title": "SAP Program Manager"})
    assert not both("pack")["active"]


def test_alert_emails(both):
    r = both("analyse", text=read("alert_one"))
    assert r["job"]["title"] == "GRC Framework Lead" and r["alert"] and r["job"]["apply_url"] == "https://seek.com.au/job/555"
    r = both("analyse", text=read("alert_email"))
    assert r["status"] == "choose" and [j["title"] for j in r["jobs"]] == ["AI Program Lead", "SAP Project Manager", "Internal Auditor"] and r["jobs"][1]["company"] == ""
    r = both("analyse", text=read("alert_email"), pick=1)
    assert r["job"]["title"] == "SAP Project Manager" and "Employer" in r["missing"] and r["job"]["apply_url"] is None


def test_empty_library_and_missing_rules(ff, monkeypatch, tmp_path):  # noqa: F811
    from jobfriend import rules
    r = ff("analyse", text=read("seek"))
    assert r["resumes"] == 0 and r["options"] == [] and r["recommendation"]["resume_name"] == "Morgan Tester - ERP.docx"
    (ff.svc.store.home / "library/resume_rules.json").unlink()
    monkeypatch.setattr(rules, "__file__", str(tmp_path / "a/b/rules.py"))
    r = ff("analyse", text=read("seek"))
    assert r["status"] == "ok" and r["recommendation"] is None and "use-rules" in r["error"]


def test_renamed_files_still_match_and_near_names_are_only_offered(ff):  # noqa: F811
    from jobfriend import quick
    b = base64.b64encode(CV["Morgan Tester - ERP.docx"]).decode()
    v = ff("add-resume", name="Morgan_Tester_-_ERP (1).docx", data_b64=b)
    assert quick.resolve(ff.svc, "Morgan Tester - ERP.docx") == v["variant_id"]
    ff("add-resume", name="Morgan Tester - AI lead.docx", data_b64=base64.b64encode(CV["Morgan Tester - AI.docx"]).decode())
    r = ff("analyse", text=read("seek_director"))["recommendation"]
    assert r["variant_id"] is None and r["likely"]["file"] == "Morgan Tester - AI lead.docx"

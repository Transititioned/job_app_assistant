"""Fictional demonstration data. Every person, company and figure here is invented."""
from __future__ import annotations

import io

from docx import Document
from docx.enum.text import WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .contracts import Profile

PROFILE = Profile(full_name="Morgan Tester", email="morgan.tester@example.com", phone="0400 000 000", location="Melbourne VIC", linkedin="linkedin.com/in/morgan-tester-example")
SKILLS = "Skills"
ERP = {
    "summary": "Senior project manager with 12 years in ERP and business systems delivery across food distribution, retail and health. Known for calm cutovers and plain reporting.",
    "jobs": [
        ("Senior Project Manager", "Bluegum Foods", "Mar 2022 – Present", [
            "Led a $4.2M ERP upgrade across 6 distribution sites, finishing two weeks ahead of the agreed cutover date.",
            "Ran weekly steering committee reporting for 9 executives and kept one risk register for all workstreams.",
            "Managed three vendors under fixed-price contracts and closed 14 disputed change requests without legal action.",
            "Planned system integration testing and UAT with 45 business testers, cutting severity 1 defects at go-live to zero.",
            "Set up data migration rehearsals that reduced cutover time from 31 hours to 12 hours."]),
        ("Acting Program Manager", "Harbour Retail Group", "Feb 2019 – Feb 2022", [
            "Coordinated 5 project managers delivering a point of sale replacement in 120 stores.",
            "Introduced a benefits tracking process that the finance team still uses each quarter.",
            "Prepared business cases that secured $1.8M in funding over two budget rounds.",
            "Trained store managers on new stock processes in four states."]),
        ("Project Manager", "Wattle Health Network", "Jan 2015 – Jan 2019", [
            "Delivered a payroll system replacement for 3,400 staff with no missed pay runs.",
            "Wrote the project governance framework adopted by the PMO."])],
    "skills": ["Pronto Xi, Dynamics 365, Jira, Confluence, Power BI", "Vendor management, risk management, budget control, stakeholder engagement"],
    "quals": ["PRINCE2 Practitioner, 2018", "Bachelor of Business, Example University, 2009"]}
AI = {
    "summary": "Delivery lead who takes AI tools from pilot to everyday use in regulated organisations, with a background in risk and business systems.",
    "jobs": [
        ("Senior Project Manager", "Bluegum Foods", "Mar 2022 – Present", [
            "Led an invoice processing pilot using Azure OpenAI that cut manual handling by 38% across two finance teams.",
            "Wrote the AI risk assessment and human review steps approved by the audit committee.",
            "Led a $4.2M ERP upgrade across 6 distribution sites, finishing two weeks ahead of the agreed cutover date.",
            "Trained 60 staff to use Copilot safely, with a one-page guide for each team."]),
        ("Acting Program Manager", "Harbour Retail Group", "Feb 2019 – Feb 2022", [
            "Coordinated 5 project managers delivering a point of sale replacement in 120 stores.",
            "Built a demand forecasting trial in Python with two data analysts."])],
    "skills": ["Azure OpenAI, Copilot, Python, Jira", "AI governance, risk assessment, change adoption, vendor management"],
    "quals": ["PRINCE2 Practitioner, 2018", "Bachelor of Business, Example University, 2009"]}


def _numbering(doc) -> None:
    st = doc.styles["List Bullet"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)


def resume(d: dict) -> bytes:
    """A styled résumé with a coloured banner, tab-aligned dates, real list bullets and mixed runs."""
    doc = Document()
    s = doc.sections[0]
    s.page_width, s.page_height = Cm(21), Cm(29.7)
    s.left_margin = s.right_margin = Cm(2)
    s.top_margin = s.bottom_margin = Cm(1.7)
    n = doc.styles["Normal"]
    n.font.name, n.font.size = "Calibri", Pt(10.5)
    n.paragraph_format.space_after = Pt(4)
    _numbering(doc)
    teal = RGBColor(0x0B, 0x5C, 0x5C)
    p = doc.add_paragraph()
    r = p.add_run(PROFILE.full_name)
    r.bold, r.font.size, r.font.color.rgb = True, Pt(22), teal
    p.paragraph_format.space_after = Pt(0)
    doc.add_paragraph(f"{PROFILE.location} | {PROFILE.phone} | {PROFILE.email}")

    def head(t):
        h = doc.add_paragraph()
        r = h.add_run(t.upper())
        r.bold, r.font.size, r.font.color.rgb = True, Pt(12), teal
        h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(10), Pt(3)
        h.paragraph_format.keep_with_next = True
        b = OxmlElement("w:pBdr")
        x = OxmlElement("w:bottom")
        for k, v in (("val", "single"), ("sz", "6"), ("space", "1"), ("color", "0B5C5C")):
            x.set(qn(f"w:{k}"), v)
        b.append(x)
        h._p.get_or_add_pPr().append(b)

    def bullet(t):
        b = doc.add_paragraph(style="List Bullet")
        b.paragraph_format.space_after = Pt(2)
        first, _, rest = t.partition(" ")
        b.add_run(first).bold = True
        b.add_run(" " + rest)
    head("Professional Summary")
    doc.add_paragraph(d["summary"])
    head("Career History")
    for role, emp, when, bullets in d["jobs"]:
        j = doc.add_paragraph()
        j.paragraph_format.tab_stops.add_tab_stop(Cm(17), WD_TAB_ALIGNMENT.RIGHT)
        j.paragraph_format.space_before, j.paragraph_format.keep_with_next = Pt(6), True
        j.add_run(role).bold = True
        j.add_run(f" | {emp}\t")
        j.add_run(when).italic = True
        for b in bullets:
            bullet(b)
    head(SKILLS)
    for b in d["skills"]:
        bullet(b)
    head("Qualifications")
    for q in d["quals"]:
        doc.add_paragraph(q)
    head("Referees")
    doc.add_paragraph("Available on request.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


RESUMES = [("Morgan Tester - ERP.docx", ERP, "ERP delivery", ["ERP", "project manager", "business systems"]),
           ("Morgan Tester - AI.docx", AI, "AI delivery", ["AI", "automation", "artificial intelligence"])]

ADS = """Senior ERP Project Manager
Kookaburra Logistics Pty Ltd
Melbourne VIC
$165,000 - $180,000 plus super
Full time
https://careers.kookaburra-logistics.example/jobs/4411

About the role
Kookaburra Logistics is replacing its warehouse and finance systems across 8 sites. You'll run the program from design to hypercare.

About you
• Demonstrated experience leading ERP implementation projects across multiple sites
• Strong vendor management, including fixed-price contracts
• Experience planning data migration and cutover
• Clear steering committee reporting and risk management
• PRINCE2 or similar project management certification
• Experience with SAP S/4HANA is highly regarded

Your application will include the following questions:
Do you have the right to work in Australia?
How much notice do you need to give your current employer?
How many years of ERP project management experience do you have?
Why do you want to work at Kookaburra Logistics?

===
AI Delivery Lead
Banksia Mutual
Sydney NSW (hybrid)
Permanent
https://boards.greenhouse.io/banksiamutual/jobs/771200

About the role
Banksia Mutual is moving AI pilots into daily use, with strong governance.

What you'll bring
• Experience taking AI pilots into production in a regulated organisation
• Understanding of AI governance and risk assessment
• Ability to train staff and lead change adoption
• Azure OpenAI or similar platforms
• Python skills are desirable

Your application will include the following questions:
Do you have the right to work in Australia?
What is your expected annual base salary, excluding super?
Are you willing to relocate to Sydney?

===
Program Manager, Finance Systems
Department of Example Services
Canberra ACT
Contract
https://jobs.example-services.example/roles/PM-2219

About the role
The Department is modernising its finance systems. You'll lead a multi-year program with several vendors.

Selection criteria
1. Demonstrated ability to manage vendors and contracts to agreed cost and time.
2. Experience preparing business cases and securing funding.
3. Sound governance and risk management in a large organisation.

Responses must be no more than 150 words per criterion. Australian citizenship and the ability to obtain a Baseline security clearance are required.

Your application will include the following questions:
Are you an Australian citizen?
Do you hold a current Australian security clearance?

===
Retail Operations Manager
Lyrebird Homewares
Brisbane QLD
Full time
https://careers.lyrebird-homewares.example/jobs/88

About the role
Run daily operations for 14 homewares stores.

About you
• Experience managing multi-site retail operations
• Forklift licence and visual merchandising experience
• Rostering and wage cost control
• Food safety supervisor certificate
"""
ANSWERS = [("Do you have the right to work in Australia?", "Yes, I'm an Australian citizen", "stable"),
           ("How much notice do you need to give your current employer?", "4 weeks", "time_bound")]

"""Who you know at an employer. Everyone here is invented."""
import base64
import io
import zipfile
from datetime import date

import pytest
from test_quick import ff  # noqa: F401

from jobfriend import people
from jobfriend.store import UserError

CSV = """Notes:
"When exporting your connection data, you may notice that some of the email addresses are missing."

First Name,Last Name,URL,Email Address,Company,Position,Connected On
Asha,Example,https://www.linkedin.com/in/asha-example,asha@example.com,Northgate Foods Pty Ltd,Chief Information Officer,03 Mar 2019
Ben,Sample,https://www.linkedin.com/in/ben-sample,,Northgate Foods,Talent Acquisition Partner,12 Jan 2024
Carla,"Test, CPA",https://www.linkedin.com/in/carla-test,,Northgate Foods Australia,Accounts Officer,01 Feb 2020
Dev,Mock,https://www.linkedin.com/in/dev-mock,,Northgate Logistics,ERP Analyst,01 Feb 2021
Zoë,Dummy,https://www.linkedin.com/in/zoe-dummy,,Southgate Foods,Head of IT,01 Feb 2021
Eve,Pretend,javascript:alert(1),,NORTHGATE FOODS PTY. LTD.,ERP Project Manager,
,,,,,,
""".encode()


def load(ff, data=CSV, name="Connections.csv", code=200):  # noqa: F811
    return ff("people-load", code=code, name=name, data_b64=base64.b64encode(data).decode())


@pytest.fixture
def app(ff):  # noqa: F811
    ff.svc.people.today = lambda: date(2027, 1, 1)         # a Friday
    return ff("job", title="ERP Project Manager", company="Northgate Foods")["application_id"]


@pytest.mark.parametrize("a,b,want", [
    ("Northgate Foods", "Northgate Foods Pty Ltd", "same"), ("Northgate Foods Group", "The Northgate Foods", "same"), ("Northgate Foods", "Northgate", "possible"),
    ("ANZ", "Australia and New Zealand Banking Group Limited", "possible"), ("Commonwealth Bank", "CBA", "possible"), ("Commonwealth Bank of Australia", "CBA", "possible"),
    ("Siemens", "Siemens Digital Industries Software", "possible"), ("Northgate Foods", "Northgate Logistics", ""), ("Northgate Foods", "Southgate Foods", ""),
    ("Global Foods", "Global", ""), ("Department of Health", "Department of Transport", ""), ("University of Melbourne", "University", ""), ("National Bank", "National", ""),
    ("AI", "AI Example Labs", ""), ("Bupa", "Bupa Australia & New Zealand", "possible"), ("", "", ""), ("Unknown advertiser", "Unknown advertiser", ""), ("Self", "Self-employed", "possible")])
def test_company_names(a, b, want):
    assert people.company_match(a, b) == people.company_match(b, a) == want


def test_finds_and_orders_the_people_there(ff, app):  # noqa: F811
    assert ff("people-known", application_id=app)["people"] == 0
    assert load(ff)["people"] == 6
    r = ff("people-known", application_id=app)
    assert [(m["name"], m["match"]) for m in r["matches"]] == [("Asha Example", "same"), ("Ben Sample", "same"), ("Eve Pretend", "same"), ("Carla Test, CPA", "same")]
    assert [m["why"] for m in r["matches"]] == ["Leads in this area", "Works in hiring", "Works in the same field", ""] and r["matches"][0]["connected_on"] == "2019-03-03"
    assert r["matches"][2]["url"] == "", "only LinkedIn's own links are kept"
    assert "asha@example.com" not in str(r) and b"asha@example.com" not in (ff.svc.store.home / "library/people.db").read_bytes(), "email addresses aren't kept"
    for m in r["matches"]:
        assert m["name"].split()[0] in m["draft"] and "ERP Project Manager role" in m["draft"] and "Northgate Foods" in m["draft"] and len(m["draft"]) < 400


def test_an_ad_with_no_employer_matches_nobody(ff):  # noqa: F811
    load(ff)
    i = ff("analyse", text="ERP Project Manager\nFull time\n", given={"title": "ERP Project Manager"})["application_id"]
    r = ff("people-known", application_id=i)
    assert r["employer"] == "" and r["matches"] == []


def test_messages_and_follow_ups(ff, app):  # noqa: F811
    load(ff)
    r = ff("people-known", application_id=app)
    asha = r["matches"][0]["id"]
    assert r["follow_up_on"] == "2027-01-08", "five working days on"
    ff("people-sent", application_id=app, person_id=asha, follow_up_on="2026-12-31", code=400)
    st = ff("people-sent", application_id=app, person_id=asha, follow_up_on="2027-01-08")
    assert st["due"] == 0 and st["waiting"][0]["name"] == "Asha Example"
    ff("people-sent", application_id=app, person_id=asha, follow_up_on="2027-01-08", code=400)
    assert ff("people-known", application_id=app)["matches"][0]["message"]["sent_on"] == "2027-01-01"
    ff.svc.people.today = lambda: date(2027, 1, 8)
    st = ff("people")
    assert st["due"] == 1 and "following up" in st["waiting"][0]["draft"]
    n = st["waiting"][0]["n"]
    st = ff("people-update", n=n, what="again")
    assert st["due"] == 0 and st["waiting"][0]["follow_up_on"] == "2027-01-15" and st["waiting"][0]["sent"] == 2
    load(ff, CSV.replace(b"Asha,", b"Ash,"))               # a later export keeps the record
    assert ff("people")["waiting"][0]["name"] == "Asha Example"
    st = ff("people-update", n=n, what="replied")
    assert not st["waiting"] and st["replied"] == st["asked"] == 1
    assert ff("people-forget")["people"] == 0 and ff("people")["asked"] == 0


def test_linkedins_zip_and_wrong_files(ff):  # noqa: F811
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Profile.csv", "x")
        z.writestr("Basic/Connections.csv", b"\xef\xbb\xbf" + CSV)
    assert load(ff, b.getvalue(), "Basic_LinkedInDataExport.zip")["people"] == 6
    e = io.BytesIO()
    with zipfile.ZipFile(e, "w") as z:
        z.writestr("Profile.csv", "x")
    assert "Connections" in load(ff, e.getvalue(), "other.zip", 400)["detail"]
    for bad in (b"a,b\n1,2\n", b"", b"\x00\x01\x02", b"First Name,Last Name,Company\n"):
        load(ff, bad, "bad.csv", 400)
    assert ff("people")["people"] == 6, "a bad file leaves the last good one alone"


def test_messages_use_the_everyday_name():
    for legal in ("Northgate Foods Pty Ltd", "Northgate Foods Pty. Limited", "Northgate Foods Ltd", "Northgate Foods"):
        assert "Northgate Foods is advertising" in people.first_message("Asha", "CIO", "ERP Project Manager", legal) and "at Northgate Foods." in people.follow_up("Asha", "ERP Project Manager", legal)


def test_old_encodings():
    assert people.read_export("c.csv", "First Name,Last Name,Company\nZoë,Dummy,Café\n".encode("cp1252"))[0]["first"] == "Zoë"
    with pytest.raises(UserError):
        people.read_export("c.csv", b"PK\x03\x04broken")

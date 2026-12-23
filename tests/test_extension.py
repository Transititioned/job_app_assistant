"""The real extension in a real browser, against local copies of form patterns. No live site is contacted."""
import json
import os
import re
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

EXT = Path(__file__).resolve().parents[1] / "extension"
FORM = """<!doctype html><meta charset=utf-8><title>Apply</title><body style="font:15px sans-serif;max-width:640px;margin:20px auto">
<h1>AI Delivery Lead</h1><form id=f onsubmit="event.preventDefault();window.sent=(window.sent||0)+1">
<div class=field><label for=fn>First Name *</label><input id=fn required></div>
<div class=field><label for=em>Email *</label><input id=em type=email></div>
<div class=field><label for=cv>Resume/CV *</label><input id=cv type=file accept=".pdf,.docx"></div>
<div class=field><label for=cl>Cover Letter</label><input id=cl type=file></div>
<div class=field><label for=q1>Do you have the right to work in Australia? *</label><select id=q1><option value="">Select...</option><option value=1>Yes</option><option value=2>No</option></select></div>
<fieldset class=field><legend>Are you willing to relocate to Sydney? *</legend><label><input type=radio name=r value=y> Yes</label> <label><input type=radio name=r value=n> No</label></fieldset>
<div class=field><label for=nt>How much notice do you need to give your current employer?</label><textarea id=nt maxlength=100></textarea></div>
<div class=field><label for=sal>What is your expected annual base salary, excluding super?</label><input id=sal type=number></div>
<div class=field><label for=cb>Which state are you in? *</label><input id=cb role=combobox aria-controls=lb autocomplete=off></div>
<ul id=lb role=listbox hidden><li role=option>New South Wales</li><li role=option>Victoria</li></ul>
<div class=field><label for=st>When can you start?</label><input id=st type=date></div>
<div class=field><label for=nw>Describe a model you retired *</label><textarea id=nw required></textarea></div>
<div class=field><label for=g>Gender</label><input id=g></div>
<div class=field><label for=pw>Create a password</label><input id=pw type=password></div>
<div style="position:absolute;left:-9999px"><label for=hp>Email address</label><input id=hp></div>
<div class=field contenteditable id=ce style="border:1px solid #999;min-height:24px"></div>
<label><input id=ag type=checkbox required> I agree to the privacy policy</label>
<p><button id=go>Submit application</button> <button type=button id=next onclick="window.moved=1">Continue</button></form>
<script>cb.onmousedown=()=>{lb.hidden=false};lb.onclick=e=>{cb.value=e.target.textContent;lb.hidden=true};window.changes=0;f.addEventListener('change',()=>changes++)</script>"""
AD = "<!doctype html><title>Job</title><script type='application/ld+json'>" + json.dumps({"@type": "JobPosting", "title": "Systems Analyst", "hiringOrganization": {"name": "Wombat Example"},
                                                                                          "description": "Reporting and analysis for a national program of work. " * 4}) + "</script><h1>Systems Analyst</h1>"


def test_extension_has_no_way_to_send_a_form():
    src = {f.name: f.read_text("utf-8") for f in EXT.glob("*.js")}
    everything = "\n".join(src.values())
    assert not re.search(r"\.submit\s*\(|requestSubmit|KeyboardEvent|['\"]Enter['\"]|SubmitEvent|new Event\(['\"]submit", everything)
    clicks = re.findall(r"^.*\.click\(\).*$", everything, re.M)
    assert [c.strip()[:38] for c in clicks] == ["if (!els[i].checked) els[i].click();", "if (list[i].isConnected && !list[i].cl"], "only a radio, a checkbox or a list option may be clicked"
    m = json.loads((EXT / "manifest.json").read_text())
    assert m["host_permissions"] == ["http://127.0.0.1/*"] and set(m["permissions"]) == {"activeTab", "scripting", "storage", "sidePanel"} and "content_scripts" not in m
    assert "innerHTML" not in everything and "eval(" not in everything


def chrome() -> str | None:
    found = sorted(Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache/ms-playwright")).glob("chromium-*/chrome-*/chrome*"))
    return os.environ.get("JOBFRIEND_CHROME") or next((str(p) for p in found if p.name in ("chrome", "chrome.exe")), None)


@pytest.fixture
def rig(svc, approved, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    exe = chrome()
    if not exe:
        pytest.skip("No Playwright Chromium")
    import uvicorn

    from jobfriend.api import create_app

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            b = (AD if self.path.startswith("/ad") else FORM).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    site = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=site.serve_forever, daemon=True).start()
    server = uvicorn.Server(uvicorn.Config(create_app(svc, ui=False), host="127.0.0.1", port=0, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    port = server.servers[0].sockets[0].getsockname()[1]
    ext = tmp_path / "ext"                                 # a toolbar click can't be scripted, so the test copy gets access through its manifest
    shutil.copytree(EXT, ext)
    m = json.loads((ext / "manifest.json").read_text())
    m["host_permissions"].append("http://*/*")
    (ext / "manifest.json").write_text(json.dumps(m))
    hosts = ", ".join(f"MAP {h} 127.0.0.1:{site.server_port}" for h in ("boards.greenhouse.io", "careers.example", "www.seek.com.au"))
    with pw.sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(str(tmp_path / "profile"), executable_path=exe, headless=False, viewport={"width": 1000, "height": 1100},
                                                   args=["--headless=new", f"--disable-extensions-except={ext}", f"--load-extension={ext}", f"--host-resolver-rules={hosts}", "--no-sandbox"])
        ctx.set_default_timeout(15000)
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
        eid = sw.url.split("/")[2]

        def open_(url):
            page = ctx.new_page()
            page.goto(url)
            tid = sw.evaluate("async u => (await chrome.tabs.query({})).find(t => t.url === u).id", page.url)
            panel = ctx.new_page()
            panel.set_viewport_size({"width": 380, "height": 1100})
            panel.goto(f"chrome-extension://{eid}/panel.html?tabId={tid}")
            if panel.locator("#code").is_visible() or not sw.evaluate("async () => (await chrome.storage.local.get('code')).code"):
                panel.fill("#code", svc.store.token)
                panel.fill("#port", str(port))
                panel.click("#pairForm button")
            panel.wait_for_selector("#items .row")
            return page, panel
        yield open_
        ctx.close()
    server.should_exit = True
    site.shutdown()


def said(panel, text):
    panel.wait_for_function("t => document.getElementById('say').textContent.includes(t)", arg=text)


def shot(page, name):
    if os.environ.get("JOBFRIEND_SHOTS"):
        page.screenshot(path=f"{os.environ['JOBFRIEND_SHOTS']}/{name}.png", full_page=True)


@pytest.mark.browser
def test_fills_a_known_form_and_leaves_the_rest(rig, svc, approved):
    page, panel = rig("http://boards.greenhouse.io/banksiamutual/jobs/1")
    assert page.evaluate("document.querySelectorAll('[data-jobfriend]').length") == 0 and page.evaluate("changes") == 0, "nothing happens before a click"
    panel.click("#scan")
    said(panel, "Filled")
    v = page.evaluate("() => Object.fromEntries(['fn','em','q1','nt','sal','cb','st','nw','g','pw','hp'].map(i => [i, document.getElementById(i).value]))")
    assert (v["fn"], v["em"], v["q1"], v["nt"]) == ("Morgan", "morgan.tester@example.com", "1", "4 weeks")
    assert v["sal"] == "175000" and page.evaluate("document.querySelector('[name=r]:checked').value") == "y"
    assert v["nw"] == v["g"] == v["pw"] == v["hp"] == "" and not page.evaluate("ag.checked"), "unknown, personal, password, hidden and consent fields are left alone"
    text = panel.inner_text("#results")
    assert "Describe a model you retired" in text and "Read it and tick it yourself" in text and "password" not in text.lower()
    assert any(q["question"].startswith("Describe a model") for q in svc.pending_questions())
    panel.get_by_role("button", name=re.compile("Attach .*Resume")).click()
    said(panel, "Attached")
    panel.get_by_role("button", name=re.compile("Attach .*Cover")).click()
    said(panel, "Cover Letter")
    size = page.evaluate("[cv.files[0].name, cv.files[0].size, cl.files[0].name]")
    d, data = svc.file(approved, "resume")
    assert size == [d.employer_filename, len(data), "Morgan Tester - Cover Letter.docx"]
    shot(page, "ext_form")
    shot(panel, "ext_panel")
    assert page.evaluate("[window.sent, window.moved]") == [None, None], "never sent and never moved on"
    kinds = [json.loads(e["detail"])["question"] for e in svc.store.events(approved) if e["kind"] == "inserted"]
    assert "First Name" in kinds and "File: resume" in kinds
    # answer the new question in JobFriend, then scan again
    svc.answer("Describe a model you retired", "An old demand forecast", app_ids=[approved])
    svc.answer("Which state are you in?", "Victoria", app_ids=[approved])
    panel.click("#scan")
    said(panel, "Filled 2")
    assert page.evaluate("[nw.value, cb.value]") == ["An old demand forecast", "Victoria"]


@pytest.mark.browser
def test_click_to_insert_on_any_employer_form(rig):
    page, panel = rig("http://careers.example/apply")
    panel.click("#scan")
    said(panel, "Press Insert")
    assert page.evaluate("fn.value") == "", "other employers' forms are never filled in bulk"

    def insert(question, selector):
        panel.get_by_role("button", name=f"Insert {question}", exact=True).first.click()
        said(panel, "Click the field")
        page.wait_for_function("document.documentElement.style.cursor === 'copy'")
        page.click(selector)
        page.wait_for_function("document.documentElement.style.cursor === ''")
    insert("Full name", "#fn")
    assert page.evaluate("fn.value") == "Morgan Tester"
    insert("Do you have the right to work in Australia?", "#q1")
    assert page.evaluate("q1.value") == "1"
    insert("Do you have the right to work in Australia?", "input[name=r][value=n]")
    assert page.evaluate("document.querySelector('[name=r]:checked').value") == "y", "the answer decides the option, not the spot that was clicked"
    insert("Cover letter", "#ce")
    assert "Banksia Mutual" in page.evaluate("ce.textContent")
    insert("Cover letter", "#nt")
    said(panel, "This field allows 100")
    page.evaluate("document.activeElement.blur()")
    insert("Email", "#ag")
    said(panel, "tick it yourself")
    page.focus("#em")                                      # already in an empty field: one click is enough
    panel.get_by_role("button", name="Insert Email", exact=True).click()
    said(panel, "Inserted into")
    assert page.evaluate("em.value") == "morgan.tester@example.com"
    assert page.evaluate("[window.sent, ag.checked]") == [None, False]


@pytest.mark.browser
def test_refuses_seek_and_captures_employer_ads(rig, svc):
    page, panel = rig("http://www.seek.com.au/job/1/apply")
    panel.click("#scan")
    said(panel, "SEEK and LinkedIn")
    panel.click("#capture")
    said(panel, "SEEK and LinkedIn")
    assert page.evaluate("[changes, document.querySelectorAll('[data-jobfriend]').length]") == [0, 0]
    _, panel = rig("http://careers.example/ad/9")
    panel.click("#capture")
    said(panel, "Added Systems Analyst, Wombat Example")

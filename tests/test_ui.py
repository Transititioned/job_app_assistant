"""One person's path through the Gradio interface, in a real browser."""
import os
import subprocess
import sys
import time
import urllib.request

import pytest
from test_extension import chrome, shot


@pytest.mark.browser
def test_paste_review_answer_approve_apply(tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    if not chrome():
        pytest.skip("No Playwright Chromium")
    port = 7899
    env = {**os.environ, "GRADIO_ANALYTICS_ENABLED": "False"}
    srv = subprocess.Popen([sys.executable, "-m", "jobfriend", "--home", str(tmp_path / "demo"), "demo", "--no-browser", "--port", str(port)], env=env)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2)
                break
            except OSError:
                time.sleep(1)
        with pw.sync_playwright() as p:
            b = p.chromium.launch(executable_path=chrome())
            pg = b.new_page(viewport={"width": 1280, "height": 1000})
            pg.set_default_timeout(60000)
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))

            def tab(t):
                pg.click(f'button[role=tab]:has-text("{t}")')
                pg.wait_for_timeout(2000)
            pg.goto(f"http://127.0.0.1:{port}/")
            pg.wait_for_selector("text=Retail Operations Manager")
            pg.get_by_label("Paste job ads").fill("Data Migration Lead\nPlatypus Example\nPerth WA\n\nAbout you\n• Experience planning data migration and cutover\n• Experience with UAT and system integration testing\n")
            pg.click('button:has-text("Add jobs")')
            pg.wait_for_selector("text=Added Data Migration Lead, Platypus Example.")
            pg.click('button:has-text("Prepare ticked jobs")')
            pg.wait_for_selector("text=Data Migration Lead: ready to review.")
            pg.wait_for_timeout(1000)
            shot(pg, "1_jobs")
            tab("Questions")
            shot(pg, "2_questions")
            pg.get_by_label("Are you willing to relocate to Sydney?").fill("Not permanently. I can travel to Sydney each fortnight.")
            pg.get_by_label("What is your expected annual base salary, excluding super?").first.fill("$175,000")
            pg.click('button:has-text("Save all answers")')
            pg.wait_for_selector("text=Saved 3 answers.")
            tab("Review")
            pg.wait_for_selector("text=Change the order")
            shot(pg, "3_review")
            pg.click('button:has-text("Approve this application")')
            pg.wait_for_selector("text=Before you approve: Accept or reject")
            pg.get_by_role("button", name="Accept", exact=True).first.click()
            pg.wait_for_selector("text=Ready for your approval")
            pg.click('button:has-text("Approve this application")')
            pg.wait_for_selector("text=is approved and ready on the Apply tab")
            tab("Apply")
            sheet = pg.frame_locator("iframe")
            sheet.locator("text=Morgan Tester - Resume").first.wait_for()
            sheet.locator("button").first.click()
            sheet.locator("text=Copied").wait_for()
            pg.wait_for_timeout(4000)
            shot(pg, "4_apply")
            pg.click("text=Sent, and I saw a confirmation")
            pg.get_by_label("Confirmation", exact=True).fill("Thank-you page")
            pg.click('button:has-text("Save outcome")')
            pg.wait_for_selector("text=Nothing waiting to send")
            tab("My material")
            shot(pg, "5_material")
            assert len(list((tmp_path / "demo/outbox").glob("*.json"))) == 1 and not errors
            b.close()
    finally:
        srv.terminate()
        srv.wait(20)

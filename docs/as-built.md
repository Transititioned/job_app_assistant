# As built

Version 0.1.0, 23 December 2026. Covers commissions C1 to C6, C7a and most of C7b.

## Tested

All tests use fictional people, employers and forms, on Linux with Python 3.13, LibreOffice and Chromium. Run them with `pytest`.

| Area | What the tests check |
|---|---|
| Documents | Rejecting every change returns the original file byte for byte. A one-line edit changes no other text, style or numbering. Bullets keep their style when moved or added |
| Truth guard | Eight kinds of seeded false claim are blocked, including the ad's own figures and tools claimed as experience. Invented AI figures go back once, then are dropped |
| Duplicates | All four levels. The second application needs a reason |
| Answers | Exact matches only. Expired, similar and ambiguous ones ask. "Why us" answers never move between employers. 03/04/2026 is 3 April |
| Approval | A batch never approves. Any change to an answer or file removes the approval |
| Handoff | Replaying an outcome creates no second event. No confirmation means unconfirmed |
| Local server | Other sites, other hosts and unpaired callers are refused |
| Browser helper | The real extension fills, inserts and attaches on local forms. It leaves unknown, personal, password, hidden and consent fields alone, refuses SEEK, and never presses Submit or Continue |
| Interface | Paste, prepare, answer, review, approve, apply and record, in a real browser |

## Not tested

- **Real résumés and real ads.** Layouts vary. Check the facts list closely after your first import.
- **Live employer forms.** The forms in the tests copy common patterns. Greenhouse, Lever and Ashby may differ.
- **Live AI calls.** No key was available. Tests use stand-ins, so quality of AI wording is unknown.
- **Windows and Word.** `run.cmd` and PDF export through Word haven't been run.
- **Clicking the toolbar icon.** A test can't click it, so the test copy of the helper gets page access through its manifest.
- **Time saved.** C0, the timing baseline, needs real applications.

## Differences from the design

| Design | Built | Why |
|---|---|---|
| Employers may not be named unless allowed | Allowed unless you mark them as never to be named | Your résumés already name them |
| Playwright fills live forms | Browser extension | Accepted in the commercial supplement |
| Greenhouse, Lever and Ashby adapters | One shared scan. On Ashby, Yes and No buttons are left for you | They are real buttons, and the helper never presses those |
| Email alert intake (C9), PageUp and Workday adapters (C8) | Not built. Paste the ad, and use click-to-insert | Later phases in the design |

## Limits

- Text inside text boxes, headers and footers is not edited. Text box text is read.
- A line with a tab or line break can't be edited where the break falls.
- Forms embedded from another site need to be opened in their own tab.
- Matching works on words. It can miss evidence worded differently, which is why gaps can be filled by hand.

## Added for FormFriend, 1 January 2027

`quick.py` holds the short path: job, recommendation, unchanged-résumé pack, approval, file. `rules.py` reads JobAlerter's résumé rules from JobAlerter's own files. `api.py` exposes both as paired `/bridge/` routes, and `companion` runs them without the Gradio page.

- `POST /bridge/analyse` takes a whole pasted ad or JobAlerter email and returns the job details, what wasn't recognised, and the recommended résumé. `intake.parse_ad` does the reading, with no AI calls.
- The pack contract gained optional fields (`mode`, `salary`, `applicant_name`, `file_format`, `recommended_variant_id`). They stay out of the approval hash when unset, so earlier approvals still hold.
- The bridge now trusts the first extension that uses the pairing code, and refuses others.
- `tests/test_rules.py` runs JobAlerter's real script in Node when a `job_alerter` folder is beside this one, and compares every answer.

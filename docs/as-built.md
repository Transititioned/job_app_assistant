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
- `resume_index.py` indexes your résumé folders, for recommendations, search and comparison. See [Résumé library](#résumé-library).
- The pack contract gained optional fields (`mode`, `salary`, `applicant_name`, `file_format`, `recommended_variant_id`). They stay out of the approval hash when unset, so earlier approvals still hold.
- The bridge now trusts the first extension that uses the pairing code, and refuses others.
- `tests/test_rules.py` runs JobAlerter's real script in Node when a `job_alerter` folder is beside this one, and compares every answer.

## Résumé library

JobFriend reads the folders you add in FormFriend and keeps an index of them in `library/index.db`, inside your JobFriend folder. Folder paths are stored there too. Neither can end up in this repository: JobFriend refuses to run with its folder inside it. No AI is used.

- **Folders.** Each has its own index entries, state and errors, in one database. One folder failing or being removed doesn't touch the others. What a document says is stored once per SHA-256, however many copies there are.
- **Refresh.** Runs in the background when FormFriend connects, or when asked. Files with the same size and date aren't opened. Renames and moves are recognised by hash. A résumé edited in its folder is used in its new version next time; approved files don't change.
- **Reading.** `.docx` and `.pdf`, through `library.parse_paras`. Older formats are reported. Cover letters and other documents are told apart by structure, then file name, and you can overrule either.
- **Roles.** JobAlerter's rule families, applied to the file name, headline and two latest job titles, plus four general families in `MORE_ROLES`.
- **OneDrive.** Files that are only online aren't downloaded unless you ask. A folder that's missing, or suddenly empty, keeps its index until it's back or you press Refresh now.
- **Using one.** A résumé is copied into the catalogue, unchanged, the first time it's used (`quick.take`). Two different files with the recommended name are offered as a choice, never guessed between.
- **Comparison.** `assess.py`'s requirement matching, run over the whole index. It never changes the recommendation.
- **Base résumés** are marked in the index for Shotgun mode, which isn't built. `ResumeIndex.docs(base=True)` returns them.
- **Choosing a file.** A browser won't let an extension choose where its file window opens, so `choose.py` opens the computer's own.

`VERSION` in `resume_index.py` must go up when reading or classifying changes. Every file is then read again.

## Who you know

`people.py` reads LinkedIn's own export of your connections (`Connections.csv`, or the .zip it comes in) and keeps it in `library/people.db` in your JobFriend folder. Email addresses are dropped. There's no AI, no LinkedIn sign-in and no sending.

- **Employers.** The same name once "Pty Ltd" and the like are removed is a match. A shorter or longer form of the name, or its initials, is a *possible* match, shown with the name as they wrote it.
- **Order.** Leaders in the job's area, then people who hire, then the same field. It's worked out from job titles alone.
- **Messages** come from fixed templates, with one version for people who hire. They claim nothing about you, or how well you know each other.
- **Follow-ups** default to five working days. Loading a newer export keeps them.

The export lists only each person's current employer, so people who used to work somewhere aren't found.

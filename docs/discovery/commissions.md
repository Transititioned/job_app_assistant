# Implementation commissions

Build in order. Sizes are relative: S is one focused agent session, M is a few, L needs splitting. Read [README.md](README.md) and [architecture.md](architecture.md) first.

**Rules for every commission**

- Python 3.11+, Pydantic 2, pytest. No paid dependency without the owner's approval.
- Fictional fixtures only. Tests run offline with a fake LLM provider.
- Every module runs from the command line on contract files.
- Record ported code in `THIRD_PARTY_NOTICES.md` with its licence and commit.
- Stop at the commission boundary.

```mermaid
flowchart LR
  C0[C0 Baseline] --> C7
  C1[C1 Contracts and ledger] --> C2[C2 Evidence and résumés]
  C1 --> C3[C3 Intake, assess, select]
  C2 --> C3
  C3 --> C4[C4 Draft and guard]
  C1 --> C5[C5 Answers and copy sheet]
  C4 --> C6[C6 Review, archive, handoff]
  C5 --> C6
  C6 --> C7[C7 ATS filling]
  C7 --> C8[C8 PageUp and Workday spikes]
  C1 --> C9[C9 Email alert intake]
```

**MVP = C1 to C6.** C0 can run alongside it.

## C0. Baseline (S, no code)

Classify about 50 recent target ads by application route, and time five manual applications.

- Output: counts by platform, minutes per application by step, and a go or no-go for C7. Keep raw data in the private folder.
- Accept when every ad has a route and the C7 decision follows the rule in README.md.

## C1. Contracts, storage and ledger (M)

Depends on: nothing. Reuse: `process_mapper` atomic `Store`; OpenApply `src/prior.ts`.

- Build all contracts, JSON Schema export, `JOBFRIEND_HOME` checks, SQLite ledger and duplicate rules.
- Accept when:
  - every contract round-trips and an unsupported major version is rejected
  - startup fails if the data folder is inside the repository
  - tests cover all four duplicate levels, including an agency repost
  - a crash during a write leaves the previous file intact

## C2. Evidence and résumé library (M)

Depends on: C1. Reuse: `process_mapper/workfriend/domain/evidence.py`; `python-docx`.

- Import existing DOCX résumés, propose evidence items, let the user confirm or reject them, and register each résumé with a hash and intended uses.
- Accept when:
  - every item has an exact quote found in its source file
  - conflicting dates or titles across résumés are reported, never merged
  - nothing becomes `confirmed` without a human action
  - originals are byte-identical after import
- First task: check real résumés for tables, text boxes and content `python-docx` can't reach. Report before going further.

## C3. Intake, assessment and selection (M)

Depends on: C1, C2. Reuse: OpenApply `src/resume-track.ts` rules.

- Accept pasted text, saved HTML and `JobPosting` files. Produce an `Assessment` with ranked résumés.
- Accept when:
  - each requirement cites evidence or is marked as a gap
  - "Retail Operations Manager" doesn't match "AI", and "AI Risk Manager" considers both résumés
  - on 20 past ads labelled by the owner, the owner's choice is in the top two at least 16 times
  - instructions hidden in an ad are treated as text and change nothing

## C4. Drafting and truth guard (L, split in two)

Depends on: C3. Reuse: OpenApply `src/truth.ts`; `process_mapper` provider protocol.

- **C4a:** guard, edit operations on a DOCX copy, PDF export through LibreOffice.
- **C4b:** cover letter, selection criteria with word limits, and unique answers.
- Accept when:
  - seeded false numbers, employers, titles, dates and certifications are all blocked
  - every inserted claim links to confirmed evidence
  - a one-bullet edit changes no other text or styling
  - PDF page count is reported and overflow is flagged
  - two LLM providers can be swapped through configuration alone

## C5. Answer bank and copy sheet (M)

Depends on: C1. Reuse: matching from OpenApply `src/apply/fieldmap.ts`, without its US rules.

- Accept when:
  - tests cover work rights, notice, salary with and without super, clearance, checks and dates
  - `03/04/2026` means 3 April
  - low-confidence matches go to the human
  - the copy sheet is a local HTML page with one-click copy, common and unique answers separated, and files listed by exact name

## C6. Review, freeze, archive and handoff (M)

Depends on: C4, C5.

- Accept when:
  - review shows the résumé diff, evidence, gaps, answers and guard results together
  - changing any approved file or answer voids the approval
  - archived files match the approved hashes
  - differences typed on the form can be recorded
  - no confirmation gives `unconfirmed`, never `confirmed`
  - replaying a handoff creates no duplicate
- **MVP exit test:** five real applications completed by the owner, with no unsupported claim, a full archive, and time compared with C0.

## C7. Fill Greenhouse, Lever and Ashby (L, one platform at a time)

Depends on: C6 and a "go" from C0. Reuse: OpenApply `scan()` and adapters; Playwright for Python.

- First compare a trial of unmodified OpenApply with porting. Port only if it wins.
- Accept when:
  - saved fixture forms fill correctly and unknown required fields stop for the human
  - the browser is visible, and no code path clicks Submit
  - a CAPTCHA or changed page stops the run and opens the copy sheet
  - SEEK and LinkedIn addresses are refused in code

## C8. PageUp and Workday spikes (S each)

Depends on: C7. Reuse: AIHawk `plugins/workday.md` as notes.

- Walk through real forms with the owner signed in, without submitting. Check each site's terms first.
- Output: field inventory, blockers, and a build or don't-build recommendation.

## C9. Email alert intake (S)

Depends on: C1. Belongs in the Career Website Monitor if that exists by then.

- Read saved-search alert emails from an exported file or a labelled mailbox folder, and create stub `JobPosting` files. The user pastes the full ad.
- Accept when it never requests a SEEK page.

## Separate fix: `job_alerter`

Repair the title matching and GRC defects in [evidence.md](evidence.md#defects-in-job_alerter) only if the owner decides to keep running it. The replacement logic lives in C3.

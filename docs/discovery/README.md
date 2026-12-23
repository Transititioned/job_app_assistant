# Application Assistant: architectural discovery pack

Research date: 23 December 2026. This pack was accepted and then built. For the working app, see the [main README](../../README.md); for differences from this design, see [as-built.md](../as-built.md).

| Deliverable | Where |
|---|---|
| Architecture options, revised MVP scope, open decisions | This file |
| Capability reuse matrix, repository findings, commercial insights, sources | [evidence.md](evidence.md) |
| Recommended architecture, contracts, automation feasibility matrix | [architecture.md](architecture.md) |
| Implementation commissions | [commissions.md](commissions.md) |
| Commercial supplement, with recommended amendments not yet accepted | [commercial-supplement.md](commercial-supplement.md) |

## How claims are labelled

| Label | Meaning |
|---|---|
| **[T]** | Tested: I executed it |
| **[V]** | Verified: I read the implementation at the commit listed in evidence.md, but did not run it |
| **[D]** | Documented: a README, vendor page, terms page or review says so |
| **[A]** | Assumption or inference |

## Findings that change the brief

1. **Don't automate SEEK.** SEEK's terms (updated 20 July 2026) prohibit bots, scripts and scrapers from accessing or querying the service, and allow device fingerprinting and account suspension [D]. They don't squarely address filling in your own application. That ambiguity isn't worth risking the account that carries most of an Australian job search. The assistant prepares the pack; the human works the SEEK page.
2. **The existing SEEK/Apify feed has the same problem, more clearly.** Scraping is expressly prohibited [D]. This affects the upstream monitor as well as this project.
3. **No candidate covers Australia end to end.** Ronin is the only one that fills SEEK forms. None has a PageUp form filler [V].
4. **Ronin's external-ATS applier isn't in its repository.** The README advertises Workday, PageUp and Greenhouse. The command imports `ronin.applier.agent_applier`, and that file isn't tracked [V].
5. **OpenApply is the best design reference.** It has an approval gate bound to one exact fill, truth checks, duplicate detection and no CAPTCHA solving [V]. It is also US-centric, in ways that would put wrong answers on Australian forms.
6. **Preparation is the safe place to win time.** Selecting, adapting, answering and archiving work on every platform. Form filling works on some. Build in that order.

## Architecture options

| | A. Adopt OpenApply | B. Assemble components around a Python core | C. Custom build |
|---|---|---|---|
| What it means | Run or fork it, then add Australian support | Own the contracts, evidence, drafting and archive. Reuse libraries and port proven parts | Write everything |
| Time to first use | Fastest for Greenhouse, Lever and Ashby | Medium. Useful before any browser work exists | Slowest |
| Australian fit | Poor: US work-rights fields, month-first dates, Letter paper, no Workday or PageUp filling [V] | Good: Australian rules sit in our own layer | Good |
| Existing Word résumés | Imports DOCX, but outputs its own PDF or attaches yours unchanged [V] | Edits a copy of the original DOCX | Possible |
| Stack | TypeScript, Node 22.13+ | Python, Pydantic, SQLite | Python |
| Maintenance risk | Four public commits, released from a private upstream [V] | Pinned dependencies and a small ported surface | All ours |
| Verdict | Benchmark and design donor | **Recommended** | Rejected |

Also rejected as a base:

- **job-ops**: AGPL-3.0 plus Commons Clause, a 2,273-file TypeScript application, and no auto-apply by design. The licence rules out copying code into anything that might be sold.
- **AIHawk** (`Jobs_Applier_AI_Agent`): its prompt tells the model to give "the most plausible answer" where the CV is silent. That breaks the no-fabrication rule.
- **Ronin**: submits without per-application approval and pushes the model to over-claim.

### What would change this recommendation

Commission C0 classifies about 50 recent target ads by application route. If most lead to Greenhouse, Lever or Ashby, trial OpenApply before building C7. If most are SEEK Quick Apply, drop C7 altogether. That mix is the biggest unknown in this pack.

## Revised MVP scope

**In: one ad in, one approved and archived application out.**

1. Capture an ad from pasted text, saved HTML, a URL the user supplies, or an upstream `JobPosting` file.
2. Assess suitability requirement by requirement, with evidence, gaps and hard blockers.
3. Check for duplicates before any drafting.
4. Rank the existing résumés and explain the choice.
5. Adapt a copy of the chosen DOCX through small, reviewable edits.
6. Draft a cover letter and selection criteria responses from approved evidence.
7. Answer common questions from an Australian answer bank.
8. Produce a copy sheet: every answer in form order, plus correctly named files.
9. Freeze the approved pack, archive the exact files and record the outcome.
10. Hand off to the Application Pipeline Manager.

| Original requirement | Change | Why |
|---|---|---|
| Browser-assisted form completion | Moved to phase 2, employer ATS only | SEEK is off limits, and the platform mix is unknown |
| Controlled submission | The human always clicks Submit | Simpler than an agent-held approval token, and removes accidental submission |
| Résumé adaptation | Edit operations on the original DOCX, not regeneration | Keeps formatting and makes every change reviewable |
| Professional evidence | Must exist before drafting | The truth guard has nothing to check against otherwise |
| Duplicate prevention | Extended to agency reposts | Agencies often hide the employer, so employer and title matching isn't enough [A] |
| AI-use record (new) | Logged per application | Australian Public Service (APS) agencies may ask, and candidates must answer truthfully [D] |
| Confidentiality flag (new) | Evidence can be marked "don't name the client" | APS guidance warns against entering confidential workplace information into AI tools [D] |

**Out of the MVP:** unattended submission, CAPTCHA handling, LinkedIn automation, SEEK scraping, account creation, recruiter outreach, Gmail outcome tracking, a hosted service.

## Decisions for the owner

| # | Decision | Recommendation |
|---|---|---|
| 1 | Keep the Apify SEEK scrape? | Stop it. Use SEEK's own saved-search emails and pasted ads |
| 2 | Public or private repository? | Make it private. The design keeps personal data out either way |
| 3 | Is "ICM" the Interpretable Context Methodology? | Assumed yes. No internal repository inspected defines it |
| 4 | Which LLM provider goes first? | Any. The interface is provider-neutral, and API use costs money, so it needs approval |

## Limits of this research

- **REA skill:** not installed in the research session and not found in the repositories inspected. Commercial findings come from vendor pages and third-party reviews, several written by competitors. No product was installed or reverse-engineered.
- **Test execution:** only a subset of the ats-scrapers tests ran. OpenApply's install and tests were blocked by the session's safety controls. Ronin, job-ops and AIHawk were read, not run.
- **Live forms:** no real application form was opened or filled.
- **Neighbouring systems:** no Career Website Monitor or Application Pipeline Manager repository was found. Their contracts here are proposals.
- **Terms:** clauses were read through an automated page summary. This isn't legal advice; read the source before relying on a clause.

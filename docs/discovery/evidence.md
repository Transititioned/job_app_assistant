# Evidence: reuse, repositories and commercial products

Labels: **[T]** tested, **[V]** verified by reading code, **[D]** documented claim, **[A]** assumption. See [README.md](README.md).

## Capability reuse matrix

| Requirement | Best available implementation | Source | Licence | Compatibility | Recommendation |
|---|---|---|---|---|---|
| Employer job ingestion | `ats-scrapers`: PageUp, Workday, SmartRecruiters, SuccessFactors, Greenhouse, Lever, Ashby and more, one Pydantic `Job` model [V]; subset passes [T] | kalil0321/ats-scrapers | MIT | Python 3.11.5+, Pydantic | **Depend on it**, pinned, in the upstream monitor. Don't use `SeekScraper` |
| SEEK ingestion | `job_alerter` (Apify to Google Sheets) [V] | Internal | Own | Google Apps Script | **Retire the scrape.** Keep the category-to-résumé idea |
| Suitability assessment | None checks requirements against evidence. Ronin and job-ops produce scores [V] | n/a | n/a | n/a | **Build** |
| Evidence library | `process_mapper`: quote verification, provenance status, conflict-safe proposals [V] | Internal | Own | Python, Pydantic | **Adapt** `domain/evidence.py` and the `domain/proposal.py` pattern |
| Résumé selection | OpenApply `resume-track.ts`: explainable whole-word rules, strongest field wins [V] | nturl/openapply | MIT | Small TypeScript file | **Port the rules**, then add evidence coverage |
| Résumé adaptation | `python-docx` for editing | python-openxml/python-docx | MIT | Python | **Depend on it.** Build the edit layer |
| Résumé regeneration (alternative) | RenderCV, Reactive Resume, Resume-Matcher | Public repositories | MIT, MIT, Apache-2.0 | Mixed | **Don't use.** They replace the existing layouts |
| Truth guard | OpenApply `truth.ts`: numbers, employers, titles, dates, schools, skills [V] | nturl/openapply | MIT | About 100 lines of rules | **Port, and make failures block.** OpenApply returns warnings |
| Metric guard | Ronin `_validate_variant`: rejects numbers not in source [V] | wmarzella/ronin | MIT | Python | Reference only; narrower than OpenApply |
| Cover letters and voice | OpenApply `voiceCheck` [V] | nturl/openapply | MIT | TypeScript | **Port selectively** |
| Selection criteria | None. Ronin always picks "already addressed" on SEEK [V] | n/a | n/a | n/a | **Build** |
| Reusable answers | OpenApply `fieldmap.ts` matching [V] | nturl/openapply | MIT | US assumptions throughout | **Port matching, rewrite the field rules** |
| Form discovery | OpenApply `scan()` in `adapters/common.ts` [V] | nturl/openapply | MIT | Browser-side code, so Playwright for Python can run its compiled JavaScript | **Reuse with attribution** in phase 2 |
| Browser driver | Playwright for Python | Microsoft | Apache-2.0 | Python | **Depend on it** in phase 2 |
| Model-driven browsing | browser-use (MIT), Stagehand (MIT), Playwright MCP (Apache-2.0), Skyvern (AGPL-3.0) | Public repositories | As listed | Mixed | **Not now.** Consider browser-use only if adapters prove too costly. Avoid Skyvern's licence |
| ATS form knowledge | AIHawk `plugins/*.md` and `docs/sites.md` [V] | feder-cr/Jobs_Applier_AI_Agent | MIT | Plain Markdown | **Use as adapter notes** |
| Approval gate | OpenApply `engine.ts`: single-use code tied to process, page and fill [V] | nturl/openapply | MIT | TypeScript | **Adopt the principle**: any change voids approval |
| Duplicate prevention | OpenApply `prior.ts`; job-ops 30-day similarity match [V] | nturl/openapply; job-ops | MIT; restricted | TypeScript | **Port `prior.ts`.** Add agency repost detection |
| Exact-document archive | None is sufficient. OpenApply stores packs and screenshots but no document hashes were found [V] | n/a | n/a | n/a | **Build** |
| LLM providers | `process_mapper` `Provider` protocol [V] | Internal | Own | Python | **Adapt.** Add LiteLLM (MIT core) only if two adapters aren't enough |
| Orchestration | ICM stage folders; `KevOS-agent-bench` runner [V] | RinDig/Interpretable-Context-Methodology; internal | MIT; own | Markdown, Python | **Follow ICM contracts.** Reuse the runner's input and output mapping idea |
| Local storage | `process_mapper` `Store`: atomic writes and undo [V] | Internal | Own | Python | **Adapt** |
| Human sign-off pattern | `RFP_eval_tool`: recommendation kept separate from human approval [V] | Internal | Own | Python | **Reuse the pattern** |

When porting MIT code, keep the copyright notice in `THIRD_PARTY_NOTICES.md` and name the source commit in the file header.

## Internal repositories

| Repository | State | Useful here |
|---|---|---|
| `job_alerter` (`39843c6`) | Apps Script: Apify trigger, CSV import, keyword filters, dedupe by job ID, résumé suggestion, email alert | Category-to-résumé mapping |
| `job_alerter` fork (`28fc1ae`) | Same pipeline with some fixes, including the syntax error below | Nothing further |
| `process_mapper` (`a2bfefe`) | Python and Pydantic, with tests in the repository | The strongest internal foundation |
| `KevOS-agent-bench` (`82d05e7`) | File-based runner. OpenAI only. `playbooks/002-job-opportunity-analysis` is a placeholder | Run-folder pattern |
| `RFP_eval_tool` (`d80aac2`) | Gradio app with logic tests | Human sign-off pattern |
| `job_app_assistant` | Empty before this pack | Target |

### Genuinely missing

- Evidence library, résumé content parsing and requirement-level matching
- Tailoring, cover letters and selection criteria
- Answer bank, form assistance, submission records and archive
- Any ICM workspace, or a repository for either neighbouring system

### Defects in `job_alerter`

1. `Apify_Integration_Gateway.gs` line 26 has an unterminated string, so the committed file doesn't parse [T]. The deployed copy may differ.
2. `getJobMetadata` matches `"ai"` anywhere in a title. "Ret**ai**l Operations Manager", "M**ai**ntenance Project Manager" and "Camp**ai**gn Manager" all score 80 and get the AI résumé [T].
3. The AI rule runs first, so "AI Risk Manager" never reaches the risk résumé [T].
4. The GRC filter writes to `included`, `score` and `resume` columns but never creates them. Unless the CSV already has them, its exclusions do nothing [V].
5. The dedupe step recalculates résumé and score from the title, discarding the GRC résumé mapping [V].
6. `applyBasePmLogic` is an empty placeholder [V].
7. The public repository contains personal identifiers. Review what should stay public.

## Open-source candidates

### Ronin, `66d9e52`, MIT, Python

**Works in code [V]:** SEEK Quick Apply through Selenium, résumé selection from SEEK's radio group (updated August 2026), cover letters, screening answers, SQLite or Postgres tracking, Gmail outcomes, and résumé variants tuned from one fact base.

**Problems [V]:**

- The external-ATS module is missing, so `apply external` can't get past its import.
- `cli/apply.py` submits every queued job with no per-application approval.
- The answer prompt says "Be AGGRESSIVE". After a validation error with no selection, it picks the first checkbox.
- Selection criteria are always marked as already addressed.
- Success detection accepts the word "submitted" anywhere in the page source.
- Chrome starts with automation signals hidden and web security disabled.

**Take:** the "truth pole" idea of one hand-owned fact base that generated variants can't overwrite.

### OpenApply, `20f2dfb`, MIT, TypeScript

**Works in code [V]:** adapters for Greenhouse, Lever, Ashby and LinkedIn, plus a generic filler. Unknown required questions go back to the user. Workday forms are refused. LinkedIn's final click is left to the user.

**Australian problems [V]:**

- Work rights are modelled as `workAuthorizedUS`. Questions naming Australia are left for the user unless a matching saved answer exists.
- `03/04/2026` is read as 4 March. Date pickers are typed month first.
- Rendered PDFs use Letter paper, and address logic uses US states.
- Truth-guard findings are warnings.

### AIHawk (`Jobs_Applier_AI_Agent`), `5684a4c`, MIT, Python

Now a terminal app driving Firefox through an LLM. Its site notes record confirmed sends on several platforms, usually one per site [D].

**Problems [V]:** plausible-answer prompting, one approval covering a batch, telemetry that the source says can't be turned off, and automatic Workday account creation with a shared password.

**Take:** the per-ATS notes, and its outcome vocabulary of submitted, rejected, asks more and unknown.

### job-ops, `606062d`, AGPL-3.0 with Commons Clause, TypeScript

Search, scoring, CV tailoring, PDF export and Gmail tracking. SEEK arrives through a third-party Apify actor and needs a token [V]. **Take ideas only.**

### ats-scrapers, `723ff81`, MIT, Python

Read-only ingestion; it doesn't fill forms. I ran the SEEK, PageUp, Workday, SmartRecruiters and SuccessFactors tests: 435 passed and 2 failed. The two failures cover proxy use and an unresolvable host, so the sandbox network is the likely cause [T for results, A for cause].

**Gaps [V]:** no JobAdder, LiveHire or Bullhorn scraper. Its company list isn't built around Australia, so the monitor needs its own employer list.

## Commercial product insights

Vendor claims and reviews only. Nothing here was tested.

| Product | Documented behaviour | Lesson |
|---|---|---|
| [LoopCV](https://blog.loopcv.pro/how-loopcv-works/amp/) | Saved search "loops", automatic or manual-review modes, recruiter emails, CV A/B testing | Separate search setup from per-job review. Track results by résumé variant |
| [LazyApply](https://www.weekday.works/post/lazyapply-review) | High-volume extension. Reported as US and Canada only, with complaints about wrong form answers | Volume without verified answers is the failure to avoid |
| [Teal](https://tealhq.com/tool/job-search-chrome-extension) | Master résumé, job capture, keyword matching, autofill in beta on selected ATSs | Capture and tracking are useful without autofill |
| [Sonara](https://careery.pro/blog/ai-job-search/sonara-ai-review) | Shut down in February 2024, locking users out, then relaunched under BOLD | Keep records local and exportable |
| [Simplify](https://help.simplify.jobs/articles/2415391) | User picks the résumé, reviews, then submits. Reuses answers when the exact question returns | Closest match to the target interaction |
| [Jobscan](https://www.jobscan.co/auto-apply) | Every field editable, nothing sent without approval | Make review the default, not a setting |
| [WorkHunt.ai](https://addons.mozilla.org/firefox/addon/workhunt-ai/) | Claims dedicated SEEK support for reading ads and tailoring résumés | One of several products claiming SEEK support. See [commercial-supplement.md](commercial-supplement.md) |

### Features the brief missed

1. **Common and unique questions shown separately**, so review time goes to the unique ones.
2. **An "uncertain" outcome.** No confirmation means unconfirmed, not submitted.
3. **File-name control.** A Simplify reviewer reported an uploaded résumé keeping its old name.
4. **Résumé performance by variant**, once enough outcomes exist.
5. **A visible diff** before a tailored résumé is accepted.

## Platform and policy sources

- [SEEK terms, Australia](https://au.seek.com/terms): clauses 7(d), 8(f), 8(g), 9(b), 9(d)
- [LinkedIn prohibited software](https://www.linkedin.com/help/linkedin/answer/a1341387): bans extensions and bots that automate activity
- [APSC principles for candidate use of AI](https://www.apsc.gov.au/sites/default/files/2026-04/Principles%20for%20candidate%20use%20of%20AI%20in%20recruitment_accessible.pdf), April 2026
- [ATS use in Australia](https://www.compono.com/articles/what-ats-do-australian-companies-use-2026): vendor article naming JobAdder, PageUp, Employment Hero, Workday and others. Weak evidence of market share
- [SEEK résumé storage](https://au.seek.com/career-advice/article/this-is-how-mobile-is-changing-the-way-you-apply-for-jobs): up to 10 résumés, from an older article. Confirm in the account
- [ICM paper](https://arxiv.org/abs/2603.16021) and [repository](https://github.com/RinDig/Interpretable-Context-Methodology)

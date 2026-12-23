# Supplementary discovery: commercial application tools

Research date: 23 December 2026. Supplements the [discovery pack](README.md). Open-source research isn't repeated. Nothing has been built, and the amendments below are recommendations until the owner accepts them.

## Bottom line

1. **Keep the MVP plan.** Preparation first, human clicks Submit, no SEEK automation.
2. **Change phase 2 from an external Playwright browser to a small browser extension** connected to the local Python core.
3. **Start that extension with click-to-insert, not full autofill.** The user clicks a field and picks a prepared answer. That needs no ATS adapter, so it can also help on PageUp, Workday and unfamiliar forms.
4. **Add a pending-questions queue.** Collect unanswered questions across applications and answer each one once.
5. **Tighten answer reuse.** Only exact, still-valid answers fill automatically. Similar ones are suggestions.

## How this was investigated

REA wasn't available: no skill, tool or synced file by that name exists in this session. I used a cloud browser on public pages, Mozilla's public add-on metadata, and ordinary research.

| Label | Meaning |
|---|---|
| **[O]** | Observed: I saw it in a public page or demo |
| **[S]** | Static technical evidence: published extension metadata, such as permissions |
| **[D]** | Vendor claim: help pages, listings and marketing |
| **[R]** | Third-party review or article |
| **[I]** | My inference |

**Not done:** no account was created, no extension was installed, no package was downloaded or unpacked, and no real form was filled. Internal code behaviour is therefore unknown for all five products. Chrome Web Store listings expose no permission list to the tools used, so static evidence covers only Simplify and WorkHunt.

## Product findings

### Simplify: the best interaction model

- **Architecture:** a browser extension with access to all sites, plus `webNavigation`, `webRequest`, `cookies` and `storage` [S]. Its permissions also name a few ATS addresses, including pages called `Final.asp` [S]. That suggests it recognises completion pages by URL [I].
- **Workflow:** open the employer's form, check the selected résumé, choose Autofill This Page, review, submit [D].
- **Answers:** common and unique questions are separate. A saved answer is reused only when the question is exactly the same; similar wording counts as a different question. Its help page warns that a reused answer may name the wrong company or be out of date [D].
- **Unfamiliar forms:** it says the site isn't supported and offers profile details to copy by hand [D].
- **Submission:** manual by default. Automatic continue-and-submit is an opt-in setting that stops on an empty required field. A separate Autopilot feature submits for the user [D].
- **Tracking:** it can log a detected submission, and tells users that "filled" isn't employer confirmation [D].
- **Files:** the attached filename can differ from the résumé's internal name [D].
- **Australia:** job matching covers Australia. Form support depends on the ATS [D].

### WorkHunt.ai: the closest Australian match, but unproven

- **SEEK claim:** the extension reads SEEK ads inside the user's tab. WorkHunt says SEEK blocks importing by link [D]. I found no evidence that it submits on SEEK, and the vendor says it never submits anywhere [D].
- **Architecture:** version 3.8.0 requests access to every site, plus `scripting`, `tabs` and `activeTab` [S]. Résumés live in its cloud account, which it says is hosted in Sydney [D].
- **Filling:** the store listing describes a bubble beside each field, filled one click at a time. The website describes filling the whole page [D]. The two don't agree, so the current behaviour is unconfirmed.
- **Quality control:** the public sample marks a requirement "Needs evidence" and says related experience doesn't prove it. Each résumé edit shows original, suggestion and reason, with Use this edit or Keep original [O].
- **Maturity:** Mozilla reports one average daily user and no ratings [S]. Don't depend on it.
- **Privacy:** its declared data types include identity, health, financial and website content [S], despite "private by design" marketing [D].

**Correction to the first pack:** WorkHunt isn't the only product claiming SEEK support. [Shortlist](https://chromewebstore.google.com/detail/ifcccgjnadggejafhdbnjicfnlafhfgo), built in Melbourne, describes a side panel that scans forms and inserts prepared answers with one click [D]. [SEEK AutoApply](https://chromewebstore.google.com/detail/seek-autoapply/iolikifkapkeijgcmibffcgojdognpig) advertises bulk applications on SEEK and has 39 users and a single one-star rating [D]. Their existence doesn't show that SEEK permits them.

### LoopCV: the best exception handling

- **Workflow:** a saved search runs daily, scores jobs, then applies automatically or waits for approval [D].
- **Channels:** server-side form submission, email, and a browser extension for LinkedIn, Indeed, Dice, Reed, StepStone and GulfTalent. SEEK isn't listed [D].
- **Exceptions:** required questions without answers become "Questions Pending" in one tab. Answers are saved and editable, and automated applications then continue [D].
- **Limits:** jobs it can't automate become "External Apply Required". It says complex Workday forms need a human [D].
- **Statuses:** separate states cover submitting, failed, expired, already applied and questions pending [D].
- **Duplicates:** syndicated ads are merged, and it won't apply to one company twice within six months [D]. That blanket rule would wrongly block different roles at a large employer or agency.

### LazyApply: mostly a warning

- **Architecture:** a Chrome extension running in the user's browser session [R].
- **Handling:** the homepage demo shows a floating panel over a form with progress, "Answering Questions…", speed control, Skip and Quit [O, vendor demo].
- **Exceptions:** I found no public explanation of what happens to an unknown question. Its Help Center link opens a contact form [O].
- **Outcomes:** reviews repeatedly report wrong or missing answers and broken sessions [R]. Some reviewers are competitors.
- **Fit:** plans go up to 1,500 applications a day [O], and one review says it supports only the USA and Canada [R].
- **Take:** visible progress, Skip and Stop. Reject the volume model and its claim that profiles "will never get blocked".

### Teal: capture and memory, not submission

- **Capture:** the extension saves title, company and full description. Pasting is the fallback [D].
- **Why it matters:** ads disappear, so Teal keeps the full text for interviews [D].
- **Record:** each job links to the résumé version used, notes, contacts, dates and a one-to-five excitement rating [D].
- **Stages:** bookmarked, applying, applied, interviewing, negotiating and accepted, plus four closed states [D].
- **Autofill:** advertised as beta on selected ATSs, though reviews disagree about whether it exists [D, R].

## Cross-product comparison

| Question | Pattern found | What JobFriend should do |
|---|---|---|
| Capture | Extension reads the open page; paste is the fallback | Paste and saved pages first. Add one-click capture for employer sites only |
| Prepare | Résumé chosen before filling; edits reviewed one at a time | Accept or reject each edit, with its evidence visible |
| Populate | Bulk autofill or per-field insertion | Per-field first, bulk only on proven forms |
| Submit | Ranges from always manual to fully automatic | Human only |
| Unknown questions | Leave blank, queue, or guess | Queue. Never guess |
| Unknown forms | Offer details to copy | Copy sheet, then click-to-insert |
| Duplicates | Company time limits or merged listings | Keep the four-level rule. No blanket company block |
| History | Résumé version, dates, notes, status | Exact files and answers, already stronger than these |

## Extension or external browser?

| | Local extension | External Playwright browser |
|---|---|---|
| Signed-in ATS accounts | Uses the user's normal session | Needs a separate profile and another sign-in |
| Bot checks | A real user session, though not immune | More exposed. OpenApply's code records Lever rejecting its automated window |
| Human control | Works beside the form in the same window | The user switches windows |
| Unfamiliar forms | Click-to-insert works without an adapter | Each form needs discovery and mapping |
| Testing | Needs a loaded extension | Easier to automate |
| Security | Must protect the link to the local core | Must protect the browser profile |
| Extra code | Small JavaScript layer | Python, plus browser-side JavaScript |

**Recommendation:** use the extension for real applications and Playwright only to test it on saved fixture forms. OpenApply's `scan()` already runs inside the page, so it suits an extension at least as well. This is a design inference [I]; C7a proves it before C7b starts.

**Rules for the extension**

- Manifest V3 using `activeTab`, `scripting`, `storage` and `sidePanel`. No standing access to all sites.
- It acts only after a user click and holds no evidence library or LLM key.
- It talks to the core on `127.0.0.1` with a pairing token and an origin check.
- It receives only the approved pack for the current application.
- It refuses to read or fill SEEK and LinkedIn. The user copies and pastes there.
- It has no code that clicks Submit, Continue or a declaration.
- It ignores hidden fields and reports them, rather than disguising automation.

## Recommended amendments

### Requirements

| ID | Amendment | Benefit | Priority |
|---|---|---|---|
| R1 | Queue unanswered questions across applications. Answer once, then apply to each pack for review | Removes repeated work | MVP |
| R2 | Prepare several packs in one batch, but approve each separately | Saves time without bulk approval | MVP |
| R3 | Accept or reject each résumé edit, with the original, reason and evidence | Faster, safer review | MVP |
| R4 | When a requirement lacks evidence, ask one targeted question and save the confirmed answer | Improves later applications | MVP |
| R5 | Give answers a reuse class and a review date | Stops stale or misdirected answers | MVP |
| R6 | Separate the internal résumé label from the employer-facing filename | Stops targeting labels reaching employers | MVP |
| R7 | Add a simple priority rating | Puts effort into the best roles | MVP |
| R8 | Check for an existing confirmation before any retry | Prevents double submission | MVP |
| R9 | Click-to-insert on any employer form | Reduces copying without adapters | Phase 2 |
| R10 | One-click ad capture on employer sites | Removes pasting | Phase 2 |

**Reuse classes**

| Class | Example | Rule |
|---|---|---|
| Stable | Name, qualification | Reuse automatically |
| Time-bound | Notice period, salary, clearance | Reuse until the review date, then ask |
| Role-specific | A project example | Suggest only |
| Employer-specific | "Why do you want to work here?" | Never reuse automatically |
| Sensitive | Health, diversity, criminal history | Human only. Never stored by default |

Only an exact question match in the first two classes fills automatically. A changed option list counts as a different question.

### Architecture and contracts

1. In `architecture.md`, split `assist` into `assist.sheet` (MVP) and `assist.extension` (phase 2).
2. Add `AnswerBankEntry`: question, normalised question, option-list hash, value, reuse class, employer scope, confirmed date and review date.
3. Add `PendingQuestion`: question, options, limit, affected application IDs, status and resolved answer ID.
4. Add `internal_label` and `employer_filename` to `DocumentRef`.
5. Add `decision` to `EditOp`: pending, accepted, rejected or edited. A pack can't freeze with pending edits.
6. Add `priority` to `Assessment`, set by the human.
7. Keep preparation state separate from submission outcome:
   - Preparation: `captured`, `assessed`, `needs_answers`, `in_review`, `frozen`
   - Outcome: the existing `confirmed`, `unconfirmed`, `not_submitted`, `abandoned`
8. Leave interview, offer and follow-up stages with the Application Pipeline Manager.

### Feasibility matrix

| Platform | Current | Amended |
|---|---|---|
| SEEK, LinkedIn | Copy sheet | No change |
| Greenhouse, Lever, Ashby | Fill in phase 2 | Click-to-insert first, then fill |
| SmartRecruiters | Trial in phase 2 | Click-to-insert first, then trial fill |
| PageUp, Workday | Spike | Click-to-insert trial. Full fill only if the spike justifies it |
| SuccessFactors, Oracle, Taleo, JobAdder, LiveHire, agency forms | Copy sheet | Click-to-insert trial, with copy sheet as fallback |
| Government portals | Copy sheet | No change until each portal's rules are checked |

### Commissions

| Commission | Change |
|---|---|
| C0 | Also count repeated questions, and time copying and form entry separately. This decides whether C7a is worth building |
| C1 | Add the contract changes above. Test that a pack with pending edits or unanswered questions can't freeze |
| C3 | Add R4 and R7. Related experience must not count as proof of a named requirement |
| C4 | Add R3. Test that rejecting an edit restores the original text and formatting |
| C5 | Add R1, R5 and R6. Test that a "why us" answer never moves between employers and an expired answer always asks |
| C6 | Add R2 and R8. Opening several packs must never approve more than one |
| **C7a (new, M)** | Extension with side panel, pairing, click-to-insert and employer-site capture |
| **C7b (was C7, L)** | Page scan and fill for Greenhouse, Lever and Ashby through the extension |
| C8 | Test PageUp and Workday with C7a first, then decide on adapters |

**C7a acceptance criteria**

- Inserts an approved answer into text, select, radio and date fields on local fixture forms, and shows what it inserted.
- Attaches the exact approved file, or tells the user to attach it by hand.
- Does nothing until clicked, and refuses SEEK and LinkedIn.
- Rejects an unpaired caller and any request from an ordinary web page.
- Contains no submit or continue action, checked by an automated test.
- Reduces form-entry time against C0 on five real applications. If it doesn't, stop there and skip C7b.

**Revised order:** C0 and C1, then C2 to C6 as the MVP, then C7a, C8 and C7b. The original go or no-go rule still applies: skip C7a and C7b if most target roles use SEEK Quick Apply.

## Rejected ideas

- Automatic submission, including opt-in "nothing needs review" modes
- Answers guessed by a model to get past a required field
- One-click keyword insertion without evidence
- Daily volume targets, recruiter mass email and human-like timing
- Access to every website, or résumé storage in a vendor cloud
- Buying or depending on any of the five products

## Decisions for the owner

1. Accept the extension as the phase 2 direction, replacing Playwright for live forms?
2. Accept R1 to R8 into the MVP?
3. Is a manual trial worthwhile? Simplify's free autofill on one Australian Greenhouse or Workday role would test the biggest unknown here. It means creating an account and giving Simplify personal data.

## Sources

- Simplify: [autofill](https://help.simplify.jobs/en/articles/2415391-use-copilot-to-autofill-applications), [answers](https://help.simplify.jobs/en/articles/7306766-answer-application-questions-with-copilot), [settings](https://help.simplify.jobs/en/articles/8686025-manage-copilot-autofill-settings), [failed applications](https://help.simplify.jobs/en/articles/4455305-autopilot-credits-and-failed-applications), [filenames](https://help.simplify.jobs/en/articles/6774075-why-is-my-resume-being-renamed), [countries](https://help.simplify.jobs/en/articles/6895855-supported-countries-and-regions), [add-on metadata](https://addons.mozilla.org/api/v5/addons/addon/simplify-jobs/)
- WorkHunt: [site and sample](https://workhunt.ai/), [extension](https://workhunt.ai/extension/), [add-on metadata](https://addons.mozilla.org/api/v5/addons/addon/workhunt-ai/)
- LoopCV: [knowledge base](https://loopcv.freshdesk.com/support/solutions/articles/103000399849-knowledge-base), [walkthrough](https://blog.loopcv.pro/how-loopcv-works/amp/)
- LazyApply: [homepage](https://lazyapply.com/), [review by Resumly, a competitor](https://resumly.ai/answers/lazyapply-review), [review by LoopCV, a competitor](https://blog.loopcv.pro/lazyapply-review/amp/), [coverage review](https://www.weekday.works/post/lazyapply-review)
- Teal: [tracking guide](https://help.tealhq.com/en/articles/14435727-how-to-track-your-job-applications), [extension](https://tealhq.com/tool/job-search-chrome-extension), [tracker comparison](https://resumly.ai/best/best-job-application-trackers)

Vendor pages change often. Recheck any claim before building against it.

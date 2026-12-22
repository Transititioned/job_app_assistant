# Recommended architecture

A local Python 3.11+ package with a command line, Pydantic contracts, SQLite and files on disk. No server, queue or hosted database. All of this is proposed design.

## Flow

```mermaid
flowchart LR
  M[Career Website Monitor] -->|JobPosting v1| I[01 Intake]
  P[Pasted ad or saved page] --> I
  I --> D{Duplicate?}
  D -->|yes| X[Stop or override]
  D -->|no| A[02 Assess]
  A --> S[03 Select résumé]
  S --> W[04 Draft]
  E[(Evidence and answer bank)] --> A
  E --> W
  W --> G[05 Truth guard]
  G -->|fail| W
  G -->|pass| R[06 Human review and freeze]
  R --> H[07 Assist by lane]
  H --> U[Human clicks Submit]
  U --> L[08 Archive and record]
  L -->|ApplicationHandoff v1| Q[Application Pipeline Manager]
```

## Components

| Module | Responsibility | LLM? |
|---|---|---|
| `contracts` | Pydantic models and exported JSON Schema | No |
| `intake` | Normalise an ad, hash it, identify the platform and lane | Only for messy text |
| `ledger` | SQLite index, duplicate checks, append-only events | No |
| `evidence` | Import résumé claims, verify quotes, record human confirmation | Proposes only |
| `assess` | Extract requirements, match evidence, list gaps and blockers | Yes, with cited evidence IDs |
| `resumes` | Library, ranking, DOCX edit operations, PDF export | Proposes edits only |
| `draft` | Cover letter, criteria and unique answers | Yes |
| `guard` | Block unsupported claims, missing citations and confidential names | No |
| `answers` | Reusable Australian answers and question matching | No |
| `assist` | Copy sheet now, browser filling in phase 2 | No |
| `archive` | Freeze, hash and store the exact pack | No |
| `handoff` | Write events for the pipeline manager | No |
| `llm` | Provider protocol and adapters | n/a |

Each module takes contract files in and writes contract files out, so each runs alone from the command line. LLM output is always a proposal that deterministic code validates.

## ICM workspace

The repository holds stage instructions. Each run's working files live in the private data folder. This departs from ICM's usual `output/` folder inside each stage, because the repository is public.

```
repo/icm/
  CONTEXT.md
  stages/01-intake/CONTEXT.md  ...  stages/08-archive/CONTEXT.md

$JOBFRIEND_HOME/
  library/evidence/  library/resumes/  library/answers.json
  runs/<application_id>/01-intake/ ... 08-archive/
  archive/<sha256>
  outbox/
  ledger.db
```

Every stage `CONTEXT.md` states its inputs, process, outputs, contract versions and pass condition.

## Privacy boundary

- `JOBFRIEND_HOME` is required, must sit outside the repository, and startup fails if it doesn't.
- Tests use fictional people and employers only.
- Never store passwords, tax file numbers, passport numbers or bank details.
- Referee details never go to an LLM and are released only when a form requires them.
- Send each LLM call the minimum evidence it needs, and log provider, model, purpose and evidence IDs.
- Diversity, health and criminal-history questions always go to the human.

## Shared contracts

Every document carries `schema_id`, `schema_version` (semantic version), `produced_by` and `produced_at`. Readers accept the same major version and reject others. Unknown fields are kept.

```python
class JobPosting(Contract):            # upstream -> intake, jobfriend.job_posting 1.0.0
    posting_id: str
    source: Literal["ats", "email", "manual", "other"]
    source_url: HttpUrl | None
    apply_url: HttpUrl | None
    platform: str | None               # "pageup", "workday", "seek", ...
    external_ids: dict[str, str]
    advertiser: str                    # may be an agency
    employer: str | None               # None when the agency hides it
    title: str
    location: str | None
    work_type: str | None
    salary_text: str | None
    closes_on: date | None
    description: str
    description_sha256: str
    captured_at: datetime

class EvidenceItem(Contract):
    evidence_id: str
    claim: str
    employer: str | None
    role: str | None
    period: str | None
    metrics: list[str]
    tags: list[str]
    sources: list[SourceQuote]         # file hash, exact quote, offsets
    status: Literal["stated", "confirmed", "inferred"]
    may_name_client: bool = False

class Requirement(BaseModel):
    text: str
    kind: Literal["mandatory", "desirable"]
    evidence_ids: list[str]
    match: Literal["met", "partial", "gap", "unknown"]

class Assessment(Contract):
    posting_id: str
    requirements: list[Requirement]
    blockers: list[str]
    recommendation: Literal["apply", "consider", "skip"]
    resume_ranking: list[ResumeRank]   # variant ID, score, reasons

class EditOp(BaseModel):
    op: Literal["replace_text", "reorder", "insert", "remove"]
    anchor: str
    before: str | None
    after: str | None
    evidence_ids: list[str]            # required for replace_text and insert

class FieldAnswer(BaseModel):
    question: str
    value: str | None
    source: Literal["profile", "bank", "generated", "human"]
    evidence_ids: list[str]
    needs_human: bool

class ApplicationPack(Contract):
    application_id: str
    posting_id: str
    documents: list[DocumentRef]       # role, file name, SHA-256, base variant, edits
    answers: list[FieldAnswer]
    guard_findings: list[Finding]
    ai_use: list[AIUse]
    state: Literal["draft", "frozen"]

class Approval(Contract):
    application_id: str
    pack_sha256: str                   # any later change voids it
    approved_by: str
    approved_at: datetime

class SubmissionRecord(Contract):
    application_id: str
    outcome: Literal["confirmed", "unconfirmed", "not_submitted", "abandoned"]
    submitted_at: datetime | None
    pack_sha256: str
    confirmation_ref: str | None       # screenshot, email or reference number
    deviations: list[str]              # anything the human changed on the form

class ApplicationHandoff(Contract):    # downstream, jobfriend.application_handoff 1.0.0
    event_id: str                      # idempotency key
    event_type: Literal["application.submitted", "application.unconfirmed", "application.abandoned"]
    application_id: str
    posting: JobPosting
    submission: SubmissionRecord
    documents: list[DocumentRef]
    follow_up_on: date | None
```

`SourceQuote`, `ResumeRank`, `DocumentRef`, `Finding` and `AIUse` are defined in C1.

### Boundaries

- **Upstream:** the monitor drops `JobPosting` JSON into an inbox folder. It owns discovery; the assistant never crawls. An adapter maps the ats-scrapers `Job` model.
- **Downstream:** the assistant writes one immutable JSON file per event to `outbox/`. The pipeline manager owns status, follow-ups and interviews after that.

## Key rules

### Truth guard

It blocks, rather than warns, when:

- a number, employer, title, date, qualification or certification isn't in confirmed evidence
- an inserted or rewritten claim has no evidence ID
- a title loses a limiting word such as "acting", "assistant" or "contract"
- a client is named where `may_name_client` is false
- a mandatory answer is empty or was guessed

It can't judge whether true facts are framed misleadingly. That is what human review of the diff is for.

### Duplicates

Check in this order:

1. Same external ID or normalised URL: block.
2. Same employer with a similar title: block, with an override that needs a reason.
3. Near-identical ad text under another advertiser: warn. This catches agency reposts.
4. Same employer, different role: inform.

### Australian answer rules

- Work rights stay as the user's own words. They are never inferred.
- Dates display as DD/MM/YYYY and are stored in ISO format.
- Salary separates base, superannuation, total package and daily rate. Never convert silently.
- Notice period, clearance, police check, licence and Working with Children Check are separate facts with expiry dates where relevant.

## Application automation feasibility matrix

"Assist level" is the recommendation, not a statement of what is technically possible.

| Platform | Assist level | Evidence and limits | Approval point | Manual fallback |
|---|---|---|---|---|
| SEEK Quick Apply | **Copy sheet only** | Ronin shows filling is possible [V]. Terms make it a poor risk [D] | Freeze pack, human submits | This is the manual route |
| SEEK link-out | **By destination** | The human follows the link; the destination decides the lane | As destination | Copy sheet |
| LinkedIn Easy Apply | **Copy sheet only** | Automation is prohibited [D] | Freeze pack, human submits | Same |
| Greenhouse, Lever, Ashby | **Fill, phase 2** | OpenApply adapters exist [V]. Lever may reject automated browsers even after a CAPTCHA is cleared [D] | Freeze, review page, human submits | Copy sheet |
| SmartRecruiters | **Trial, phase 2** | AIHawk notes report filled forms and a bot challenge [D] | Same | Copy sheet |
| Workday | **Spike, phase 2** | An account per employer. OpenApply refuses it [V]; AIHawk reports one completed run on a test tenant [D] | Human signs in, reviews each page, submits | Copy sheet |
| PageUp | **Spike, phase 2** | Ingestion exists [V]. No form filler found in any candidate | Human signs in and submits | Copy sheet |
| SuccessFactors, Oracle, Taleo | **Copy sheet** | Ingestion exists [V]. No adapter found | Human submits | Same |
| JobAdder, LiveHire, agency forms | **Copy sheet** | No adapter found in the candidates | Human submits | Same |
| Government portals | **Copy sheet** | Criteria-heavy. Check each agency's AI rules | Human submits | Same |
| Email applications | **Draft only** | The assistant prepares the message and attachments | Human sends | Same |

Across every platform: never solve or bypass a CAPTCHA, hide automation signals, create accounts, type passwords, accept declarations or click Submit. When a page is unfamiliar, stop and open the copy sheet.

# 04 Draft

**Job:** suggest small edits to a copy of the résumé, and draft the letter and selection criteria.

**In:** `job_posting`, `assessment`, confirmed evidence, the original .docx
**Out:** `runs/<application_id>/04-draft/pack.json`, state `draft`

Every edit has the original text, the new text, a reason and evidence IDs, and starts as `pending`. The truth guard runs on every save. AI wording that fails the guard goes back once, then it is dropped.

# 01 Intake

**Job:** turn one ad into a `job_posting`, and say whether you already have it.

**In:** pasted text, saved HTML, JSON from the Career Website Monitor (drop files in `inbox/`), or a link to an employer's own page.
**Out:** `runs/<application_id>/01-intake/posting.json`

SEEK and LinkedIn are never requested. Their ads are pasted by a person.

Duplicate levels: 1 same ad, not added again. 2 same company and a similar title, blocked until a person gives a reason. 3 nearly the same text from another advertiser, shown as a warning. 4 another role at the same company, shown for information.

# 08 Archive

**Job:** record what happened and tell the Application Pipeline Manager.

**In:** the outcome a person reports
**Out:** `08-archive/submission.json`, and one file per event in `outbox/`

`confirmed` needs a reference or what was seen. Anything less is `unconfirmed`. Event IDs come from the content, so replaying a handoff gives the same file, not a second one.

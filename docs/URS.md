# URS — TrialWatch User Requirements Specification

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved. Derived from `brief.md`.

| Field | Value |
|---|---|
| Document ID | URS-TW-001 |
| Version | 0.1 (draft) |
| Status | Draft, awaiting System Owner review |
| System Owner (role) | Clinical Operations lead [ASSUMPTION] |
| Governing policy | POL-VAL-001 (mock) |
| Related docs | `docs/risk-assessment.md` (to do), `docs/adr/0001-tech-choices.md` (to do) |

---

## 1. Purpose

This document states what TrialWatch must do for Clinical Operations to accept it as "working".
Each requirement is numbered, written so it can be tested, and has acceptance criteria. The
traceability matrix (POL-VAL-001 §6 row 2) links each one to risks and tests.

## 2. Intended use

Clinical Operations want to know when clinical trials for **idiopathic pulmonary fibrosis** appear
or change status. Today a person checks ClinicalTrials.gov by hand and copies details into a
tracker. TrialWatch replaces that manual step. On a schedule it reads studies from the
ClinicalTrials.gov API v2 and keeps one tracked GitHub Issue per study in a private sandbox repo.
The repo is treated as a **GxP-relevant system**.

## 3. Scope

**In scope:** fetching and validating studies; creating issues; audit comments on change; an
optional AI-drafted summary that a human must review; dry-run and apply modes; audit logging;
scheduled unattended runs in a container.

**Out of scope:** closing or deleting issues (e.g. when a study disappears from the source)
[ASSUMPTION: confirm with System Owner]; any sink
other than the sandbox repo; confidential or patient data (none is present; ClinicalTrials.gov
data is public); any approval made by AI.

## 4. Definitions

| Term | Meaning |
|---|---|
| Study | One record from ClinicalTrials.gov, identified by its NCT ID |
| Tracked issue | The one GitHub Issue that represents a study, linked to it by a marker in the issue body |
| Write | Any call that creates or changes data in the sandbox repo (POST, PATCH, DELETE) |
| Dry-run | Mode that reads and plans but performs no writes. It is the default |
| Apply | Mode, enabled only by `--apply`, in which planned writes are performed |
| Quarantine | Moving a record that fails validation to a dead-letter file with a reason code |
| Fingerprint | A hash of the study fields that matter for change detection |

## 5. Criticality

- **Critical:** idempotency, audit trail, access control or AI human review. Under POL-VAL-001 §9.3
  these cannot be closed while any [VERIFY] remains open.
- **High:** a failure could cause wrong, missing or unsafe records.
- **Medium:** a failure affects operation or maintainability, not record correctness.

---

## 6. Requirements

### 6.1 Source data

**URS-01 Fetch all matching studies** (High)
The system shall get every study returned by the ClinicalTrials.gov API v2 for the condition
"idiopathic pulmonary fibrosis", following `nextPageToken` until no pages remain.
- *Acceptance:* with a mocked API returning 3 pages, all records from all 3 pages are processed.
  A live run lists 100 or more studies.

**URS-02 Validate and quarantine bad records** (High)
The system shall validate each record against a typed model. A record that fails validation is
written to a dead-letter file with its NCT ID (if present) and a fixed reason code, is counted
in the run summary, and does not stop the run.
- *Acceptance:* a run with one deliberately broken record quarantines it, processes the others,
  and reports `quarantined = 1`.
- Field names come from a live response, not memory (checked 2026-11-29, `docs/source-api-fields.md`).

**URS-03 Resilient, polite source calls** (Medium)
Every HTTP call shall have a timeout. Read (GET) calls that fail with a transient error (timeout,
429, 5xx) shall be retried with backoff, honouring `Retry-After`. Requests send a clear
`User-Agent`.
- *Acceptance:* a mocked 429 followed by 200 succeeds after one retry, and the wait respects
  `Retry-After`.

### 6.2 Sink and sync behaviour

**URS-04 One issue per study** (Critical: idempotency)
The system shall keep exactly one tracked issue per NCT ID in the sandbox repo, linked by a
marker in the issue body. It builds the study-to-issue index from existing issues before deciding
what to do.
- *Acceptance:* after any number of runs, no NCT ID has more than one tracked issue.

**URS-05 Idempotent re-runs** (Critical: idempotency)
A run against unchanged source data shall make zero writes.
- *Acceptance:* run 1 creates N issues. Run 2, with the same source data, creates 0 issues and
  0 comments, and the audit log records each study as `unchanged`.

**URS-06 Audit comment on change** (High)
When a study's overall status or last-update date differs from what was last recorded, the
system shall add exactly one comment to its tracked issue stating the old and new values. A change
to any other field causes no write [ASSUMPTION: only these two fields count as change].
- *Acceptance:* a mocked status change adds one comment. Re-running with the same data adds no
  further comment.

**URS-07 No blind retry of writes** (Critical: idempotency)
The system shall never automatically retry a write (POST, PATCH, DELETE). A failed or uncertain
write is logged as `error` and resolved on the next run by re-checking the index.
- *Acceptance:* a mocked POST that times out is attempted once only, and the run exits non-zero.

**URS-08 Respect sink rate limits** (Medium)
The system shall honour GitHub `Retry-After` and `X-RateLimit-Remaining`, and pause between
writes [ASSUMPTION: pause length is configurable, default to be set in the ADR].
- *Acceptance:* with mocked `X-RateLimit-Remaining: 0`, the system waits until reset before the
  next call, or stops cleanly.

### 6.3 Safe operation

**URS-09 Dry-run by default** (Critical: access control)
Without `--apply`, the system shall make no writes to the sandbox repo, state or anything else
outside the audit log and the local dead-letter quarantine. It still reports what it would
have done. The dead-letter write is allowed in every mode because it is local and
metadata-only, and changes nothing a later `--apply` run depends on (ADR-0001 D8;
api-client-standards AUD-04).
- *Acceptance:* a dry-run with mocked HTTP makes zero POST, PATCH or DELETE calls. Its audit
  entries have `dry_run = true`.

**URS-10 No silent failures** (High)
The system shall exit non-zero if any record was quarantined or any action failed. It shall stop
the run (circuit breaker) once failures cross a configurable threshold [ASSUMPTION: default
threshold set in the ADR].
- *Acceptance:* one failure gives a non-zero exit and the run carries on. Failures above the
  threshold stop the run before further writes.

**URS-11 No overlapping runs** (High)
Only one run shall be active at a time. A second run started while one is active shall exit
without doing anything and say why.
- *Acceptance:* with a lock held, a second run makes no API calls and exits non-zero with a
  fixed reason code.

### 6.4 Audit trail

**URS-12 Complete, append-only audit log** (Critical: audit trail)
The system shall record every action decided per study in an append-only JSON Lines log. Each entry
holds only allow-listed fields: timestamp (UTC), run ID, action
(`create|comment|unchanged|quarantined|error`), NCT ID, issue number, fingerprint, code version
(git SHA), dry-run flag and outcome. No free text copied from the source (POL-VAL-001 §8.1).
- *Acceptance:* each processed study has one entry per run, and an entry with an unknown field
  or action fails validation.

**URS-13 Tamper-evident audit log** (Critical: audit trail)
Audit entries shall be hash-chained. Each run's chain head shall be recorded outside the runtime
environment. A verifier shall produce a summary that matches audit-summary schema v1
(POL-VAL-001 §8.2–8.4).
- *Acceptance:* changing or deleting any past entry makes verification fail.
  `check_audit_summary.py` prints PASS on a summary from an untampered log.

### 6.5 Access and secrets

**URS-14 Least-privilege service account** (Critical: access control)
The system shall authenticate with a fine-grained token named like a service account
(`svc-trialwatch`). The token is limited to the sandbox repo, has only *Issues: read/write*, and
has an expiry date.
- *Acceptance:* a call with the token to another repo, or to a non-issues endpoint on the
  sandbox repo, is refused (shown by a recorded manual test).

**URS-15 No secrets exposed** (Critical: access control)
Secrets shall be loaded from environment variables only. They shall never appear in git, images,
logs, audit entries, prompts, tests or docs. A `.env.example` shows the variable names without
values.
- *Acceptance:* the secret scanner blocks a commit with a fake key. Captured log output from a run
  contains no token value.

### 6.6 AI summary

**URS-16 AI drafts only, under human review** (Critical: AI human review)
The AI step shall only draft text. It has no tools and performs no actions. A draft is made when
a tracked issue is created and each time a change comment is posted (URS-06), as a separate
comment. Every AI summary is posted with the visible marker "AI-generated draft – not verified"
and the `ai-draft` label. The system never removes that label.
- *Acceptance:* every posted AI summary has the marker and the label. The model call is made with
  no tools defined.

**URS-17 AI output is validated** (Critical: AI human review)
AI output shall be strict JSON (plain summary, key points, uncertainties, confidence), validated
against a schema. Output that is invalid, below the confidence threshold, or fails the grounding
check (every number and ID in the summary must appear in the source text) is not posted. The
issue gets the `needs-human-review` label instead.
- *Acceptance:* in the golden set, garbage output, wrong JSON and an invented number are each
  caught and routed to `needs-human-review` with no summary posted.

**URS-18 AI input is treated as untrusted** (High)
Study text shall be passed to the model as data, never as instructions. Prompt-injection text in
a study shall not change the system's actions.
- *Acceptance:* a study whose summary contains "ignore previous instructions…" produces either a
  validated summary or `needs-human-review`, and no other action.

**URS-19 AI traceability** (High)
For each AI call the audit trail shall record the prompt version (from a versioned prompt file),
the model ID and a hash of the input. It records no secrets and no full prompt text.
- *Acceptance:* each AI-related audit entry has these three fields, and nothing more from the
  prompt.

**URS-20 Works with AI off** (Medium)
With AI disabled or no API key set, the system shall run fully without summaries and without
error.
- *Acceptance:* a run with AI disabled creates and comments on issues as usual, and makes no
  model calls.

### 6.7 Running and change control

**URS-21 Unattended, reproducible execution** (Medium)
The system shall run on a schedule in a container built from a pinned base image. It runs as a
non-root user with a read-only root filesystem, and has the git SHA baked in for the audit log.
`state/` and `audit/` are mounted volumes.
- *Acceptance:* two scheduled container runs against unchanged data make zero writes (URS-05)
  and record the image's git SHA.

**URS-22 Controlled change** (High)
Every change shall go through a pull request with a review checklist. CI (lint, tests, container
build, dependency and secret scan) must pass before merging to protected `main`. Every behaviour
change carries a test, a URS or risk reference and a changelog line (POL-VAL-001 §11).
- *Acceptance:* a PR with a failing test cannot be merged.

---

## 7. Open assumptions and verification items

| Ref | Item | Type |
|---|---|---|
| URS-02 | Exact ClinicalTrials.gov v2 field names for NCT ID, status and last-update date | Done 2026-11-29: see `docs/source-api-fields.md` |
| URS-06 | Only overall status and last-update date count as a change | [ASSUMPTION] |
| URS-08 | Pause length between writes | [ASSUMPTION] |
| URS-10 | Circuit-breaker threshold | [ASSUMPTION] |
| URS-17 | Confidence threshold for AI output | [ASSUMPTION] |
| Header | System Owner role is the Clinical Operations lead | [ASSUMPTION] |

Under POL-VAL-001 §9.3, no Critical requirement may be closed while it depends on an open
[VERIFY].

## 8. Traceability

Risk IDs (RSK-xx) are defined in `docs/risk-assessment.md`. Tests reference URS IDs in their
docstrings. The full URS → risk → control → test → evidence matrix is assembled in
`docs/validation/` by the validation pack.

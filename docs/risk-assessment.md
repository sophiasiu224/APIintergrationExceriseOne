# Risk Assessment — TrialWatch

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved. Based on `docs/URS.md`
> (URS-TW-001 v0.1) and `brief.md`.

| Field | Value |
|---|---|
| Document ID | RA-TW-001 |
| Version | 0.1 (draft) |
| Status | Draft, awaiting System Owner and QA review |
| Governing policy | POL-VAL-001 (mock) §5, §9.1 |
| Related docs | `docs/URS.md`, `docs/adr/0001-tech-choices.md` (to do) |

---

## 1. Purpose

This document lists what could go wrong with TrialWatch, how bad it would be, how likely it is,
what control prevents or detects it, and which test proves the control works. Under
POL-VAL-001 §9.1, every High or Medium risk must have a control and a linked test. A gap is a QA
escalation.

## 2. Method

Each risk is scored before controls (inherent) and after controls (residual).

| Score | Impact | Likelihood |
|---|---|---|
| 3 | Wrong, duplicate or lost GxP record; secret exposed; AI text taken as fact | Expected to happen without a control |
| 2 | Monitoring gap or misleading record that a person would likely notice | Plausible, has happened in similar systems |
| 1 | Inconvenience only, no record impact | Unlikely |

**Risk = Impact × Likelihood.** High is 6 to 9, Medium is 4, Low is 1 to 3.

Controls mostly lower likelihood. Residual impact is lowered only where a control limits the
harm when the failure does happen (for example, the model has no tools, or a failure is detected
and reported before anyone relies on the record).

**Linked tests** are planned names. The tests don't exist yet [ASSUMPTION: final names are
set when they are written, and the traceability matrix uses the final names]. "Manual" means a
recorded manual test, as in the brief's "prove it by trying".

---

## 3. Summary

| ID | Failure mode | Inherent | Residual | URS |
|---|---|---|---|---|
| RSK-01 | Duplicate issues for one study | High (9) | Low (3) | 04, 05, 07 |
| RSK-02 | Writes happen when they shouldn't (dry-run broken) | High (6) | Low (3) | 09 |
| RSK-03 | Token leaked or broader than needed | High (6) | Low (3) | 14, 15 |
| RSK-04 | Audit log incomplete, edited or poisoned | High (6) | Low (3) | 12, 13 |
| RSK-05 | AI summary contains invented facts and is trusted | High (9) | Medium (4) | 16, 17 |
| RSK-06 | Prompt injection through study text | High (6) | Low (2) | 16, 18 |
| RSK-07 | Bad or changed source record skipped silently or misread | High (6) | Low (2) | 02, 10 |
| RSK-08 | Studies missed (incomplete fetch) | High (6) | Low (2) | 01, 10 |
| RSK-09 | Real change missed, or false change reported | Medium (4) | Low (2) | 06 |
| RSK-10 | Two runs overlap | Medium (4) | Low (1) | 11 |
| RSK-11 | Stale lock silently stops all runs | Medium (4) | Low (2) | 10, 11 |
| RSK-12 | Rate limiting causes a partial run | Medium (4) | Low (2) | 03, 08, 10 |
| RSK-13 | Scheduled run fails and nobody notices | High (6) | Medium (4) | 10, 21 |
| RSK-14 | Audit log records the wrong code version, or untested code runs | Medium (4) | Low (2) | 21, 22 |

Two residual risks stay at Medium: RSK-05 (AI) and RSK-13 (unattended failure). Section 5
explains why.

---

## 4. Risks

### RSK-01 Duplicate issues for one study
- **Cause:** the issue index misses an existing issue because issue listing stopped after the first
  page, a person edited the marker, or a POST timed out after GitHub had already created the issue
  and was then retried.
- **Effect:** two records for one study. People update the wrong one and history splits. This
  breaks the core idempotency rule.
- **Score:** Impact 3 × Likelihood 3 = High (9). **Residual:** 3 × 1 = Low (3).
- **Controls:**
  - Preventive: the index is built from all issue pages before any write. One marker holds the
    NCT ID. Writes are never retried automatically (URS-07). The next run re-checks the index.
  - Detective: before creating an issue, the run checks for duplicate markers in the index. If
    it finds any, it reports an error and doesn't create the issue.
- **Linked tests:** `test_rerun_creates_nothing`, `test_issue_index_paginates`,
  `test_post_timeout_not_retried`, `test_duplicate_marker_detected`.

### RSK-02 Writes happen when they shouldn't
- **Cause:** dry-run isn't the default, a code path skips the dry-run check, or the apply flag
  is set by accident (for example through an environment variable).
- **Effect:** unreviewed writes to a GxP-relevant system.
- **Score:** 3 × 2 = High (6). **Residual:** 3 × 1 = Low (3), relying on a single tested
  write gate [ASSUMPTION: all writes go through one sink function that checks the flag].
- **Controls:**
  - Preventive: writes are enabled only by the `--apply` command-line flag. All writes go
    through one gated sink client.
  - Detective: each audit entry records `dry_run`.
- **Linked tests:** `test_dry_run_makes_no_writes` (asserts zero POST/PATCH/DELETE on the mock),
  `test_default_mode_is_dry_run`.

### RSK-03 Token leaked or broader than needed
- **Cause:** the token is committed, baked into an image, printed in a log or error, put in a
  prompt, or created with more scope than *Issues: read/write* on the sandbox repo.
- **Effect:** someone else could change GxP records or other repos.
- **Score:** 3 × 2 = High (6). **Residual:** 3 × 1 = Low (3).
- **Controls:**
  - Preventive: a fine-grained token scoped to one repo, with Issues r/w only and an expiry.
    The token is read from the environment only. `.env` is gitignored and in `.dockerignore`.
    Logging redacts auth headers.
  - Detective: gitleaks runs in pre-commit and CI. Rotation and leak response are in
    `docs/access-and-secrets.md`.
- **Linked tests:** `test_auth_header_not_logged`, secret scanner blocking a fake key (CI),
  Manual: token refused on another repo and on a non-issues endpoint.

### RSK-04 Audit log incomplete, edited or poisoned
- **Cause:** an action isn't logged, an entry is edited or deleted afterwards, or free text from
  a study (possibly hostile) ends up in the log and later in the validation pack.
- **Effect:** nobody can show what the system did. Under Part 11 and Annex 11 this is a data
  integrity failure.
- **Score:** 3 × 2 = High (6). **Residual:** 3 × 1 = Low (3), relying on the external
  chain head being in place.
- **Controls:**
  - Preventive: the log is append-only JSONL with allow-listed fields and enumerated actions
    (POL-VAL-001 §8.1). The agent cannot read `audit/` (settings deny plus hook).
  - Detective: entries are hash-chained, and each run's chain head is stored outside the
    runtime. A verifier writes the summary, and `check_audit_summary.py` validates it against
    schema v1.
- **Linked tests:** `test_every_decision_logged`, `test_audit_rejects_unknown_field`,
  `test_chain_detects_edit`, `test_chain_detects_deletion`, existing
  `check_audit_summary.py` tests.

### RSK-05 AI summary contains invented facts and is trusted
- **Cause:** the model invents a number, date, ID or claim, or returns malformed output, and a
  reader treats the summary as fact.
- **Effect:** a wrong statement on a GxP record could feed a decision.
- **Score:** 3 × 3 = High (9). **Residual:** 2 × 2 = Medium (4). Labelling and human
  review lower the impact, but a wrong claim in plain words can still get past the checks.
- **Controls:**
  - Preventive: strict JSON schema, a confidence threshold, and a deterministic grounding check
    (every number and ID must appear in the source). Anything that fails gets the
    `needs-human-review` label and no summary.
  - Detective: every summary carries "AI-generated draft – not verified" and the `ai-draft`
    label. A human reviews it.
- **Linked tests:** `test_ai_invalid_json_routed_to_review`, `test_ai_low_confidence_routed`,
  `test_ai_invented_number_fails_grounding`, `test_ai_summary_has_marker_and_label`, golden set
  of 8 to 10 studies.

### RSK-06 Prompt injection through study text
- **Cause:** a study's summary or eligibility text contains instructions aimed at the model.
- **Effect:** misleading output, or, if the model could act, unwanted actions.
- **Score:** 3 × 2 = High (6). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: the model has no tools, so it can't take actions. Study text is passed as
    delimited data. Output is only accepted after schema and grounding checks. Validators never
    echo input values.
  - Detective: injected output fails the checks and goes to `needs-human-review`.
- **Linked tests:** `test_injection_text_causes_no_action`, `test_model_called_without_tools`.

### RSK-07 Bad or changed source record skipped silently or misread
- **Cause:** a record is malformed, or ClinicalTrials.gov renames or removes a field, and the code
  either drops the record quietly or reads a default value as real data.
- **Effect:** a study goes untracked, or an issue shows wrong data, and nobody knows.
- **Score:** 3 × 2 = High (6). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: each record is validated into a typed model, and a missing required field fails
    validation rather than getting a default. Field names were checked against a live
    response on 2026-11-29 (`docs/source-api-fields.md`).
  - Detective: failed records go to the dead-letter file with a reason code. The quarantine count
    is in the run summary, and the run exits non-zero.
- **Linked tests:** `test_malformed_record_quarantined`, `test_missing_required_field_quarantined`,
  `test_quarantine_gives_nonzero_exit`.

### RSK-08 Studies missed (incomplete fetch)
- **Cause:** pagination stops early, a page request fails partway through, or the query filter is
  wrong.
- **Effect:** new studies or status changes are never seen. This is a monitoring gap.
- **Score:** 3 × 2 = High (6). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: follow `nextPageToken` until it's absent. Retry GETs with backoff.
  - Detective: if a page fails after its retries, the run is marked failed and exits non-zero,
    and it isn't treated as a complete list. The run summary records how many studies were
    fetched.
- **Linked tests:** `test_fetch_follows_all_pages`, `test_page_failure_fails_run`.

### RSK-09 Real change missed, or false change reported
- **Cause:** the fingerprint covers the wrong fields, date formats or time zones differ between
  runs, or stored state is lost.
- **Effect:** a missed status change, or noisy comments that train people to ignore them.
- **Score:** 2 × 2 = Medium (4). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: the fingerprint covers only status and last-update date (URS-06), normalised
    before hashing. The last known values are stored in the tracked issue marker, so a lost
    `state/` doesn't reset history [ASSUMPTION: decide in ADR-0001].
- **Linked tests:** `test_status_change_adds_one_comment`, `test_other_field_change_no_write`,
  `test_date_format_variation_no_false_change`.

### RSK-10 Two runs overlap
- **Cause:** the schedule fires while a previous run is still going, or someone runs it by hand
  during a scheduled run.
- **Effect:** both runs see "no issue yet" and both create one (RSK-01). The audit chain forks.
- **Score:** 2 × 2 = Medium (4). **Residual:** 1 × 1 = Low (1).
- **Controls:**
  - Preventive: an exclusive lock file is taken before any API call. The second run exits
    non-zero with a fixed reason code.
- **Linked tests:** `test_second_run_blocked_by_lock`.

### RSK-11 Stale lock silently stops all runs
- **Cause:** a run crashes or the container is killed while holding the lock.
- **Effect:** every later run exits at the lock, and monitoring stops without anyone noticing.
- **Score:** 2 × 2 = Medium (4). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: the lock is released on normal exit and on handled errors. The lock records its
    start time and PID.
  - Detective: a blocked run exits non-zero (it never exits 0). A lock older than a set age is
    reported as stale, and the runbook says how to clear it safely [ASSUMPTION: no automatic
    break, a person clears it].
- **Linked tests:** `test_lock_released_on_error`, `test_stale_lock_reported`.

### RSK-12 Rate limiting causes a partial run
- **Cause:** GitHub primary or secondary rate limits, or a ClinicalTrials.gov 429, during a big
  first run.
- **Effect:** some studies are processed and others aren't. With retries that are too
  aggressive, the account could be blocked.
- **Score:** 2 × 2 = Medium (4). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: honour `Retry-After` and `X-RateLimit-Remaining`, pause between writes, and cap
    backoff.
  - Detective: a run that stops early because of a limit exits non-zero. The next run continues
    safely because runs are idempotent.
- **Linked tests:** `test_429_then_success`, `test_rate_limit_remaining_zero_waits`.

### RSK-13 Scheduled run fails and nobody notices
- **Cause:** the cron job or container fails, the token expires, or the exit code isn't watched.
- **Effect:** monitoring stops. The audit log would show the gap, but only if someone looks.
- **Score:** 3 × 2 = High (6). **Residual:** 2 × 2 = Medium (4).
- **Controls:**
  - Detective: non-zero exit on any failure (URS-10). The runbook defines health checks, such as
    when the last successful run happened and the token expiry date. A failed scheduled
    GitHub Actions run sends a notification.
- **Linked tests:** `test_failure_gives_nonzero_exit`, Manual: expired or invalid token gives a
  clear failure.

### RSK-14 Audit log records the wrong code version, or untested code runs
- **Cause:** the git SHA isn't baked in, `unknown` is logged, or an image built outside CI is
  deployed.
- **Effect:** nobody can prove which code made a given change. The tested version may differ
  from the version that ran (POL-VAL-001 §9.7).
- **Score:** 2 × 2 = Medium (4). **Residual:** 2 × 1 = Low (2).
- **Controls:**
  - Preventive: the SHA is a build argument baked into the image, and the run refuses to apply if
    the version is unknown [ASSUMPTION]. Images are built only in CI from protected `main`.
  - Detective: every audit entry carries the code version. The validation pack compares the
    tested SHA with the released SHA.
- **Linked tests:** `test_audit_entry_has_code_version`, `test_apply_refused_without_version`.

---

## 5. Residual risks accepted for review

| ID | Why it stays Medium | Proposed handling |
|---|---|---|
| RSK-05 | The grounding check catches invented numbers and IDs but not a wrong claim in plain words | A human reviews every `ai-draft`. AI can be turned off (URS-20). The System Owner to accept or reject |
| RSK-13 | Detection depends on someone acting on a failure notice | Stretch goal: a failed run opens an alert issue. The System Owner to accept or reject |

Accepting a residual risk is the System Owner's and QA's decision (POL-VAL-001 §10). This
document only proposes it.

## 6. Open items

| Ref | Item | Type |
|---|---|---|
| RSK-02 | All writes go through one gated function | [ASSUMPTION] |
| RSK-07 | Field names confirmed against the live API | Done 2026-11-29 (`docs/source-api-fields.md`) |
| RSK-09 | Last known values stored in the issue marker, not only in `state/` | [ASSUMPTION] |
| RSK-11 | Stale lock is cleared by a person, never broken automatically | [ASSUMPTION] |
| RSK-14 | Apply is refused when the code version is unknown | [ASSUMPTION] |
| All | Test names are planned, not yet written | [ASSUMPTION] |

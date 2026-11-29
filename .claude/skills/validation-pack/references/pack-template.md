# Validation pack template (POL-VAL-001 §6)

Write into `docs/validation/`. One file per section. Which files are required depends on the
tier (policy §6). Fill only from recorded evidence; anything else is a gap, [VERIFY] or
[ASSUMPTION].

## Header — required at the top of every file

```markdown
| Field | Value |
|---|---|
| Document ID | VP-<system>-<NN> |
| Pack version | 0.x |
| System / code version | <system> @ <git SHA> (image <digest or "n/a">) |
| Policy | POL-VAL-001 v<x> |
| Status | Ready for review  OR  Blocked — escalated to QA |
| Prepared | <date> — AI-assisted draft |
```

No approver names, signature lines, or decision fields anywhere in the pack.

## Files

### 00-index.md (all tiers)
Header; one-paragraph system description; tier + one-line rationale; contents table:

| # | Section | File | Required at this tier | Present |
|---|---|---|---|---|

Sections not required → `Not required at <tier> tier (POL-VAL-001 §6)`.
Close with counts: open deviations, §9 triggers, [VERIFY], [ASSUMPTION].

### 01-validation-plan.md (all tiers; short at Low)
Scope and intended use · out of scope · GxP impact · GAMP category · data sensitivity ·
autonomy · tier per §5.2 with each input shown · assurance approach (scripted / unscripted /
CI evidence, CSA-style) · acceptance criteria · roles (role names only).

### 02-traceability-matrix.md (all tiers)

| URS | Requirement (short) | Risk IDs | Control | Test ID | Evidence ref | Result | Notes |
|---|---|---|---|---|---|---|---|

Result is one of `Pass` · `Fail` · `Skipped` · `Not tested` · `Manual — no record`. Only `Pass`
with an evidence ref counts as covered. Add a second table for risks with no control or test.

### 03-test-execution-record.md (all tiers; summary at Low)
One row per run, **all runs including failures**:

| Run | Date (UTC) | Commit | Command | Passed | Failed | Skipped | Evidence file |
|---|---|---|---|---|---|---|---|

High tier: add a live-environment run section (e.g. two container runs proving idempotency).

### 04-deviations-and-escalations.md (all tiers)

| ID | Found in | Description | Policy ref | §9 trigger? | Impact on requirements | Needed to close |
|---|---|---|---|---|---|---|

Includes failed/repeated runs, process deviations (including your own), and every §9 trigger.

### 05-release-baseline.md (Medium, High)
Release tag → commit · tested commit(s) · match yes/no · image digest · dependency lockfile
hash · configuration baseline · changelog entry for this version.

### 06-access-and-secrets.md (Medium, High)
Service account name · documented scope · evidence that out-of-scope actions are refused ·
expiry/rotation date · secret storage method · secret files found in repo (names only).

### 07-data-integrity.md (Medium, High)
From the validated audit summary only: validator result · chain verified · chain head hash ·
runs and outcomes · action counts · duplicate creates. Then an ALCOA+ table:

| Principle | How the system meets it | Evidence ref | Gap |
|---|---|---|---|

(Attributable, Legible, Contemporaneous, Original, Accurate, Complete, Consistent, Enduring,
Available.)

### 08-ai-assessment.md (any tier, if AI present)
Model + version · prompt file + version · input handling (untrusted, no tools) · output schema
and validation · grounding check · golden-set results (with run ref) · human-review control and
evidence it happens · behaviour with AI disabled · Annex 22 (draft) watch note [VERIFY].

### 09-part11-annex11-checklist.md (Medium, High)

| Clause | Requirement (short) | Applies? | How met | Evidence ref | Gap |
|---|---|---|---|---|---|

Rows — 21 CFR 11.10 (a)–(k); 11.50/11.70/11.100–11.300 e-signatures (usually N/A: say why).
Annex 11 (2011) clauses 1–17; mark the revision draft status [VERIFY].

### 10-operational-readiness.md (Medium, High)
Runbook ref · monitoring/health signals · backup and restore of state (tested? ref) · rollback ·
change control route · periodic review date · incident route · operator training record.

### 11-findings-and-gaps.md (all tiers)
Final status (one of the two) · §9 triggers, one line each with deviation ID · open gaps by
section · [VERIFY] and [ASSUMPTION] lists. **No recommendation, no decision.**

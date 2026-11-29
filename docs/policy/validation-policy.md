# POL-VAL-001 — Validation of Internal Automations

> **MOCK POLICY — NOT APPROVED.** Written for the TrialWatch practice project to stand in for an
> enterprise computerised-system validation (CSV) policy. Replace with the organisation's
> approved policy before any real use. Framework references are marked [VERIFY] where the
> current edition or status should be confirmed.

| Field | Value |
|---|---|
| Document ID | POL-VAL-001 |
| Version | 0.1 (mock) |
| Status | Draft — mock, not approved |
| Owner (role) | Quality Assurance |
| Applies to | Internal automations, integrations, scripts and AI-assisted tools that create, change or transmit GxP-relevant records |

---

## 1. Purpose

Define the minimum, risk-proportionate evidence needed to show an internal automation is fit for
its intended use, and the rules for assembling that evidence into a validation pack.

## 2. Scope

**In scope:** custom code and configured tools that read from or write to a system treated as
GxP-relevant, including AI-assisted steps.
**Out of scope:** personal productivity scripts that never touch GxP records; vendor SaaS
validated under its own supplier assessment (referenced, not re-validated).

## 3. Framework basis

| Framework | Used for |
|---|---|
| ISPE GAMP 5, 2nd ed. (2022) | Lifecycle, software categories, risk-based scaling |
| FDA Computer Software Assurance guidance [VERIFY: final edition/date] | Choosing assurance activities; lean records; unscripted testing where risk allows |
| 21 CFR Part 11 | Controls checklist for electronic records and audit trails (§11.10) |
| EU GMP Annex 11 | Controls checklist across the lifecycle (risk, suppliers, data, audit trail, change, periodic review, security, continuity) |
| EU GMP Annex 22 (AI) — draft [VERIFY: status] | Watch item for any AI/ML step |

GAMP 5 and CSA set **how much** assurance is needed. Part 11 and Annex 11 set **which controls**
must be shown.

## 4. Roles

| Role | Responsibility |
|---|---|
| System Owner | Accountable for intended use, URS and fitness for use |
| Developer | Builds, tests, assembles evidence |
| Independent Reviewer | Reviews the pack; must not be the author of the code under review |
| QA | Receives escalations; approves or rejects the pack (outside the pack-assembly process) |
| AI assistant | May draft and assemble only. **May never approve, sign, recommend release, or alter evidence.** |

## 5. Risk classification and tiering

### 5.1 Inputs

- **GxP impact:** Does the system create, modify, delete or transmit a GxP record? (Yes / Indirect / No)
- **GAMP software category:** 1 (infrastructure), 3 (non-configured), 4 (configured), 5 (custom).
- **Data sensitivity:** Public / Internal / Confidential / Personal or patient data.
- **Autonomy:** Human in the loop for every write? Unattended writes? AI-generated content?

### 5.2 Tier rule (first match wins)

| Tier | Condition |
|---|---|
| **High** | Confidential or patient data, OR direct GxP impact with unattended writes and Category 5, OR AI output that can affect a GxP decision |
| **Medium** | Direct or indirect GxP impact on public/internal data, Category 4 or 5 |
| **Low** | No GxP impact, OR indirect impact with Category 1 or 3 only |

The tier and its rationale must be stated in the validation plan. Choosing a lower tier than the
rule gives is a deviation and must be escalated to QA (§9).

## 6. Required pack contents by tier

| # | Section | Low | Medium | High |
|---|---|---|---|---|
| 0 | Pack index and document control | R | R | R |
| 1 | Validation plan (scope, intended use, GxP assessment, category, tier rationale, acceptance criteria) | R (short) | R | R |
| 2 | Traceability matrix: URS → risk → control → test → evidence → result | R | R | R |
| 3 | Test execution record | R (summary) | R | R + live-environment run |
| 4 | Deviations and open issues log | R | R | R |
| 5 | Configuration and release baseline | — | R | R |
| 6 | Access and secrets verification | — | R | R |
| 7 | Data integrity (ALCOA+) and audit-trail review | — | R | R |
| 8 | AI component assessment | R if AI present | R if AI present | R if AI present |
| 9 | Part 11 / Annex 11 controls checklist | — | R | R |
| 10 | Operational readiness (runbook, backup/restore, change control, periodic review, training) | — | R | R |
| 11 | Findings and gaps summary | R | R | R |

R = required. — = not required; state "not required at this tier" rather than omitting silently.

## 7. Evidence rules

1. **Traceable to a version.** Every piece of evidence names the git commit SHA it was produced
   from (and image digest, where containerised).
2. **Produced, not asserted.** A test result is evidence only if the command, timestamp, SHA and
   raw outcome (pass/fail/skip counts) are recorded. Statements such as "tests pass" without
   that record are not evidence.
3. **Produced by the system, not the author.** Audit-trail evidence is taken from a
   system-generated, integrity-checked summary — never from hand-copied log lines.
4. **No secrets or full payloads.** Evidence holds identifiers, counts, hashes and redacted
   excerpts only. Raw artifacts are referenced by location and hash.
5. **Failures are kept.** Failed and repeated test runs are recorded in the deviations log, not
   replaced by the final passing run.
6. **Unknowns are labelled.** Unverifiable claims are marked [VERIFY]; assumptions are marked
   [ASSUMPTION]. Neither may be used to close a requirement.
7. **AI-assisted content is labelled.** Any document drafted with AI carries an
   "AI-assisted draft" marker in its header.

## 8. Audit-trail evidence (integrity and injection controls)

1. Audit logs use an allow-listed schema: identifiers, enumerated actions, hashes, counts,
   timestamps, code version, run ID. No free text copied from external sources.
2. Entries are hash-chained; each run's chain head is recorded outside the runtime environment.
3. A verifier produces a fixed-schema JSON summary. Pack assembly uses only that summary.
4. The summary is validated against its schema before use. Any mismatch, unexpected field or
   failed verification is a QA escalation, not something to interpret or work around.
5. Pack assembly tools must not read raw audit logs.

## 9. Mandatory QA escalation

Pack assembly stops and the item is escalated to QA when any of the following is found:

1. A URS item with no linked passing test, or a High/Medium risk with no control or test.
2. A failing, skipped or flaky test; or a test changed in the same change as the code it tests
   without independent review.
3. A [VERIFY] item on a critical requirement (idempotency, audit trail, access control, AI
   human review).
4. A secret, credential or full payload in code, logs, evidence or docs.
5. Access scope broader than documented.
6. Duplicate records or audit-trail gaps; audit summary failing verification or schema.
7. Tested version ≠ release candidate version.
8. Scope change: confidential/patient data, new production sink, change of GxP impact or tier.
9. Any AI path that can write or act without human review; prompt or model change since the
   last AI evaluation.
10. Any request to approve, sign, backdate, or edit evidence or historical results.

## 10. Approval

Approval of a validation pack is performed by the System Owner and QA under a separate
procedure. The pack-assembly process ends at status **"Ready for review"** and never records an
approval, a release recommendation or a signature.

## 11. Periodic review and change control

Validated automations are reviewed at least annually and on any change to intended use,
supplier, data classification, AI model or prompt. Every behaviour change carries a test, a
URS/risk reference and a changelog entry.

## 12. Record retention

Validation packs and their evidence are retained for the life of the system plus the period
required by the applicable predicate rule [VERIFY: retention period].

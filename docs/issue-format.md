# Issue format and sink behaviour — TrialWatch

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved.

This document is what the GitHub sink writes and how it reads it back. It records the decisions
made on 2026-11-29, and the assumptions and exception codes behind them. The code is in
`src/trialwatch/sink/` and `src/trialwatch/sync/`.

## 1. Decisions

| # | Decision | Where |
|---|---|---|
| 1 | The issue **body is owned by the machine** and fully rewritten on every update. This project assumes no human edits it [ASSUMPTION]. The body says so at the top. | `render.issue_body` |
| 2 | `needs-human-review` is used **only when the LLM is unavailable**, with a traceable reason code. Built in Module 5. Until then `--ai` is refused with `AI_NOT_IMPLEMENTED`. | Module 5 |
| 3 | The **AI draft is tamper-evident**, not editable by design. It is a comment by the service account, with its hash in the issue marker, and each run checks it is unchanged (`AI_DRAFT_TAMPERED` if not). A person posts the approved text as a separate `Approved summary:` comment and adds the label `ai-reviewed`. TrialWatch never edits or removes either. Built in Module 5; the label already exists in the catalogue. | Module 5 |
| 4 | One `status:<value>` label per issue, swapped in the same PATCH as the body. | `render.issue_labels` |
| 5 | Caps: 10 conditions, 200 characters per cell, 600 characters for the AI summary (Module 5). | `render` |
| 6 | A change comment shows **only the fields that changed**. | `render.change_comment` |
| 7 | Exceptional cases go to an **exception report** (`reports/<run_id>-exceptions.jsonl`). The run continues where that's safe and exits non-zero. | `report.py` |

## 2. Tracked issue (one per study)

- **Title:** `[NCT########] <brief title>`. The title is plain text, with control characters stripped, `@` and `#123` references broken, and the length capped at 256 [VERIFY]. The `[NCT…]` prefix is always kept, because the index uses it as a fallback.
- **Labels:** `trialwatch` and `status:<status in kebab case>`.
- **Body:**
  1. The hidden marker line, then a fixed notice line.
  2. A table: status (with verified date), last update posted (with type), study type, phase, lead sponsor, conditions.
  3. The source link `https://clinicaltrials.gov/study/<NCT>`, built from the validated ID only.
  4. A footer with the service account, the run ID and the code version.

  The study's summary, eligibility and contacts are never copied.

**Study marker:** `<!-- trialwatch:v1 kind=study nct=… status=… last_update=YYYY-MM-DD fp=sha256:<64> req=<32 hex> -->`

## 3. Change comment

**Marker:** `<!-- trialwatch:v1 kind=change nct=… prev_fp=sha256:… fp=sha256:… req=… -->`

The comment then has one line for each changed field, such as `**Status changed:** OLD → NEW`, and a footer.

**Order:** the comment is posted first, then one PATCH rewrites the body marker and the labels. Before commenting, the issue's comments are read. If a change comment with this fingerprint already exists, only the PATCH is sent.

## 4. Audit anchor issue

- **Issue:** title `TrialWatch audit anchor`, label `trialwatch-anchor`, locked. Its marker is `kind=anchor-root`. It is created by `trialwatch setup --apply`.
- **Comment per run:** each `sync --apply` run adds a comment with the marker `kind=anchor run=… entries=… head=sha256:…`. The head covers every audit entry of the run, up to and including the anchor write's own `started` entry.
- **Dry-runs:** never anchored, because anchoring is a write (ADR-0001 D7).

## 5. Labels

| Labels | Created by |
|---|---|
| `trialwatch`, `trialwatch-anchor`, `ai-draft`, `ai-reviewed`, `needs-human-review`, `trialwatch-test` and the 14 `status:*` labels | `trialwatch setup --apply` |

`sync --apply` refuses to run (`SETUP_REQUIRED`) if `trialwatch` or any `status:*` label is missing, or if there's no anchor issue.

## 6. Index (reading issues back)

- **The anchor issue** is recognised only by its `anchor-root` marker, never by label. It is found by marker across all issues, so a study issue wrongly labelled `trialwatch-anchor` is still indexed, and removing the anchor's label doesn't lead to a second anchor (re-review F1, F7).
- **What is read:** `GET /issues?state=all`, **every issue, with no label filter**, all pages via `Link`, with pull requests excluded. A tracked issue is still found if someone removes its `trialwatch` label (security review F1). Closed issues are kept, and they get comments but are never reopened. The anchor issue is skipped.
- **Valid marker without the `trialwatch` label:** still indexed, and `LABEL_REMOVED` is reported. The next change's PATCH re-adds the label.
- **Valid study marker:** the issue is indexed under that NCT. If the title names a different NCT, both NCTs are blocked (`MARKER_INVALID`).
- **Two issues for one NCT:** `DUPLICATE_MARKER`, the NCT is blocked.
- **No valid marker:** the title's `[NCT…]` blocks that NCT (`MARKER_INVALID`).
- **`trialwatch` label but neither a marker nor a title NCT:** `UNIDENTIFIABLE_ISSUE`. The run continues and exits non-zero (decision 7). Unrelated issues, with no label, marker or NCT title, are ignored.
  - Residual risk: if that issue belonged to a study in the source, that study could get a second issue. The report makes this visible to a person.
- **Blocked NCTs** get no writes until a person repairs the issue.
- **Pending creates (security review F2):** when a create is ambiguous and can't be found by reading back, its NCT and request ID go into `state/pending-creates.json` (apply runs only). On the next run:
  - found in the full index (by NCT or request ID) → cleared;
  - still missing and younger than 15 min → the NCT is blocked (`PENDING_CREATE`);
  - older than that → cleared (`PENDING_EXPIRED`) and it may be created.

  So idempotency no longer depends on the issue list being up to date immediately after a write, only within 15 minutes [ASSUMPTION]. Dry-run never changes the file. An unreadable file stops the run (`PENDING_STATE_CORRUPT`, exit 4).

## 7. Exception codes (`reports/<run_id>-exceptions.jsonl`)

| Code | Meaning | Run |
|---|---|---|
| `DUPLICATE_MARKER` | Two issues claim one NCT | continues; NCT blocked |
| `MARKER_INVALID` | Marker missing or damaged, or it disagrees with the title | continues; NCT blocked |
| `UNIDENTIFIABLE_ISSUE` | A `trialwatch` issue with no marker and no title NCT | continues |
| `LABEL_REMOVED` | A tracked issue lost its `trialwatch` label | continues; label re-added on next change |
| `PENDING_CREATE` | An earlier uncertain create is still settling | continues; NCT blocked this run |
| `PENDING_EXPIRED` | An uncertain create never appeared within 15 min | continues; may be created |
| `ANCHOR_UNLOCKED` | The anchor issue isn't locked | reported; `setup --apply` re-locks it |
| `ANCHOR_LABEL_MISSING` | The anchor (found by its marker) lost its label | reported |
| `PENDING_STATE_CORRUPT` | `state/pending-creates.json` is unreadable, oversized or has a bad entry (including a bool or future timestamp) | stops before any write; exit 4 |
| `PENDING_STATE_UNWRITABLE` | The pending file couldn't be saved | stops at once; the uncertain write is recorded first |
| `DATE_REGRESSION` | The source's last-update date is older than the stored one | continues; no write |
| `WRITE_REJECTED` | GitHub refused a write (4xx) | continues; counts toward the circuit breaker |
| `WRITE_DEFERRED` | A write clearly wasn't processed (rate limit, connect timeout) | continues after the wait; retried next run |
| `WRITE_UNCERTAIN` | A write may have happened and reading back couldn't confirm it | continues; counts toward the circuit breaker; never resent |
| `LOOKUP_FAILED` | A read needed before a write failed | that study gets no write |
| `LABEL_MISSING`, `ANCHOR_MISSING` | Set-up not done | dry-run: reported; apply: refused |
| `ONLY_NOT_IN_SOURCE` | An `--only` NCT isn't in the source data | continues |
| `WRITE_BUDGET_REACHED` | 400 writes used | stops; next run continues |
| `RATE_LIMITED` | A required wait would be longer than 15 min | stops; next run continues |
| `CIRCUIT_BREAKER` | Failures ≥ min(5, 10% of planned writes) | stops; exit 2 |
| `ANCHOR_NOT_RECORDED` | The chain-head comment failed | reported |
| `DUPLICATE_ANCHOR`, `SETUP_*` | Problems during set-up | reported |

## 8. Retry and exception handling (summary)

| Call | Retry | Result |
|---|---|---|
| GitHub GET | Up to 3 attempts on connection errors, timeouts and 502/503/504, with jittered backoff (2 s doubling, 60 s cap). On a rate limit it waits `retry-after`, else until `x-ratelimit-reset`, else 60 s. A wait over 15 min stops the run. | 401/403/404/410 → configuration error (exit 4). Other errors → `LookupFailed`, and no write happens on a failed read (REL-05). |
| GitHub write (POST, PATCH, PUT) | **Never.** Sent once through the single write gate (CLAUDE.md, REL-03). | `ok` · `rejected` (4xx) · `deferred` (connect timeout, 429/403 rate limit, 503 with `retry-after`) · `ambiguous` (read timeout, reset, TLS error, 500/502/504, 2xx without an id). Ambiguous → read back by `req` → `reconciled`, or `unknown` + `WRITE_UNCERTAIN`. |
| Pacing | 8 s between writes, 1 s during set-up, a budget of 400 writes per run. | |

**Audit trail:** every write gets a `started` entry with the payload hash before it is sent, and an outcome entry after, linked by `attempt_id`. Dry-run records `would-<op>`. Entries are hash-chained, and if an append fails all writes stop (exit 5).

## 9. Live verification (2026-11-29, private sandbox `trialwatch-sandbox`, code `e7698218b4b9`)

| Run | Result |
|---|---|
| `setup --apply` | 20 labels created (`201`), anchor issue #1 created (`201`) and locked (`204`). No exceptions |
| `sync --apply --only NCT06323876` | 644/644 studies valid. 1 write: issue #2 created (`201`). Anchor comment posted on the locked #1 (`201`). Outcome `success` |
| Same command again | Index found #2 by its marker. Plan `unchanged: 1`, `writes_attempted: 0`, and #2's `updated_at` didn't change. The only write was the anchor comment. **URS-05 shown live** |

Settled by these runs: a sandbox-only token with Issues read/write can create labels, lock an issue, and comment on a locked issue. API version `2022-11-28` is accepted. A live `ConnectionError` on a GET was retried and recovered (dry run, 2026-11-29).

**Known limitation:** GitHub shows the token's owner (the developer's personal account) as the author of every
issue and comment. A fine-grained token acts as the person who created it. `svc-trialwatch` is
the token's name and the `actor` in the audit trail, not a GitHub identity. A real service
account needs a GitHub App or a dedicated bot account [ASSUMPTION: out of scope for the
exercise; required before any regulated use].

## 10. Assumptions and items to verify

- [ASSUMPTION] No one edits issue bodies by hand (decision 1).
- [ASSUMPTION] The `run` and `setup` audit actions are ignored by the schema v1 summary, which counts only `create`, `comment`, `unchanged`, `quarantined` and `error`.
- [ASSUMPTION] `entries` in the anchor comment counts this run's entries; the chain head covers the whole log.
- [ASSUMPTION] An NCT is blocked until a person fixes its issue. There's no automatic repair.
- [VERIFY] Issue title limit is 256 characters.
- [VERIFY] A 403/429 rate-limit refusal creates nothing (docs/external-api-limits.md §2).
- [VERIFY] `state=all` returns closed issues.
- [ASSUMPTION] A created issue appears in the issue list within 15 minutes (pending creates, §6). This replaces the earlier [VERIFY] that the list has no lag right after a create: correctness no longer depends on that, so the POL-VAL-001 §9.3 escalation trigger no longer applies [ASSUMPTION: to be confirmed by QA].

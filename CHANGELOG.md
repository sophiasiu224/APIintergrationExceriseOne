# Changelog

All notable changes to this project are recorded here. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Audit trail verifier: `src/trialwatch/audittrail/verify.py` and the `trialwatch verify [--no-anchors] [--env-file PATH]` command, read-only. It checks:
  - **line validity:** allow-listed fields and enums (`LINE_INVALID`);
  - **hash chain:** links from genesis (`CHAIN_BROKEN`); nothing after a break is trusted;
  - **pairing:** intent and outcome entries match (`OPEN_ATTEMPT`, `ORPHAN_OUTCOME`, `DUPLICATE_OUTCOME`);
  - **runs:** each run has a start and an end (`RUN_UNFINISHED`);
  - **anchors:** the comments on the anchor issue match the chain (`ANCHOR_MISMATCH`, `ANCHOR_MISSING`, `ANCHOR_UNKNOWN_RUN`, `ANCHOR_ISSUE_MISSING`, `ANCHORS_UNREADABLE`);
  - **duplicate creates** per NCT.

  Counts cover apply runs only. It writes `evidence/audit-summary.json` atomically. Exit codes: 0 clean, 1 problems (QA escalation), 3 lock held, 4 config error, 5 I/O error. `sync --apply` ends with a full verification and exits 1 if it finds problems (option B). Offline `--no-anchors` reports `anchors_verified: null`, never a pass. Ref: URS-04, URS-12, URS-13, RSK-04, ADR-0001 D7, POL-VAL-001 §8.2–8.5, api-client-standards AUD-01/05/06.
- Tests: 19 new verifier tests (`tests/test_verify.py`). They cover a clean chain that passes the checker; edited, deleted, inserted and reordered lines; a non-allow-listed field that is never echoed; an empty log; open and orphan attempts; unfinished runs; derived outcomes; mismatched, unknown and missing anchors; offline mode; apply-only counts; duplicate creates; code versions; auto-verify after sync; the verify command; a tampered anchor on GitHub; and that verify never writes to GitHub. 4 new checker tests.

- GitHub Issues sink and sync engine (Modules 3–4). Ref: URS-04 to URS-15, RSK-01 to RSK-04, RSK-09 to RSK-14, ADR-0001 D4/D5/D7/D10, api-client-standards REL-01 to REL-10, SEC-01 to SEC-07, AUD-01 to AUD-06.
  - `sink/github.py`:
    - Reads: GET only, with timeouts, bounded retry and backoff, rate-limit waits capped at 15 min, and fail-closed `Link` pagination. Pull requests are excluded.
    - Writes: one write gate, refused without `--apply`. Each write is sent once and classified `ok`/`rejected`/`deferred`/`ambiguous`, never resent.
    - Connection: https to api.github.com only, pinned `X-GitHub-Api-Version`, no env proxies or `.netrc`.
  - `sink/render.py`: title, body, change comment and anchor text. Neutralises mentions, `#refs`, URLs, Markdown and HTML, and caps lengths. Strict marker grammar. Label catalogue with 14 `status:*` labels.
  - `sync/index.py`:
    - Valid markers are indexed under their NCT.
    - `DUPLICATE_MARKER` and `MARKER_INVALID` block the NCT; the title `[NCT…]` is the fallback when a marker is damaged.
    - `UNIDENTIFIABLE_ISSUE` goes to the exception report.
  - `sync/planner.py`: a pure function that plans create, change, unchanged, blocked or regression for each study.
  - `sync/executor.py`:
    - Audit `started` before each write and an outcome after.
    - Dry-run records `would-*`.
    - An ambiguous create or comment is reconciled by reading back its `req` ID. A change is comment then PATCH, with patch-only if the comment already exists.
    - Pacing 8 s, budget 400, circuit breaker min(5, 10%).
  - `sync/setup.py`: `trialwatch setup` creates the label catalogue and the locked anchor issue. The anchor comment records the chain head after each apply run.
  - `audittrail/writer.py`: append-only JSONL with allow-listed fields, fsync, and a hash chain continued across runs. Stops all writes if an append fails.
  - `lock.py`: an exclusive run lock. A stale lock is reported, never broken.
  - `report.py`: the per-run exception report.
  - `config.py`: settings from env only, with the token redacted from repr. `--env-file` sets names only and never echoes values. Apply is refused on an unknown or dirty code version.
  - `commands.py` and the CLI: `trialwatch setup [--apply]` and `trialwatch sync [--apply] [--only NCT…] [--env-file PATH]`. `--ai` is refused until Module 5.
- `docs/issue-format.md` §9: record of the live verification on the private sandbox (setup, one issue created, rerun with zero writes, so URS-05 is shown live). Closes three [VERIFY] items, and records that GitHub shows the token owner as author. Ref: URS-05, URS-14.
- `docs/issue-format.md`: issue structure, the seven decisions, exception codes, retry rules, assumptions and [VERIFY] items.
- Tests: 47 new (`tests/test_sink_render.py`, `tests/test_sync_e2e.py`, and `tests/fake_github.py`, an in-memory GitHub). They cover dry-run with zero writes, create and anchor, the hash chain, idempotent rerun, change, patch-only recovery, date regression, an ambiguous create reconciled and an unconfirmed one not resent, rate-limit deferral, failed lookups blocking writes, the circuit breaker, damaged and duplicate markers, setup, the lock, `--only`, and the token never appearing in output, audit, reports or logs. Ref: TST-01, TST-03.

- `src/trialwatch/source/ctgov.py`: the ClinicalTrials.gov API v2 client, GET only.
  - Timeouts: (5 s connect, 30 s read) on every call.
  - Retries: up to 3 attempts on connection errors, timeouts and HTTP 429/502/503/504. Waits are exponential backoff (2 s base, 50–100% jitter, 60 s cap) or the server's `Retry-After` (capped at 60 s). Other 4xx, 500 and TLS errors are never retried.
  - Pagination: follows `nextPageToken` with a 1 s pause between pages. It fails closed on a missing `studies`/`totalCount`, a malformed or repeated token, or a 100-page cap.
  - Completeness: checks the count against `totalCount`, and compares `dataTimestamp` before and after to catch a data refresh mid-run.
  - Safety: https only, host allowlist, no redirects. Decodes UTF-8 explicitly. Requests the 11 used fields only.
  - Ref: URS-01, URS-03, RSK-07, RSK-08, RSK-12, ADR-0001 D3 and D10, api-client-standards REL-01/02/05/06/07/10 and SEC-03/05/06/08.
- `src/trialwatch/models.py`: typed pydantic `Study` model.
  - Required fields: NCT ID, title, overall status and last-update date. If any is missing or invalid, the record fails with a fixed reason code, never a default.
  - Validation: status is checked against the 14-value enum, and the date must be a `YYYY-MM-DD` string (numbers are rejected).
  - Free text: AI-input text is excluded from `repr`.
  - Ref: URS-02, RSK-07, RSK-09, REL-06.
- `src/trialwatch/quarantine.py`: an append-only dead-letter writer holding metadata only (NCT ID or null, reason code, field path, error type, record hash, position). `validate_items` keeps one bad record from stopping the run and drops a second copy of the same NCT ID as `SOURCE_DUPLICATE`. Ref: URS-02, URS-10, ADR-0001 D8, REL-08.
- `trialwatch fetch`: read-only command. It fetches, validates and quarantines, then prints a JSON summary (counts, IDs, enums, short fingerprints; no study text). Exit codes are 0/1/2/4/5 as in ADR-0001 D10. Verified live on 2026-11-29: 644/644 studies over 4 pages, 0 quarantined, exit 0. Ref: URS-01, URS-02, URS-10.
- Runtime dependencies `requests==2.34.2` and `pydantic==2.14.4`, hash-pinned in `requirements.txt` (from `requirements.in`). Ref: ADR-0001 D2, SEC-08.
- Tests: 46 new mocked-HTTP tests (`tests/test_ctgov_client.py`, `tests/test_models_quarantine.py`, `tests/test_cli_fetch.py`, helper `tests/fakes.py`), with no live calls. They cover timeouts, 429→success, Retry-After cap, no retry on 4xx/500/TLS, jitter bounds, UTF-8, fail-closed shapes, repeated token, page cap, count mismatch, mid-run refresh, quarantine content, duplicates and log redaction. Ref: TST-01, TST-03.
- Empty project skeleton following ADR-0001 D3: `pyproject.toml` (Python 3.13, `trialwatch` command, no runtime dependencies yet), `src/trialwatch/` module stubs with URS/RSK docstrings and no logic, `prompts/README.md`, and a CLI that parses `--apply`/`--ai`, defaults to dry-run and touches nothing. `tests/test_skeleton.py` (5 tests) checks that every planned module imports, that dry-run is the default, that AI is off by default and that no network call is made. Ref: URS-09, URS-20, URS-22, RSK-02.
- `.github/workflows/ci.yml`: automatic checks on every push and PR, with read-only permissions and actions pinned to commit SHAs. Jobs: ruff lint and format; all unittest suites; pip-audit on both requirements files; gitleaks over the full git history (checksum-verified binary); and a container build that is skipped until a Dockerfile exists. Ref: URS-15, URS-21, URS-22, RSK-03, RSK-14, POL-VAL-001 §11.
- `.github/dependabot.yml`: weekly update PRs for pip and GitHub Actions. Ref: URS-22, RSK-03.
- `scripts/run_tests.py`: runs every unittest suite (the same set as CI) and fails if any suite fails or runs no tests. Ref: URS-22, POL-VAL-001 §7.2.
- `.pre-commit-config.yaml`: pre-push hooks for all unittest suites and pip-audit. Ref: URS-22.
- `requirements.txt` (empty, for hash-pinned runtime dependencies) and `pip-audit==2.10.1` in `requirements-dev.txt`. Ref: ADR-0001 D2.
- `.gitignore`: keeps `.env*` (except `.env.example`), key and credential files, `state/`, `audit/`, `dead-letter/`, logs, venvs and caches out of git. Ref: URS-15, RSK-03, RSK-04, POL-VAL-001 §8.5.
- `.pre-commit-config.yaml` (pre-commit 4.7.0): runs on every commit. Includes pre-commit-hooks v6.0.0 (private-key detection, large files, merge conflicts, YAML/JSON/TOML, whitespace, no direct commits to `main`), ruff v0.17.6 (lint with fix, format), gitleaks v8.30.1, and a local hook that refuses `.env`, `state/` and `audit/` files even if force-added. Verified: a fake `ghp_` token was blocked (rule `github-pat`) and a force-added `state/` file was refused. Ref: URS-15, URS-22, RSK-03, POL-VAL-001 §11. One-time exception: the starting commit on `main` (`.gitignore` only) skipped `no-commit-to-branch`, because a PR needs `main` to exist first. All later changes go through PRs.
- `ruff.toml`: targets py313 with line length 100. Rules E, W, F, I, B, UP and S (security), with S101 allowed in tests. Ref: URS-22.
- `requirements-dev.txt`: pins pre-commit 4.7.0 and ruff 0.17.6. Ref: URS-22.
- `.github/pull_request_template.md`: the review checklist every PR must complete (change control, safety, evidence, review). Ref: URS-22, POL-VAL-001 §11.
- `.github/CODEOWNERS`: `@sophiasiu224` is the named approver for all paths, with sensitive paths listed explicitly. Ref: URS-22, POL-VAL-001 §4. Self-approval is not possible on GitHub [ASSUMPTION: solo-practice exception to be set in Module 1].
- `.claude/hooks/block_env_access.py` + tests (10 tests across both hook suites pass): PreToolUse hook on Bash/PowerShell/Grep/Glob, registered in `.claude/settings.json`, that blocks agent access to `.env`, `.env.example`, `.env.local` and similar files. It closes the gap where the Read deny rule did not cover shell commands such as `cat .env`. Never echoes the input. Defence in depth only: it does not stop shell obfuscation or reading of the process environment. Ref: URS-15, RSK-03.
- `.gitattributes`: forces LF line endings for text files regardless of the machine's `core.autocrlf`. Windows scripts stay CRLF and binaries are left untouched. Ref: URS-21, RSK-09, RSK-14.
- `docs/external-api-limits.md`: research on four open items, with sources. (1) ClinicalTrials.gov publishes no rate limit (the OpenAPI spec has no 429); mitigated by design. (2) GitHub content creation is limited to 80/minute and 500/hour, sized as an 8 s write pause and a budget of 400 writes per run. (3) List lag after a create isn't documented, and the design doesn't depend on it (empirical check planned for Module 3). (4) GitHub has no idempotency key, so a client `req` ID in the marker, read-to-settle and an operator `repair-duplicates` command are used instead. Ref: URS-03, URS-04, URS-05, URS-07, URS-08, RSK-01, RSK-12.
- `docs/source-api-fields.md`: a record of the live ClinicalTrials.gov API v2 check (2026-11-29, apiVersion 2.0.5: 644 IPF studies over 4 pages, matching `totalCount`). Lists the fields used (identity and change detection, display, AI input only), what logic each one drives, the response behaviour observed (`totalCount` on page 1 only, HTTP 400 on a bad field or token, no rate-limit headers, a cp1252 decode crash on Windows without explicit UTF-8) and the fields deliberately not used. Closes the field-name [VERIFY] in URS-02 and RSK-07. Ref: URS-01, URS-02, URS-06, RSK-07, RSK-08.
- `docs/adr/0001-tech-choices.md` (Proposed): Python 3.13 batch CLI; runtime dependencies `requests`, `pydantic` v2 and `anthropic`, pinned with hashes; the issue body marker as the system of record; one write gate with no write retries; the AI drafts on create and on change; a hash-chained audit log anchored on a locked sandbox issue after each apply run (dry-runs are not anchored); dead-letter entries hold metadata only; runs via Docker Compose and Windows Task Scheduler. Ref: URS-01–22, RSK-01–14, POL-VAL-001 §8.
- `docs/data-classification.md`: source data is public, the records and logs are internal, and the tokens are confidential. It notes what would change at Qureight (High tier, QA escalation under POL-VAL-001 §5.2 and §9.8).
- `docs/risk-assessment.md` (RA-TW-001 v0.1, draft): 14 failure modes (RSK-01 to RSK-14) with inherent and residual impact × likelihood scores, controls, linked URS IDs and planned tests. Two residual Medium risks (RSK-05 AI, RSK-13 unattended failure) are proposed for System Owner acceptance. Marked AI-assisted draft. Ref: POL-VAL-001 §5, §9.1, §10.
- `docs/URS.md` (URS-TW-001 v0.1, draft): 22 testable user requirements (URS-01 to URS-22) with acceptance criteria and criticality, derived from `brief.md`. Marked AI-assisted draft. Ref: POL-VAL-001 §6 (row 2), §7.6–7.7, §9.3.
- `docs/policy/validation-policy.md` (POL-VAL-001): mock validation policy (tiers, required pack sections, evidence rules, audit-trail controls, QA escalation triggers). Marked mock, not approved.
- `.claude/skills/validation-pack/`: project skill that assembles a proportionate validation pack and ends at "Ready for review" or "Blocked — escalated to QA"; never approves. Ref: POL-VAL-001 §4, §6, §10.
- `.claude/agents/test-writer.md`: black-box test-writer subagent. It writes `unittest` tests from URS and risk IDs without reading implementation code, for one ID or as a `sweep` of all IDs. It is dry-run unless `--apply` is given, proposes rewording for untestable requirements and never edits source docs. Each run writes a new coverage table to `docs/validation/coverage/`. Ref: POL-VAL-001 §6 (row 2, traceability), §7.5–7.7. Its "no reading implementation" rule is enforced by instruction only [ASSUMPTION: no hook yet].
- `check_audit_summary.py` + tests: stdlib validator for the audit-summary JSON (schema v1); never echoes field values. Ref: POL-VAL-001 §8.3–8.4; risk: audit tampering / prompt injection.
- `.claude/hooks/block_audit_access.py` + tests: PreToolUse hook blocking Bash/PowerShell/Grep/Glob access to `audit/`. Defence in depth only. Ref: POL-VAL-001 §8.5.
- `.claude/settings.json`: PreToolUse hook running `pr_gate.py` from the user-level `security-reviewer` subagent's scripts. It refuses agent `gh pr create` until a fresh report in `docs/security-reviews/` has verdict `ready-for-human-review`. It stops only the agent, and humans can still open PRs. The reviewer is a read-only subagent with a guard hook limiting it to read-only git, the pre-scan and writing one new report. Ref: POL-VAL-001 §11 [ASSUMPTION: no section covers pre-PR security review]; risk: secret leakage, over-privilege, prompt injection. The hook path uses `$HOME`, so no personal username is committed. It was tested on Windows: the gate refused `gh pr create` with `SECREV-GATE-NO-REPORT`. It still depends on a user-level install [VERIFY: move the agent and scripts into the repo before others clone it].

### Security
Fixes for security review `docs/security-reviews/2026-11-29-feat-audit-verifier.md`:
- F1: the summary reports `unanchored_entries` (entries after the newest matching anchor). Any apply write in that tail is flagged `UNANCHORED_WRITES` and sets `anchors_verified: false`, so a run that wrote but was never anchored can't pass as verified. A normal run leaves only its anchor outcome and end entry (2) unanchored. Ref: URS-13, RSK-04.
- F2: anchor comments only count if they were posted by the anchor issue's author and never edited (`created_at == updated_at`). Others are dropped and reported (`ANCHOR_FOREIGN_AUTHOR`, `ANCHOR_EDITED`). The GitHub client now exposes the author and comment timestamps, which are compared but never printed. Residual risk: the same token could forge both the trail and the anchors (accepted; `docs/access-and-secrets.md` §2). Ref: URS-13, RSK-04.
- F3: `verify` deletes any previous `evidence/audit-summary.json` before it starts, so a crash can't leave stale evidence that still passes the checker. An integer over Python's digit limit, or an oversized line, is `LINE_INVALID`, and an oversized log is `LOG_TOO_LARGE`, instead of a crash. Ref: POL-VAL-001 §8.4.
- F4: the log is streamed line by line (64 KiB per line, 200 MB in total) instead of being read into memory at once.
- F5: intents and outcomes are paired within the same run. Entries after a run's end, or a run ID reused in another mode, are `RUN_ID_REUSED`; a second start or end entry is `DUPLICATE_RUN_MARKER`. `RUN_UNFINISHED` now gives the run's first line.
- F6: the injection test vector in `tests/test_verify.py` is marked and built from fragments.
- Summary contract v2 (not yet released): `unanchored_entries` and the six new issue codes were added to the schema file, the checker and its tests together. 11 new verifier tests and 1 new checker test.

Fixes for re-review `docs/security-reviews/2026-11-29-feat-github-sink-2.md`:
- F1: the index skips the anchor by its `anchor-root` marker only, never by label, so a study issue with the anchor label can't be duplicated. Ref: URS-04, RSK-01.
- F2: a failed pending-file save raises `PendingCorrupt("PENDING_STATE_UNWRITABLE")`. The executor records the uncertain write (audit `unknown` + `WRITE_UNCERTAIN`) and then stops the run, and a failed save during reconcile stops the run before any write. Ref: URS-07, URS-10.
- F3: pending entries need an int (not bool) timestamp between 0 and now + 60 s, and the file is capped at 1 MB. Otherwise `PENDING_STATE_CORRUPT`. Ref: URS-04.
- F4: the `sink/github.py` docstring now lists a TLS error on writes as ambiguous, and marks the 503 + Retry-After rule [ASSUMPTION]. ADR-0001 D4 describes marker-based finding across all issues.
- F5: `git status` runs with `-c core.fsmonitor=false --no-optional-locks`, `GIT_CONFIG_NOSYSTEM=1` and `GIT_CONFIG_GLOBAL=<devnull>`. Ref: RSK-14.
- F6: the summary shows `env_file_ignored_lines` (a count only, never names).
- F7: `find_anchor` searches all issues by marker (`ANCHOR_LABEL_MISSING` if the label is gone), so setup can't create a second anchor. Ref: URS-13.
- 6 new tests. Ref: TST-01.

Fixes for security review `docs/security-reviews/2026-11-29-feat-github-sink.md`:
- F1: the index lists every issue (no label filter), so a tracked issue whose `trialwatch` label was removed is still found (`LABEL_REMOVED` reported; label re-added on the next change) instead of being duplicated. Ref: URS-04, RSK-01.
- F2: `sync/pending.py` keeps uncertain creates in `state/pending-creates.json` and blocks that NCT until it appears in the index or 15 min pass (`PENDING_CREATE` / `PENDING_EXPIRED`). Dry-run never changes the file, and a corrupt file stops the run. Also fixed: the pending entry is saved before the circuit breaker can stop the run. Idempotency no longer depends on immediate read-after-write consistency. Ref: URS-04, URS-07, RSK-01, POL-VAL-001 §9.3.
- F3: `--env-file` only sets `GITHUB_TOKEN`, `SANDBOX_REPO`, `TRIALWATCH_ACTOR` and `ANTHROPIC_API_KEY`. Other names (including `TRIALWATCH_CODE_VERSION` and `GIT_*`) are ignored and only counted. git runs with `GIT_*` removed. Ref: URS-15, RSK-14.
- F4: new `docs/access-and-secrets.md`: owner, scope, expiry, rotation, leak response, the person-identity limitation and the anchor-edit risk. Ref: URS-14, RSK-03.
- F5: the personal GitHub username is removed from `docs/issue-format.md`.
- F6: `find_anchor` reports `ANCHOR_UNLOCKED`, and `setup --apply` re-locks an existing unlocked anchor. Ref: URS-13.
- F7: a TLS error on a write is `ambiguous` (reconciled), not `deferred`. Ref: REL-03.
- F8: NCT, date, number and version patterns use `[0-9]`, not `\d`, so non-ASCII digits can't pass. Ref: URS-02.
- F9: an existing change comment counts only if both `fp` and `prev_fp` match the current transition. Ref: URS-06.
- 9 new tests, and 1 updated (an uncertain create now blocks the NCT on the next run). Ref: TST-01.

Fixes for third review `docs/security-reviews/2026-11-29-feat-source-client-3.md`:
- F1: `record_sha256` uses `ensure_ascii=True`, so a lone-surrogate value in an invalid record is escaped instead of raising `UnicodeEncodeError` and stopping the fetch with exit 5. New test. Ref: URS-02, URS-10, REL-08.
- F2: `_decode` treats `RecursionError` from deeply nested JSON as `SOURCE_NOT_JSON` (exit 2), not a crash (exit 5). New test. Ref: URS-03, REL-06.
- Two leftover "total deadline" comments in `ctgov.py` now say "soft deadline".
- These fixes were merged without a fourth security review, by the developer's decision. Neither changes the design (one argument and one added exception type).

Fixes for re-review `docs/security-reviews/2026-11-29-feat-source-client-2.md`:
- F1: the `lastUpdatePostDateStruct.type` validator checks for a string before the set lookup, so a list or dict there no longer raises an uncaught `TypeError` that stopped the whole fetch with exit 5. It is dropped like any unknown value. A new test sends 7 odd value types into all 12 mapped fields and checks that `parse_study` only ever returns or raises `RecordInvalid`. Ref: URS-02, URS-10, REL-08.
- F2: the per-request deadline is documented honestly as soft. It is checked per chunk, and chunks are now 8 KiB instead of 64 KiB. A normal or stalled server is caught within about 120 s. A hostile byte-dripping server is bounded only by the scheduler's run-time limit, now recorded in ADR-0001 D9 as 2 hours [ASSUMPTION]. This corrects the earlier changelog line that called it a "total deadline". Ref: URS-03, REL-01.
- The CLI "no study text" test now also covers phases, study type and an injected `apiVersion`. Ref: SEC-05.

Fixes for security review `docs/security-reviews/2026-11-29-feat-source-client.md`:
- F1: source values that reach the fetch summary are now validated. Unknown `phases` items become `UNRECOGNISED`, and an unknown `lastUpdatePostDateStruct.type` is dropped instead of failing the record. `apiVersion` must match a version pattern. New tests. Ref: URS-02, SEC-05, CLAUDE.md "never echo input values".
- F2: `Retry-After` seconds must be ASCII digits. Unusual values, such as a Unicode digit or a bad date, fall back to backoff instead of raising. Ref: URS-03, REL-02.
- F3: the HTTP session sets `trust_env = False`, so it ignores proxy, CA-bundle and `.netrc` settings from the host. Ref: SEC-03.
- F4: responses are streamed with a 10 MB size cap (checked on `Content-Length` and while reading) and a 90 s total deadline per request. An oversized body is an error; a missed deadline is retried like a timeout. A connection drop mid-body is retried. Ref: URS-03, REL-01.
- F5: URS-09 and ADR-0001 D8 now record that the local, metadata-only dead-letter file is written in every mode (exempt from "nothing writes without `--apply`", per AUD-04). Ref: URS-09.

Fixes for security review 3, `docs/security-reviews/2026-11-29-chore-skeleton-and-ci-3.md`:
- F1: `scripts/run_pip_audit.py` starts pip-audit as `python -I -m pip_audit`. The parent's `-I` doesn't reach a child process, so without it a planted `pip_audit` module in the repo could run. Its docstring is corrected, and `tests/test_run_pip_audit.py` (3 tests) checks the command. Ref: URS-22, RSK-03.
- F2: `setuptools==84.2.1` is added to `requirements-dev.in` and the recompiled hashed lock. CLAUDE.md's set-up now installs the package with `--no-build-isolation`, so the local build backend is hash-checked like CI's. Ref: URS-22, RSK-03.

Fixes for re-review `docs/security-reviews/2026-11-29-chore-skeleton-and-ci-2.md`:
- F2: `pr_gate.py` no longer orders reports by file name. Any non-ready verdict among the reports that match the current code blocks, so `-2`/`-10` suffixes can't let an older verdict win. 4 new tests. Ref: URS-22, POL-VAL-001 §11.
- F3: `block_audit_access.py` and `block_env_access.py` now also check `notebook_path`. Those two hooks and `pr_gate.py` fail closed when the event is valid JSON but not an object. New tests. Ref: URS-15, RSK-03, RSK-04, POL-VAL-001 §8.5.
- F5: `requirements-dev.txt` is now hash-pinned (compiled from `requirements-dev.in`) and installed with `--require-hashes`. All three requirement files are audited in one pip-audit call. Ref: URS-22, RSK-03.
- F6: the injection test vector in `test_pr_gate.py` is marked and built from fragments. Ref: POL-VAL-001 §8.4.
- F7: `pr_gate.py` resolves `git` to an absolute path and refuses one found in the working directory. `scripts/run_pip_audit.py` runs `python -m pip_audit` instead of looking it up on PATH. Ref: URS-22.
- Deferred until test-case work starts: F1 (test-writer can run code through a test file it writes) and F4 (black-box read-rule bypasses). Tracked as open; the test-writer agent isn't in use yet.

Fixes for security review `docs/security-reviews/2026-11-29-chore-skeleton-and-ci.md`:
- F1: `.claude/settings.json` denies Edit and Write (not only Read) on `audit/**` and `.env*`. Both guard hooks now also run on Edit, MultiEdit, Write and NotebookEdit, with new tests for file paths. Ref: URS-12, URS-15, RSK-03, RSK-04, POL-VAL-001 §8.5.
- F2: `.claude/hooks/guard_test_writer.py` + 11 tests, registered in the test-writer agent's frontmatter. It enforces the agent's rules: shell commands only `python -I -m unittest ...` and `git rev-parse HEAD`, writes only under `tests/` and `docs/validation/coverage/`, no reads under `src/`, and any other tool or unreadable input is refused. Ref: POL-VAL-001 §6 row 2, §7, URS-22.
- F3: CI installs its tools from the new hash-pinned `requirements-ci.txt` (compiled from `requirements-ci.in` with `uv pip compile --universal --generate-hashes`) using `--require-hashes`. The package builds with `--no-build-isolation` against the pinned setuptools. pip-audit also checks the lock. `scripts/run_pip_audit.py` runs both audits locally. Ref: URS-22, RSK-03.
- F4: pre-commit hook repos are pinned to commit SHAs (tag in a comment). `default_stages: [pre-commit]` stops the commit checks from repeating on push. Ref: URS-22, RSK-03.
- F5: the PR gate is vendored as `.claude/hooks/pr_gate.py` + 15 tests and referenced through `$CLAUDE_PROJECT_DIR`, so every clone has it under version control. The verdict constant was renamed to avoid a ruff S105 false positive; behaviour is unchanged. Ref: URS-22, POL-VAL-001 §11.
- F6: the injection test constant in `test_check_audit_summary.py` is marked as a deliberate test vector and built from fragments. Ref: POL-VAL-001 §8.4.

### Changed
- **Audit-summary contract v1 → v2:**
  - **New fields:** `code_versions`, `anchors_verified` (bool or null), `anchors_checked`, `open_attempts`, `derived_run_outcomes` and `issues[{code, line}]`, which uses an enumerated code list.
  - **Nullable:** `code_version`, `first_ts` and `last_ts` may be null.
  - **Validation:** v1 documents are rejected. Digit patterns are ASCII-only.
  - **Files changed together, as CLAUDE.md requires:** the schema file, `check_audit_summary.py` and its tests.
  - Ref: POL-VAL-001 §8.3–8.4.
- Run end entries now carry `run_outcome` (success, partial, failed or aborted). Every early exit writes an aborted end entry, and `setup` writes an end entry even when a GitHub error stops it. Older entries without `run_outcome` are derived by the verifier and counted in `derived_run_outcomes` [ASSUMPTION]. Ref: URS-12.
- CLAUDE.md and ADR-0001 D3/D7 describe the verifier and the v2 contract.
- `.gitignore` and the pre-commit file guard now also cover `reports/` (exception reports) and `dead-letter/`. Ref: URS-15, POL-VAL-001 §8.5.
- `quarantine.validate_items` takes an optional callback, so each quarantined record also gets an audit entry. Ref: URS-12.
- ADR-0001 D3 and §2b: the audit-trail package is renamed `audittrail`, because any folder named `audit/` is gitignored and blocked by the guards. `CLAUDE.md` adds the current state, set-up commands and the automatic checks. Ref: URS-12, POL-VAL-001 §8.5.
- `docs/adr/0001-tech-choices.md`: adds §2b, a worked example following real study NCT06323876 (live values from 2026-11-29, real fingerprint and AI input hashes) through three runs: create with AI draft, unchanged, and a mock status change with a grounding failure. It shows validation, a dead-letter example, the audit entries before and after each write, the issue payload, the anchor, two failure variants, the audit summary, and a table of where each value ends up. Mock values are labelled. Ref: URS-04–07, URS-12, URS-16–19, RSK-01, RSK-04, RSK-05.
- `docs/adr/0001-tech-choices.md`: D5 adds the `req` ID and read-to-settle after uncertain writes, plus write pacing and the write budget. D7 adds the `request_id` field. The D10 write and rate-limit rows are updated, and the §5 open items are closed or narrowed. Ref: URS-07, URS-08, RSK-01, RSK-12.
- `docs/adr/0001-tech-choices.md`: adds D10 exception handling (error levels, retry rules, a write-ahead entry before each write, exit codes 0–5, Anthropic SDK retries turned off) and section 2a with Mermaid system-flow and data-flow (trust boundary) diagrams. Ref: URS-07, URS-10, URS-12, URS-20, RSK-01, RSK-04, RSK-08, RSK-12, RSK-13.
- `docs/URS.md` and `docs/risk-assessment.md`: field-name [VERIFY] items marked done, with a reference to `docs/source-api-fields.md`. Ref: URS-02, RSK-07.
- `docs/URS.md` URS-16: says when a draft is made (on create and on each change comment) and that the system never removes `ai-draft`. Ref: ADR-0001 D6.
- `check_audit_summary.py`: unused loop variable renamed to `_`, with a comment explaining that unknown key names are deliberately never printed. Layout reformatted by ruff. No behaviour change, and 7/7 tests pass. Ref: POL-VAL-001 §8.4, §11.
- `test_check_audit_summary.py` and `test_block_audit_access.py`: docstring wrapped and layout reformatted by ruff. No behaviour change, and 5/5 hook tests pass. Ref: POL-VAL-001 §11.

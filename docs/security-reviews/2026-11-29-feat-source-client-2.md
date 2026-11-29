---
schema: secrev-report/1
branch: feat/source-client
base: origin/main
head: 9e8e2f04fff9980503bd88252101b8b3f3eba28e
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `feat/source-client` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `9e8e2f0`, 15 files changed (+1870 / -18)
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture); `.gitignore` at HEAD for context; previous report `docs/security-reviews/2026-11-29-feat-source-client.md` (head `e682884`)
- Pre-scan: `secrev-prescan/1`, exit 1 (findings listed; exit status inferred, the tool did not print it), blocker 0 / high 3 / medium 2 / low 0

## Status of findings from the previous review (head `e682884`)
| Earlier ID | Status | Evidence |
|---|---|---|
| F1 (SEC-INJ-005, summary echoes source text) | Resolved | `phases` items outside the known enum, or non-strings, become a fixed token (`src/trialwatch/models.py:79-84`). An unknown `lastUpdatePostDateStruct.type` becomes `None` (`src/trialwatch/models.py:85-87`), and that field is not in the summary anyway. `apiVersion` must fully match a digits-and-dots pattern before it reaches `FetchResult` (`src/trialwatch/source/ctgov.py:69`, `:273-283`). `dataTimestamp` now uses `fullmatch` too, which closes the earlier trailing-newline note. Tests: `tests/test_models_quarantine.py` (unknown phase, wrong-type phases, unknown date type) and `tests/test_ctgov_client.py` `TestReviewFixes` (bad apiVersion values). Residual: the CLI-level "no study text" test was not extended with phase or apiVersion markers, which is optional. The new date-type validator introduced the regression in F1 below. |
| F2 (Retry-After `isdigit`/`float`) | Resolved | ASCII-only seconds regex used with `fullmatch` after `strip()` (`src/trialwatch/source/ctgov.py:70`, `:250`). Date parse errors (`TypeError`, `ValueError`, `IndexError`, `OverflowError`) and naive datetimes return `None`, so the caller falls back to backoff (`:253-258`). Tests cover a Unicode digit, an unreadable value and an HTTP date. |
| F3 (`trust_env`) | Resolved | `session.trust_env = False` is set on the default session and on an injected one (`src/trialwatch/source/ctgov.py:158`). Tested. TLS verification is still on. |
| F4 (no size cap or total deadline) | Mostly resolved; residual gap is F2 below | Requests are made with `stream=True`. `Content-Length` over `MAX_RESPONSE_BYTES` is refused (`:229-231`), and so is a running total over the cap (`:234-237`). The size check is on decoded bytes, so a compressed body cannot get past it. `resp.close()` is in a `finally` block for every status (`:175-179`). `_DeadlineExceeded` and `ChunkedEncodingError` are retried within `MAX_ATTEMPTS`, and the oversize error is not retried. The deadline is checked only between chunks (F2 below). |
| F5 (dead-letter write without `--apply`) | Resolved | The exemption is recorded in `docs/URS.md` URS-09 and ADR-0001 D8, with an AUD-04 reference and a CHANGELOG line. `dead-letter/` is still gitignored. |

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-TOOL-005 (nearest code; robustness against untrusted input) | Medium | `src/trialwatch/models.py:87` | The new `BeforeValidator` for `last_update_type` checks set membership on the raw source value. If the source sends a list or object there, the check raises `TypeError` because the value is unhashable. Pydantic v2 turns only `ValueError` and `AssertionError` from validators into a `ValidationError`, so the `TypeError` gets past `parse_study`'s `except ValidationError`. It also gets past `validate_items` and `run_fetch`, and ends in the CLI last-resort guard with exit 5 [VERIFY: no test sends a non-scalar `type`]. Before this change the enum field rejected such input as an ordinary record failure. | A single malformed upstream record stops the whole unattended fetch instead of being quarantined. That breaks "one bad record never stops the run" (URS-02, REL-08). It fails closed and leaks nothing (only the exception type name is printed), so it affects availability only. | Guard the type first, for example return `None` unless the value is a `str` in the allowed set, or catch `TypeError` in the validator. Add a test where `lastUpdatePostDateStruct.type` is a list and a dict, and assert the record parses with `None` or is quarantined, never raising. | manual |
| F2 | SEC-TOOL-005 | Low | `src/trialwatch/source/ctgov.py:234` (deadline check at `:238`) | `REQUEST_DEADLINE` is checked only after `iter_content` returns a chunk. For a body without chunked encoding, one 64 KiB chunk read can block across many socket reads. Each read gets its own 30 s timeout, so a slow-drip response can hold one chunk far past 90 s before the check runs [VERIFY: depends on urllib3 2.8.0 `read(amt)` behaviour]. The CHANGELOG and docstring describe the deadline as a total per-request limit. | The wall-clock bound is weaker than documented. Exploiting it needs the allow-listed, TLS-verified source (or something on its path) to stall deliberately, so this is hardening. | Enforce the deadline below the chunk level, for example with a much smaller `chunk_size` and a shrinking per-read socket timeout, or by running the request under a hard watchdog. Alternatively, document the deadline as "checked between chunks" and give the worst-case bound in the CHANGELOG and ADR. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-TOOL-001 | `docs/security-reviews/2026-11-29-feat-source-client.md:46` | false positive | Prose in the previous review report's checklist notes that names unsafe APIs as absent. Not code. |
| SEC-PRIV-002 | `pyproject.toml:0` | false positive (reviewed) | Adds compatibility ranges for `requests` and `pydantic` only. No scripts, build hooks or index URLs changed. Exact versions are hash-pinned in `requirements.txt`. |
| SEC-PRIV-003 | `pyproject.toml:11` | false positive | The removed lines are a comment and the empty `dependencies` list. No control is removed. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive (reviewed) | Every runtime dependency, transitive ones included, is pinned to an exact version with sha256 hashes, generated from `requirements.in`. urllib3 is pinned at 2.8.0. Versions and hashes were not checked against PyPI [VERIFY]. CI runs pip-audit. |
| SEC-PRIV-003 | `requirements.txt:1` | false positive | The removed lines are header comments, replaced by the uv compile header. Hash enforcement stays in CI. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats, secret-named literals or secret-bearing files. The 64-hex value in `tests/test_models_quarantine.py` is the SHA-256 fingerprint of synthetic data. Lockfile hashes are package digests. `.env*`, `state/`, `audit/` and `dead-letter/` are still gitignored. |
| 2. Least privilege | yes | The client is anonymous and GET-only. The session no longer picks up ambient credentials, proxies or CA overrides (F3 resolved). No CI, hook or agent-settings changes in this diff. Dependencies are hash-pinned. |
| 3. Logging leaks | yes | Retry logs carry the fixed path, attempt numbers, exception type name or HTTP status. `_DeadlineExceeded` logs as a type name. `SourceError` codes are fixed strings, plus exception type names for `SOURCE_REQUEST_*`. Quarantine and duplicate log lines use pattern-validated NCT IDs only. The CLI guard prints only the type name. Bodies of non-200 responses are never read. |
| 4. Prompt injection | yes | No reviewer- or agent-directed text in the diff. The marker strings in the tests are synthetic negative-test fixtures and address no one. Every summary field is now a count, a fixed code, an enum, a pattern-validated value (NCT ID, date, apiVersion, dataTimestamp) or a hash prefix. Dead-letter entries hold only metadata. No LLM calls. |
| 5. Unsafe tool and LLM use | yes | No `shell=True`, eval, pickle or yaml. Retries are GET-only, bounded and jittered. Only transient errors are retried. TLS errors, 500 responses, other 4xx responses, redirects and oversized bodies are not. Streamed responses are always closed. https-only, host allowlist and no redirects are unchanged. Exceptions raised inside `iter_content` are handled: decoding errors are not retried, and connection, timeout and chunk errors are. See F1 (validator `TypeError`) and F2 (deadline granularity). |

## Immediate actions
None.

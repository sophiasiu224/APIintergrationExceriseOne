---
schema: secrev-report/1
branch: feat/source-client
base: origin/main
head: 0db0a3934bb3424faa6249b8a4a99570f21fb272
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `feat/source-client` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `0db0a39`, 16 files changed (+1993 / -18). New since the previous review (head `9e8e2f0`): `fb93276` (adds the second report) and `0db0a39` (fixes for that report's F1 and F2).
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture); previous report `docs/security-reviews/2026-11-29-feat-source-client-2.md` (head `9e8e2f0`)
- Pre-scan: `secrev-prescan/1`, exit 1 (findings listed; exit status inferred, the tool did not print it), blocker 0 / high 4 / medium 2 / low 0

## Status of findings from the previous review (head `9e8e2f0`)
| Earlier ID | Status | Evidence |
|---|---|---|
| F1 (SEC-TOOL-005, `_known_date_type` `TypeError` on unhashable values) | Resolved | `src/trialwatch/models.py:86-87` returns `None` for any non-`str` before the set lookup, so no unhashable value reaches it. The other validators already type-check first (`_iso_date_text` `:62`, `_known_phases` `:77-79`). New tests: `tests/test_models_quarantine.py:56-61` (list, dict, int, None into the date type) and `:63-87` (7 odd value types into all 12 `FIELD_PATHS` entries; any exception other than `RecordInvalid` fails the test). The 12 test paths match `FIELD_PATHS` in `models.py:127-140`. Residual: the test changes leaf values only, not intermediate nodes. `_dig` (`models.py:144-149`) already returns `None` for a non-dict node, so this is covered by the code but not by a test. |
| F2 (SEC-TOOL-005, deadline checked only between chunks) | Resolved (by documentation; residual accepted) | The module docstring (`src/trialwatch/source/ctgov.py:17-24`), the constant comments (`:74-75`) and the `_DeadlineExceeded` docstring (`:120`) now call the deadline soft and describe the slow-drip worst case. `CHUNK_SIZE` is now 8 KiB, so the check runs more often. The CHANGELOG `### Security` entry corrects the earlier "total deadline" wording. ADR-0001 D9 (`docs/adr/0001-tech-choices.md:150-155`) names the scheduler run-time limit as the hard outer bound. Residual: that limit is marked [ASSUMPTION] and lives outside the repo, so nothing in code or CI checks it is set [VERIFY: confirm the Task Scheduler setting when the task is created]. The `_read_body` docstring (`ctgov.py:230`) still says "total deadline", a small wording leftover. |
| Extra (CLI no-study-text test) | Done | `tests/test_cli_fetch.py:70-90` adds phase and study-type markers, asserts the phase becomes the fixed token, and adds a test where an invalid `apiVersion` aborts the fetch with exit 2 and is not printed. The summary in `src/trialwatch/cli.py:95-118` prints no study type, so the study-type marker is a negative check only. |

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-TOOL-005 (nearest code; robustness against untrusted input) | Medium | `src/trialwatch/models.py:192-195` (called from `src/trialwatch/quarantine.py:46`) | `record_sha256` serialises the raw record with `ensure_ascii=False` and then encodes it as UTF-8. JSON allows a lone surrogate escape inside a string, and `json.loads` in `ctgov.py:267` accepts it, so the decoded record can hold a lone surrogate. Encoding that as UTF-8 raises `UnicodeEncodeError`. This only happens for a record that is also invalid (it is hashed only when quarantined). The error is not a `RecordInvalid`, so it escapes `validate_items` and `run_fetch` and ends in the CLI last-resort guard with exit 5. The same class of bug as the previous F1, present since `e682884` and missed by both earlier reviews. No test covers it [VERIFY: run a unit test with a lone-surrogate escape in a quarantined record]. | One crafted or corrupt upstream record stops the whole unattended fetch instead of being quarantined. That breaks "one bad record never stops the run" (URS-02, REL-08). It fails closed and leaks nothing (only the exception type name is printed), so it affects availability only. | Hash a form that cannot fail, for example `ensure_ascii=True` (which escapes surrogates) or `.encode("utf-8", "surrogatepass")`. Note the change, because existing dead-letter hashes would differ. Add a test with a lone-surrogate escape in an otherwise invalid record and assert it is quarantined. | manual |
| F2 | SEC-TOOL-005 (nearest code) | Low | `src/trialwatch/source/ctgov.py:266-269` | `_decode` catches `UnicodeDecodeError` and `JSONDecodeError` but not `RecursionError`. A body under the 10 MiB cap made of deeply nested arrays makes `json.loads` raise `RecursionError`, which ends in the CLI guard with exit 5 instead of a fixed `SOURCE_NOT_JSON` code and exit 2. This existed before this change. | A whole-page failure is the correct fail-closed outcome either way, so only the exit code and error code are wrong. Monitoring that treats exit 5 as a code bug would mislabel a hostile or broken upstream response. | Add `RecursionError` to the caught exceptions in `_decode` and map it to `SOURCE_NOT_JSON`. Add a test with a deeply nested body. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-TOOL-001 | `docs/security-reviews/2026-11-29-feat-source-client-2.md:53` | false positive | Prose in the previous review report's checklist notes that names unsafe APIs as absent. Not code. |
| SEC-TOOL-001 | `docs/security-reviews/2026-11-29-feat-source-client.md:46` | false positive | Same: prose in the first review report's checklist notes. Not code. |
| SEC-PRIV-002 | `pyproject.toml:0` | false positive (reviewed) | Adds compatibility ranges for `requests` and `pydantic` only. No scripts, build hooks or index URLs changed. Unchanged since the previous review. |
| SEC-PRIV-003 | `pyproject.toml:11` | false positive | The removed lines are a comment and the empty `dependencies` list. No control is removed. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive (reviewed) | Every runtime dependency, transitive ones included, is pinned to an exact version with sha256 hashes, compiled from `requirements.in`. Unchanged since the previous review. Versions and hashes were not checked against PyPI [VERIFY]. |
| SEC-PRIV-003 | `requirements.txt:1` | false positive | The removed lines are header comments, replaced by the uv compile header. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats, secret-named literals or secret-bearing files. The new commit adds only code, tests, ADR text and CHANGELOG text. Lockfile hashes are package digests. |
| 2. Least privilege | yes | No CI, hook, agent-settings or dependency changes in the new commits. The client is still anonymous, GET-only and ignores the environment (`trust_env = False`). The ADR now relies on an external scheduler run-time limit (see previous F2 residual). |
| 3. Logging leaks | yes | No new log lines. The new tests check that the summary holds no title, summary, phase, study type or invalid `apiVersion` text. The CLI guard still prints only the exception type name, which also holds for F1 and F2. |
| 4. Prompt injection | yes | No reviewer- or agent-directed text in the diff. The new marker strings in tests are synthetic negative-test fixtures and address no one. Summary fields are still counts, fixed codes, enums, pattern-validated values and hash prefixes. No LLM calls. |
| 5. Unsafe tool and LLM use | yes | No `shell=True`, eval, pickle or yaml. Retries are GET-only and bounded. The smaller chunk size does not change the size-cap logic (the running total is checked before the deadline on every chunk). See F1 (quarantine hash can raise on a lone surrogate) and F2 (`RecursionError` not mapped). |

## Immediate actions
None.

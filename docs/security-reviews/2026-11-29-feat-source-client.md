---
schema: secrev-report/1
branch: feat/source-client
base: origin/main
head: e6828841ee11a8915659f16722141eb34c4b4784
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `feat/source-client` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `e682884`, 12 files changed (+1625 / -17)
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture); `api-client-standards` skill (user-level, `SKILL.md` quick reference); `.gitignore` and `.github/workflows/ci.yml` at HEAD for context
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 2 / medium 2 / low 0

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-INJ-005 | Medium | `src/trialwatch/cli.py:112` (also `src/trialwatch/cli.py:95`, `src/trialwatch/models.py:83`) | The `fetch` JSON summary echoes source-supplied strings that are not constrained to an enum or pattern: `phases` items are typed as free `str`, and `api_version` from `/version` is any string. The docstring, CHANGELOG and the "no study text" test claim the summary holds only counts, IDs, enums and hashes, but these two fields are untrusted text. | The summary is read by agents during development (the CHANGELOG records a live run). A crafted or changed source value reaches agent context, breaking the CLAUDE.md rule that tools echo only paths and fixed codes. Needs a hostile or compromised upstream, hence Medium. | Validate `phases` against the API's Phase enum (unknown value -> record fails or maps to a fixed `unrecognised` token, as `study_type_display` does) and validate `api_version` with a strict pattern (e.g. digits and dots) or omit it. Extend `test_summary_holds_no_study_text` with markers in `phases` and `apiVersion`. | manual |
| F2 | SEC-TOOL-005 | Low | `src/trialwatch/source/ctgov.py:207` | `Retry-After` parsing uses `str.isdigit()` then `float()`. Headers are latin-1 decoded, and some latin-1 characters (superscript digits) pass `isdigit()` but make `float()` raise `ValueError`, which is not caught inside `get_json`. | A malformed header from the source aborts the run via the CLI last-resort guard (exit 5) instead of falling back to backoff. It fails closed with no leak, so impact is availability only. [VERIFY] not exercised. | Use `value.isascii() and value.isdecimal()` (or wrap the `float()` in the existing `try`) and add a test for a non-ASCII digit header. | manual |
| F3 | SEC-TOOL-005 | Low | `src/trialwatch/source/ctgov.py:141` | The default `requests.Session()` keeps `trust_env=True`, so it reads proxy env vars, `REQUESTS_CA_BUNDLE`/`CURL_CA_BUNDLE`, and `~/.netrc` credentials for the target host. | On an unattended host, ambient environment can silently change the CA trust store, route traffic through a proxy, or attach a Basic auth header to an anonymous read-only client. Needs a specific host misconfiguration. | Set `session.trust_env = False` for the default session (document if a proxy must be supported), and add a test that asserts it. | manual |
| F4 | SEC-TOOL-005 | Low | `src/trialwatch/source/ctgov.py:222` | The whole response body is read with no size limit, and the `(5, 30)` read timeout is per socket read, not a total deadline. | A slow-drip or oversized response from the source can hold the run far past the expected time or use large memory. Hardening only, since the host is allowlisted and redirects are refused. | Stream the response with a byte cap (e.g. a few MB per page) and add an overall per-request deadline; fail closed with a fixed code such as `SOURCE_RESPONSE_TOO_LARGE`. | manual |
| F5 | SEC-TOOL-004 | Low | `src/trialwatch/cli.py:91` | `trialwatch fetch` writes dead-letter files without `--apply`. CLAUDE.md says "Default to dry-run. Nothing writes without --apply." The write is local, metadata-only and the folder is gitignored, so this is a policy interpretation question rather than an external write. | If the rule is read literally, the command breaches it; the URS/ADR reference for exempting local diagnostics is not stated in the diff. Lowered to Low because no external system or apply-run state is touched (AUD-04 intent preserved). | Record the exemption (local quarantine is allowed in read-only modes) in ADR-0001 D8 or the URS, cite it in the `cli.py` docstring, or gate the dead-letter write behind an explicit flag. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-PRIV-002 | `pyproject.toml:0` | false positive (reviewed) | Adds compatibility ranges for `requests` and `pydantic` only; exact versions are hash-pinned in `requirements.txt`. No scripts, build hooks or index URLs changed. |
| SEC-PRIV-003 | `pyproject.toml:11` | false positive | Removed lines are a comment and the empty `dependencies` list; no control removed. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive (reviewed) | Every runtime dependency, including transitive ones (annotated-types, certifi, charset-normalizer, idna, pydantic-core, typing-extensions, typing-inspection, urllib3), is pinned to an exact version with sha256 hashes. CI installs with `--require-hashes` and runs pip-audit. Package versions and hashes were not checked against PyPI [VERIFY]. |
| SEC-PRIV-003 | `requirements.txt:1` | false positive | Removed lines are header comments, including an install hint for `--require-hashes`; hash enforcement remains in CI (`.github/workflows/ci.yml`, test job). |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats, secret-named literals or secret-bearing files. The 64-hex value in `tests/test_models_quarantine.py:34` is a SHA-256 fingerprint of synthetic data, not a credential. `dead-letter/`, `state/`, `audit/` and `.env*` remain gitignored. |
| 2. Least privilege | yes | Client is anonymous and GET-only; no credentials added. No CI, hook or agent-settings changes. Dependencies hash-pinned (see dispositions). |
| 3. Logging leaks | yes | Retry log lines carry the fixed path, attempt counts, exception type name or HTTP status only; no query string, body or headers (`ctgov.py:184`). `SourceError` messages are fixed codes plus status. urllib3 is set to WARNING; requests' default adapter does no internal retries, so no URL-bearing retry warnings. Quarantine and duplicate log lines use only pattern-validated NCT IDs. CLI last-resort guard prints the exception type name only. Free-text `brief_summary`/`eligibility` excluded from repr; `title`, `sponsor`, `conditions` remain in repr but are not logged anywhere in this diff. |
| 4. Prompt injection | yes | No reviewer- or agent-directed text found in the diff. Dead-letter entries hold only fixed codes, fixed field paths, pydantic error type names, a hash and positions; malformed NCT IDs stored as null. Stdout summary is clean except F1. No LLM calls in this diff. |
| 5. Unsafe tool and LLM use | yes | No `shell=True`, eval, pickle or yaml. Retry policy: GET only; bounded to 3 attempts; retries only connect/read timeouts, connection errors, chunked-body errors and 429/502/503/504; 500, other 4xx, TLS errors and redirects are not retried; backoff jittered and capped at 60 s; `Retry-After` capped at 60 s (robustness gap F2). Pagination fails closed on missing `studies`/`totalCount`, bad or repeated token, page cap and count mismatch; mid-run refresh detected. https-only and host allowlist enforced at construction, redirects disabled, TLS verification left on. Hardening F3, F4; policy note F5. Minor: `version()` uses `re.match` with `$`, which admits a trailing newline in `dataTimestamp` (`ctgov.py:234`); prefer `fullmatch`. |

## Immediate actions
None.

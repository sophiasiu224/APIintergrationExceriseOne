---
schema: secrev-report/1
branch: feat/github-sink
base: origin/main
head: 82fbb79ec82b02b0428c2a4d5401d9665aa0dc1d
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `feat/github-sink` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `82fbb79`, 20 files changed
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules), `docs/policy/validation-policy.md` (POL-VAL-001 §7–§9). The `api-client-standards` skill was not found in the repository, so its REL/SEC/AUD IDs cited in the diff were not checked against a source text.
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 4 / medium 2 / low 0

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-TOOL-003 | Medium | `src/trialwatch/commands.py:209` | The duplicate-create check (the index) only lists issues that carry the `trialwatch` label. That label is mutable: a person can remove it, and `issue_labels` keeps other labels a person sets. An issue that has lost the label is invisible to the index and to `_find_created` (`src/trialwatch/sync/executor.py:244`), so its NCT is planned as `create`. | A second issue for the same study (RSK-01, URS-04), in a system treated as GxP-relevant. The title fallback and DUPLICATE_MARKER guard never see the unlabelled issue. | Build the index from all issues (`state=all`, no label filter, PRs excluded) and identify TrialWatch issues by marker or `[NCT…]` title. Alternatively, also query issues without the label and block any NCT found there with a fixed reason code. Add a test where the label is removed from a tracked issue. | manual |
| F2 | SEC-TOOL-003 | Medium | `src/trialwatch/sync/executor.py:239` | An ambiguous create is reconciled by one list read immediately after the write. Whether that list reflects a just-created issue is still marked [VERIFY] at `docs/issue-format.md:127`. A lagging list returns "not found", the attempt is recorded `unknown`, and the next run creates again if the issue is still not listed. No record of the outstanding `req` is kept to block the NCT until confirmed. | POL-VAL-001 §9.3: a [VERIFY] on an idempotency-critical requirement is a mandatory QA escalation. A lag can turn one ambiguous write into a duplicate issue. | Close the [VERIFY] with a live or documented check. Retry the read-back a few times with a short delay (GETs are safe to retry), and/or `GET /issues/{n}` style confirmation. Persist the uncertain `req` and NCT in `state/` and block that NCT on the next run until a read finds it or a person clears it. | manual |
| F3 | SEC-PRIV-002 | Medium | `src/trialwatch/config.py:72` | `load_env_file` sets any variable name it finds, not an allow-list. That includes `TRIALWATCH_CODE_VERSION`, which `code_version()` (`src/trialwatch/config.py:80`) trusts as clean without checking git. It also includes `GIT_*` variables that are inherited by the `git` subprocess the same function starts. | A settings file can bypass the "apply refused on a dirty or unknown code version" control (RSK-14, POL-VAL-001 §7.1, §9.7). `GIT_*` config variables can change what the git subprocess does, including running configured commands. This needs control of the env file, so it is Medium. | Allow-list the names the loader may set (`GITHUB_TOKEN`, `SANDBOX_REPO`, `TRIALWATCH_ACTOR`) and refuse others with a fixed code that names only the variable. Never accept `TRIALWATCH_CODE_VERSION` from the file. Run git with a minimal, scrubbed environment. Add tests for both. | manual |
| F4 | SEC-PRIV-004 | Medium | `docs/issue-format.md:113` | The live credential is a personal fine-grained token that acts as a named individual. The same credential writes the audit-anchor comments that record the chain head, so it can also edit or delete them. No expiry, rotation plan or named owning role is recorded in this diff. Default severity High is lowered to Medium because the token is limited to a private sandbox, it is not committed, and the limitation is documented as an [ASSUMPTION]. | Authorship attribution in GitHub is to a person rather than the service account (Part 11 / Annex 11 attribution). The chain-head record is not independent of the credential whose writes it attests (POL-VAL-001 §8.2). | Before any regulated use, move to a GitHub App or dedicated bot account. Record token expiry, owner role and a rotation plan in the runbook. Mirror the chain head to a store the sync credential cannot modify. | manual |
| F5 | SEC-LOG-003 | Low | `docs/issue-format.md:113` | The doc names the token owner's personal GitHub account. | Personal identifier in a committed document that may be shared as validation evidence. | Replace it with a role, such as "the token owner's personal account". | manual |
| F6 | SEC-TOOL-004 | Low | `src/trialwatch/sync/setup.py:123` | The anchor issue is locked only in the run that creates it. If the create is ambiguous, or the lock write fails, later `setup` runs find the anchor through `find_anchor` and never lock it. `sync --apply` does not check the lock state. | The anchor can stay unlocked without anyone noticing, which weakens its tamper resistance. | On every `setup` run, read the anchor and lock it if it is not locked. Have `sync` report a fixed code such as `ANCHOR_UNLOCKED`. | manual |
| F7 | SEC-TOOL-004 | Low | `src/trialwatch/sink/github.py:312` | An `SSLError` on a write is classed DEFERRED ("clearly not processed"). urllib3 can raise SSL errors after the request has been sent, for example while the response is being read. The same applies to the DEFERRED class for a 503 with `Retry-After`, which is an assumption not marked as one. | Read-back reconciliation is skipped and the audit outcome can misstate a write that may have happened. Impact is limited, because nothing is resent in the run and the next run's index decides. | Class SSL errors on writes as AMBIGUOUS, unless they can be shown to come from the handshake. Mark the 503 rule [ASSUMPTION] or [VERIFY] in `docs/issue-format.md`. | manual |
| F8 | SEC-TOOL-005 | Low | `src/trialwatch/sink/render.py:39` | NCT validation uses `\d`, which matches non-ASCII Unicode digits in Python `re`. The same applies to the source pattern in `src/trialwatch/models.py`, the title fallback in `src/trialwatch/sync/index.py`, the report pattern and the audit `nct_id` pattern. A non-ASCII NCT would pass into the marker, the title, the source URL and the index. | Hardening. An odd NCT could create an issue that the ASCII form of the same NCT does not match. | Use `[0-9]` or `re.ASCII` in every NCT, date and count pattern. | manual |
| F9 | SEC-TOOL-004 | Low | `src/trialwatch/sync/executor.py:268` | The "change comment already posted" check matches on the new fingerprint only, not on `prev_fp` plus fingerprint. If a study returns to an earlier fingerprint, the change comment is skipped as `skipped-existing`. For example, two changes on the same last-update date. | A status change could get no audit comment (URS-06). This is a rare edge case. | Match on both `prev_fp` and `fp`, or match on the `req` of the planned change, and add a test. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-PRIV-002 | `.gitignore:0` | false positive | Every line reviewed. The change only adds an exclusion for the runtime reports folder. Nothing is removed. |
| SEC-PRIV-002 | `.pre-commit-config.yaml:0` | false positive | Every line reviewed. The file guard pattern is a strict superset of the old one and now also covers reports and dead-letter. |
| SEC-PRIV-003 | `.pre-commit-config.yaml:56` | false positive | The removed hook name is replaced by an equivalent name. The guard still exists. |
| SEC-PRIV-003 | `.pre-commit-config.yaml:58` | false positive | The removed message and pattern lines are replaced by broader ones. No path is dropped from the guard. |
| SEC-PRIV-001 | `src/trialwatch/sink/github.py:76` | false positive | An exception docstring mentions token scope and repo. It is not a permission grant. |
| SEC-SECRET-002 | `tests/test_sync_e2e.py:32` | false positive | A test-token constant that is clearly fake and labelled as such. It has no known credential format and is used only with the in-memory fake GitHub. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential literals. The token goes only into the session `Authorization` header and is redacted from `Settings` repr. Exceptions are re-raised with fixed codes (`from None`). Logs hold method, path label, status and exception type names. Summary, audit and report hold no token, and the test covers this. `.env`, `state/`, `audit/`, `reports/` and `dead-letter/` stay ignored and guarded. |
| 2. Least privilege | yes | No CI or agent-config changes. Ignore and pre-commit changes only broaden protection. Credential scope and attribution are covered in F4. The env-file loader is covered in F3. |
| 3. Logging leaks | yes | Audit fields are allow-listed with per-field patterns, and payloads are stored as SHA-256 only. Reports hold fixed codes, NCT IDs and issue numbers. The CLI last-resort guard prints only a type name. The personal identifier in docs is F5. |
| 4. Prompt injection | yes | No LLM path; `--ai` is refused. Study text is neutralised before it reaches GitHub: controls and bidi stripped, HTML escaped, Markdown escaped in cells, mentions, `#refs`, URLs and `www.` broken, caps applied. Free text is never written. The marker is first-line only with a strict per-kind grammar, and source text cannot reach line 1. No reviewer-directed text found in the diff. |
| 5. Unsafe tool and LLM use | yes | No `shell=True`, eval or pickle. git runs with a fixed argv and a cwd-planted-binary check. The write gate is enforced in both the client and the executor, and dry-run is the default. Writes are sent once, with no retry loop. Reads have timeouts and bounded retries. Only https to api.github.com, no redirects, `trust_env` off, the API version is pinned, and pagination stays on the repo path. Idempotency gaps are F1 and F2. Classification and anchor hardening are F6, F7 and F9. |

## Immediate actions
None.

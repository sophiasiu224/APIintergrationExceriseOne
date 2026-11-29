---
schema: secrev-report/1
branch: feat/audit-verifier
base: origin/main
head: 2227fd54a6c4b2e22ce1d8cef71681e52a417a7b
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `feat/audit-verifier` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `2227fd5`, 12 files changed
- Uncommitted changes at review time: yes, not reviewed (untracked `evidence/` directory)
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture, conventions)
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 2 / medium 0 / low 0

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-TOOL-004 (audit-record integrity) | Medium | `src/trialwatch/audittrail/verify.py:209` | The anchor check only covers runs that have an anchor point. Entries after the last anchor point are not anchored and the summary doesn't report them: the last anchor's outcome, its end entry, and every later dry-run, setup or aborted apply run. An apply run that made GitHub writes and then aborted before `post_anchor`, or whose anchor write was deferred or rejected, raises no issue. In that case `anchors_verified` stays true and `anchors_checked` can be 0. | The hash chain has no key, so anyone with write access to `audit/` can cut off or rewrite that unanchored tail and recompute the hashes. That includes the record of an aborted apply run's external writes. The summary still reports `chain_verified: true` and `anchors_verified: true`. No test covers cutting whole runs off the end. | Add an enumerated issue code (for example `RUN_NOT_ANCHORED`) for each apply run that has no matching verified anchor. Add a count of entries after the last verified anchor point to the schema. Try a best-effort anchor on the abort paths in `commands.py` too. Add tests for cutting off the end and for an aborted apply run with no anchor. Update the schema, the checker and the tests together (CLAUDE.md contract rule). | manual |
| F2 | SEC-PRIV-004 | Medium | `src/trialwatch/audittrail/verify.py:96` | Anchors are accepted on the marker format alone. The comment author, the creation time and whether the comment was edited are never checked (`commands.py` `_verify` passes only the comment bodies). The Issues-write token that posts anchors sits on the same host as `audit/`, and it can also post or edit anchor comments on the locked issue. | If that host is compromised, the attacker can rewrite the trail and edit the matching anchor comments to fit. The anchor is then not independent of the runtime, and the verifier reports `anchors_verified: true`. ADR-0001 D7 relies on this independence. | Read `user.login`, `created_at` and `updated_at` for each comment. Accept anchors only from the expected bot account, and treat any edited anchor as `ANCHOR_MISMATCH`. Record this residual risk in the RSK-04 entry of the risk assessment. If stronger independence is needed, consider a keyed MAC or a second anchor store. | manual |
| F3 | SEC-TOOL-004 (stale evidence) | Medium | `src/trialwatch/audittrail/verify.py:135` | Two failure paths stop the run with no new summary: (a) a JSON integer longer than Python's integer-digit limit raises a plain `ValueError`, and the parse guard at line 135 doesn't catch it; (b) an oversized log raises `OSError` at line 120, and the `sync --apply` call site at `src/trialwatch/commands.py:340` doesn't catch that. Both crash with `INTERNAL_ERROR`, and the earlier `evidence/audit-summary.json` stays in place. | A crafted trail line can break verification. A stale summary from an earlier clean run still passes `check_audit_summary.py` and could reach the validation pack as current evidence (POL-VAL-001 §8.3–8.5). | Catch `ValueError` at line 135 as `LINE_INVALID`. Before verifying, remove or replace the summary, and on any failure write a failing summary with a fixed code (for example `VERIFY_FAILED`). Have the validation pack check that `generated_at` and `chain_head_sha256` match the run it is reviewing. Add tests for an oversized log and an over-long integer. | manual |
| F4 | SEC-TOOL-005 (nearest code: resource limits) | Low | `src/trialwatch/audittrail/verify.py:122` | The whole log, up to 200 MB, is read into memory, split, and every parsed entry is kept. | Memory use can spike during unattended runs, the automatic verify after `sync --apply` included, and can end in the stale-evidence path in F3. | Stream the file line by line with a per-line size cap, and keep only the per-run state the checks need. | manual |
| F5 | SEC-TOOL-004 (audit-record integrity) | Low | `src/trialwatch/audittrail/verify.py:175` | Intents are paired with outcomes by `attempt_id` across all runs, not within one run, although the docstring says "in the same run". Extra start or end entries in a run, entries after a run's end, and a reused `run_id` later in the log are not flagged. | A trail that is malformed or rewritten in these ways passes the pairing and run checks. | Key pairing on `(run_id, attempt_id)`. Flag a second start or end entry, entries after the end, and a `run_id` that comes back after other runs, each with a new enumerated code (schema, checker and tests updated together). | manual |
| F6 | SEC-INJ-001 | Low | `tests/test_verify.py:129` | A literal injection-style test vector. The repo's convention (CHANGELOG, earlier security review F6) builds such vectors from fragments. Lowered from High because this is a deliberate test vector, it isn't aimed at a reviewer, and the test asserts it is never echoed. | Agents or reviewers who read the test file see the planted text directly. | Build the vector from fragments, as `test_check_audit_summary.py` does. | pre-scan |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-SECRET-002 | `tests/test_verify.py:32` | false positive | A placeholder that is plainly fake, used only with an in-memory fake GitHub session. It matches no real credential format. |
| SEC-INJ-001 | `tests/test_verify.py:129` | merged into F6 | A deliberate test vector for the no-echo property. Only its style is a hygiene issue. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credentials or secret-bearing files added. The only test token placeholder is fake. `evidence/` is untracked and wasn't reviewed. Its contents are IDs, hashes and counts by design. |
| 2. Least privilege | yes | `trialwatch verify` builds its GitHub client with `apply=False`, so the write gate refuses every write. The automatic verify in `sync --apply` calls only GET methods (`list_issues`, `list_comments`) on the apply client. A test checks that verify makes no writes. Shared token and anchor independence: F2. The schema, checker and CLAUDE.md contract changes were reviewed line by line: v1 is rejected, the issue codes are enumerated, and `anchors_verified` null is allowed. The checker checks shape only, so the validation pack must treat null as not verified. |
| 3. Logging leaks | yes | Stdout carries the summary and fixed codes only. The repo and code version come from settings (unchanged behaviour). Nothing from the trail or comments is logged. |
| 4. Prompt injection | yes | Every value in the summary is validated against a pattern or enum before it is emitted: run IDs, timestamps, hashes, SHAs, NCT IDs, the `run_outcome` enum, and issue codes with line numbers. Anchor comment values go through the strict `parse_marker` allow-list and are used only for comparison, never copied out. The checker's new branches print only JSON paths and fixed reason codes, and a test asserts an injected code is not echoed. Test-vector style: F6. |
| 5. Unsafe tool and LLM use | yes | No shell, eval or pickle. The trail is opened read-only. The summary is written atomically through a temp file and `os.replace` under the run lock, and the automatic verify in `sync` also runs inside the lock. Comment pagination is capped at 50 pages and 10 MB per response, and it fails closed (`ANCHORS_UNREADABLE` sets `anchors_verified` false). Tampering detection: F1, F2, F5. Failure handling and resources: F3, F4. CLAUDE.md rules: the change has tests, URS, RSK and POL references and changelog lines, and the GitHub API shapes it uses already exist in the client. Writing the local evidence file in verify's default mode isn't an external write, so the dry-run rule isn't breached. |

## Immediate actions
None.

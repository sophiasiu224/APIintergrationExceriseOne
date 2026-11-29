---
schema: secrev-report/1
branch: chore/skeleton-and-ci
base: origin/main
head: 7d16626b0fe1e9a2198b7678c347607bedff0d33
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `chore/skeleton-and-ci` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `7d16626`, 65 files changed (+5147). This is the third review. It follows `7d16626` ("fix: address security re-review findings F2, F3, F5, F6, F7"), which changed 13 files on top of the previous head `7ce4b2e` (report `docs/security-reviews/2026-11-29-chore-skeleton-and-ci-2.md`). The full diff was re-checked, and the fix commit was read line by line. The lock `requirements-dev.txt` was read in full. The PR targets `main`.
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture), `docs/policy/validation-policy.md` (POL-VAL-001 §7, §8, §11)
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 22 / medium 0 / low 0
- Carried over, still open for a human: `.env.example` was not read by this reviewer, because the project's `.env` guard blocks it. A human must confirm in the PR diff that every value is empty or a placeholder. Not verifiable offline: whether the action SHAs in `ci.yml`, the gitleaks checksum and the pre-commit `rev` SHAs match the tags named in their comments, and whether the new `requirements-dev.txt` hashes match PyPI [VERIFY against upstream once]. Also not verifiable offline: whether Claude Code honours the `hooks:` block in subagent frontmatter (`.claude/agents/test-writer.md:5`) [VERIFY with one live refused call].

## Previous findings (report at `7ce4b2e`)
| Prev ID | Status | Evidence |
|---|---|---|
| F1 (test-writer runs code through a test file it writes) | Open, deferred | The user deferred it until test-case work starts. `.claude/hooks/guard_test_writer.py` and `.claude/agents/test-writer.md` are unchanged since `7ce4b2e`. `CHANGELOG.md` records it as open. It is still Medium, and the test-writer agent must not be used until it is fixed. |
| F2 (gate report ordering) | Resolved | `.claude/hooks/pr_gate.py:105-123` no longer sorts by name. Every report whose head matches the current code is collected, and any verdict other than ready blocks. Tests at `.claude/hooks/test_pr_gate.py:144-175` cover unsuffixed vs `-2`, `-9` vs `-10` and the reverse, a blocked report on older code, and several ready reports. Side effect, which fails safe: a blocked report keeps blocking until the code changes or a human removes it. |
| F3 (notebook_path, non-object events) | Resolved | `.claude/hooks/block_audit_access.py:37-46` and `.claude/hooks/block_env_access.py:34-42` check `notebook_path` and exit 2 when the event or `tool_input` is not an object. `.claude/hooks/pr_gate.py:132-135` does the same. Tests are at `test_block_audit_access.py:73-82`, `test_block_env_access.py:75-84` and `test_pr_gate.py:194-202`. Residual, unchanged and accepted in the code comments: input that is not valid JSON still exits 0 in all three hooks, and the deny rules in settings still apply. |
| F4 (black-box read-rule bypasses) | Open, deferred | The user deferred it with F1. The guard is unchanged. Still Low. |
| F5 (unhashed dev tools in pip-audit) | Resolved | `requirements-dev.txt` is uv-generated from the new `requirements-dev.in`. Every entry has hashes, and there are no index, find-links or VCS overrides. `.github/workflows/ci.yml:76-77` and `scripts/run_pip_audit.py:13-20` audit all three files in one call, so pip-audit resolves only hashed requirements. Residual in new F2 (local editable install). |
| F6 (unmarked injection vector) | Resolved | `.claude/hooks/test_pr_gate.py:185-187` marks the constant as a deliberate test vector and builds it from fragments. The pre-scan no longer flags this file for SEC-INJ-001. |
| F7 (bare-name executable lookup) | Resolved for `git`, partly for pip-audit | `.claude/hooks/pr_gate.py:56-63` resolves git with `shutil.which`, requires an absolute path, and refuses one in the working directory. A relative current-directory result on Windows is refused, so the check fails closed. Tests at `test_pr_gate.py:204-216`. `scripts/run_pip_audit.py:17` now uses the running interpreter with `-m`, so no PATH lookup is needed. That change adds a module-path variant of the same problem: new F1. |

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-PRIV-002 | Low | `scripts/run_pip_audit.py:17` | The child interpreter is started with `-m` but without `-I`. The parent's `-I` (from the pre-commit entry and `ci.yml:77`) is not passed on. With `-m`, Python puts the current directory (the repo root) first on `sys.path`, so a `pip_audit` module or package in the repo root would be imported in place of the installed tool. The docstring at `:4-5` says the tool is never looked up in the current directory, which is not accurate for modules. | A planted module would run on every pre-push and in the CI deps job (read-only token, no secrets). It has to be committed or dropped into the checkout, where a diff makes it visible. This is the same class of risk as the previous F7, moved from PATH to `sys.path`. | Add `-I` to the child argv, before `-m`. Add a unit test that asserts the argv, as the CLAUDE.md rule "every behaviour change: a test" requires. The script has no test at present. | manual |
| F2 | SEC-TOOL-006 | Low | `CLAUDE.md:30` | The local set-up step runs the editable install with `--no-deps` but with build isolation still on. setuptools is not in `requirements-dev.txt`, so pip downloads the build backend named in `pyproject.toml` without a hash check. CI avoids this with `--no-build-isolation` after the hashed CI lock (`ci.yml:52-55`). | A developer's first install fetches one unhashed (version-pinned) package that runs at build time. It is a narrow gap in the F5 hash-pinning story. | Add setuptools to `requirements-dev.in` and recompile, then document `--no-build-isolation` for the editable install, matching CI. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-PRIV-002 | `.claude/hooks/block_audit_access.py:0` | false positive | Previous F3 fix. It adds a field and fails closed on non-object input. No guardrail removed, no input echoed. |
| SEC-PRIV-002 | `.claude/hooks/block_env_access.py:0` | false positive | Same change as the audit hook. Fixed reason codes only. |
| SEC-PRIV-002 | `.claude/hooks/guard_test_writer.py:0` | open (deferred previous F1, F4) | Unchanged since `7ce4b2e`. Tracked as deferred, not a new finding. |
| SEC-PRIV-002 | `.claude/hooks/pr_gate.py:0` | false positive | Previous F2, F3, F7 fixes reviewed line by line. Fixed argv, no shell, validated SHA, fixed reason codes, fails closed on git errors. |
| SEC-PRIV-002 | `.claude/hooks/test_block_audit_access.py:0` | false positive | Tests only. Notebook and non-object cases. |
| SEC-PRIV-002 | `.claude/hooks/test_block_env_access.py:0` | false positive | Tests only. Path strings, no values. |
| SEC-PRIV-002 | `.claude/hooks/test_guard_test_writer.py:0` | false positive | Unchanged. Tests only. |
| SEC-PRIV-002 | `.claude/hooks/test_pr_gate.py:0` | false positive | Tests only. Temporary repos, mocked lookups. The injection vector is now marked and fragmented. |
| SEC-PRIV-002 | `.claude/settings.json:0` | false positive | Unchanged since the previous review. Deny rules and hook registrations only, no broad grants. |
| SEC-TOOL-002 | `.claude/skills/validation-pack/references/pack-template.md:46` | false positive | Unchanged template prose with no execution sink. |
| SEC-PRIV-002 | `.github/CODEOWNERS:0` | false positive | Unchanged. Public owner handle, required by CODEOWNERS. |
| SEC-PRIV-002 | `.github/workflows/ci.yml:0` | merged into F1 | The two audit steps are replaced by one repo-script call. Permissions are still `contents: read`, credentials are not persisted, actions are SHA-pinned, and there is no untrusted `${{ }}` in `run:`. |
| SEC-PRIV-002 | `.pre-commit-config.yaml:0` | merged into F1 | Unchanged. The pre-push hook calls the script in F1. |
| SEC-INJ-001 | `docs/URS.md:193` | false positive | Unchanged. An acceptance criterion that names test input, not an instruction. |
| SEC-PRIV-001 | `docs/adr/0001-tech-choices.md:181` | false positive | Unchanged prose about token scope. It grants nothing. |
| SEC-TOOL-002 | `docs/policy/validation-policy.md:80` | false positive | Unchanged policy prose with no sink. |
| SEC-PRIV-001 | `docs/risk-assessment.md:101` | false positive | Unchanged. It describes the least-privilege control. |
| SEC-TOOL-001 | `docs/security-reviews/2026-11-29-chore-skeleton-and-ci.md:61` | false positive | A prior report's prose saying the construct is absent. Not code. |
| SEC-PRIV-002 | `pyproject.toml:0` | merged into F2 | Unchanged. The build backend is pinned by version, and the local install path fetches it without a hash. |
| SEC-PRIV-002 | `requirements-ci.txt:0` | false positive | Unchanged hashed lock with no overrides. |
| SEC-PRIV-002 | `requirements-dev.txt:0` | false positive | Now a uv-generated hashed lock (previous F5 fix). Read in full. No index, find-links or VCS lines. Top-level pins match `requirements-dev.in`. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive | Comments only. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats or secret-named literals in the fix commit. The new 64-hex strings are package hashes. `.gitignore` is unchanged. `.env.example` is still unread, see Scope. |
| 2. Least privilege | yes | No allow rules or broad grants added. CI permissions are unchanged. Hooks now fail closed on non-object events. Executable resolution is hardened for git, with the residual in F1. No Dockerfile yet. |
| 3. Logging leaks | yes | All hooks print fixed reason codes only. The tests confirm the gate does not echo report content. `run_pip_audit.py` prints nothing of its own. |
| 4. Prompt injection | yes | The test vector is marked and fragmented (previous F6). The test-writer residuals (previous F1, F4) are deferred. No LLM code yet. |
| 5. Unsafe tool and LLM use | yes | Subprocess calls use list argv, no shell and fixed arguments. Dev tools are now hash-locked. The module-path residual is F1 and the unhashed build backend locally is F2. |

## Immediate actions
None.

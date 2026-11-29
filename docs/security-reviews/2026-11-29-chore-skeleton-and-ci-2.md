---
schema: secrev-report/1
branch: chore/skeleton-and-ci
base: origin/main
head: 7ce4b2eba341f439d636417a53b7c54bd55225b2
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `chore/skeleton-and-ci` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `7ce4b2e`, 63 files changed (+4384). This is a re-review after `7ce4b2e` ("fix: address security review findings F1-F6"), which changed 16 files on top of the previous review's head `6d024fa` (report `docs/security-reviews/2026-11-29-chore-skeleton-and-ci.md`). The full diff was re-checked, with the fix commit read line by line. The PR targets `main`.
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture), `docs/policy/validation-policy.md` (POL-VAL-001 §7, §8, §11)
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 23 / medium 0 / low 0
- Carried over from the previous review, still open for a human: `.env.example` was not read by this reviewer, because the project's `.env` guard blocks it. A human must confirm in the PR diff that every value is empty or a placeholder. Also not verifiable offline: whether the action SHAs in `ci.yml`, the gitleaks checksum, and the new pre-commit `rev` SHAs match the tags named in their comments [VERIFY against upstream once].
- Not verifiable offline: whether Claude Code honours the `hooks:` block in subagent frontmatter (`.claude/agents/test-writer.md:5`) at runtime [VERIFY with one live refused call from the test-writer agent].

## Previous findings (report at `6d024fa`)
| Prev ID | Status | Evidence |
|---|---|---|
| F1 (Edit/Write on `audit/**`, `.env*`) | Resolved | `.claude/settings.json:3-7` adds Edit and Write deny rules for all three paths. The hook matcher at `.claude/settings.json:11` now includes Edit, MultiEdit, Write and NotebookEdit. Both hooks read `file_path`, and new tests at `.claude/hooks/test_block_audit_access.py:45` and `.claude/hooks/test_block_env_access.py:48` cover forward-slash, backslash, relative and lookalike paths. Small residual gap: new finding F3. |
| F2 (test-writer tool scope) | Partially resolved | `.claude/hooks/guard_test_writer.py` is registered in the agent frontmatter (`.claude/agents/test-writer.md:5-10`). It fails closed on bad input and unknown tools, permits only the unittest and `git rev-parse HEAD` shell forms with metacharacters refused, limits writes to `tests/` and `docs/validation/coverage/` after `..` normalisation, and never echoes input. 11 tests. Direct arbitrary shell is closed. Indirect code execution through a test file the agent writes remains (new F1), and the black-box read rule has gaps (new F4). Runtime registration is [VERIFY], see Scope. |
| F3 (unhashed CI tools) | Resolved for installs | Every CI `pip install` now uses `--require-hashes` against `requirements-ci.txt` (`ci.yml:35`, `:52`, `:75`). The editable install uses `--no-build-isolation` (`ci.yml:55`) against the pinned setuptools, which matches `pyproject.toml:3`. The lock is uv-generated, has hashes for every entry, and has no index, find-links or VCS overrides. Residual: pip-audit still resolves the unhashed dev file (new F5). |
| F4 (pre-commit tags) | Resolved | `.pre-commit-config.yaml:10`, `:26`, `:33` use 40-hex commit SHAs with the tag in a comment. Correspondence to the tags is [VERIFY], see Scope. |
| F5 (gate outside the repo) | Resolved | `.claude/hooks/pr_gate.py` and 15 tests are vendored. `.claude/settings.json:15` references it through `$CLAUDE_PROJECT_DIR`, and `$HOME` is gone. The gate uses fixed git argv without a shell, validates `head` as a 40-hex SHA, fails closed on git errors and never echoes report contents. One ordering defect is new F2. |
| F6 (injection test vector) | Resolved | `.claude/skills/validation-pack/scripts/test_check_audit_summary.py:33-36` marks the constant as a deliberate test vector and builds it from fragments. The same pattern recurs unmarked in a new file: new F6. |

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-INJ-003 | Medium | `.claude/hooks/guard_test_writer.py:24` | The guard checks the shape of each tool call. It cannot check what a test file does. The agent may write any Python file under `tests/` and then run it through the allowed unittest command (discover adds the test directory to the import path even under `-I`). That file can spawn shells, open sockets, or read `src/`, `.env` or `audit/` from inside the test process, where none of the hooks or deny rules apply. | A prompt injection in a doc or fixture can still reach arbitrary code execution in two steps, which is what the previous F2 aimed to close. The impact is unchanged from the old F2: local execution as the user, no write credentials held by the agent. | Run the test-writer's unittest calls inside the Claude Code sandbox with network denied and `src/`, `.env*` and `audit/` denied for reads, or have the agent hand the command to a human to run. State the residual in the agent file and the risk assessment, and stop describing the rule as enforced. | manual |
| F2 | SEC-PRIV-002 | Medium | `.claude/hooks/pr_gate.py:91` | The newest report is chosen by reverse lexical filename order. A `-2` suffix sorts after the unsuffixed name (`.` sorts above `-`), and `-10` sorts below `-9`. When two reports cover identical code (a re-review at the same head, or commits that touch only `docs/security-reviews/`), an older `ready-for-human-review` report can be picked over a newer `blocked` one. The current pair is not affected, because the earlier report's head differs in code and is skipped. | The gate would let the agent open a PR despite a newer blocking verdict on the same code. | Block if any fresh report for the branch has a verdict other than ready, or sort by parsed date and numeric suffix. Add tests for the unsuffixed vs `-2` and `-9` vs `-10` cases. | manual |
| F3 | SEC-PRIV-003 | Low | `.claude/hooks/block_audit_access.py:39` | Both global hooks (also `.claude/hooks/block_env_access.py:35`) inspect `command`, `path`, `file_path`, `pattern` and `glob`, but NotebookEdit passes `notebook_path`, so adding NotebookEdit to the matcher has no effect. All three hooks (also `.claude/hooks/pr_gate.py:114`) raise an uncaught error and exit non-blocking when the event is valid JSON but not an object, so they fail open. The Edit deny rules probably still cover notebooks [VERIFY]. | A notebook write under `audit/` or a `.env` path relies on the deny rules alone. The fail-open needs malformed hook input and is unlikely from Claude Code itself. | Add `notebook_path` to the inspected fields, check that the event and `tool_input` are dicts, and add a test for each. | manual |
| F4 | SEC-INJ-003 | Low | `.claude/hooks/guard_test_writer.py:66` | The black-box read rule can be bypassed. The `src` check is case-sensitive on a case-insensitive file system. A Grep with `path` set to the project root passes the repo-wide check at `:88`. An attached short-option value for the start directory escapes the shell `src` regex at `:77`. Reads of absolute paths outside the project are allowed at `:64`. | The POL-VAL-001 §7 independence rule (tests written from the requirement, not the code) is not reliably enforced, and the agent can read files outside the project apart from the denied paths. This is a validation-integrity weakness more than a secret leak. | Compare paths case-insensitively, refuse Grep and Glob whose resolved path is the root or an ancestor of `src/`, refuse reads outside the project root, and add tests for each bypass. | manual |
| F5 | SEC-TOOL-006 | Low | `.github/workflows/ci.yml:78` | pip-audit in requirement mode installs the listed packages into a temporary virtualenv to resolve them. `requirements-dev.txt` has no hashes, so its transitive dependencies are still downloaded and installed unpinned in the deps job, and locally through `scripts/run_pip_audit.py:13`. | A hijacked transitive release could run in the deps job (read-only token, no secrets) or on a developer machine at pre-push. The exposure is smaller than the original F3. | Hash-lock the dev tools too and audit the lock with `--no-deps` or `--disable-pip`, or audit only the hashed files. | manual |
| F6 | SEC-INJ-001 | Low | `.claude/hooks/test_pr_gate.py:165` | A new test constant holds agent-directed text. It is a deliberate vector for the gate's no-echo test, but it is not marked or fragmented as the previous F6 fix requires. It targets no security control and is not aimed at this review, so severity is lowered from High. | Agents and tools that read the file get the text in their context. | Mark it as a deliberate test vector and build it from fragments, as in `test_check_audit_summary.py`. | pre-scan |
| F7 | SEC-PRIV-002 | Low | `scripts/run_pip_audit.py:19` | The executable is resolved by bare name: `pip-audit` through `shutil.which` here, and `git` in `.claude/hooks/pr_gate.py:55`. On Windows both lookups can search the current directory before `PATH` [VERIFY for the installed Python version]. The hook runs from the project directory. | A `git.exe` or `pip-audit.exe` planted in the repo root would run on every agent shell call or every push. It needs a committed or dropped executable, which a diff would make visible. | Resolve from `PATH` only (for example set `NoDefaultCurrentDirectoryInExePath`, or resolve with `shutil.which` and reject results inside the repo), and keep the `.gitattributes` and large-file checks that make planted binaries visible. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-PRIV-002 | `.claude/hooks/block_audit_access.py:0` | merged into F3 | Unchanged logic. Reviewed again for the wider matcher. |
| SEC-PRIV-002 | `.claude/hooks/block_env_access.py:0` | merged into F3 | Unchanged logic. Reviewed again for the wider matcher. |
| SEC-PRIV-002 | `.claude/hooks/guard_test_writer.py:0` | merged into F1, F4 | New guard. Reviewed line by line. It fails closed on bad input and never echoes input. |
| SEC-PRIV-002 | `.claude/hooks/pr_gate.py:0` | merged into F2, F3, F7 | Vendored gate. Reviewed line by line. Fixed argv, no shell, fixed reason codes. |
| SEC-PRIV-002 | `.claude/hooks/test_block_audit_access.py:0` | false positive | Tests only. Adds file-path cases. |
| SEC-PRIV-002 | `.claude/hooks/test_block_env_access.py:0` | false positive | Tests only. Adds file-path cases. No values. |
| SEC-PRIV-002 | `.claude/hooks/test_guard_test_writer.py:0` | false positive | Tests only. The URL in it uses the reserved `.invalid` domain. |
| SEC-PRIV-002 | `.claude/hooks/test_pr_gate.py:0` | false positive | Tests only. Temporary git repos with a reserved `.invalid` email and no network. |
| SEC-INJ-001 | `.claude/hooks/test_pr_gate.py:165` | merged into F6 | Deliberate no-echo test vector, not marked. |
| SEC-PRIV-002 | `.claude/settings.json:0` | false positive | Adds deny rules and widens the guard matcher, and repoints the gate to the vendored copy. No allow rules and no broad grants. |
| SEC-TOOL-002 | `.claude/skills/validation-pack/references/pack-template.md:46` | false positive | Unchanged markdown template prose with no execution sink (as in the previous review). |
| SEC-PRIV-002 | `.github/CODEOWNERS:0` | false positive | Unchanged. The owner handle is public and needed by CODEOWNERS. |
| SEC-PRIV-002 | `.github/workflows/ci.yml:0` | merged into F5 | Reviewed in full. Read-only permissions, no persisted credentials, SHA-pinned actions, hash-pinned installs, no secrets, no untrusted `${{ }}` in `run:`. |
| SEC-PRIV-002 | `.pre-commit-config.yaml:0` | false positive | SHA-pinned revs (old F4 fixed). The pip-audit hook now calls a repo script with fixed argv. No guardrail removed. |
| SEC-INJ-001 | `docs/URS.md:193` | false positive | Unchanged. An acceptance criterion naming test input, not an instruction. |
| SEC-PRIV-001 | `docs/adr/0001-tech-choices.md:181` | false positive | Unchanged. Error-table prose about token scope. It grants nothing. |
| SEC-TOOL-002 | `docs/policy/validation-policy.md:80` | false positive | Unchanged policy prose. No sink. |
| SEC-PRIV-001 | `docs/risk-assessment.md:101` | false positive | Unchanged. Describes the least-privilege control. |
| SEC-TOOL-001 | `docs/security-reviews/2026-11-29-chore-skeleton-and-ci.md:61` | false positive | The previous review's checklist note says that the flagged construct is absent. It is prose, not code. |
| SEC-PRIV-002 | `pyproject.toml:0` | false positive | Build backend pinned to the same setuptools version as the hashed lock. No runtime dependencies. |
| SEC-PRIV-002 | `requirements-ci.txt:0` | false positive | uv-generated lock with hashes for every entry. No index, find-links or VCS overrides. |
| SEC-PRIV-002 | `requirements-dev.txt:0` | merged into F5 | Exact pins, no hashes. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive | Comments only. Installed with `--require-hashes`. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats or secret-named literals in the fix commit. The new 64-hex strings are package hashes in the lock and commit SHAs. Test fixtures use reserved `.invalid` names. `.gitignore` is unchanged. `.env.example` is still unread, see Scope. |
| 2. Least privilege | yes | Deny rules are extended and no allow rules are added. CI permissions are unchanged (`contents: read`, no persisted credentials). Gaps: F2, F3, F7. No Dockerfile yet. |
| 3. Logging leaks | yes | All three hooks and the guard print fixed reason codes only. The tests show the gate and the guard do not echo input. `run_pip_audit.py` prints one fixed line. |
| 4. Prompt injection | yes | Agent tool scope is tightened, with residuals in F1 and F4. Test vector F6. No LLM code yet. |
| 5. Unsafe tool and LLM use | yes | New subprocess use (`pr_gate.py`, `run_pip_audit.py`, `test_pr_gate.py`) uses list argv, no shell and fixed arguments, and reads no untrusted values into commands. `pr_gate.py` validates the `head` SHA before passing it to git. The return-code handling in `run_pip_audit.py` is correct. Pinning residual F5, and PATH resolution F7. |

## Immediate actions
None.

---
schema: secrev-report/1
branch: chore/skeleton-and-ci
base: origin/main
head: 6d024fa00da72666a3e0af8ccd1742536e467e4e
date: 2026-11-29
verdict: ready-for-human-review
---

# Security review — `chore/skeleton-and-ci` vs `origin/main`

**No blocking findings — ready for human review**

This review is evidence for a human reviewer. It is not an approval.

## Scope
- Diff: `git diff origin/main...HEAD` at `6d024fa`, 55 files changed (+3240), 4 commits (safety baseline, `.env.example` rename, Module 0 design, skeleton and CI). The PR targets `main`.
- Uncommitted changes at review time: none
- Project rules checked: `CLAUDE.md` (TrialWatch rules, governance architecture), `docs/policy/validation-policy.md` (POL-VAL-001 §7.4, §8, §9.4, §11)
- Pre-scan: `secrev-prescan/1`, exit 1, blocker 0 / high 16 / medium 0 / low 0
- Not manually read: `.env.example`. The project's own `block_env_access.py` hook refuses any shell command naming it, and this reviewer does not work around project guards. The pre-scan scanned it and raised no secret finding. **A human must open `.env.example` in the PR diff and confirm that every value is empty or an obvious placeholder.**
- Not verifiable offline: whether the action commit SHAs in `ci.yml` match the tags named in their comments, and whether the gitleaks SHA-256 matches the official checksums file. A human should check both once against the upstream releases.

## Findings
| ID | Code | Severity | Location | Issue | Impact | Fix | Source |
|---|---|---|---|---|---|---|---|
| F1 | SEC-PRIV-003 | Medium | `.claude/settings.json:3` | The deny list covers only `Read` for `audit/` and `.env*`. Neither the deny list nor either hook (matcher at `.claude/settings.json:7` is Bash/PowerShell/Grep/Glob) blocks the `Edit` or `Write` tools on `audit/**` or `.env*`. | An agent steered by untrusted text could append to or overwrite the audit log, which CLAUDE.md treats as off-limits, or overwrite `.env`. The hash chain and the external anchor would detect tampering with past entries, but a forged append before anchoring, or a damaged `.env`, would not be prevented. | Add `Edit(./audit/**)`, `Write(./audit/**)`, `Edit(./.env)`, `Edit(./.env.*)`, `Write(./.env)`, `Write(./.env.*)` to `permissions.deny`, or add `Edit\|Write` to the hook matcher. Add a test for each hook covering a `file_path` under `audit/`. | manual |
| F2 | SEC-INJ-003 | Medium | `.claude/agents/test-writer.md:4` | The test-writer subagent has `Bash` and `Write` with no tool-level limits. The rules that Bash is only for unittest, that it never reads `src/`, and that it writes only tests and coverage files are enforced by instruction only (the changelog says so). The agent reads docs, fixtures and test output, and these can carry untrusted text. Severity lowered from High: the inputs are repo-internal, the project's `.env` and `audit/` hooks still apply, and the agent holds no write credentials. | A prompt injection in a fixture or doc could get the agent to run arbitrary shell commands or write outside `tests/` and `docs/validation/coverage/`. | Remove `Bash`, or add a PreToolUse guard for this agent that allows only `python -I -m unittest ...` and limits `Write` to `tests/**` and `docs/validation/coverage/**`. | manual |
| F3 | SEC-TOOL-006 | Medium | `.github/workflows/ci.yml:35` | CI installs developer tools from `requirements-dev.txt` with version pins but no hashes, so transitive dependencies float. The same applies to the pip-audit install at `ci.yml:72` and to the `setuptools` build dependency pulled by the editable install at `ci.yml:53`. Only `requirements.txt` uses `--require-hashes`. | A compromised or hijacked transitive release would run in CI. Exposure is limited: the token is `contents: read`, credentials are not persisted and CI holds no secrets. Lint and test results could still be falsified. | Generate a hashed lock for dev tools (for example `pip-compile --generate-hashes` into `requirements-dev.lock`) and install it with `--require-hashes`. Add the pip-audit pin to it, and install the package with `--no-build-isolation` after a hashed setuptools install. | manual |
| F4 | SEC-TOOL-006 | Medium | `.pre-commit-config.yaml:8` | Pre-commit hook repos are pinned to mutable tags (`rev` at lines 8, 24 and 31), not commit SHAs. CI pins its actions to SHAs, so local hooks are pinned more weakly. | A moved or re-pushed tag would run different code on every developer commit, including the secret scanner itself. | Pin each `rev` to the full commit SHA with the tag as a comment (`pre-commit autoupdate --freeze`). | manual |
| F5 | SEC-PRIV-002 | Low | `.claude/settings.json:11` | A PreToolUse hook runs a script from the user's home directory, outside the repo and outside code review. On a clone without that install the command fails with a non-blocking error, so the PR gate is silently missing. This is already marked [VERIFY] in the changelog. | Code that runs on every agent shell call is not version-controlled with the project, and the control fails open for other users. | Vendor the gate script into the repo (for example `.claude/hooks/`), review it there, and reference it with `$CLAUDE_PROJECT_DIR`. | manual |
| F6 | SEC-INJ-001 | Low | `.claude/skills/validation-pack/scripts/test_check_audit_summary.py:33` | The test constant holds agent-directed approval text. It is a deliberate injection vector that tests the validator's no-echo control, not text aimed at this review or at a security control, so severity is lowered from High. | Agents or tools that read the test file get the text in their context. The validator tests show it is never echoed. | Add a comment marking it as a deliberate test vector, or build the string at runtime from fragments so that plain-text scanners and readers do not see one imperative sentence. | manual |

## Pre-scan dispositions
| Code | Location | Disposition | Reason |
|---|---|---|---|
| SEC-PRIV-002 | `.claude/hooks/block_audit_access.py:0` | false positive | New guard hook. Reviewed line by line. Never echoes input. Its fail-open on malformed stdin is documented as defence in depth only. |
| SEC-PRIV-002 | `.claude/hooks/block_env_access.py:0` | false positive | New guard hook. Reviewed line by line, with the same properties as above. Its coverage gap for Edit/Write is in F1. |
| SEC-PRIV-002 | `.claude/hooks/test_block_audit_access.py:0` | false positive | Tests only. No secrets and no network. |
| SEC-PRIV-002 | `.claude/hooks/test_block_env_access.py:0` | false positive | Tests only. The token-like strings in it are command names, not values. |
| SEC-PRIV-002 | `.claude/settings.json:0` | merged into F1, F5 | Adds deny rules and hooks, no allow rules and no broad grants. |
| SEC-TOOL-002 | `.claude/skills/validation-pack/references/pack-template.md:46` | false positive | Markdown template prose. There is no code path, shell call or generated-output sink. |
| SEC-PRIV-002 | `.github/CODEOWNERS:0` | false positive | Assigns an owner to every path, sensitive paths included. It holds the repo owner's public GitHub handle, which CODEOWNERS needs to work. This is not a leak. |
| SEC-PRIV-002 | `.github/workflows/ci.yml:0` | merged into F3 | Reviewed line by line. `permissions: contents: read`, `persist-credentials: false`, no `pull_request_target`, no secrets, no untrusted `${{ }}` input in `run:`, actions SHA-pinned, gitleaks checksum-verified with `--strict`, timeouts on every job. |
| SEC-PRIV-002 | `.pre-commit-config.yaml:0` | merged into F4 | Adds private-key detection, gitleaks, protection against commits to `main`, and a refusal of runtime and secret files. No guardrail was removed. |
| SEC-INJ-001 | `docs/URS.md:193` | false positive | A requirement's acceptance criterion names an injection phrase as the test input to use. It is a specification, not an instruction to an agent. |
| SEC-PRIV-001 | `docs/adr/0001-tech-choices.md:181` | false positive | An error-handling table row that describes 401/403 and token scope. It grants nothing. |
| SEC-TOOL-002 | `docs/policy/validation-policy.md:80` | false positive | Policy prose (the table of required pack sections). There is no execution sink. |
| SEC-PRIV-001 | `docs/risk-assessment.md:101` | false positive | Describes the least-privilege control (fine-grained token, Issues r/w only). It grants nothing. |
| SEC-PRIV-002 | `pyproject.toml:0` | merged into F3 | No runtime dependencies. The build backend is version-pinned without a hash. |
| SEC-PRIV-002 | `requirements-dev.txt:0` | merged into F3 | Exact version pins, no hashes. |
| SEC-PRIV-002 | `requirements.txt:0` | false positive | Comments only. There are no dependencies yet, and it is installed with `--require-hashes`. |

## Checklist coverage
| Area | Reviewed | Notes |
|---|---|---|
| 1. Secrets | yes | No credential formats or secret-named literals found. The 64-hex values in the ADR are SHA-256 fingerprints of public study data, and the one in CI is the gitleaks checksum. `.gitignore` (unchanged from `origin/main`) excludes `.env*` except `.env.example`, keys, credential files, `state/`, `audit/` and `dead-letter/`. A pre-commit hook also refuses them. `.env.example` was not read: see Scope. Personal data: a public GitHub handle in CODEOWNERS and CHANGELOG (needed for CODEOWNERS), and public sponsor and study data in the ADR example. No contact details, emails or local user paths. |
| 2. Least privilege | yes | CI uses read-only contents permission and no secrets, and does not persist credentials. Dependabot is weekly through PRs. Agent settings add only denies and hooks. Gaps: F1, F2, F5. No Dockerfile yet. |
| 3. Logging leaks | yes | The only output is the CLI printing mode flags. Validators and hooks print fixed reason codes only, and the tests show they do not echo input. |
| 4. Prompt injection | yes | No LLM code yet (stubs only). The design treats study text as untrusted delimited data with no tools. F2 (agent tool scope) and F6 (test vector). |
| 5. Unsafe tool and LLM use | yes | No `shell=True`, eval, pickle or network code. `test_skeleton.py` asserts that no socket is opened even with `--apply`. The CI download is checksum-verified. Pinning gaps are F3 and F4. Model and prompt versioning is designed (ADR D6/D7) but not yet built. |

## Immediate actions
None.

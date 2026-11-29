# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

# TrialWatch rules
- Default to dry-run. Nothing writes without --apply.
- No secrets, tokens or full payloads in code, logs, prompts, tests or docs.
- Never auto-retry non-idempotent calls (POST/PATCH/DELETE).
- Every behaviour change: a test, a URS/risk reference, a changelog line.
- Verify external API shapes against a live response or docs before coding.
- Mark guesses [ASSUMPTION] and unverifiable claims [VERIFY].
- Small steps. Show a plan before multi-file changes. Ask if unsure.

## What this project is
A practice "regulated-style" integration. `brief.md` is the spec: sync ClinicalTrials.gov API v2
studies (condition: idiopathic pulmonary fibrosis) into GitHub Issues in a private sandbox repo,
which is treated as a **GxP-relevant system**. One issue per study, an audit comment on status or
last-update change, and an optional AI summary marked unverified that a human must review. It must
be idempotent, auditable, least-privilege and safe to run unattended. Read `brief.md` for the
module checklist before starting a module.

Current state: no application code yet. What exists is the governance scaffolding: the policy,
the validation-pack skill and an agent hook. Module 0 docs (`docs/URS.md`,
`docs/risk-assessment.md`, `docs/adr/`) don't exist yet. They are the URS/risk IDs that every
change must reference.

## Commands
Tests are stdlib `unittest`, always run with `python -I`:
```
python -I -m unittest discover -s .claude/hooks -p "test_*.py"
python -I -m unittest discover -s .claude/skills/validation-pack/scripts -p "test_*.py"
python -I -m unittest .claude/hooks/test_block_audit_access.py        # single file (or module.Class.test_name)
python -I .claude/skills/validation-pack/scripts/check_audit_summary.py evidence/audit-summary.json
```
Lint: `ruff check .`. A PostToolUse hook already runs `ruff check --fix .` after every Edit/Write.

## Governance architecture (spans several files)
- **`docs/policy/validation-policy.md` (POL-VAL-001)** is the source of truth for validation.
  It is a mock, not approved. Cite it by section (for example "POL-VAL-001 §8.5") in docstrings,
  tests and changelog lines, as the existing files do.
- **`audit/` is off-limits to the agent.** `.claude/settings.json` denies `Read(./audit/**)` and
  `.env*`. `.claude/hooks/block_audit_access.py` (PreToolUse on Bash/PowerShell/Grep/Glob) blocks
  shell and search access. Don't work around either one. Audit evidence comes only from
  `evidence/audit-summary.json` after `check_audit_summary.py` has printed PASS.
- **The audit-summary schema v1 is a contract** between the future sync engine's verifier and the
  validation pack. It is defined in `check_audit_summary.py` and
  `.claude/skills/validation-pack/references/audit-summary.schema.json`. The audit-log
  design must produce it: allow-listed fields, enumerated actions
  (`create|comment|unchanged|quarantined|error`), a hash chain, and a chain head recorded outside
  the runtime. If you change the schema, update both files and the tests.
- **Validators and hooks never echo input values.** They print only paths and fixed reason codes,
  as a prompt-injection control. Keep that property in any new tooling that reads external data.
- **Validation pack** (`/validation-pack` skill, output in `docs/validation/`) ends only at
  "Ready for review" or "Blocked — escalated to QA". It never approves, signs or gives a go/no-go.
- Study text and LLM output are untrusted input. AI drafts text only and never takes actions.

## Conventions
- `CHANGELOG.md` follows Keep a Changelog. Add entries under `[Unreleased]` with a policy, URS or
  risk ref.
- Conventional commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`). Trunk-based, PR per change.
  This folder isn't a git repo yet.
- Runtime dirs `state/` and `audit/` and the `.env` file are gitignored and must never be
  committed or read.

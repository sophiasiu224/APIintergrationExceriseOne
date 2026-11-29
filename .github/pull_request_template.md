## What and why

<!-- One or two sentences. Conventional-commit title: feat: / fix: / docs: / test: / chore: -->

**References:** URS-__ / RSK-__ / POL-VAL-001 §__

## Checklist (every box must be ticked or marked N/A with a reason)

Ref: URS-22, POL-VAL-001 §11.

### Change control
- [ ] Linked to at least one URS or risk ID above
- [ ] `CHANGELOG.md` has a line under `[Unreleased]` with that reference
- [ ] Behaviour changes have a test that failed before and passes now
- [ ] All tests pass locally (`python -I -m unittest discover ...`)
- [ ] Pre-commit checks pass (ruff, gitleaks, file checks)

### Safety
- [ ] No secrets, tokens, full payloads or personal data in code, logs, tests, prompts or docs
- [ ] Nothing from `.env`, `state/` or `audit/` is in this PR
- [ ] Dry-run is still the default; writes only happen with `--apply`
- [ ] No automatic retry of POST / PATCH / DELETE
- [ ] Token scope unchanged, or the change is justified in `docs/access-and-secrets.md`
- [ ] Study text and LLM output are treated as untrusted; AI drafts text only

### Evidence
- [ ] External API field names checked against a live response or the docs
- [ ] Guesses marked `[ASSUMPTION]`, unverifiable claims marked `[VERIFY]`
- [ ] AI-assisted parts identified, and the author can explain every line

### Review
- [ ] Reviewed by the code owner, who is not the author of the change
      (solo practice: self-review recorded in a PR comment [ASSUMPTION])
- [ ] Security review report attached, if the change touches secrets, access, logging or the LLM

## How it was tested

<!-- Commands run and the result. No secret values or full payloads. -->

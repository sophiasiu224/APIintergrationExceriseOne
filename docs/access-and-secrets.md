# Access and secrets — TrialWatch

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved.

This is the brief's Module 3 document: who owns the credential, what it can do, how it is rotated,
and what to do if it leaks. It addresses security review 2026-11-29 (feat/github-sink) F4.
Ref: URS-14, URS-15; RSK-03; api-client-standards SEC-01, SEC-02, SEC-04.

## 1. Credentials

| Item | Value |
|---|---|
| Name | `svc-trialwatch` (a fine-grained personal access token) |
| Owner (role) | System Owner. In this practice project, the developer's own GitHub account |
| Repository access | **Only** the private sandbox repo `<owner>/trialwatch-sandbox` |
| Permissions | **Issues: read and write.** Metadata: read (added automatically by GitHub). Nothing else |
| Expiry | 30–90 days, set when the token is created [ASSUMPTION: the owner records the actual date in their own password manager, not in the repo] |
| Where it lives | `GITHUB_TOKEN` in the operator's local `.env` file. It is gitignored, guarded by a pre-commit hook and blocked from the agent by hooks. In the container: `env_file`, never baked into the image |
| Where it never goes | git, images, logs, the audit trail, exception reports, the run summary, prompts, tests (tests use `test-token-not-real-…`) |
| Not needed | The code repo. TrialWatch never holds a credential that can touch the code repo or CI |

`SANDBOX_REPO` and `TRIALWATCH_ACTOR` are not secrets. `ANTHROPIC_API_KEY` (Module 5) gets its
own entry here when it's introduced.

## 2. What the token can do, and the limits we accept

- It can create, edit and close issues and comments, and manage labels, in the sandbox repo
  only. A live check on 2026-11-29 confirmed it can't read issues in any other repo: an older
  token without the Issues permission on the sandbox got HTTP 403, `x-accepted-github-permissions:
  issues=read`.
- **It acts as a person.** A fine-grained token acts as the account that created it, so GitHub
  shows that person as the author of every TrialWatch issue and comment. `svc-trialwatch` is
  only the token's name and the `actor` in the audit trail.
- **It can edit or delete the anchor comments** that record the audit chain head, as can any
  account with write access to the repo. What limits this:
  - the hash chain in the local audit log is the primary record;
  - GitHub keeps edit history on comments;
  - the anchor issue is locked, which stops non-collaborators. Setup and sync report
    ANCHOR_UNLOCKED if the lock is removed;
  - `trialwatch verify` only counts anchor comments posted by the anchor issue's author
    and never edited, and reports any others (ANCHOR_FOREIGN_AUTHOR, ANCHOR_EDITED);
  - entries after the newest anchor are reported (`unanchored_entries`, UNANCHORED_WRITES).

  None of this stops someone holding this token on this host from rewriting the trail
  *and* posting new, unedited anchors to match. That is the accepted residual risk
  for the practice project.
- [ASSUMPTION] These limits are accepted for the practice project. **Before any regulated use**,
  replace the token with a GitHub App installation, which has its own identity and short-lived
  tokens. Record the chain head somewhere TrialWatch can append to but not edit, for example a
  WORM store or a separate repo whose credential TrialWatch doesn't hold.

## 3. Rotation

1. Create a new fine-grained token with the same settings (§1).
2. Replace `GITHUB_TOKEN` in `.env`.
3. Run `trialwatch setup --env-file .env` (dry run, read-only). It should report no missing
   labels and an existing anchor, proving the new token works.
4. Revoke the old token on GitHub.
5. Note the rotation date in the operator's own records [ASSUMPTION: no ticket system in the
   practice project].

Rotate before expiry, whenever someone with access to `.env` leaves, and straight away after any
suspected leak.

## 4. If the token leaks

1. **Revoke it now:** GitHub → Settings → Developer settings → Fine-grained tokens → the token →
   Revoke. This stops any further use within seconds.
2. **Contain:** stop the scheduled task so no run uses a half-rotated configuration.
3. **Assess:**
   - review the sandbox repo's issue and comment history for writes the audit trail doesn't
     explain (each TrialWatch write has an audit entry with its `attempt_id` and request ID);
   - check that the anchor comments match the local chain heads.
4. **Rotate** (§3) and restart the schedule.
5. **Record** a deviation for QA (POL-VAL-001 §9.4): what leaked, when, where it appeared, and
   what was done. Never include the token value.

## 5. Checks that enforce this

| Control | Where |
|---|---|
| Token only from the environment; missing → `CONFIG_MISSING` naming the variable, never its value | `config.py`, tests |
| `--env-file` only sets allow-listed names (`GITHUB_TOKEN`, `SANDBOX_REPO`, `TRIALWATCH_ACTOR`, `ANTHROPIC_API_KEY`) | `config.py`, tests |
| Token redacted from `repr`, sent only in the `Authorization` header, never in URLs | `config.py`, `sink/github.py` |
| Token absent from summary, audit, reports and logs | `tests/test_sync_e2e.py::TestSecrets` |
| `.env` refused by git and pre-commit; blocked from the agent | `.gitignore`, `.pre-commit-config.yaml`, `.claude/settings.json`, hooks |
| Secret scanning on every commit and over full history in CI | gitleaks (pre-commit, CI) |

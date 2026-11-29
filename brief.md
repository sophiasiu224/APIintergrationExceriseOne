# Practice project – "TrialWatch": a regulated-style integration, end to end

**Goal:** practise building one small integration the way Qureight would expect it built: version-controlled, tested, documented, containerised, auditable, and safe to run unattended. The *what* is deliberately boring. The *how* is the exercise.

**Time:** one day (about 8.5 hours, time-boxed modules below). Modules 0–4 and 6–8 are the core. Module 5 (AI step) can be trimmed if you run short.

**Pretend:** the public systems below stand in for Qureight's private ones.

| Real world (Qureight) | Practice stand-in | Auth |
|---|---|---|
| Source system with records to sync (HiBob / Box / Zendesk) | **ClinicalTrials.gov API v2** (`https://clinicaltrials.gov/api/v2/studies`) | None |
| Validated ticketing system (JIRA) | **GitHub Issues** in a private sandbox repo | Fine-grained token (service account stand-in) |
| LLM / Claude Code automation | **Claude API** (or Claude Code only, if you have no API key) | API key (optional) |

Treat the sandbox repo as if it were a **GxP-relevant system**. That assumption drives every design choice.

---

## The scenario (what you're building)

> The Clinical Operations team want to be told when clinical trials in a condition of interest (use *idiopathic pulmonary fibrosis*) appear or change status. Today someone checks the website by hand and copies details into a tracker. Build an automation that:
> 1. fetches studies for a condition from ClinicalTrials.gov,
> 2. creates one tracked issue per study in the sandbox repo,
> 3. adds an audit comment when a study's status or last-update date changes,
> 4. adds an AI-drafted plain-English summary that is **clearly marked unverified** and requires human review,
> 5. can run unattended on a schedule without ever creating duplicates.

## Non-negotiable constraints (the "regulated" bit)

- **Idempotent:** running it twice must create zero duplicates.
- **Auditable:** every action is recorded (who/what/when/which code version/which run).
- **Least privilege:** the token can touch only the sandbox repo's issues.
- **No secrets** in git, images, logs or prompts.
- **Dry-run by default.** Writes only when explicitly enabled.
- **No silent failures.** Bad records are quarantined and reported, not skipped quietly.
- **Every change goes through a pull request** with a checklist, even though you're working alone.
- **AI never takes an action.** It drafts text only. A human approves it.

---

## Modules

### Module 0 – Frame it (45 min)
Write, before any code:
- [ ] `docs/URS.md`: at least 8 numbered user requirements (URS-01, URS-02…) in testable language.
- [ ] `docs/risk-assessment.md`: at least 6 failure modes (what could go wrong, impact, likelihood, control, linked test).
- [ ] `docs/adr/0001-tech-choices.md`: language, libraries, how it runs, why.
- [ ] A one-paragraph data classification note (what is public here, what would be confidential at Qureight).

**Done when:** someone else could tell what "working" means without asking you.

### Module 1 – Repo and version control (40 min)
- [ ] Two repos: `trialwatch` (code, **public** so branch protection works on the free plan) and `trialwatch-sandbox` (issues only, private).
- [ ] `.gitignore` covering `.env`, `state/`, `audit/`, `__pycache__`.
- [ ] Trunk-based flow: `main` protected, work on feature branches, squash-merge via PR.
- [ ] Conventional commit messages (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- [ ] PR template with a review checklist; `CODEOWNERS`; a `CHANGELOG.md`.
- [ ] Pre-commit hooks (ruff, a secret scanner such as gitleaks).

**Done when:** you've merged your first PR and the secret scanner has blocked a deliberate fake key.

### Module 2 – Source client (60 min)
- [ ] Call the API with a `requests` session, timeouts, retries with backoff, and a clear `User-Agent`.
- [ ] Handle **pagination** (`nextPageToken`).
- [ ] Validate each record into a typed model. Check field names against the live response; don't trust memory or AI.
- [ ] Malformed records go to a **dead-letter file** with the reason.

**Done when:** you can list 100+ studies, and a deliberately broken record is quarantined rather than crashing the run.

### Module 3 – Service account and sink client (60 min)
- [ ] Create a **fine-grained token** limited to the sandbox repo with only *Issues: read/write*. Name it like a service account (`svc-trialwatch`), set an expiry.
- [ ] Load secrets from environment only. Provide `.env.example`.
- [ ] Sink client: list issues (paginated), create issue, add comment, patch issue.
- [ ] Respect rate limits (`Retry-After`, `X-RateLimit-Remaining`). Pause between writes.
- [ ] **Do not blindly retry POSTs.** Think about why.
- [ ] Write a short `docs/access-and-secrets.md` (who owns the account, what it can do, how it's rotated, what happens if it leaks).

**Done when:** the token can't do anything outside issues on that one repo (prove it by trying).

### Module 4 – Sync engine (75 min)
- [ ] Build an index of existing issues (marker in the body links issue ↔ study).
- [ ] Decide per study: create / comment-on-change / unchanged.
- [ ] Fingerprint each record so you only act on real change.
- [ ] `--dry-run` (default) vs `--apply`.
- [ ] One bad record never stops the run. Exit non-zero if anything failed. Abort if failures cross a threshold (circuit breaker).
- [ ] Prevent two overlapping runs (lock).
- [ ] Append-only **audit log** (JSON Lines): timestamp, run ID, action, record ID, issue number, fingerprint, code version, dry-run flag, outcome.

**Done when:** run 1 creates N issues, run 2 creates 0, and the audit log explains both.

### Module 5 – AI step with guardrails (60 min)
- [ ] Ask the model to turn the study's brief summary + eligibility text into **strict JSON** (plain summary, key points, uncertainties, confidence).
- [ ] Validate against a schema. Invalid or low confidence leads to a `needs-human-review` label and no summary.
- [ ] Treat study text as **untrusted input** (prompt injection). Give the model no tools.
- [ ] Prompt stored as a versioned file. Log prompt version, model, input hash. Never log secrets.
- [ ] Mark output clearly: "AI-generated draft – not verified" plus an `ai-draft` label.
- [ ] Create a **golden set** of 8–10 studies with a deterministic grounding check (every number and ID in the summary must exist in the source text).
- [ ] The tool must still work with AI switched off.

**Done when:** a bad model response (garbage, wrong JSON, invented fact) is caught and routed to a human.

### Module 6 – Tests and CI (60 min)
- [ ] Unit tests with mocked HTTP (no live calls in CI).
- [ ] Minimum cases: pagination, 429 then success, malformed record, idempotent rerun, status change adds a comment, dry-run writes nothing, bad LLM output handled.
- [ ] GitHub Actions: lint, tests, container build, dependency/secret scan.
- [ ] Required status checks on `main`.

**Done when:** a PR with a failing test cannot be merged.

### Module 7 – Docker and running it (45 min)
- [ ] Multi-stage Dockerfile, pinned base image, **non-root** user, no secrets baked in, `.dockerignore`.
- [ ] Bake the git SHA into the image so the audit log records the code version.
- [ ] `docker compose` with `env_file`, mounted volumes for `state/` and `audit/`, read-only root filesystem.
- [ ] A scheduled run (cron on your machine, or a GitHub Actions `schedule`).
- [ ] Run it twice via Docker and confirm idempotency.

### Module 8 – Documentation, validation pack, review, release (60 min)
- [ ] `README.md`: what it does, how to run it, how to configure it.
- [ ] `docs/runbook.md`: how to tell it's healthy, what each failure looks like, how to recover, how to roll back.
- [ ] `docs/validation/`: traceability matrix (URS → risk → test), test evidence, and a short **validation summary report** with a go/no-go decision.
- [ ] `docs/ai-usage.md`: where AI helped, what you changed or rejected, what you verified by hand.
- [ ] **Subagent review:** set up `.claude/agents/` reviewers (code, tests, docs) and run them on your code. Record what they found and what you accepted or rejected.
- [ ] Tag `v1.0.0`, update the changelog, write release notes.

**Done when:** a stranger could operate and audit it from the docs alone.

---

## Stretch (only if you finish early)
1. **Webhook mode:** a small FastAPI receiver for GitHub issue events with HMAC signature verification and replay protection.
2. **MCP server** exposing `status`, `dry_run` and `last_audit_entries` as read-only tools; connect it from Claude Code.
3. **Second sink:** swap GitHub for Jira Cloud free tier (or Box developer account) behind the same interface to show you designed an adapter, not a one-off.
4. **Metrics:** run summary to stdout in a machine-readable form, plus an alert (email or issue) when a run fails.
5. **Secrets manager:** replace `.env` with Docker secrets.

## Interview-simulation mode (90 min)
Do a cut-down run to practise the real thing:
1. Set a timer. Give yourself only this prompt: *"Sync records from a public API into a ticket system, safely, with an audit trail."*
2. Spend 10 minutes asking yourself clarifying questions out loud, then writing assumptions.
3. Build the thinnest end-to-end slice (fetch → create issue → rerun creates nothing).
4. Add error handling, logging and 3 tests.
5. Finish with a 2-minute spoken summary: built, left out, risks, next week.
6. Record yourself and listen back. Check you said "idempotent", "least privilege", "audit trail" and "dry-run" without being asked.

Likely follow-up questions to rehearse: *How do you know it didn't duplicate?* *What if the API changes a field?* *Who can run this and how do we know what it did last Tuesday?* *What would you change before this touches Box trial imaging?* *Why did you trust or distrust the AI's code here?*

## Rules for using AI during this exercise
- Use it freely, as you would in the interview.
- For each module, write down one thing it got wrong or one thing you changed.
- You must be able to explain every line you commit.

## Self-assessment (score each 0 = missing, 1 = partial, 2 = solid)

| Area | Score |
|---|---|
| Requirements and risk written before code | |
| Git flow, PRs, conventional commits, protected `main` | |
| API client: timeouts, retries, pagination, validation | |
| Service account, least privilege, secrets handling | |
| Idempotency and dry-run | |
| Error handling, dead-letter, no silent failures | |
| Audit log (complete, append-only, versioned) | |
| AI guardrails (schema, grounding, human review) | |
| Tests and CI | |
| Docker (non-root, no secrets, reproducible) | |
| Documentation and runbook | |
| Traceability and validation summary | |

**Reading it:** 20–24 = interview-ready. 14–19 = good base, fix the zeros. Under 14 = repeat the weak modules.

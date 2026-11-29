# ADR-0001: Technology and architecture choices

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved.

| Field | Value |
|---|---|
| Status | Proposed |
| Date | 2026-11-29 |
| Decider (role) | System Owner [ASSUMPTION: same person as developer for this practice project] |
| Related | `docs/URS.md` (URS-TW-001), `docs/risk-assessment.md` (RA-TW-001), `docs/data-classification.md` |

---

## 1. Context

TrialWatch syncs ClinicalTrials.gov API v2 studies for idiopathic pulmonary fibrosis into GitHub
Issues in a private sandbox repo. The repo is treated as a GxP-relevant system. The design must be
idempotent, auditable, least-privilege, dry-run by default and safe to run unattended. The URS
and risk assessment set out what "safe" means. This ADR records how the system will meet them.

## 2. Decisions

### D1. Language and runtime: Python 3.13, a single batch CLI
- One process per run. No long-running service, no database, no inbound port.
- Each run reads the full current list of studies, compares it with the issues, and acts only
  on differences.
- **Why:** a batch job is the smallest attack surface, and it makes "run twice, change nothing"
  easy to test. Python 3.13 matches `ruff.toml` (`py313`).

### D2. Libraries: three runtime dependencies, pinned with hashes
| Package | Used for | Why not stdlib |
|---|---|---|
| `requests` | HTTP for both APIs | Sessions, timeouts and urllib3 retry policies (restricted to GET) |
| `pydantic` v2 | Typed `Study` model and AI output schema | Strict validation with clear error types. Hand-written validation is easy to get wrong |
| `anthropic` | Claude API call for the AI draft | The official client. Optional at runtime: the tool works without it (URS-20) |

- Tests use stdlib `unittest` and `unittest.mock`, matching the existing tooling. No live HTTP
  in CI.
- Dev tools stay in `requirements-dev.txt` (ruff, pre-commit). Runtime pins go in
  `requirements.txt` with `--require-hashes`.
- **Why:** fewer packages means a smaller supply chain to scan and keep up to date (RSK-03).

### D3. Components
| Module | Responsibility | URS / RSK |
|---|---|---|
| `cli` | Arguments (`--apply`, `--ai/--no-ai`) and exit codes | URS-09, 10 · RSK-02, 13 |
| `config` | Env-only settings, validated, secrets redacted when printed | URS-15 · RSK-03 |
| `source.ctgov` | GET-only client, pagination, retry with backoff | URS-01, 03 · RSK-08, 12 |
| `models` | Typed `Study`. Missing required fields are rejected, never defaulted | URS-02 · RSK-07 |
| `quarantine` | Dead-letter entries (see D8) | URS-02 · RSK-07 |
| `sink.github` | List, create, comment and patch issues through one write gate | URS-07, 08, 14 · RSK-01, 02, 12 |
| `sync.index` | NCT ID → issue map from body markers. Raises an error on duplicates | URS-04 · RSK-01 |
| `sync.planner` | Pure function: (studies, index) → actions | URS-05, 06 · RSK-09 |
| `sync.executor` | Applies actions, counts failures, trips the circuit breaker | URS-10 |
| `ai.drafter` | Claude call with no tools, then schema, confidence and grounding checks | URS-16–20 · RSK-05, 06 |
| `audittrail.writer` / `audittrail.verify` | Hash-chained JSONL log, verifier writes the schema v2 summary. Named `audittrail`, not `audit`, so it doesn't collide with the gitignored runtime `audit/` folder or the guards that block it | URS-12, 13 · RSK-04 |
| `lock` | Exclusive lock file. A stale lock is reported, never broken automatically | URS-11 · RSK-10, 11 |

Exit codes are defined in D10.

### D4. The issue is the system of record
- Each tracked issue body carries a hidden marker, for example:
  `<!-- trialwatch:v1 nct=NCT01234567 status=RECRUITING last_update=2026-01-02 fp=sha256:… -->`
- `state/` holds the run lock and `pending-creates.json`, a list of uncertain creates that are still settling (docs/issue-format.md §6). Losing it can't reset history. It could only allow a duplicate if a create was uncertain *and* the issue list still lagged on the next run, which is rare and reported.
- Issues are found by the marker across **all** issues, with the `[NCT…]` title prefix as a
  fallback. The `trialwatch` label is for people filtering, not for finding issues (security
  reviews 2026-11-29, feat/github-sink F1 and re-review F1). The anchor issue is recognised
  by its `anchor-root` marker only.
- **Why:** a single source of truth that lives where the records are (RSK-01, RSK-09).

### D5. Write safety
- All writes go through one `_write()` function in `sink.github`. It refuses to write unless
  `--apply` was given.
- Writes (POST, PATCH, DELETE) are never retried automatically. GitHub has no idempotency key
  for creates, so each write carries a client-generated `req` ID in its hidden marker, which is
  also recorded in the audit `started` entry. After an uncertain result (timeout, 5xx), the run
  does a **read** (GET, safe to retry) for that exact `req`. Found → `outcome=reconciled`. Not
  found → `outcome=unknown` (`WRITE_UNCERTAIN`), with no second POST, and the next run's full
  index decides. A separate operator command, `repair-duplicates` (dry-run by default), closes
  any duplicates found as `duplicate`. Full protocol: `docs/external-api-limits.md` §4.
- Writes are paced at **8 s apart**, with a **budget of 400 writes per run**, to stay under
  GitHub's 80/minute and 500/hour content-creation limits. The first full load spreads over
  several runs. See `docs/external-api-limits.md` §2.
- The index is built from the issue **list** endpoint (`state=all`, pull requests excluded). The
  search API is never used, because its eventual consistency could hide a just-created issue.
- A change is two writes, in this order:
  1. Post the change comment. It carries its own marker with the new fingerprint.
  2. Patch the body marker.

  If step 2 fails, the next run sees a fingerprint mismatch and reads that issue's latest
  TrialWatch comment. If the comment is already there, it only patches. This prevents both
  duplicate comments and missed changes.
- Apply mode is refused if the code version is `unknown` (RSK-14).

### D6. AI step
- The AI drafts a summary **when an issue is created and when a change comment is posted**
  (status or last-update date). Each draft is a separate comment, so earlier drafts stay as
  history.
- No tools are given to the model. Study text is passed as delimited data. The prompt is a
  versioned file under `prompts/`.
- The output must pass a JSON schema check, a confidence threshold and a deterministic grounding
  check (every number and ID in the draft must appear in the source text).
- If it passes, it's posted with the marker "AI-generated draft – not verified" and the
  `ai-draft` label. If it fails, the issue gets `needs-human-review` and no text is posted.
- The tool never removes `ai-draft`. A person does that after review.
- [ASSUMPTION] The model ID and confidence threshold are set in config and chosen during
  Module 5. Any change to either triggers a re-run of the golden set (POL-VAL-001 §9.9, §11).

### D7. Audit trail
- The log is append-only JSON Lines in `audit/`. Each entry holds allow-listed fields only:
  `ts`, `run_id`, `action`, `nct_id`, `issue_number`, `fingerprint`, `code_version`, `dry_run`,
  `outcome`, `request_id` (for writes), `prev_hash` and `entry_hash`. Entries are fsync'd.
- AI-related entries add `ai_status`, `prompt_version`, `model` and `input_sha256` (URS-19).
  Run end entries carry `run_outcome` (success, partial, failed or aborted).
- `entry_hash` is the SHA-256 of the entry's canonical JSON, including `prev_hash`.
- **Chain anchor:** at the end of every **apply** run, the chain head, run ID and entry count are
  posted as a comment on a dedicated, locked issue, "TrialWatch audit anchor", in the sandbox
  repo. This needs no token scope beyond Issues r/w.
- **Dry-runs are not anchored.** Anchoring is a write, and dry-run must make zero writes
  (URS-09). Dry-run entries are still hash-chained locally.
- **Verifier** (`trialwatch verify`, `audittrail/verify.py`):
  - **What it checks:** the hash chain, field allow-list, intent/outcome pairing, run
    completion, anchor comments, duplicate creates and counts (apply runs only).
  - **Output:** `evidence/audit-summary.json` (schema v2), with every problem as a fixed code
    plus line number.
  - **When it runs:** automatically at the end of every `sync --apply` (option B), and on
    demand by the operator with `--env-file` (option A).
  - **Offline:** `--no-anchors` gives `anchors_verified: null`, never a pass.
  - **Hardening:**
    - The old summary is deleted first, so a crash leaves no stale evidence.
    - The log is streamed with size caps.
    - Pairing is within each run.
    - Anchors count only if posted by the anchor issue's author and never edited.
    - Entries after the newest anchor are reported (`unanchored_entries`), and any apply
      write among them is `UNANCHORED_WRITES`.
  - **Exit codes:** 0 clean, 1 problems (a QA escalation, POL-VAL-001 §8.4).
  - **Before use:** `check_audit_summary.py` must print PASS before the validation pack uses
    the summary.

### D8. Dead-letter content: metadata only
Each quarantined record writes one JSONL line to `dead-letter/`:
- `run_id`, `ts`, `nct_id` (or `null`), `reason_code` (fixed enum), `field_path` (for example
  `protocolSection.statusModule.overallStatus`), `error_type` (pydantic's error type, such as
  `missing` or `string_type`), `record_sha256`, and `page_index` with `item_index`.
- **No raw record and no field values.**
- **Why:**
  - Study text is untrusted. Storing it creates a file an agent or tool might later read and be
    steered by.
  - The CLAUDE.md rule is "no full payloads".
  - The data is public, so a record with an NCT ID can be re-fetched for diagnosis. The field
    path and error type usually explain the failure without the value.
- **Gap:** a record without an NCT ID can only be located by page and item index. Those aren't
  stable across runs. This is accepted: it shows up as a quarantine count and a non-zero exit,
  and needs a manual look.
- **Written in every mode, including dry-run and `trialwatch fetch`:** quarantining is a local,
  metadata-only record of what failed. It isn't an external write, and it changes nothing a
  later `--apply` run depends on. So it is exempt from the "nothing writes without `--apply`"
  rule, in line with api-client-standards AUD-04, which allows the audit log and quarantine to
  be written in dry-run. Recorded after security review 2026-11-29 (feat/source-client) F5.

### D9. How it runs: Docker Compose on the developer machine, Windows Task Scheduler
- Multi-stage Dockerfile, pinned base image digest, non-root user, read-only root filesystem.
  The git SHA is baked in as a build argument.
- Compose uses `env_file: .env` and mounts `state/`, `audit/` and `dead-letter/` as volumes.
- Windows Task Scheduler runs `docker compose run --rm trialwatch --apply` on a schedule
  [ASSUMPTION: daily].
- The scheduled task has **"Stop the task if it runs longer than" set to 2 hours**
  [ASSUMPTION: the first full load needs up to about an hour of paced writes]. That is the
  hard outer limit on a run. The client's own per-request deadline is soft (checked per
  8 KiB chunk), so a hostile server that drips data can only be stopped from outside
  (re-review 2026-11-29 F2, `docs/security-reviews/2026-11-29-feat-source-client-2.md`). A
  stopped run exits non-zero, and the next run continues safely because runs are idempotent.
- CI (GitHub Actions) runs lint, tests, the container build and scans only. It never runs the
  sync and never holds the sandbox token.
- **Why:** the audit log stays on persistent local storage. A scheduled GitHub Actions run would
  start with empty storage every time and would need the log shipped elsewhere.

### D10. Exception handling

**Principles**
1. **Contain at the smallest level.** A bad record affects only that record, a failed call
   affects only that study, and only run-level faults stop the run.
2. **Never guess about a write.** An uncertain write result is recorded as uncertain and
   resolved by reading on the next run. It is never retried (D5).
3. **No action without an audit entry.** Before each write, an entry with `outcome=started` is
   appended; after the call, an entry with the result. If the audit append fails, the run stops
   before the next write. A crash between the two entries leaves a `started` with no result,
   which the verifier reports as a gap and the next run reconciles by reading
   [ASSUMPTION: the verifier counts only completed entries in the summary's `actions`].
4. **Fail loudly.** Every failure ends in a fixed reason code in the audit log, a count in the
   run summary on stdout, and a non-zero exit. Messages never echo source text, tokens or
   response bodies.
5. **Release what you hold.** A top-level handler (including on Ctrl-C or SIGTERM) writes the
   final run entry, posts the chain anchor if in apply mode, and releases the lock.

**Error levels**

| Level | Examples | Response | Retry | Audit | Run continues? |
|---|---|---|---|---|---|
| **Record** | Missing or invalid `nctId`; unknown `overallStatus`; bad date; missing title | Quarantine with a reason code (ADR D8) | No | `quarantined` | Yes |
| **Record anomaly** | Same NCT ID twice in the source (`SOURCE_DUPLICATE`); last update date older than stored (`DATE_REGRESSION`); two issues with the same marker (`DUPLICATE_MARKER`) | No write for that study, flagged for a person | No | `error` | Yes |
| **Read call** | CT.gov or GitHub GET: timeout, connection error, 429, 5xx | Backoff with jitter, honour `Retry-After` when sent, capped [ASSUMPTION: 3 attempts, 60 s cap] | **Yes (GET only)** | Logged only if it finally fails | A source page failure → no (fetch incomplete). An issue-list failure → no (index incomplete) |
| **Write call** | GitHub POST/PATCH: timeout, 5xx, connection reset | Read to settle it by `req` (GET only). Found → `reconciled`. Not found → `unknown`, and the next run's index settles it | **Never resend** | `error` (`WRITE_UNCERTAIN`) or `reconciled` | Yes. An `unknown` result counts toward the circuit breaker |
| **Write rejected** | GitHub 422 (for example a title too long or an invalid label) | Outcome `failed` | No | `error` (`WRITE_REJECTED`) | Yes, counts toward the circuit breaker |
| **Rate limit** | GitHub 403/429 with `x-ratelimit-remaining: 0`, `retry-after`, or a secondary-limit message; write budget reached | Wait for `retry-after`, else until `x-ratelimit-reset`, else at least 60 s, then back off. If the wait is over 15 min, or the budget of 400 writes is used up, stop cleanly; the next run continues | Wait, then go on to the *next* action. The refused write is never resent | `error` (`RATE_LIMITED`, `WRITE_BUDGET_REACHED`) | Stops if the wait is too long or the budget runs out |
| **AI** | Anthropic API error or timeout; invalid JSON; low confidence; grounding failure; input missing | No draft, `needs-human-review` label. The SDK's built-in retries are **turned off** (`max_retries=0`), so there are no automatic POST retries | No | `ai_status` on the entry | Yes. An AI failure never fails the run (URS-20), but is counted in the summary |
| **Run: completeness** | Fetched count ≠ `totalCount` (`FETCH_INCOMPLETE`); data refreshed mid-run (`SOURCE_REFRESHED_MID_RUN`) | No "disappeared" logic runs on an incomplete list | No | Final run entry | Writes for studies already fetched still go ahead; the run exits non-zero |
| **Run: circuit breaker** | Failures in this run exceed the threshold [ASSUMPTION: 5 failures or 10% of planned writes, whichever comes first] | Stop before the next write | No | Final run entry, outcome `aborted` | No |
| **Run: fatal** | Config missing or invalid; GitHub 401 or 403 (bad or expired token, or a scope that's too narrow); sandbox repo 404; CT.gov 400 (bad field list or token); lock held; code version unknown in apply mode | Stop before any write | No | Final run entry, outcome `aborted` (except lock held, which writes nothing) | No |
| **System** | Audit append fails (disk full or read-only); unhandled exception | Stop at once. Release the lock. Print a fixed reason code, never a traceback with data in it | No | Best effort | No |

**Exit codes**

| Code | Meaning |
|---|---|
| `0` | Success: nothing quarantined, no errors |
| `1` | Run finished with record-level failures (quarantined, error or uncertain writes) |
| `2` | Run aborted: circuit breaker tripped or the fetch was incomplete |
| `3` | Lock held by another run (nothing done) |
| `4` | Configuration or authentication error (nothing written) |
| `5` | Internal error: audit write failed or an unhandled exception |

The Task Scheduler wrapper treats any non-zero code as a failed run (RSK-13).

## 2a. Diagrams

### System flow (one run)

```mermaid
flowchart TD
    A([Start: Task Scheduler or manual]) --> B[Load config from env]
    B -->|invalid| X4([Exit 4: config])
    B --> C{Take lock}
    C -->|held| X3([Exit 3: lock held])
    C --> D[Open audit log, write run-start entry]
    D -->|append fails| X5([Exit 5: internal])
    D --> E[GET /version: dataTimestamp before]
    E --> F[Fetch pages from CT.gov<br/>follow nextPageToken, GET retries]
    F -->|400 / auth| XA([Abort: exit 4])
    F -->|page fails after retries| XF[FETCH_INCOMPLETE]
    F --> G[Validate each record]
    G -->|invalid| Q[Quarantine + audit 'quarantined']
    G -->|valid| H[Fetched count = totalCount?<br/>dataTimestamp unchanged?]
    H -->|no| XF
    H --> I[GET issues, all pages<br/>build index from markers]
    I -->|duplicate marker| DM[audit 'error' DUPLICATE_MARKER]
    I -->|list fails| XA2([Abort: exit 2])
    I --> J[Planner: per study<br/>create / comment / unchanged / anomaly]
    J --> K{--apply?}
    K -->|no: dry-run| L[Audit planned actions<br/>dry_run=true, zero writes]
    K -->|yes| M[Executor: for each action<br/>audit 'started' then write once]
    M -->|uncertain or rejected| N[audit 'error'<br/>failure count +1]
    N --> O{Over circuit-breaker threshold?}
    O -->|yes| XB([Abort: exit 2])
    O -->|no| M
    M -->|create or comment ok and AI on| P[AI drafter: no tools<br/>schema, confidence, grounding]
    P -->|pass| P1[Post draft comment<br/>+ ai-draft label]
    P -->|fail| P2[needs-human-review label]
    M --> R[All actions done]
    L --> R
    XF --> R
    R --> S[Write run-end entry<br/>apply: post chain head to anchor issue]
    S --> T[Release lock, print run summary]
    T --> U([Exit 0 / 1 / 2])
```

### Data flow and trust boundaries

```mermaid
flowchart LR
    subgraph EXT1[Untrusted external: public]
        CT[(ClinicalTrials.gov<br/>API v2)]
    end
    subgraph EXT3[External: AI vendor]
        LLM[Claude API<br/>no tools]
    end
    subgraph RUN[TrialWatch container: non-root, read-only rootfs]
        SRC[source.ctgov] --> VAL[models: validate<br/>and normalise]
        VAL --> PLN[planner]
        IDX[sync.index] --> PLN
        PLN --> EXE[executor<br/>single write gate]
        EXE --> AID[ai.drafter]
        AID --> EXE
        EXE --> AUD[audit.writer]
        VAL --> QUA[quarantine]
    end
    subgraph HOST[Host volumes: gitignored, agent-blocked]
        ENV[".env: token, API key"]
        AL[(audit/ JSONL<br/>hash chain)]
        DL[(dead-letter/<br/>metadata only)]
        ST[(state/ lock)]
    end
    subgraph GH[GitHub sandbox repo: GxP-relevant]
        ISS[(Issues: marker,<br/>comments, labels)]
        ANC[(Audit anchor issue)]
    end
    subgraph EVID[Validation evidence]
        VER[audit.verify] --> SUM["evidence/audit-summary.json"]
        SUM --> CHK[check_audit_summary.py] --> PACK[validation pack]
    end

    CT -- "selected fields only (JSON, UTF-8)" --> SRC
    ENV -- "token via env vars" --> EXE
    ISS -- "issue list (markers)" --> IDX
    EXE -- "create / comment / patch (Issues r/w only)" --> ISS
    AID -- "briefSummary + eligibility (delimited data)" --> LLM
    LLM -- "JSON draft (untrusted)" --> AID
    QUA -- "NCT ID, reason, field path, hash" --> DL
    AUD -- "IDs, hashes, enums only" --> AL
    EXE -- "lock" --> ST
    AUD -- "chain head (apply runs)" --> ANC
    AL --> VER
    ANC --> VER
```

**What crosses each boundary**
- **CT.gov → TrialWatch:** public data, treated as untrusted. Only the fields in
  `docs/source-api-fields.md` are requested, and the long free text goes only to the AI drafter.
- **TrialWatch → Claude API:** two public text fields per study. The token never goes there,
  and no tools are offered.
- **TrialWatch → GitHub:** structured fields, escaped titles, AI drafts that passed the checks,
  and the marker. No free-text copies of the study description.
- **TrialWatch → audit/ and dead-letter/:** identifiers, enums, hashes and counts only. No source
  text and no secrets.
- **audit/ → validation pack:** only through the verifier's fixed-schema summary, after
  `check_audit_summary.py` prints PASS. The agent can't read `audit/` directly.

## 2b. Worked example: one study, end to end

This walks one study through three runs, showing what is captured at each step and where it is
stored.

**Which values are real and which are mock**

| Kind | Values |
|---|---|
| **Real** (live API, read 2026-11-29) | Source values for **NCT06323876**, and the fingerprint and input hashes computed from them |
| **Mock** (marked *mock*) | Run IDs, timestamps, issue numbers, request IDs, the code version, the AI output and the run 3 status change |
| **Shortened** | Hashes in audit entries are cut to 8 characters (`…`) |

Free text from the study is never shown, only its length (POL-VAL-001 §7.4).

### Step 0. Trigger and set-up (run 1, *mock* 2026-11-30 06:00 UTC)

| Step | What happens | Captured where |
|---|---|---|
| Trigger | Windows Task Scheduler runs `docker compose run --rm trialwatch --apply` | Task Scheduler history |
| Config | Settings are read from the environment only. `GITHUB_TOKEN=***` is never printed, and `SANDBOX_REPO=<owner>/trialwatch-sandbox` | In memory only |
| Identity | `run_id=20261130T0600Z-7f3a` *(mock)*, `code_version=3f9c2e1` *(mock, baked into the image)*. `--apply` was given, so `dry_run=false` | Every audit entry |
| Lock | `state/run.lock` is created exclusively, holding `{"pid": 1, "started": "2026-11-30T06:00:02Z"}` | `state/` |
| Snapshot | `GET /api/v2/version` returns `dataTimestamp=2026-11-27T10:00:05` (real) | Run-start audit entry |

### Step 1. Fetch: ClinicalTrials.gov to TrialWatch

```
GET https://clinicaltrials.gov/api/v2/studies
    ?query.cond=idiopathic pulmonary fibrosis&pageSize=200&countTotal=true
    &fields=<the 11 fields in docs/source-api-fields.md>
→ 200, page 1 of 4, totalCount=644; this study is item 1 on page 1
```

The part of the response that matters here, with **real** values (free text replaced by its
length):

```json
{
  "protocolSection": {
    "identificationModule": {
      "nctId": "NCT06323876",
      "briefTitle": "The Role of Quantitative CT and Radiomic Biomarkers for Precision Medicine in Pulmonary Fibrosis"
    },
    "statusModule": {
      "overallStatus": "RECRUITING",
      "statusVerifiedDate": "2024-08",
      "lastUpdatePostDateStruct": { "date": "2024-08-16", "type": "ACTUAL" }
    },
    "designModule": { "studyType": "OBSERVATIONAL" },
    "sponsorCollaboratorsModule": { "leadSponsor": { "name": "University of Virginia", "class": "OTHER" } },
    "conditionsModule": { "conditions": ["Idiopathic Pulmonary Fibrosis"] },
    "descriptionModule": { "briefSummary": "<512 characters, untrusted>" },
    "eligibilityModule": { "eligibilityCriteria": "<1,219 characters, untrusted>" }
  }
}
```

Note that `designModule.phases` is **absent**. This is an observational study, like 205 of the
644.

### Step 2. Validate and normalise

The `Study` model accepts the record:

| Model field | Value | Rule applied |
|---|---|---|
| `nct_id` | `NCT06323876` | Required, matches `^NCT\d{8}$` |
| `title` | the brief title (98 characters) | Required. Control characters stripped, no `@` mentions found, under the 256-character limit |
| `status` | `RECRUITING` | Required, in the 14-value enum |
| `last_update` | `date(2024, 8, 16)` | Required, parsed as a date |
| `last_update_type` | `ACTUAL` | Optional, display only |
| `status_verified` | `"2024-08"` | Optional, kept as a partial date (not parsed) |
| `study_type` | `OBSERVATIONAL` | Optional, enum checked |
| `phases` | `None`, shown as "Not applicable / not given" | Optional. Missing is normal |
| `sponsor` | `University of Virginia` | Optional, escaped for display |
| `conditions` | `["Idiopathic Pulmonary Fibrosis"]` | Optional, escaped |
| `ai_input` | brief summary + eligibility = 1,731 characters, `truncated=false` | Under the 8,000-character cap. Kept in memory only |

**If validation had failed**, for example with `overallStatus` missing, nothing would be written
to GitHub. One line would go to `dead-letter/`, holding metadata only:

```json
{"run_id":"20261130T0600Z-7f3a","ts":"2026-11-30T06:00:09Z","nct_id":"NCT06323876",
 "reason_code":"REQUIRED_FIELD_MISSING","field_path":"protocolSection.statusModule.overallStatus",
 "error_type":"missing","record_sha256":"<hash of the record received>","page_index":0,"item_index":1}
```

An audit entry with `action=quarantined` would follow, and the run would exit `1`.

### Step 3. Index and plan

- **Index:** the run lists all `trialwatch` issues (`state=all`, 100 per page) and reads each body
  marker. No marker with `nct=NCT06323876` exists yet.
- **Fingerprint** (real): SHA-256 of `"NCT06323876|RECRUITING|2024-08-16"` =
  `cfaecdade9e2bc5e4b747efd3a28eee1dec17e14d4470db085a0b56c209d7b70`.
- **Planner decision:** `create`, because the study isn't in the index.

### Step 4. Write the issue (TrialWatch to GitHub)

**4a. Audit before the write.** The run generates `req=5b1e0c2a-…` *(mock)* and appends:

```json
{"ts":"2026-11-30T06:03:41Z","run_id":"20261130T0600Z-7f3a","action":"create","outcome":"started",
 "nct_id":"NCT06323876","issue_number":null,"fingerprint":"cfaecdad…","request_id":"5b1e0c2a-…",
 "code_version":"3f9c2e1","dry_run":false,"prev_hash":"a41c09e2…","entry_hash":"77d0b3f5…"}
```

**4b. One POST, never retried.** `POST /repos/<owner>/trialwatch-sandbox/issues`:

```json
{
  "title": "[NCT06323876] The Role of Quantitative CT and Radiomic Biomarkers for Precision Medicine in Pulmonary Fibrosis",
  "labels": ["trialwatch", "status:recruiting"],
  "body": "<!-- trialwatch:v1 nct=NCT06323876 status=RECRUITING last_update=2024-08-16 fp=sha256:cfaecdade9e2bc5e4b747efd3a28eee1dec17e14d4470db085a0b56c209d7b70 req=5b1e0c2a-… -->\n| Field | Value |\n|---|---|\n| Status | RECRUITING (verified 2024-08) |\n| Last update posted | 2024-08-16 (ACTUAL) |\n| Study type | OBSERVATIONAL |\n| Phase | Not applicable / not given |\n| Lead sponsor | University of Virginia |\n| Conditions | Idiopathic Pulmonary Fibrosis |\n\nSource: https://clinicaltrials.gov/study/NCT06323876\n\n_Created by svc-trialwatch, run 20261130T0600Z-7f3a, code 3f9c2e1._"
}
```

**Response:** `201 Created`, issue **#42** *(mock)*. The run then:
- adds `NCT06323876 → #42` to the in-memory index;
- appends an audit entry with `outcome=ok`, `issue_number=42` and `prev_hash=77d0b3f5…`;
- waits 8 s before the next write.

### Step 5. AI draft (TrialWatch to the Claude API, then back to GitHub)

| Step | What happens |
|---|---|
| Input | The two free-text fields, wrapped as delimited data. `input_sha256=4bf9e5b2abb7c8b575c3239e41396fb67c28634af2490020bacaa5c991468797` (real). No tools are offered |
| Prompt and model | `prompt_version=summary-v1` and `model=<model-id>` [ASSUMPTION: chosen in Module 5]. The SDK is set to `max_retries=0` |
| Output | *Mock*. It must pass the schema check |

```json
{"plain_summary":"An observational study, now recruiting, that looks at whether quantitative CT and radiomic measures can support more personalised care in pulmonary fibrosis.",
 "key_points":["Observational design, no study drug","Uses CT imaging measures"],
 "uncertainties":["Who is eligible should be checked on the study page"],
 "confidence":0.82}
```

**Checks:**
- Schema: pass.
- Confidence: 0.82 is at or above the threshold [ASSUMPTION: 0.7].
- Grounding: pass. The draft contains no numbers or IDs, so there's nothing that could be
  invented.

**Write:** audit `started` (`req=c09a…`, *mock*), then one POST comment on #42 with the label
`ai-draft`:

```
<!-- trialwatch:v1 kind=ai-draft nct=NCT06323876 prompt=summary-v1 model=<model-id> input=sha256:4bf9e5b2… req=c09a… -->
> ⚠️ **AI-generated draft – not verified.** A person must review this before relying on it.

An observational study, now recruiting, that looks at whether quantitative CT and radiomic …
```

The audit entry `action=comment, outcome=ok` carries `ai_status=posted`,
`prompt_version=summary-v1`, `model` and `input_sha256`. The draft text is **not** logged.

### Step 6. End of run

| Step | What happens | Captured where |
|---|---|---|
| Completeness | Fetched 644 = `totalCount` 644, and `dataTimestamp` is unchanged. OK | Run-end audit entry |
| Chain anchor | Comment on issue **#1** "TrialWatch audit anchor" *(mock)*: `run=20261130T0600Z-7f3a entries=802 head=sha256:e1f4…` | GitHub, outside the runtime |
| Lock | `state/run.lock` deleted | `state/` |
| Summary | `{"run_id":"20261130T0600Z-7f3a","dry_run":false,"create":200,"comment":200,"unchanged":0,"quarantined":0,"error":0,"stopped":"WRITE_BUDGET_REACHED"}` *(mock: the budget of 400 writes covers 200 creates and their 200 AI drafts; the first load spreads over several runs, see D5)* | stdout |
| Exit | `1` (budget reached), so the next run continues | Task Scheduler |

### Step 7. Run 2, next day, source unchanged

The index now has `NCT06323876 → #42` with `fp=cfaecdad…`. The fresh fingerprint is the same.
The planner decides **`unchanged`**: one audit entry (`action=unchanged, outcome=ok`), **zero
writes** for this study, exit `0` once the backlog is done. This is URS-05.

### Step 8. Run 3, the study changes (*mock* change on 2027-01-15)

- **Source:** `overallStatus` is `ACTIVE_NOT_RECRUITING` and `lastUpdatePostDate` is
  `2027-01-15` *(mock)*.
- **New fingerprint:** SHA-256 of `"NCT06323876|ACTIVE_NOT_RECRUITING|2027-01-15"` =
  `e90c7fc530d509afe00b18523222ed26cf71c4e6836174127031d61372e4bed2`. It differs from the
  marker, and the date is newer, so the planner decides **`comment`**.

Then, in order (ADR D5):

1. **Change comment on #42**, after an audit `started` entry:

   ```
   <!-- trialwatch:v1 kind=change nct=NCT06323876 fp=sha256:e90c7fc5… req=… -->
   **Status changed:** RECRUITING → ACTIVE_NOT_RECRUITING
   **Last update posted:** 2024-08-16 → 2027-01-15
   _Run 20270115T0600Z-… · code 3f9c2e1_
   ```

2. **PATCH #42**, in one call:
   - new body marker: `status=ACTIVE_NOT_RECRUITING last_update=2027-01-15 fp=sha256:e90c7fc5…`
   - labels: `status:recruiting` is replaced by `status:active-not-recruiting`
3. **AI draft** (*mock* failure). The model writes "about 200 participants", but 200 doesn't
   appear in the source text.
   - Grounding check: **fail**.
   - No draft is posted. The label `needs-human-review` is added.
   - Audit `ai_status=grounding_failed`.

**If the PATCH in step 2 had timed out:** the outcome would be `unknown`. On the next run, the
fingerprint `e90c…` still differs from the marker `cfae…`, so the run reads the latest
TrialWatch comment on #42. It finds `kind=change fp=e90c…` already there, so it **only
patches**. No duplicate comment.

**If the create in step 4b had timed out:** the run would do a GET for issues with
`creator=svc-trialwatch, labels=trialwatch, since=<run start>` and look for `req=5b1e0c2a-…`.
- Found → `outcome=reconciled`, `issue_number=42`.
- Not found → `outcome=unknown`. No second POST, and the next run's index decides.

### Step 9. Evidence (from the audit log to the validation pack)

`audittrail.verify` recomputes the hash chain over all entries, compares each run's head with the
anchor comments on #1, and writes `evidence/audit-summary.json` (shown in the v1 shape for the worked example; the live contract is now v2 with anchor, pairing and issue fields; *mock* values):

```json
{"schema_version":"1","generated_at":"2027-01-15T07:00:00Z","code_version":"3f9c2e1",
 "chain_verified":true,"chain_head_sha256":"<64 hex>","entries":2950,
 "runs":[{"run_id":"20261130T0600Z-7f3a","dry_run":false,"outcome":"partial"}],
 "actions":{"create":644,"comment":645,"unchanged":1287,"quarantined":0,"error":0},
 "duplicate_creates":[],"first_ts":"2026-11-30T06:00:02Z","last_ts":"2027-01-15T06:04:10Z"}
```

`check_audit_summary.py` prints PASS, and only then does the validation pack use the summary.

### Where each value ends up

| Value | Issue title | Issue body / marker | Labels | Change comment | AI comment | Audit log | Dead-letter | Claude API |
|---|---|---|---|---|---|---|---|---|
| `nctId` | ✔ prefix | ✔ marker and link | | ✔ marker | ✔ marker | ✔ `nct_id` | ✔ | |
| `briefTitle` | ✔ escaped | | | | | | | |
| `overallStatus` | | ✔ table and marker | ✔ `status:*` | ✔ old → new | | via fingerprint | | |
| `lastUpdatePostDate` | | ✔ table and marker | | ✔ old → new | | via fingerprint | | |
| `lastUpdate type`, `statusVerifiedDate`, `studyType`, `phases`, `sponsor`, `conditions` | | ✔ table | | | | | | |
| `briefSummary`, `eligibilityCriteria` | | | | | from the draft only | `input_sha256` only | | ✔ delimited |
| Fingerprint | | ✔ marker | | ✔ marker | | ✔ | | |
| `run_id`, `code_version` | | ✔ footer | | ✔ footer | | ✔ | ✔ `run_id` | |
| `request_id` | | ✔ marker | | ✔ marker | ✔ marker | ✔ | | |
| AI result (`ai_status`, prompt, model) | | | ✔ `ai-draft` or `needs-human-review` | | ✔ marker | ✔ | | |
| Token | never | never | never | never | never | never | never | never |

## 3. Alternatives considered

| Option | Rejected because |
|---|---|
| Scheduled GitHub Actions run | Storage is temporary, so the audit log and lock wouldn't persist. It would also put the sandbox token in CI |
| `state/` file as the system of record | Losing it would cause mass duplicates or reset change history |
| GitHub search API for the index | Eventually consistent, so it could miss a just-created issue |
| Retrying POST with an idempotency key | GitHub Issues doesn't support idempotency keys (confirmed in the docs, see `docs/external-api-limits.md` §4) |
| Stdlib dataclasses instead of pydantic | Smaller supply chain, but hand-written validation is a correctness risk |
| Chain head in a second repo | Needs a second token scope, which goes against least privilege |
| Anchoring dry-runs too | Would break the zero-writes rule for dry-run |
| Storing raw quarantined records | Untrusted text at rest and against the "no payloads" rule. Re-fetching covers most cases |

## 4. Consequences

**Positive**
- Every run is safe to repeat. Losing `state/` doesn't cause damage.
- The pure planner can be tested exhaustively without mocks.
- One write gate makes "dry-run writes nothing" provable with one test.

**Negative and limitations**
- The audit log lives on one machine. The anchor detects loss or tampering but can't restore
  anything, so backup belongs in `docs/runbook.md`.
- The anchor is in the same GitHub repo as the records. It's outside the runtime but not
  outside the vendor.
- The marker can be edited by anyone with write access. GitHub keeps edit history, and the
  index catches duplicates.
- The grounding check is lexical. It catches invented numbers and IDs but not a wrong claim in
  plain words (residual RSK-05).
- Running the AI on every change multiplies the review load during a period of many changes.
- The schedule depends on the machine being on. A missed run is caught only by checking when
  the last successful run happened (residual RSK-13).
- There's no consistent snapshot of the source. Changes during a run are picked up next run.
- GitHub Issues stands in for a validated system. Part 11 controls are demonstrated, not claimed.

## 5. Open items
- Done: field names, response shape and error behaviour checked against the live API on 2026-11-29. See `docs/source-api-fields.md`.
- Closed: ClinicalTrials.gov rate limit. No official limit is published (the OpenAPI spec has no 429 and no limit). Mitigated by design: about 6 requests per run, a 1 s pause, backoff. See `docs/external-api-limits.md` §1.
- Closed: GitHub secondary limits (80/minute, 500/hour content creation). Sized as an 8 s write pause and a budget of 400 writes per run. See §2.
- Narrowed: list lag after a create. Not documented by GitHub, and the design doesn't depend on it. [VERIFY] empirically in Module 3 (§3).
- Closed: GitHub has no idempotency key for creates. Replaced by a client `req` ID, read-to-settle and operator repair of duplicates (§4).
- [VERIFY] Module 3: a 403/429 rate-limit refusal creates nothing; `state=all` returns closed issues; `state_reason=duplicate` is accepted.
- [ASSUMPTION] A daily schedule. The model ID and confidence threshold are chosen in Module 5.

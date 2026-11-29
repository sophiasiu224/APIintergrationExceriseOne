# External API limits and write idempotency — research notes

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved. Researched 2026-11-29.
> This resolves or narrows four open [VERIFY] items from ADR-0001 §5.

## 1. ClinicalTrials.gov rate limit

**Finding: no official limit was found.**

| Source | What it says |
|---|---|
| Official OpenAPI spec (`GET https://clinicaltrials.gov/api/oas/v2`, read 2026-11-29) | No rate limit and **no 429 response documented**. The only documented codes are 200, 301, 400 and 404. `pageSize` defaults to 10 and is "coerced down to 1,000" if larger |
| Official docs pages (`/data-api/api`, `/data-api/about-api`) | Rendered by JavaScript, so they couldn't be read by a fetch tool [VERIFY: read them in a browser] |
| Live responses (2026-11-29) | No `RateLimit-*`, `X-RateLimit-*` or `Retry-After` headers |
| Secondary sources (community guides) | Disagree: "about 50 requests per minute per IP", "3 per second", or "no published limit, don't exceed a human user's rate" |

**What this means for us:** our load is tiny whichever figure is true. One run needs
`ceil(644 / 200) = 4` study pages plus 2 `/version` calls, so **about 6 requests a day**.
Even at 1,000 per page, it's 1 page plus 2 calls.

**Decision:**
- `pageSize=200`. This was tested live, and smaller responses fail faster if a page breaks.
- A fixed **1 s pause between pages**.
- On 429 or 5xx, back off with jitter (starting at 2 s, capped at 60 s, 3 attempts). Honour
  `Retry-After` if it's ever sent.
- Never run concurrent requests.
- **Status:** closed as "not published, mitigated by design". If the browser read of the docs
  finds a figure, put it in config and change nothing else.

## 2. GitHub secondary rate limits on content creation

**Finding: documented, but only as guidance that "may change without notice".**

Sources: GitHub Docs, *Rate limits for the REST API* and *Best practices for using the REST API*
(read 2026-11-29).

| Limit | Value | Relevance to TrialWatch |
|---|---|---|
| Primary (personal access token) | 5,000 requests/hour | Not binding. One run is about 7 issue-list pages plus writes |
| Concurrent requests | 100 | Not binding. We run serially |
| REST points | 900 points/minute; GET = 1 point, POST/PATCH = 5 points | Not binding at our pace |
| CPU time | 90 s per 60 s | Not binding |
| **Content creation** | **80/minute and 500/hour.** Web UI actions count too | **Binding on the first run** |
| Best practice | Serial requests; **at least 1 s between writes** | Minimum pause |
| Signal when exceeded | 403 or 429. Primary: `x-ratelimit-remaining: 0`. Secondary: an error message naming it | Must handle both codes |
| Required behaviour | Wait `retry-after` if present; else wait until `x-ratelimit-reset` if remaining is 0; else **wait at least 1 minute**, then back off exponentially and stop after a set number of tries | GitHub says that continuing while limited "may result in the banning of your integration" |

**Sizing the first run.** [ASSUMPTION: every write counts as content creation, including the
issue PATCH and the anchor comment.]

| Run | Writes |
|---|---|
| First run, AI off | 644 creates (labels set in the same POST) + 1 anchor = **645** |
| First run, AI on | 644 creates + up to 644 AI draft comments + 1 anchor = **up to 1,289** |
| Normal daily run | Changed studies × (comment + PATCH + AI comment), usually a handful |

At 500/hour, the AI-on first run needs at least 2.6 hours of writes. A 1 s pause is not enough:
it would hit 80/minute and 500/hour within minutes.

**Decision:**
- **Write pause of 8 s** (about 450 writes/hour). That leaves headroom for people using the web
  UI on the same account.
- A **per-run write budget of 400 writes** [ASSUMPTION]. When it's used up, the run stops
  planning new creates, finishes cleanly, logs `WRITE_BUDGET_REACHED` and exits `1`. The next
  run continues where it left off, which is safe because runs are idempotent.
  - With a daily schedule, the first sync takes about 2 days (AI off) or 4 days (AI on).
  - For a faster first load, an operator can start a few runs by hand, at least an hour apart.
- On any 403 or 429 that names a rate limit: follow GitHub's waiting rule above, then go on. If
  the wait would be longer than 15 minutes [ASSUMPTION], stop the run cleanly with
  `RATE_LIMITED` and exit `1`.
- **Never resend a write that got a rate-limit response.** A 403/429 rate-limit response means
  the request was refused, so after the wait the executor goes on to the *next* planned action.
  The refused action is left for the next run [ASSUMPTION: a rate-limit refusal guarantees
  nothing was created; [VERIFY] in Module 3. Until then it's treated as `WRITE_UNCERTAIN`].
- Use conditional requests (`If-None-Match` with the saved `ETag`) on issue-list pages. A 304
  doesn't count against the primary limit. It's an optimisation, not a must.

## 3. Can the issue list lag just after a create?

**Finding: GitHub doesn't document read-after-write consistency for the REST issue list, either
way.** The docs pages read don't mention eventual consistency. The only related public
reports are for other vendors (for example Bitbucket's eventually consistent PR lists). The
GitHub **search** API is the one that's known to lag, and ADR D5 already rules it out. One more
documentation quirk: the list endpoint's description says "only open issues will be listed",
but the same page documents `state=all` [VERIFY in Module 3 that `state=all` returns closed
issues].

**Why the design doesn't depend on it.** The list is read in only two places:
1. **The index at run start.** The previous run finished hours earlier (daily schedule, and the
   lock prevents overlap), so any lag of seconds or minutes has long passed.
2. **Within a run, creates never depend on re-reading the list.** After a successful create,
   the executor adds the returned issue number to the in-memory index. If the same NCT ID came
   up again, it would find it there, and source duplicates are already dropped as
   `SOURCE_DUPLICATE`.

The one place lag *could* matter is reconciling an uncertain create (see §4, option A). That's
why "not found" is never treated as proof that the issue doesn't exist.

**Planned empirical check (Module 3, needs the sandbox token, run by the operator):**
1. Create a test issue with a unique marker.
2. Immediately list `?labels=trialwatch-test&state=all&sort=created&direction=desc`, and record
   whether it appears on the first read.
3. Repeat 20 times, then close the test issues.
4. Record the counts (not the payloads) as evidence.

**Status:** narrowed. The risk is contained by design, and the empirical check is in the Module 3
checklist.

## 4. Idempotency for issue creation

**Finding: GitHub has no idempotency-key support for creating issues.**
- The *Create an issue* docs list no idempotency or request-ID header. The documented codes are
  201, 400, 403, 404, 410, 422 and 503.
- The *Best practices* page says nothing about idempotency.
- Conditional request headers are "not supported" for unsafe methods (POST, PATCH, PUT, DELETE).
- GraphQL's `clientMutationId` is only echoed back. It doesn't stop duplicates [VERIFY].

So the server can't make a create safe to retry. The protection has to be built on our side.

### Options considered

| # | Option | How it works | Verdict |
|---|---|---|---|
| A | **Read to settle an uncertain write (never resend)** | After a timeout or 5xx on POST, do a *GET* (safe to retry): `?creator=<svc account>&labels=trialwatch&state=all&sort=created&direction=desc&since=<run start>`, and look for the marker. Found → record the create with that issue number (`outcome=reconciled`). Not found → **don't create again in this run.** Leave `WRITE_UNCERTAIN` and let the next run's full index decide | **Adopt** |
| B | **Client-generated request ID in the payload** | Before the POST, generate `req=<uuid4>`, write it in the audit `started` entry, and put it in the issue's hidden marker. Settling (A) then looks for that exact `req`, which proves *this* POST created *that* issue. That separates it from an issue a person created by hand | **Adopt, together with A.** It's an idempotency key we carry in the payload because GitHub won't honour one in a header |
| C | **Detect and repair duplicates** | The index already raises an error on two issues with the same NCT marker. Add a separate operator command, `trialwatch repair-duplicates`, dry-run by default. It keeps the oldest issue and closes the others with `state_reason=duplicate` (and `duplicate_issue_id`), with an audit comment on each | **Adopt as a detective control**, run by a person, never automatically [VERIFY: `duplicate` as a `state_reason` came from a summary of the docs page, not read word for word] |
| D | Unique label per study (`nct:NCT…`) as a reservation | Labels are unique by name, but nothing ties a label to exactly one issue, so it doesn't stop duplicate issues. It would also add 644 labels | Reject |
| E | Find the marker with the search API | Search is eventually consistent, so it's unreliable for decisions | Reject |
| F | GraphQL `clientMutationId` | Only echoed back, no server-side dedupe | Reject |
| G | Resend the POST "because the marker check will catch it" | Breaks CLAUDE.md ("never auto-retry non-idempotent calls"), and the marker check is the very thing lag can defeat | Reject |

### Resulting create protocol
1. The planner decides `create` for NCT X, because it isn't in the index built at run start.
2. Generate `req`. Append the audit entry `action=create, outcome=started, request_id=req`.
3. POST once, with the marker including `req`.
4. **201:** append `outcome=ok` with the issue number, and add it to the in-memory index.
   **4xx:** append `outcome=failed` with a reason code; nothing was created.
   **Timeout, 5xx or connection reset:** run **A** (GET only).
   - Marker with `req` found → `outcome=reconciled`, with the issue number.
   - Not found → `outcome=unknown` (`WRITE_UNCERTAIN`). Counts toward the circuit breaker. No
     second POST.
5. **Next run:** its full index either contains X, so nothing to do, or doesn't, so it creates.
   If a late-appearing issue causes a duplicate anyway, the duplicate-marker check reports it
   and **C** repairs it under a person's control.

Remaining exposure: an uncertain create, plus list lag lasting more than a day, plus nobody
acting on the `DUPLICATE_MARKER` error. That needs three independent failures (residual RSK-01:
Low).

**Comments** follow the same pattern. The comment carries a `req` in its marker, and after an
uncertain comment write, the run reads that issue's latest comments. That's already described
in ADR D5 for the comment-then-patch order.

**At Qureight (JIRA):** this pattern carries over. Jira Cloud has no general idempotency key
for issue creation either [VERIFY]. Use an external-ID field or entity property, plus a JQL
read to settle uncertain writes. The same "read, don't resend" rule applies.

## Sources
- ClinicalTrials.gov API v2 OpenAPI spec: <https://clinicaltrials.gov/api/oas/v2>
- ClinicalTrials.gov API docs (JavaScript-rendered, not read): <https://clinicaltrials.gov/data-api/api>
- GitHub Docs, Rate limits for the REST API: <https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api>
- GitHub Docs, Best practices for using the REST API: <https://docs.github.com/en/rest/using-the-rest-api/best-practices-for-using-the-rest-api>
- GitHub Docs, REST API endpoints for issues: <https://docs.github.com/en/rest/issues/issues>
- Community figure "about 50 requests per minute" (secondary, unofficial): <https://glama.ai/mcp/servers/@genomoncology/biomcp/blob/117cbf50ecab72819025bb21cc6d6d20afec27d5/docs/backend-services-reference/04-clinicaltrials-gov.md>
- Analogous eventual-consistency report (Bitbucket, not GitHub): <https://community.developer.atlassian.com/t/bitbucket-changes-made-via-rest-api-calls-are-eventually-consistent/30108>

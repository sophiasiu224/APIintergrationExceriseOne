# Source API fields and the logic that uses them

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved.

This document records what was checked against the live API, closing the URS-02 / RSK-07
[VERIFY] on field names. It holds field names, counts and response behaviour only. No study
text is copied (POL-VAL-001 §7.4).

## 1. Live check record

| Item | Value |
|---|---|
| Date checked | 2026-11-29 (UTC) |
| API | ClinicalTrials.gov API v2, `apiVersion` 2.0.5 (from `GET /api/v2/version`) |
| Data timestamp at check | `2026-11-27T10:00:05` (`dataTimestamp`, same endpoint) |
| Query | `GET /api/v2/studies?query.cond=idiopathic pulmonary fibrosis&pageSize=200&countTotal=true&fields=…` |
| Result | 4 pages (200, 200, 200, 44) = **644 studies**, 644 unique NCT IDs, matching `totalCount` |
| Method | `curl` with a generic `User-Agent`. The response was saved to a scratch folder outside the repo and profiled with a script that prints counts only |

### Response behaviour observed
| Observation | Consequence for the design |
|---|---|
| The top level is `{totalCount, studies[], nextPageToken}` | Paginate on `nextPageToken`. The last page has no token |
| `totalCount` appears **only on the first page** and only with `countTotal=true` | Save it from page 1, then check that the number fetched equals it at the end |
| `fields=` limits the payload (about 3.5 KB per study with our fields, versus about 13 KB in full) | Always send the field list in §2. It makes runs faster and keeps untrusted text we don't use out of memory |
| An invalid field name returns **HTTP 400** with a plain-text message | Treat 400 as a configuration error: no retry, the run aborts. It catches field-list typos on the first call |
| An invalid `pageToken` returns **HTTP 400** | Same. Never build or edit tokens by hand; pass back exactly what the API gave |
| The 200 response carries **no rate-limit or `Retry-After` headers** | Client-side politeness: a fixed delay between pages and capped backoff on 429/5xx. No official limit is published (see `docs/external-api-limits.md` §1) |
| The body is UTF-8 JSON, and some records contain non-ASCII characters | Always decode as UTF-8 explicitly. A test read on Windows without that **crashed** with a cp1252 decode error |
| `GET /api/v2/studies/enums` returns the allowed values for each enum | Use it to check our enum lists during development, not at runtime (see `overallStatus`) |

## 2. Fields used

Paths are relative to each item in `studies[]`. "Required" means a missing or invalid value sends
the record to quarantine (URS-02). The value is never defaulted.

### 2.1 Identity and change detection (drive the sync)

| Field | Observed | Required | Logic |
|---|---|---|---|
| `protocolSection.identificationModule.nctId` | 644/644 present, all match `^NCT\d{8}$` | **Yes** | **Primary key.** Goes in the issue marker, the issue index key, the title prefix, the audit `nct_id` and the dead-letter key. Missing → quarantine `NCT_ID_MISSING`. Bad format → `NCT_ID_INVALID`. The same NCT ID twice in one run → `error` `SOURCE_DUPLICATE`, the second copy is ignored, and the run exits non-zero |
| `protocolSection.statusModule.overallStatus` | 644/644; 11 of the 14 enum values seen (most often COMPLETED 340, RECRUITING 85, UNKNOWN 69) | **Yes** | **In the fingerprint.** A change → change comment "status: OLD → NEW" (URS-06), the `status:<value>` label is updated, and an AI draft is made (ADR D6). Checked against the 14-value enum. An unknown value → quarantine `STATUS_UNKNOWN_VALUE`, which flags that the API has added a value (RSK-07). Note: `UNKNOWN` is a real status (not verified in over 2 years), not missing data |
| `protocolSection.statusModule.lastUpdatePostDateStruct.date` | 644/644, all `YYYY-MM-DD` | **Yes** | **In the fingerprint.** Parsed as a date and compared as a date, not as text. A newer date → change comment. An **older** date than the one stored in the marker → no write, `error` `DATE_REGRESSION`, and a person looks at it |
| `protocolSection.statusModule.lastUpdatePostDateStruct.type` | ACTUAL 570, ESTIMATED 74 | No | Display only. **Not** in the fingerprint, so a type flip alone causes no comment [ASSUMPTION] |

**Fingerprint** = SHA-256 of the canonical string `"{nctId}|{overallStatus}|{lastUpdatePostDate ISO}"`.
The last update date changes whenever the sponsor posts *any* update. So under URS-06 a comment
appears for any posted update, not only for status changes. That fits the brief, but it means
more comments and AI drafts [ASSUMPTION: accepted. Narrow it to status only if the review load
is too high].

### 2.2 Display fields (issue title and body, no logic)

| Field | Observed | Required | Logic |
|---|---|---|---|
| `protocolSection.identificationModule.briefTitle` | 644/644 | **Yes** | Issue title `[NCT01234567] <briefTitle>`, truncated to the GitHub limit [VERIFY: 256 characters]. Untrusted: control characters are stripped and `@` mentions are neutralised before use |
| `protocolSection.statusModule.statusVerifiedDate` | `YYYY-MM` (a partial date) | No | Shown in the body as is. Not parsed as a full date |
| `protocolSection.designModule.studyType` | INTERVENTIONAL 439, OBSERVATIONAL 201, EXPANDED_ACCESS 4 | No | Shown in the body. Checked against its enum, and an unknown value is shown as `unrecognised` (not quarantined, because no logic depends on it) |
| `protocolSection.designModule.phases[]` | **Missing in 205/644** (mostly observational) | No | Shown in the body. Missing → "Not applicable / not given". This field shows why "optional" must stay optional: making it required would quarantine 32% of studies |
| `protocolSection.sponsorCollaboratorsModule.leadSponsor.name` | 644/644 | No | Shown in the body. Untrusted text, rendered escaped |
| `protocolSection.conditionsModule.conditions[]` | 644/644 | No | Shown in the body as a list, escaped |

The body also carries a link to `https://clinicaltrials.gov/study/<nctId>` and the hidden marker
(ADR D4). The long free-text fields below are **not** copied into the issue. Readers follow the
link. That keeps untrusted markdown, links and mentions out of the GxP record.

### 2.3 AI input only (untrusted text)

| Field | Observed length | Logic |
|---|---|---|
| `protocolSection.descriptionModule.briefSummary` | 39 / 429 / 4,149 characters (min / median / max) | Sent to the model as delimited data. If missing → no AI draft, `needs-human-review` |
| `protocolSection.eligibilityModule.eligibilityCriteria` | 0 / 1,304 / **19,185** characters; empty in 1 study | Sent to the model as delimited data, capped [ASSUMPTION: 8,000 characters combined with the summary]. When it's cut, the draft says so and `truncated=true` is in the audit entry. The grounding check always uses the **full** text |

Neither field is logged, stored in the audit log or kept in dead-letter. Only `input_sha256` is
recorded (URS-19).

### 2.4 Response-level fields

| Field | Logic |
|---|---|
| `nextPageToken` | Passed back exactly as received. Absent → last page |
| `totalCount` (page 1 only) | At the end of the fetch, fetched count + quarantined count must equal `totalCount`. If not → `FETCH_INCOMPLETE`, the run is marked failed, and **no "disappeared" logic runs** on an incomplete list (RSK-08) |
| `/api/v2/version` → `dataTimestamp` | Read before and after paging. If it changed, the API refreshed its data mid-run and pages may have shifted. The run still dedupes by NCT ID, logs `SOURCE_REFRESHED_MID_RUN` and exits non-zero so the next run re-checks [ASSUMPTION] |

## 3. Fields deliberately not used

`officialTitle`, `detailedDescription`, contacts and locations (`contactsLocationsModule`, which
holds names, phone numbers and emails), outcomes, arms and interventions, and the
`derivedSection` and `annotationSection` objects. Leaving them out keeps the payload small. It
also avoids copying contact details into the sandbox, even though they are public.

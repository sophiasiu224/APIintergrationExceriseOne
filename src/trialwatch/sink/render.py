"""Everything TrialWatch writes to GitHub: titles, bodies, comments, markers and labels.

Rules (docs/issue-format.md; api-client-standards SEC-07):
- Source text is untrusted. Control characters are stripped, whitespace collapsed, Markdown and
  HTML neutralised, `@mentions`, `#123` references and URLs broken with a zero-width space,
  and every value capped. Free text (summary, eligibility) is never written.
- Every TrialWatch body and comment starts with a hidden marker line,
  `<!-- trialwatch:v1 kind=<kind> key=value ... -->`, with allow-listed keys and per-key value
  patterns. `parse_marker` accepts only that exact form; anything else is "no valid marker".
- The issue body belongs to the machine and is fully rewritten on each update.

Ref: ADR-0001 D4, D5, D7; URS-04, URS-06; RSK-01, RSK-06.
"""

from __future__ import annotations

import re
import unicodedata

from trialwatch.models import NCT_PATTERN, OverallStatus, Study

ZWSP = "​"
TITLE_MAX = 256  # [VERIFY] GitHub's issue title limit
CELL_MAX = 200
CONDITIONS_MAX = 10
MARKER_PREFIX = "<!-- trialwatch:v1 "

LABEL_TRACKED = "trialwatch"
LABEL_ANCHOR = "trialwatch-anchor"
LABEL_AI_DRAFT = "ai-draft"
LABEL_AI_REVIEWED = "ai-reviewed"
LABEL_NEEDS_REVIEW = "needs-human-review"
LABEL_TEST = "trialwatch-test"
ANCHOR_TITLE = "TrialWatch audit anchor"

_SHA = r"sha256:[0-9a-f]{64}"
MARKER_KEYS: dict[str, dict[str, str]] = {
    "study": {
        "nct": NCT_PATTERN[1:-1],
        "status": r"[A-Z_]{1,40}",
        "last_update": r"[0-9]{4}-[0-9]{2}-[0-9]{2}",
        "fp": _SHA,
        "req": r"[0-9a-f]{32}",
    },
    "change": {
        "nct": NCT_PATTERN[1:-1],
        "prev_fp": _SHA,
        "fp": _SHA,
        "req": r"[0-9a-f]{32}",
    },
    "anchor-root": {},
    "anchor": {
        "run": r"[A-Za-z0-9_-]{1,64}",
        "entries": r"[0-9]{1,9}",
        "head": _SHA,
    },
}
_MARKER_RE = re.compile(
    r"^<!-- trialwatch:v1 kind=([a-z-]{1,20})((?: [a-z_]{1,20}=[^\s]{1,80})*) -->$"
)


def status_label(status: OverallStatus | str) -> str:
    value = status.value if isinstance(status, OverallStatus) else status
    return "status:" + value.lower().replace("_", "-")


STATUS_LABELS = tuple(status_label(s) for s in OverallStatus)


# ---- neutralisation (SEC-07) ------------------------------------------------------------
def _clean(text: object) -> str:
    if not isinstance(text, str):
        return ""
    no_controls = "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text
    )
    return " ".join(no_controls.split())


def _break_refs(text: str) -> str:
    text = text.replace("@", "@" + ZWSP)
    text = re.sub(r"#(?=\w)", "#" + ZWSP, text)
    text = text.replace("://", ":" + ZWSP + "//")
    return re.sub(r"(?i)\bwww\.", "www" + ZWSP + ".", text)


def _cap(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def cell(text: object, limit: int = CELL_MAX) -> str:
    """Neutralise text for a Markdown table cell."""
    t = _clean(text)
    t = t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    t = re.sub(r"([\\`*_{}\[\]()+!|~])", r"\\\1", t)
    return _cap(_break_refs(t), limit)


def title(study: Study) -> str:
    """Plain-text title (GitHub doesn't render Markdown in titles): `[NCT…] <title>`."""
    prefix = f"[{study.nct_id}] "
    body = _break_refs(_clean(study.title)) or "(no title)"
    return prefix + _cap(body, TITLE_MAX - len(prefix))


# ---- markers -----------------------------------------------------------------------------
def marker(kind: str, **fields: str) -> str:
    allowed = MARKER_KEYS[kind]
    parts = [f"kind={kind}"]
    for key, value in fields.items():
        if key not in allowed or not re.fullmatch(allowed[key], value):
            raise ValueError(f"bad marker field {key}")
        parts.append(f"{key}={value}")
    return MARKER_PREFIX + " ".join(parts) + " -->"


def parse_marker(text: object) -> dict[str, str] | None:
    """Parse the first line of a body or comment. None unless it is an exact, valid marker."""
    if not isinstance(text, str):
        return None
    first = text.split("\n", 1)[0].rstrip("\r")
    m = _MARKER_RE.fullmatch(first)
    if not m:
        return None
    kind = m.group(1)
    if kind not in MARKER_KEYS:
        return None
    allowed = MARKER_KEYS[kind]
    out = {"kind": kind}
    for pair in m.group(2).split():
        key, _, value = pair.partition("=")
        if key not in allowed or key in out or not re.fullmatch(allowed[key], value):
            return None
        out[key] = value
    if set(out) - {"kind"} != set(allowed):
        return None  # every key for the kind must be present
    return out


# ---- bodies and comments -----------------------------------------------------------------
def _phases(study: Study) -> str:
    return ", ".join(study.phases) if study.phases else "Not applicable / not given"


def _conditions(study: Study) -> str:
    shown = [cell(c, 80) for c in study.conditions[:CONDITIONS_MAX]]
    extra = len(study.conditions) - len(shown)
    text = ", ".join(shown) if shown else "Not given"
    return text + (f" (+{extra} more)" if extra > 0 else "")


def issue_body(study: Study, run_id: str, code_version: str, actor: str, req: str) -> str:
    verified = f" (verified {study.status_verified})" if study.status_verified else ""
    update_type = f" ({study.last_update_type.value})" if study.last_update_type else ""
    lines = [
        marker(
            "study",
            nct=study.nct_id,
            status=study.status.value,
            last_update=study.last_update.isoformat(),
            fp="sha256:" + study.fingerprint,
            req=req,
        ),
        "> ℹ️ This description is maintained by TrialWatch. "
        "Add notes as comments; edits here are overwritten.",
        "",
        "| Field | Value |",
        "|---|---|",
        f"| Status | {study.status.value}{verified} |",
        f"| Last update posted | {study.last_update.isoformat()}{update_type} |",
        f"| Study type | {cell(study.study_type_display)} |",
        f"| Phase | {_phases(study)} |",
        f"| Lead sponsor | {cell(study.sponsor) or 'Not given'} |",
        f"| Conditions | {_conditions(study)} |",
        "",
        f"Source: https://clinicaltrials.gov/study/{study.nct_id}",
        "",
        f"_Maintained by {actor} · last written by run {run_id} · code {code_version}_",
    ]
    return "\n".join(lines) + "\n"


def change_comment(
    prev: dict[str, str], study: Study, run_id: str, code_version: str, req: str
) -> str:
    """Only fields that changed get a line (docs/issue-format.md §2). `prev` is a parsed,
    validated study marker, so its values are safe to print."""
    lines = [
        marker(
            "change",
            nct=study.nct_id,
            prev_fp=prev["fp"],
            fp="sha256:" + study.fingerprint,
            req=req,
        )
    ]
    if prev["status"] != study.status.value:
        lines.append(f"**Status changed:** {prev['status']} → {study.status.value}")
    if prev["last_update"] != study.last_update.isoformat():
        lines.append(
            f"**Last update posted:** {prev['last_update']} → {study.last_update.isoformat()}"
        )
    lines += ["", f"_Run {run_id} · code {code_version}_"]
    return "\n".join(lines) + "\n"


def issue_labels(existing: list[str], study: Study) -> list[str]:
    """Existing labels minus any status:* label, plus the current one. Keeps ai-draft,
    needs-human-review and anything else a person added."""
    kept = [name for name in existing if not name.startswith("status:")]
    if LABEL_TRACKED not in kept:
        kept.insert(0, LABEL_TRACKED)
    return kept + [status_label(study.status)]


def anchor_root_body() -> str:
    return (
        marker("anchor-root")
        + "\n"
        + "This issue records the audit-trail chain head after every TrialWatch `--apply` run "
        "(ADR-0001 D7). It is locked. Each comment holds a run ID, the number of audit "
        "entries and the SHA-256 chain head. Don't edit or delete these comments.\n"
    )


def anchor_comment(run_id: str, entries: int, head: str, code_version: str) -> str:
    return (
        marker("anchor", run=run_id, entries=str(entries), head="sha256:" + head)
        + "\n"
        + f"Run {run_id} · {entries} entries · chain head sha256:{head} · code {code_version}\n"
    )


LABEL_CATALOGUE: dict[str, tuple[str, str]] = {
    LABEL_TRACKED: ("1d76db", "Tracked by TrialWatch"),
    LABEL_ANCHOR: ("5319e7", "TrialWatch audit-trail anchor"),
    LABEL_AI_DRAFT: ("fbca04", "AI-generated draft, not verified"),
    LABEL_AI_REVIEWED: ("0e8a16", "AI draft reviewed by a person"),
    LABEL_NEEDS_REVIEW: ("d93f0b", "Needs a person: AI unavailable"),
    LABEL_TEST: ("cccccc", "TrialWatch test issue"),
    **{name: ("c5def5", "Study overall status") for name in STATUS_LABELS},
}

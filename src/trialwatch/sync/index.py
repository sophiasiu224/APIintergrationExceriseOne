"""NCT ID → tracked issue map, built from the hidden marker on each issue in the sandbox.

Every issue is listed (open and closed, no label filter), so a tracked issue is still found
after someone removes its `trialwatch` label (security review 2026-11-29 feat/github-sink, F1).
Rules (docs/issue-format.md §6):
- The anchor issue is skipped only by its `kind=anchor-root` marker, never by label. A study
  issue that wrongly carries the `trialwatch-anchor` label is still indexed (re-review F1).
- A valid `kind=study` marker indexes the issue under its NCT. If the `trialwatch` label is
  missing, it's still indexed and LABEL_REMOVED is reported. The next change re-adds the label.
  If the `[NCT…]` title prefix names a different NCT, both NCTs are blocked (MARKER_INVALID).
- Two issues with the same NCT → DUPLICATE_MARKER, the NCT is blocked (no writes).
- An issue with a `[NCT…]` title but no valid marker → that NCT is blocked (MARKER_INVALID), so
  a damaged marker can't cause a duplicate create.
- A `trialwatch`-labelled issue with neither a marker nor a title NCT → UNIDENTIFIABLE_ISSUE
  (decision 7: report and continue). Unrelated issues (no label, marker or NCT title) are ignored.
Blocked NCTs get no writes until a person fixes the issue.

Ref: ADR-0001 D4; URS-04; RSK-01; api-client-standards REL-04/05.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from trialwatch.report import ExceptionReport
from trialwatch.sink.github import IssueRef
from trialwatch.sink.render import LABEL_TRACKED, parse_marker

_TITLE_NCT = re.compile(r"^\[(NCT[0-9]{8})\]")


@dataclass
class Tracked:
    issue: IssueRef
    marker: dict[str, str]


@dataclass
class Index:
    by_nct: dict[str, Tracked] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)
    unidentifiable: list[int] = field(default_factory=list)
    requests: dict[str, int] = field(default_factory=dict)  # marker req → issue number


def title_nct(title: str) -> str | None:
    m = _TITLE_NCT.match(title or "")
    return m.group(1) if m else None


def build_index(issues: list[IssueRef], report: ExceptionReport) -> Index:
    index = Index()
    groups: dict[str, list[Tracked]] = defaultdict(list)
    for issue in issues:
        marker = parse_marker(issue.body)
        if marker and marker["kind"].startswith("anchor"):
            continue
        from_title = title_nct(issue.title)
        labelled = LABEL_TRACKED in issue.labels
        if marker and marker["kind"] == "study":
            index.requests[marker["req"]] = issue.number
            if from_title and from_title != marker["nct"]:
                for nct in (from_title, marker["nct"]):
                    index.blocked.add(nct)
                    report.add("MARKER_INVALID", nct, issue.number)
                continue
            if not labelled:
                report.add("LABEL_REMOVED", marker["nct"], issue.number)
            groups[marker["nct"]].append(Tracked(issue, marker))
        elif from_title:
            index.blocked.add(from_title)
            report.add("MARKER_INVALID", from_title, issue.number)
        elif labelled:
            index.unidentifiable.append(issue.number)
            report.add("UNIDENTIFIABLE_ISSUE", None, issue.number)
    for nct, tracked in groups.items():
        if len(tracked) > 1:
            index.blocked.add(nct)
            for t in tracked:
                report.add("DUPLICATE_MARKER", nct, t.issue.number)
        elif nct not in index.blocked:
            index.by_nct[nct] = tracked[0]
    return index

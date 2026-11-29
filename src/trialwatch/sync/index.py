"""NCT ID → tracked issue map, built from the hidden marker on each `trialwatch` issue.

Rules (docs/issue-format.md §6):
- A valid `kind=study` marker indexes the issue under its NCT ID. If the `[NCT…]` title prefix
  names a different NCT, both NCTs are blocked (MARKER_INVALID): someone has edited one of them.
- Two issues with the same NCT → DUPLICATE_MARKER, the NCT is blocked (no writes).
- A `trialwatch` issue without a valid marker → the `[NCT…]` title prefix is used to block that
  NCT (MARKER_INVALID), so a damaged marker can't cause a duplicate create.
- Neither a marker nor a title NCT → UNIDENTIFIABLE_ISSUE in the exception report. The run
  continues and exits non-zero (decision 7). A person must repair or remove the issue.
Blocked NCTs get no writes until a person fixes the issue.

Ref: ADR-0001 D4; URS-04; RSK-01; api-client-standards REL-04/05.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field

from trialwatch.report import ExceptionReport
from trialwatch.sink.github import IssueRef
from trialwatch.sink.render import parse_marker

_TITLE_NCT = re.compile(r"^\[(NCT\d{8})\]")


@dataclass
class Tracked:
    issue: IssueRef
    marker: dict[str, str]


@dataclass
class Index:
    by_nct: dict[str, Tracked] = field(default_factory=dict)
    blocked: set[str] = field(default_factory=set)
    unidentifiable: list[int] = field(default_factory=list)


def title_nct(title: str) -> str | None:
    m = _TITLE_NCT.match(title or "")
    return m.group(1) if m else None


def build_index(issues: list[IssueRef], report: ExceptionReport) -> Index:
    index = Index()
    groups: dict[str, list[Tracked]] = defaultdict(list)
    for issue in issues:
        marker = parse_marker(issue.body)
        from_title = title_nct(issue.title)
        if marker and marker["kind"] == "study":
            if from_title and from_title != marker["nct"]:
                for nct in (from_title, marker["nct"]):
                    index.blocked.add(nct)
                    report.add("MARKER_INVALID", nct, issue.number)
                continue
            groups[marker["nct"]].append(Tracked(issue, marker))
        elif from_title:
            index.blocked.add(from_title)
            report.add("MARKER_INVALID", from_title, issue.number)
        else:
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

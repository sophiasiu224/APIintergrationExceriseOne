"""Pure function: (studies, index) → actions. No I/O, so it can be tested exhaustively.

- NCT blocked by the index → `blocked` (no write).
- Not in the index → `create`.
- Same fingerprint as the marker → `unchanged`.
- Last-update date older than the marker's → `regression` (no write, DATE_REGRESSION).
- Otherwise → `change` (comment, then patch body and labels).

Ref: ADR-0001 D3, D4; URS-04, URS-05, URS-06; RSK-01, RSK-09.
"""

from __future__ import annotations

from dataclasses import dataclass

from trialwatch.models import Study
from trialwatch.sync.index import Index, Tracked

CREATE, CHANGE, UNCHANGED, BLOCKED, REGRESSION = (
    "create",
    "change",
    "unchanged",
    "blocked",
    "regression",
)


@dataclass(frozen=True)
class Action:
    kind: str
    study: Study
    tracked: Tracked | None = None

    @property
    def writes(self) -> int:
        return {CREATE: 1, CHANGE: 2}.get(self.kind, 0)


def plan(studies: list[Study], index: Index) -> list[Action]:
    actions = []
    for study in studies:
        if study.nct_id in index.blocked:
            actions.append(Action(BLOCKED, study))
            continue
        tracked = index.by_nct.get(study.nct_id)
        if tracked is None:
            actions.append(Action(CREATE, study))
        elif tracked.marker["fp"] == "sha256:" + study.fingerprint:
            actions.append(Action(UNCHANGED, study, tracked))
        elif study.last_update.isoformat() < tracked.marker["last_update"]:
            actions.append(Action(REGRESSION, study, tracked))
        else:
            actions.append(Action(CHANGE, study, tracked))
    return actions

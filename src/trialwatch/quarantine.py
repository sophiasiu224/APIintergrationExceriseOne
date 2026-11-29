"""Dead-letter entries for invalid records: metadata only, never raw values.

Each entry holds the run ID, a timestamp, the NCT ID (only if it is a well-formed NCT ID,
otherwise null, because a malformed ID is untrusted text), a fixed reason code, the field
path, the validation error type, a hash of the raw record and its page/item position.
The raw record and field values are never stored (ADR-0001 D8).

The file is opened in append mode only (AUD-05). The log line gets the ID and reason only
(SEC-05, REL-08).

Ref: ADR-0001 D8; URS-02; RSK-07.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from trialwatch.models import NCT_PATTERN, RecordInvalid, Study, parse_study, record_sha256

log = logging.getLogger(__name__)
_NCT = re.compile(NCT_PATTERN)


class QuarantineWriter:
    def __init__(self, directory: str, run_id: str):
        self.run_id = run_id
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, f"{run_id}.jsonl")

    def add(self, raw: Any, error: RecordInvalid, page_index: int, item_index: int) -> None:
        nct = _safe_nct(raw)
        entry = {
            "run_id": self.run_id,
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "nct_id": nct,
            "reason_code": error.reason_code,
            "field_path": error.field_path,
            "error_type": error.error_type,
            "record_sha256": record_sha256(raw),
            "page_index": page_index,
            "item_index": item_index,
        }
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        log.warning("record quarantined nct_id=%s reason=%s", nct, error.reason_code)


@dataclass
class ValidationOutcome:
    studies: list[Study] = field(default_factory=list)
    quarantined: int = 0
    duplicates: int = 0
    reasons: dict[str, int] = field(default_factory=dict)

    @property
    def failed(self) -> int:
        return self.quarantined + self.duplicates


def validate_items(items, writer: QuarantineWriter, on_quarantine=None) -> ValidationOutcome:
    """Validate each (page_index, item_index, raw) item. One bad record never stops the run.

    Invalid records go to the dead-letter file. A second copy of the same NCT ID is dropped
    and counted as SOURCE_DUPLICATE (docs/source-api-fields.md §2.1). Both count as failures,
    so the caller exits non-zero (REL-08).
    """
    out = ValidationOutcome()
    seen: set[str] = set()
    for page_index, item_index, raw in items:
        try:
            study = parse_study(raw)
        except RecordInvalid as exc:
            writer.add(raw, exc, page_index, item_index)
            if on_quarantine is not None:  # e.g. one audit entry per quarantined record
                on_quarantine(_safe_nct(raw), exc.reason_code)
            out.quarantined += 1
            out.reasons[exc.reason_code] = out.reasons.get(exc.reason_code, 0) + 1
            continue
        if study.nct_id in seen:
            out.duplicates += 1
            out.reasons["SOURCE_DUPLICATE"] = out.reasons.get("SOURCE_DUPLICATE", 0) + 1
            log.warning("duplicate in source nct_id=%s", study.nct_id)
            continue
        seen.add(study.nct_id)
        out.studies.append(study)
    return out


def _safe_nct(raw: Any) -> str | None:
    """The NCT ID if well formed, else None. Never copies malformed source text."""
    try:
        value = raw["protocolSection"]["identificationModule"]["nctId"]
    except (KeyError, TypeError):
        return None
    return value if isinstance(value, str) and _NCT.fullmatch(value) else None

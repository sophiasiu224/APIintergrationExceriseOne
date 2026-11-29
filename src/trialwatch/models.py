"""Typed Study model and per-record validation.

Each raw study from ClinicalTrials.gov API v2 is mapped from explicit field paths (see
docs/source-api-fields.md) into a pydantic model. A missing or invalid *required* field
fails the record, which is then quarantined. It is never given a default (REL-06, REL-08).

Unknown-field policy: fields we didn't ask for are ignored (we request a fixed `fields=`
list, and the API may add new ones). Unknown *enum values* on fields that drive logic
(overallStatus) fail the record, because that's how an API change shows up (RSK-07).

Free text (title, summary, eligibility) is untrusted. The two AI-input fields are excluded
from repr so they can never reach a log line by accident.

Ref: ADR-0001 D3, D8; URS-02; RSK-07, RSK-09.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from enum import StrEnum
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError

NCT_PATTERN = r"^NCT[0-9]{8}$"  # ASCII digits only (F8)


class OverallStatus(StrEnum):
    """All 14 values from GET /api/v2/studies/enums (checked 2026-11-29)."""

    ACTIVE_NOT_RECRUITING = "ACTIVE_NOT_RECRUITING"
    COMPLETED = "COMPLETED"
    ENROLLING_BY_INVITATION = "ENROLLING_BY_INVITATION"
    NOT_YET_RECRUITING = "NOT_YET_RECRUITING"
    RECRUITING = "RECRUITING"
    SUSPENDED = "SUSPENDED"
    TERMINATED = "TERMINATED"
    WITHDRAWN = "WITHDRAWN"
    AVAILABLE = "AVAILABLE"
    NO_LONGER_AVAILABLE = "NO_LONGER_AVAILABLE"
    TEMPORARILY_NOT_AVAILABLE = "TEMPORARILY_NOT_AVAILABLE"
    APPROVED_FOR_MARKETING = "APPROVED_FOR_MARKETING"
    WITHHELD = "WITHHELD"
    UNKNOWN = "UNKNOWN"  # a real status ("not verified in 2+ years"), not missing data


class DateType(StrEnum):
    ACTUAL = "ACTUAL"
    ESTIMATED = "ESTIMATED"


KNOWN_STUDY_TYPES = frozenset({"EXPANDED_ACCESS", "INTERVENTIONAL", "OBSERVATIONAL"})
_ISO_DATE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")  # ASCII digits only (F8)


def _iso_date_text(value: Any) -> Any:
    """Only accept a `YYYY-MM-DD` string. pydantic would otherwise also turn numbers
    (Unix timestamps) or partial dates into a date, which would hide an API change."""
    if not isinstance(value, str) or not _ISO_DATE.fullmatch(value):
        raise ValueError("date must be a YYYY-MM-DD string")
    return value


IsoDate = Annotated[date, BeforeValidator(_iso_date_text)]

# Phase values from GET /api/v2/studies/enums (checked 2026-11-29).
KNOWN_PHASES = frozenset({"NA", "EARLY_PHASE1", "PHASE1", "PHASE2", "PHASE3", "PHASE4"})
UNRECOGNISED = "UNRECOGNISED"


def _known_phases(value: Any) -> Any:
    """Display-only field: an unknown or non-text value becomes a fixed token rather than
    failing the record, so raw source text never reaches output (security review F1)."""
    if not isinstance(value, (list, tuple)):
        raise ValueError("phases must be a list")
    return tuple(v if isinstance(v, str) and v in KNOWN_PHASES else UNRECOGNISED for v in value)


def _known_date_type(value: Any) -> Any:
    """Display-only field: an unknown value is dropped instead of failing the record.
    The isinstance check comes first: a list or dict is unhashable, and the TypeError from a
    set lookup would escape pydantic and stop the whole run (re-review 2026-11-29, F1)."""
    if not isinstance(value, str):
        return None
    return value if value in {t.value for t in DateType} else None


Phases = Annotated[tuple[str, ...], BeforeValidator(_known_phases)]
OptionalDateType = Annotated[DateType | None, BeforeValidator(_known_date_type)]


class Study(BaseModel):
    """One validated study. Required fields drive the sync; the rest are display only."""

    model_config = ConfigDict(frozen=True, extra="ignore", strict=False)

    nct_id: str = Field(pattern=NCT_PATTERN)
    title: str = Field(min_length=1)
    status: OverallStatus
    last_update: IsoDate
    last_update_type: OptionalDateType = None
    status_verified: str | None = Field(default=None, pattern=r"^[0-9]{4}-[0-9]{2}(-[0-9]{2})?$")
    study_type: str | None = None
    phases: Phases = ()
    sponsor: str | None = None
    conditions: tuple[str, ...] = ()
    brief_summary: str | None = Field(default=None, repr=False)
    eligibility: str | None = Field(default=None, repr=False)

    @property
    def fingerprint(self) -> str:
        """SHA-256 of `nct|status|last_update` (docs/source-api-fields.md §2.1)."""
        canonical = f"{self.nct_id}|{self.status.value}|{self.last_update.isoformat()}"
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def study_type_display(self) -> str:
        if self.study_type is None:
            return "Not given"
        return self.study_type if self.study_type in KNOWN_STUDY_TYPES else "unrecognised"


# Model field -> source path inside each `studies[]` item. Required ones come first.
FIELD_PATHS: dict[str, tuple[str, ...]] = {
    "nct_id": ("protocolSection", "identificationModule", "nctId"),
    "title": ("protocolSection", "identificationModule", "briefTitle"),
    "status": ("protocolSection", "statusModule", "overallStatus"),
    "last_update": ("protocolSection", "statusModule", "lastUpdatePostDateStruct", "date"),
    "last_update_type": ("protocolSection", "statusModule", "lastUpdatePostDateStruct", "type"),
    "status_verified": ("protocolSection", "statusModule", "statusVerifiedDate"),
    "study_type": ("protocolSection", "designModule", "studyType"),
    "phases": ("protocolSection", "designModule", "phases"),
    "sponsor": ("protocolSection", "sponsorCollaboratorsModule", "leadSponsor", "name"),
    "conditions": ("protocolSection", "conditionsModule", "conditions"),
    "brief_summary": ("protocolSection", "descriptionModule", "briefSummary"),
    "eligibility": ("protocolSection", "eligibilityModule", "eligibilityCriteria"),
}
REQUIRED = ("nct_id", "title", "status", "last_update")


def _dig(obj: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(key)
    return obj


class RecordInvalid(Exception):
    """A record failed validation. Carries only fixed codes and paths, never values."""

    def __init__(self, reason_code: str, field_path: str | None, error_type: str | None):
        super().__init__(reason_code)
        self.reason_code = reason_code
        self.field_path = field_path
        self.error_type = error_type


def parse_study(raw: Any) -> Study:
    """Map one raw API item into a Study, or raise RecordInvalid with a fixed reason code."""
    if not isinstance(raw, dict):
        raise RecordInvalid("NOT_AN_OBJECT", None, type(raw).__name__)
    values: dict[str, Any] = {}
    for name, path in FIELD_PATHS.items():
        value = _dig(raw, path)
        if value is None:
            if name in REQUIRED:
                code = "NCT_ID_MISSING" if name == "nct_id" else "REQUIRED_FIELD_MISSING"
                raise RecordInvalid(code, ".".join(path), "missing")
            continue
        if name in ("phases", "conditions") and isinstance(value, list):
            value = tuple(value)
        values[name] = value
    try:
        return Study(**values)
    except ValidationError as exc:
        first = exc.errors()[0]
        name = str(first["loc"][0]) if first.get("loc") else ""
        path = ".".join(FIELD_PATHS[name]) if name in FIELD_PATHS else None
        if name == "nct_id":
            code = "NCT_ID_INVALID"
        elif name == "status":
            code = "STATUS_UNKNOWN_VALUE"
        else:
            code = "INVALID_VALUE"
        raise RecordInvalid(code, path, str(first.get("type"))) from None


def record_sha256(raw: Any) -> str:
    """Hash of the raw record (canonical JSON), so a quarantined record can be identified."""
    # ensure_ascii=True: a lone surrogate (valid JSON, not encodable as UTF-8) is escaped
    # instead of raising UnicodeEncodeError mid-quarantine (third review 2026-11-29, F1).
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

"""Study model and quarantine: required fields, strict dates, enums, metadata-only dead-letter.

Ref: URS-02, URS-10; RSK-07, RSK-09; ADR-0001 D8; docs/source-api-fields.md;
api-client-standards REL-06, REL-08, TST-01.5.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fakes import DELETE, study  # noqa: E402

from trialwatch.models import RecordInvalid, parse_study  # noqa: E402
from trialwatch.quarantine import QuarantineWriter, validate_items  # noqa: E402


class TestParseStudy(unittest.TestCase):
    def test_valid_study_maps_fields(self):
        s = parse_study(study())
        self.assertEqual(s.nct_id, "NCT06323876")
        self.assertEqual(s.status.value, "RECRUITING")
        self.assertEqual(s.last_update.isoformat(), "2024-08-16")
        self.assertEqual(s.conditions, ("Idiopathic Pulmonary Fibrosis",))

    def test_fingerprint_matches_the_value_in_the_adr(self):
        """RSK-09: sha256('NCT06323876|RECRUITING|2024-08-16'), recorded in ADR-0001 §2b."""
        self.assertEqual(
            parse_study(study()).fingerprint,
            "cfaecdade9e2bc5e4b747efd3a28eee1dec17e14d4470db085a0b56c209d7b70",
        )

    def test_missing_optional_phases_is_fine(self):
        """205/644 live studies have no phases; optional must stay optional."""
        s = parse_study(study(designModule__phases=DELETE))
        self.assertEqual(s.phases, ())

    def test_unknown_phase_values_become_a_fixed_token(self):
        """Review F1: phases reach the summary, so unknown values never pass through."""
        s = parse_study(study(designModule__phases=["PHASE2", "PHASE-MARKER", 7]))
        self.assertEqual(s.phases, ("PHASE2", "UNRECOGNISED", "UNRECOGNISED"))

    def test_phases_of_the_wrong_type_fail_the_record(self):
        with self.assertRaises(RecordInvalid):
            parse_study(study(designModule__phases="PHASE2"))

    def test_unknown_date_type_is_dropped_not_fatal(self):
        s = parse_study(study(statusModule__lastUpdatePostDateStruct__type="GUESSED"))
        self.assertIsNone(s.last_update_type)
        self.assertEqual(s.last_update.isoformat(), "2024-08-16")

    def test_non_text_date_type_never_escapes_as_an_exception(self):
        """Re-review F1: a list or dict here used to raise an uncaught TypeError."""
        for bad in (["ACTUAL"], {"a": 1}, 5, None):
            with self.subTest(value=bad):
                s = parse_study(study(statusModule__lastUpdatePostDateStruct__type=bad))
                self.assertIsNone(s.last_update_type)

    def test_no_malformed_value_escapes_parse_study(self):
        """REL-08: whatever shape a field has, parse_study either returns or raises
        RecordInvalid, so one record can never stop the run."""
        odd_values = (["x"], {"a": 1}, 5, 1.5, True, "", None)
        fields = (
            "identificationModule__nctId",
            "identificationModule__briefTitle",
            "statusModule__overallStatus",
            "statusModule__statusVerifiedDate",
            "statusModule__lastUpdatePostDateStruct__date",
            "statusModule__lastUpdatePostDateStruct__type",
            "designModule__studyType",
            "designModule__phases",
            "sponsorCollaboratorsModule__leadSponsor__name",
            "conditionsModule__conditions",
            "descriptionModule__briefSummary",
            "eligibilityModule__eligibilityCriteria",
        )
        for path in fields:
            for value in odd_values:
                with self.subTest(field=path, value=value):
                    try:
                        parse_study(study(**{path: value}))
                    except RecordInvalid:
                        pass

    def test_unknown_study_type_is_kept_but_shown_as_unrecognised(self):
        s = parse_study(study(designModule__studyType="NEW_KIND"))
        self.assertEqual(s.study_type_display, "unrecognised")

    def test_required_field_failures_have_fixed_codes(self):
        cases = {
            "NCT_ID_MISSING": study(identificationModule__nctId=DELETE),
            "NCT_ID_INVALID": study(nct="NCT123"),
            "STATUS_UNKNOWN_VALUE": study(status="PAUSED_FOREVER"),
            "REQUIRED_FIELD_MISSING": study(identificationModule__briefTitle=DELETE),
            "INVALID_VALUE": study(last_update="2024-08"),
        }
        for code, raw in cases.items():
            with self.subTest(code=code):
                with self.assertRaises(RecordInvalid) as ctx:
                    parse_study(raw)
                self.assertEqual(ctx.exception.reason_code, code)

    def test_dates_must_be_iso_strings_not_numbers(self):
        """REL-06: a Unix timestamp must not silently become a date."""
        with self.assertRaises(RecordInvalid):
            parse_study(study(last_update=1723766400))

    def test_not_an_object(self):
        with self.assertRaises(RecordInvalid) as ctx:
            parse_study(["not", "a", "study"])
        self.assertEqual(ctx.exception.reason_code, "NOT_AN_OBJECT")

    def test_free_text_is_not_in_repr(self):
        """SEC-05: AI-input text can't reach a log line through repr()."""
        text = repr(parse_study(study(descriptionModule__briefSummary="SUMMARY-MARKER")))
        self.assertNotIn("SUMMARY-MARKER", text)


class TestValidateAndQuarantine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.writer = QuarantineWriter(self.dir, "run-1")

    def entries(self):
        if not os.path.exists(self.writer.path):
            return []
        with open(self.writer.path, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_bad_record_is_quarantined_and_run_continues(self):
        """URS-02 | URS-10 | TST-01.5: one bad record never stops the others."""
        items = [
            (0, 0, study("NCT00000001")),
            (0, 1, study("NCT00000002", status="NOT_A_STATUS")),
            (0, 2, study("NCT00000003")),
        ]
        out = validate_items(items, self.writer)
        self.assertEqual([s.nct_id for s in out.studies], ["NCT00000001", "NCT00000003"])
        self.assertEqual(out.quarantined, 1)
        self.assertEqual(out.failed, 1)
        (entry,) = self.entries()
        self.assertEqual(entry["nct_id"], "NCT00000002")
        self.assertEqual(entry["reason_code"], "STATUS_UNKNOWN_VALUE")
        self.assertEqual((entry["page_index"], entry["item_index"]), (0, 1))
        self.assertEqual(len(entry["record_sha256"]), 64)

    def test_dead_letter_holds_metadata_only_never_values(self):
        """ADR-0001 D8: no raw record and no field values in dead-letter."""
        raw = study("NCT00000009", status="INJECTED-STATUS-MARKER", title="TITLE-MARKER")
        validate_items([(1, 4, raw)], self.writer)
        with open(self.writer.path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertNotIn("INJECTED-STATUS-MARKER", text)
        self.assertNotIn("TITLE-MARKER", text)
        self.assertEqual(
            set(json.loads(text)),
            {
                "run_id",
                "ts",
                "nct_id",
                "reason_code",
                "field_path",
                "error_type",
                "record_sha256",
                "page_index",
                "item_index",
            },
        )

    def test_malformed_nct_id_is_stored_as_null(self):
        """A malformed ID is untrusted text, so it is never copied."""
        validate_items([(0, 0, study(nct="IGNORE-ME-MARKER"))], self.writer)
        (entry,) = self.entries()
        self.assertIsNone(entry["nct_id"])
        self.assertEqual(entry["reason_code"], "NCT_ID_INVALID")

    def test_duplicate_nct_in_source_is_dropped_and_counted(self):
        items = [(0, 0, study("NCT00000001")), (1, 0, study("NCT00000001"))]
        out = validate_items(items, self.writer)
        self.assertEqual(len(out.studies), 1)
        self.assertEqual(out.duplicates, 1)
        self.assertEqual(out.reasons, {"SOURCE_DUPLICATE": 1})

    def test_lone_surrogate_record_is_quarantined_not_crashed(self):
        """Third review F1: a lone surrogate (valid JSON) used to raise UnicodeEncodeError."""
        raw = json.loads('{"protocolSection": {"identificationModule": {"nctId": "\\ud800"}}}')
        out = validate_items([(0, 0, raw)], self.writer)
        self.assertEqual(out.quarantined, 1)
        (entry,) = self.entries()
        self.assertEqual(len(entry["record_sha256"]), 64)
        self.assertIsNone(entry["nct_id"])

    def test_quarantine_file_is_append_only(self):
        validate_items([(0, 0, study(nct="bad1"))], self.writer)
        validate_items([(0, 1, study(nct="bad2"))], self.writer)
        self.assertEqual(len(self.entries()), 2)


if __name__ == "__main__":
    unittest.main()

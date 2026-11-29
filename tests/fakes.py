"""Test doubles for the ClinicalTrials.gov client. No network.

Fixture shapes follow the live API v2 response checked on 2026-11-29
(docs/source-api-fields.md). Values are synthetic except where a test says otherwise.
"""

from __future__ import annotations

import copy
import json

from requests.structures import CaseInsensitiveDict


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None, raw=None):
        self.status_code = status
        self.headers = CaseInsensitiveDict(headers or {"Content-Type": "application/json"})
        if raw is not None:
            self.content = raw
        else:
            self.content = json.dumps(body if body is not None else {}).encode("utf-8")
        self.closed = False
        self.chunk_error = None  # an exception to raise while streaming the body

    def iter_content(self, chunk_size=1):
        for start in range(0, len(self.content), chunk_size):
            if self.chunk_error is not None:
                raise self.chunk_error
            yield self.content[start : start + chunk_size]

    def close(self):
        self.closed = True


class FakeSession:
    """Returns scripted responses in order. An Exception in the script is raised instead."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []
        self.headers = {}
        self.trust_env = True

    def get(self, url, params=None, timeout=None, allow_redirects=True, stream=False):
        self.calls.append(
            {
                "url": url,
                "params": dict(params or {}),
                "timeout": timeout,
                "allow_redirects": allow_redirects,
                "stream": stream,
            }
        )
        if not self.script:
            raise AssertionError("unexpected extra request")
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def study(
    nct="NCT06323876",
    title="A synthetic study title",
    status="RECRUITING",
    last_update="2024-08-16",
    **overrides,
):
    raw = {
        "protocolSection": {
            "identificationModule": {"nctId": nct, "briefTitle": title},
            "statusModule": {
                "overallStatus": status,
                "statusVerifiedDate": "2024-08",
                "lastUpdatePostDateStruct": {"date": last_update, "type": "ACTUAL"},
            },
            "designModule": {"studyType": "OBSERVATIONAL"},
            "sponsorCollaboratorsModule": {"leadSponsor": {"name": "Synthetic Sponsor"}},
            "conditionsModule": {"conditions": ["Idiopathic Pulmonary Fibrosis"]},
            "descriptionModule": {"briefSummary": "Synthetic summary text."},
            "eligibilityModule": {"eligibilityCriteria": "Synthetic eligibility text."},
        }
    }
    for path, value in overrides.items():
        node = raw["protocolSection"]
        *parents, leaf = path.split("__")
        for key in parents:
            node = node.setdefault(key, {})
        if value is DELETE:
            node.pop(leaf, None)
        else:
            node[leaf] = value
    return copy.deepcopy(raw)


DELETE = object()


def version(ts="2026-11-27T10:00:05"):
    return FakeResponse(body={"apiVersion": "2.0.5", "dataTimestamp": ts})


def page(studies, total=None, next_page=None):
    body = {"studies": studies}
    if total is not None:
        body["totalCount"] = total
    if next_page is not None:
        body["nextPageToken"] = next_page
    return FakeResponse(body=body)

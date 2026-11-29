# Data classification note — TrialWatch

> **AI-assisted draft** (POL-VAL-001 §7.7). Not reviewed or approved.

All study data in this practice project is **public**. It comes from ClinicalTrials.gov, which
publishes registry records openly, and contains no patient-level or personal health data. The
GitHub Issues built from it, the audit log and the dead-letter entries hold only that public data
plus identifiers, hashes and counts, so they are **internal**, not confidential. The one
**confidential** item is the sandbox service-account token, along with the optional Claude API
key. They live only in the gitignored `.env` file and the process environment (URS-15, RSK-03).
At Qureight the picture would change: the HiBob, Box and Zendesk sources would carry employee
personal data, confidential trial documents and imaging, and possibly pseudonymised patient
data. That would make the synced records and the audit trail confidential or personal data,
raise the system to the **High** tier under POL-VAL-001 §5.2, and trigger a mandatory QA
escalation for scope change (§9.8). It would also raise questions this design doesn't answer
yet: whether study text may be sent to an external LLM at all, data residency, retention, and
encrypting the audit log and dead-letter files at rest.

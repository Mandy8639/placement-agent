"""Assemble an ACORD-style submission from extracted fields.

Hard rule: assembly only uses fields the extractor marked "ok". A
required field that is missing or abstained BLOCKS the submission and
produces a broker query naming exactly what is needed. No value is
ever fabricated, defaulted, or carried over from a conflicting source.
"""
from __future__ import annotations

import hashlib
import json

from .corpus import REQUIRED_FIELDS


def assemble(case_id: str, extraction: dict) -> dict:
    fields = extraction["fields"]
    missing = [f for f in REQUIRED_FIELDS if fields[f]["status"] != "ok"]
    if missing:
        return {
            "status": "blocked",
            "case_id": case_id,
            "missing_fields": missing,
            "broker_query": (
                "Before we can assemble the submission for case "
                f"{case_id}, please confirm: "
                + "; ".join(
                    f"{f} ({fields[f]['status']}"
                    + (f" - {fields[f].get('reason')})"
                       if fields[f].get("reason") else ")")
                    for f in missing
                )
                + ". We will not guess these values."
            ),
            "submission": None,
            "submission_hash": None,
        }
    submission = {f: fields[f]["value"] for f in fields
                  if fields[f]["status"] == "ok"}
    canonical = json.dumps(submission, sort_keys=True)
    return {
        "status": "assembled",
        "case_id": case_id,
        "missing_fields": [],
        "broker_query": None,
        "submission": submission,
        "submission_hash": hashlib.sha256(canonical.encode()).hexdigest(),
    }

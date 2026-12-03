"""Intake: fold an email thread + documents into one case record."""
from __future__ import annotations


def ingest(case: dict) -> dict:
    emails = case.get("emails", [])
    documents = case.get("documents", [])
    return {
        "case_id": case["case_id"],
        "email_count": len(emails),
        "document_count": len(documents),
        "source_ids": [e["id"] for e in emails] + [d["id"] for d in documents],
        "ready": len(emails) > 0 and len(documents) > 0,
    }

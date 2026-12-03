"""Grounded Q&A over a client file.

Answers come only from extracted fields that carry a citation, or from
the quote ledger. If the underlying field was abstained on or is not
in the file, the answer is an abstention — the assistant says what it
does not know instead of filling the gap.
"""
from __future__ import annotations

import re

from .store import Store

_FIELD_ALIASES = {
    "annual_revenue": ["revenue", "annual revenue", "sales"],
    "annual_payroll": ["payroll"],
    "num_employees": ["employees", "headcount", "staff"],
    "fein": ["fein", "tax id", "ein"],
    "address": ["address", "located"],
    "prior_carrier": ["prior carrier", "current carrier", "incumbent"],
    "prior_premium": ["prior premium", "current premium", "paying now"],
    "coverage_limit": ["coverage limit", "limit"],
    "deductible": ["deductible"],
    "effective_date": ["effective date", "start date", "renewal date"],
    "claims_last_3y": ["claims", "loss history"],
    "years_in_business": ["years in business", "how long"],
    "class_code": ["class code"],
    "business_name": ["business name", "insured name"],
}


def _format(field: str, value) -> str:
    if isinstance(value, int) and field in {
        "annual_revenue", "annual_payroll", "prior_premium",
        "coverage_limit", "deductible",
    }:
        return f"${value:,}"
    return str(value)


def answer(store: Store, case_id: str, question: str) -> dict:
    extraction = store.get_checkpoint(case_id, "extract")
    if extraction is None:
        return {"answer": None, "abstained": True,
                "reason": "case has not been extracted yet",
                "citations": []}
    q = question.lower()

    # The file holds business placement data only. Questions about a
    # person (their home address, personal contact details, salary...)
    # are out of scope for the file, however they are phrased — answer
    # with an abstention, not with the business's own address.
    personal_markers = [
        "home address", "personal phone", "personal email", "ceo",
        "owner", "founder", "spouse", "salary", "date of birth",
        "social security", "ssn",
    ]
    if any(m in q for m in personal_markers):
        return {"answer": None, "abstained": True,
                "reason": "that is personal information and is not in "
                          "the client file",
                "citations": []}

    if "quote" in q or "premium" in q and "prior" not in q and "current" not in q:
        ledger = store.quote_ledger(case_id)
        if ledger:
            lines = [
                f"{row['carrier']}: ${row['quote']['annual_premium']:,.2f}/yr"
                for row in ledger
            ]
            return {
                "answer": "Carrier quotes on file — " + "; ".join(lines) + ".",
                "abstained": False,
                "citations": [f"quote-ledger:{row['idempotency_key']}"
                              for row in ledger],
            }

    for field, aliases in _FIELD_ALIASES.items():
        if any(a in q for a in aliases):
            info = extraction["fields"][field]
            if info["status"] == "ok":
                return {
                    "answer": f"{field.replace('_', ' ').title()}: "
                              f"{_format(field, info['value'])}.",
                    "abstained": False,
                    "citations": [f"{info['source']}: \"{info['snippet']}\""],
                }
            return {
                "answer": None, "abstained": True,
                "reason": (f"{field} is {info['status']} in this file"
                           + (f" ({info.get('reason')})"
                              if info.get("reason") else "")
                           + "; I won't guess it."),
                "citations": [],
            }

    if re.search(r"\b(who|what|where|when|how many|how much)\b", q):
        return {"answer": None, "abstained": True,
                "reason": "that is not in the client file",
                "citations": []}
    return {"answer": None, "abstained": True,
            "reason": "I can only answer from the client file, and that "
                      "is not in it",
            "citations": []}

"""Carrier quote gateway simulator with idempotency keys.

Every quote request carries an idempotency key derived from
(case, carrier, submission hash). The store's quote ledger is the
external record: a row exists only if a request actually went out.
Re-running the quote stage, resubmitting the same submission, or
retrying after a crash therefore produces exactly one request per
carrier — the ledger insert either creates the row (request sent)
or finds the key already present (no request sent, stored quote
returned).
"""
from __future__ import annotations

import hashlib

from .corpus import CARRIERS
from .store import Store

# Deterministic rating rules per carrier: base rate per $1,000 of
# coverage limit, scaled by class-code risk band and claims history.
_CLASS_BAND = {"0": 0.9, "3": 1.4, "4": 1.1, "5": 1.2, "8": 1.0, "9": 1.15}
_CARRIER_BASE = {
    "Meridian Mutual": 11.50,
    "Harborline Insurance": 12.25,
    "Summit Casualty": 10.90,
}


def idempotency_key(case_id: str, carrier: str, submission_hash: str) -> str:
    raw = f"{case_id}|{carrier}|{submission_hash}"
    return "q_" + hashlib.sha256(raw.encode()).hexdigest()[:32]


def rate_quote(carrier: str, submission: dict) -> dict:
    band = _CLASS_BAND.get(submission["class_code"][0], 1.0)
    claims = submission.get("claims_last_3y") or 0
    units = submission["coverage_limit"] / 1000.0
    premium = _CARRIER_BASE[carrier] * units * band * (1 + 0.07 * claims)
    premium += submission["annual_payroll"] * 0.0011
    return {
        "carrier": carrier,
        "annual_premium": round(premium, 2),
        "coverage_limit": submission["coverage_limit"],
        "deductible": submission.get("deductible"),
        "effective_date": submission["effective_date"],
        "status": "quoted",
    }


def request_quotes(store: Store, case_id: str, submission: dict,
                   submission_hash: str,
                   crash_after_first: bool = False) -> dict:
    """Request one quote per carrier, exactly once. Returns the quotes
    and how many NEW external requests this call actually made."""
    quotes = []
    new_requests = 0
    for carrier in CARRIERS:
        key = idempotency_key(case_id, carrier, submission_hash)
        existing = store.get_quote(key)
        if existing is not None:
            quotes.append(existing)
            continue
        quote = rate_quote(carrier, submission)
        if store.insert_quote_request(key, case_id, carrier,
                                      submission_hash, quote):
            new_requests += 1
            quotes.append(quote)
            store.audit(case_id, "quote_requested",
                        {"carrier": carrier, "key": key})
            if crash_after_first:
                raise SimulatedCrash(
                    "worker killed mid-quote-stage, after first carrier")
        else:  # lost a race; the stored quote is the one true quote
            quotes.append(store.get_quote(key))
    return {"quotes": quotes, "new_requests": new_requests,
            "carriers": len(CARRIERS)}


class SimulatedCrash(Exception):
    """Raised to simulate a worker dying mid-stage in durability tests."""

"""The human gate (pattern from Reliable Gate).

Nothing sends without an explicit, recorded human approval, and an
approval is only accepted for a complete, assembled submission.
Sending executes exactly once: the sends table's primary key makes a
second execution impossible to record, and repeat calls report the
original send instead of sending again.
"""
from __future__ import annotations

from .store import Store


class GateError(Exception):
    pass


def approve(store: Store, case_id: str, approver: str) -> dict:
    assembly = store.get_checkpoint(case_id, "assemble")
    if assembly is None or assembly.get("status") != "assembled":
        store.audit(case_id, "approval_refused",
                    {"reason": "submission not assembled/complete"})
        raise GateError(
            "cannot approve: submission is not assembled "
            "(blocked or incomplete submissions cannot be approved)")
    if store.get_send(case_id) is not None:
        raise GateError("cannot approve: case already sent")
    created = store.add_approval(case_id, approver)
    store.audit(case_id, "approved" if created else "approve_duplicate",
                {"approver": approver})
    approval = store.get_approval(case_id)
    return {"case_id": case_id, "approver": approval["approver"],
            "approved_at": approval["approved_at"],
            "duplicate": not created}


def send(store: Store, case_id: str) -> dict:
    if store.get_approval(case_id) is None:
        store.audit(case_id, "send_refused",
                    {"reason": "no human approval on record"})
        raise GateError("cannot send: no human approval on record")
    assembly = store.get_checkpoint(case_id, "assemble")
    if assembly is None or assembly.get("status") != "assembled":
        raise GateError("cannot send: submission not assembled")
    quotes = store.get_checkpoint(case_id, "quote") or {}
    detail = {
        "submission_hash": assembly["submission_hash"],
        "carriers_notified": [q["carrier"] for q in quotes.get("quotes", [])],
    }
    created = store.record_send(case_id, detail)
    if created:
        store.audit(case_id, "sent", detail)
        store.set_status(case_id, "sent")
        return {"case_id": case_id, "status": "sent", "detail": detail,
                "duplicate": False}
    prior = store.get_send(case_id)
    store.audit(case_id, "send_duplicate_prevented", {})
    return {"case_id": case_id, "status": "sent", "detail": prior["detail"],
            "duplicate": True}

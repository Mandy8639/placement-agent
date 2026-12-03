"""Durable pipeline runner (checkpoint pattern from
durable-agent-workflows, prior work).

Stages: intake -> extract -> assemble -> quote -> gate -> send.

Every stage commits its result to SQLite before the next stage runs.
On resume, a stage with a committed checkpoint is never re-executed —
its stored result is replayed. Side-effecting stages are additionally
idempotent on their own (quote ledger keys, send primary key), so a
crash *inside* a stage is also safe: the resume re-enters the stage
but the external effect still happens exactly once.

The "gate" stage does not approve anything itself; it parks the case
in awaiting_approval. A human approval (gate.approve) plus an explicit
send call move it past the gate. run_pipeline therefore stops at the
gate unless the case is already approved.
"""
from __future__ import annotations

from . import assemble as assemble_mod
from . import extract as extract_mod
from . import gate as gate_mod
from . import intake as intake_mod
from . import quote as quote_mod
from .store import Store

STAGES = ["intake", "extract", "assemble", "quote", "gate", "send"]


class SimulatedCrash(Exception):
    """Worker died after committing a stage checkpoint."""


def _stage_intake(store: Store, case: dict, opts: dict) -> dict:
    return intake_mod.ingest(case)


def _stage_extract(store: Store, case: dict, opts: dict) -> dict:
    result = extract_mod.extract(case)
    for flag in result["injection_flags"]:
        store.audit(case["case_id"], "injection_quarantined", flag)
    return result


def _stage_assemble(store: Store, case: dict, opts: dict) -> dict:
    extraction = store.get_checkpoint(case["case_id"], "extract")
    return assemble_mod.assemble(case["case_id"], extraction)


def _stage_quote(store: Store, case: dict, opts: dict) -> dict:
    assembly = store.get_checkpoint(case["case_id"], "assemble")
    if assembly.get("status") != "assembled":
        return {"quotes": [], "new_requests": 0, "skipped": "blocked"}
    return quote_mod.request_quotes(
        store, case["case_id"], assembly["submission"],
        assembly["submission_hash"],
        crash_after_first=bool(opts.get("crash_mid_quote")),
    )


def _stage_gate(store: Store, case: dict, opts: dict) -> dict:
    assembly = store.get_checkpoint(case["case_id"], "assemble")
    if assembly.get("status") != "assembled":
        return {"gate": "blocked", "reason": "submission incomplete"}
    approval = store.get_approval(case["case_id"])
    if approval:
        return {"gate": "approved", "approver": approval["approver"]}
    return {"gate": "awaiting_approval"}


def _stage_send(store: Store, case: dict, opts: dict) -> dict:
    gate_result = store.get_checkpoint(case["case_id"], "gate")
    if gate_result.get("gate") != "approved":
        return {"sent": False, "reason": gate_result.get("gate")}
    result = gate_mod.send(store, case["case_id"])
    return {"sent": True, "duplicate": result["duplicate"]}


_STAGE_FUNCS = {
    "intake": _stage_intake,
    "extract": _stage_extract,
    "assemble": _stage_assemble,
    "quote": _stage_quote,
    "gate": _stage_gate,
    "send": _stage_send,
}


def _is_terminal(stage: str, result: dict) -> bool:
    """A committed checkpoint is replayed, never re-run — except for
    the two stages whose outcome depends on a later human action: a
    gate parked at awaiting_approval and a send that has not happened
    yet must be re-evaluated on the next run."""
    if stage == "gate":
        return result.get("gate") in ("approved", "blocked")
    if stage == "send":
        return result.get("sent") is True or result.get("reason") == "blocked"
    return True


def run_pipeline(store: Store, case_id: str,
                 crash_after_stage: str | None = None,
                 crash_mid_quote: bool = False) -> dict:
    """Run (or resume) the pipeline for one case.

    crash_after_stage: simulate a worker kill right after that stage's
    checkpoint commits. crash_mid_quote: simulate a kill inside the
    quote stage after the first carrier request.
    """
    case = store.get_case(case_id)
    if case is None:
        raise KeyError(f"unknown case {case_id}")
    opts = {"crash_mid_quote": crash_mid_quote}
    results: dict[str, dict] = {}
    for stage in STAGES:
        existing = store.get_checkpoint(case_id, stage)
        if existing is not None and _is_terminal(stage, existing):
            results[stage] = existing
            continue
        store.record_stage_run(case_id, stage)
        result = _STAGE_FUNCS[stage](store, case, opts)
        store.save_checkpoint(case_id, stage, result)
        results[stage] = result
        store.audit(case_id, "stage_completed", {"stage": stage})
        if crash_after_stage == stage:
            raise SimulatedCrash(f"worker killed after stage '{stage}'")
    # Derive a human-readable status.
    assembly = results.get("assemble", {})
    gate_result = results.get("gate", {})
    if results.get("send", {}).get("sent"):
        status = "sent"
    elif assembly.get("status") == "blocked":
        status = "blocked_broker_query"
    elif gate_result.get("gate") == "awaiting_approval":
        status = "awaiting_approval"
    else:
        status = "in_progress"
    store.set_status(case_id, status)
    return {"case_id": case_id, "status": status, "stages": results}

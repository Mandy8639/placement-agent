"""Seed a demo database from the synthetic corpus.

Ten corpus cases are pushed through the pipeline in different states
so the dashboard shows the full board: some sent, some waiting at the
gate, one blocked on a broker query (fields withheld from its file),
one mid-flight.
"""
from __future__ import annotations

import copy

from . import gate, workflow
from .corpus import BUSINESS_SPECS, build_case
from .store import Store


def seed_demo(store: Store) -> dict:
    summary = {}
    for i, spec in enumerate(BUSINESS_SPECS):
        spec = copy.deepcopy(spec)
        cid = spec["case_id"]
        # case-007: payroll doc withheld -> payroll/employees missing,
        # assembly blocks and a broker query is issued.
        if cid == "case-007":
            spec["missing"] = ["annual_payroll", "num_employees"]
        # case-003: broker "correction" conflicts with the documents ->
        # revenue abstains, assembly blocks.
        if cid == "case-003":
            spec["conflicts"] = {"annual_revenue": 975000}
        case, truth = build_case(spec)
        store.put_case(case, truth)
        state = workflow.run_pipeline(store, cid)
        # First five complete cases get a human approval + send.
        if i < 5 and state["status"] == "awaiting_approval":
            gate.approve(store, cid, approver="dana@brokerage.example")
            state = workflow.run_pipeline(store, cid)
        summary[cid] = state["status"]
    return summary

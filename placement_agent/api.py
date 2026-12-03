"""FastAPI service over the placement pipeline.

Run:  uvicorn placement_agent.api:app --port 8000
Storage is a local SQLite file (placement.db by default). The schema
is relational and Postgres-shaped, but the storage is SQLite and is
labelled as such.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import gate, qa, workflow
from .demo import seed_demo
from .store import Store

DB_PATH = os.environ.get("PLACEMENT_DB", "placement.db")
_store: Store | None = None


def get_store() -> Store:
    global _store
    if _store is None:
        _store = Store(DB_PATH)
        if not _store.list_cases():
            seed_demo(_store)
    return _store


app = FastAPI(title="Placement Agent API")
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
    allow_headers=["*"],
)


def _case_view(store: Store, case: dict) -> dict:
    cid = case["case_id"]
    checkpoints = store.checkpoints(cid)
    return {
        "case_id": cid,
        "business_name": case.get("business_name_hint"),
        "status": case.get("status", "new"),
        "stages": {s: ("done" if s in checkpoints else "pending")
                   for s in workflow.STAGES},
        "stage_results": checkpoints,
        "approval": store.get_approval(cid),
        "send": store.get_send(cid),
    }


@app.get("/api/cases")
def list_cases():
    store = get_store()
    return [_case_view(store, c) for c in store.list_cases()]


@app.get("/api/cases/{case_id}")
def get_case(case_id: str):
    store = get_store()
    case = store.get_case(case_id)
    if case is None:
        raise HTTPException(404, "unknown case")
    view = _case_view(store, case)
    view["emails"] = case["emails"]
    view["documents"] = case["documents"]
    return view


@app.get("/api/cases/{case_id}/extraction")
def get_extraction(case_id: str):
    store = get_store()
    extraction = store.get_checkpoint(case_id, "extract")
    if extraction is None:
        raise HTTPException(404, "case not extracted")
    return extraction


@app.get("/api/quotes")
def list_quotes():
    return get_store().quote_ledger()


@app.get("/api/approvals")
def list_approvals():
    store = get_store()
    pending = []
    for case in store.list_cases():
        cid = case["case_id"]
        gate_cp = store.get_checkpoint(cid, "gate")
        if gate_cp and gate_cp.get("gate") == "awaiting_approval":
            assembly = store.get_checkpoint(cid, "assemble") or {}
            pending.append({
                "case_id": cid,
                "business_name": case.get("business_name_hint"),
                "submission_hash": assembly.get("submission_hash"),
                "quotes": (store.get_checkpoint(cid, "quote") or {})
                          .get("quotes", []),
            })
    return pending


class ApproveBody(BaseModel):
    approver: str = "dana@brokerage.example"


@app.post("/api/cases/{case_id}/approve")
def approve_case(case_id: str, body: ApproveBody):
    store = get_store()
    try:
        result = gate.approve(store, case_id, body.approver)
    except gate.GateError as e:
        raise HTTPException(409, str(e))
    workflow.run_pipeline(store, case_id)  # advance through the gate
    return result


@app.get("/api/audit")
def list_audit(case_id: str | None = None):
    return get_store().list_audit(case_id)


class AskBody(BaseModel):
    question: str


@app.post("/api/cases/{case_id}/ask")
def ask_case(case_id: str, body: AskBody):
    return qa.answer(get_store(), case_id, body.question)


@app.get("/api/eval")
def get_eval():
    path = Path(__file__).resolve().parent.parent / "eval" / "results.json"
    if not path.exists():
        raise HTTPException(404, "eval has not been run")
    return json.loads(path.read_text())

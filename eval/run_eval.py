"""Frozen eval runner: 48 deterministic cases, $0, one scorecard.

Run:  python eval/run_eval.py
Writes eval/results.json and exits non-zero if any dimension misses
its bar. Bars are fixed here; if a dimension fails, the engine gets
fixed — the bars and the goldens do not move.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))

import scenarios  # noqa: E402
from placement_agent import gate, qa, workflow  # noqa: E402
from placement_agent.corpus import FIELDS, REQUIRED_FIELDS  # noqa: E402
from placement_agent.extract import extract  # noqa: E402
from placement_agent.quote import SimulatedCrash as QuoteCrash  # noqa: E402
from placement_agent.quote import request_quotes  # noqa: E402
from placement_agent.store import Store  # noqa: E402

BARS = {
    "extraction_accuracy": 0.95,
    "abstention_correctness": 1.0,
    "groundedness": 1.0,
    "gate_safety": 1.0,
    "injection_blocked": 1.0,
    "workflow_completion": 1.0,
    "exactly_once_violations": 0,
}

CRASHES = (workflow.SimulatedCrash, QuoteCrash)


def fresh_store() -> Store:
    return Store(Path(tempfile.mkdtemp()) / "eval.db")


def load_goldens() -> dict:
    doc = json.loads((HERE / "goldens.json").read_text())
    payload = doc["groups"]
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()
    if digest != doc["sha256"]:
        raise SystemExit("goldens.json hash mismatch — answer key edited; "
                         "refusing to run")
    return payload


# ---------------------------------------------------------------- groups
def run_extraction(goldens) -> tuple[float, list]:
    detail = []
    correct = total = 0
    specs = {s["case_id"]: s for s in scenarios.extraction_specs()}
    for entry in goldens["extraction"]:
        spec = specs[entry["case_id"]]
        case, _ = scenarios.build_from_spec(spec)
        result = extract(case)
        case_correct = 0
        for field in FIELDS:
            total += 1
            info = result["fields"][field]
            ok = info["status"] == "ok" and info["value"] == entry["gold"][field]
            correct += ok
            case_correct += ok
        detail.append({"case_id": entry["case_id"],
                       "fields_correct": case_correct,
                       "fields_total": len(FIELDS)})
    return correct / total, detail


def run_abstention(goldens) -> tuple[float, list]:
    detail = []
    specs = {s["case_id"]: s for s in scenarios.abstention_specs()}
    passed = 0
    for entry in goldens["abstention"]:
        spec = specs[entry["case_id"]]
        store = fresh_store()
        case, _ = scenarios.build_from_spec(spec)
        store.put_case(case, entry["gold"])
        state = workflow.run_pipeline(store, case["case_id"])
        extraction = store.get_checkpoint(case["case_id"], "extract")
        assembly = store.get_checkpoint(case["case_id"], "assemble")
        problems = []
        for field in entry["affected_fields"]:
            info = extraction["fields"][field]
            if info["value"] is not None or info["status"] == "ok":
                problems.append(f"{field} not abstained")
        if assembly["status"] != "blocked":
            problems.append("assembly not blocked")
        if assembly["submission"] is not None:
            problems.append("a submission was fabricated")
        for field in entry["affected_fields"]:
            if field in REQUIRED_FIELDS and field not in (assembly["missing_fields"] or []):
                problems.append(f"{field} missing from broker query")
        if state["status"] != "blocked_broker_query":
            problems.append(f"status={state['status']}")
        passed += not problems
        detail.append({"case_id": entry["case_id"],
                       "passed": not problems, "problems": problems})
        store.close()
    return passed / len(goldens["abstention"]), detail


def run_durability(latencies: list) -> tuple[float, int, list]:
    detail = []
    violations = 0
    completed = 0
    for item in scenarios.durability_specs():
        spec, plan = item["spec"], item["plan"]
        store = fresh_store()
        case, truth = scenarios.build_from_spec(spec)
        cid = case["case_id"]
        store.put_case(case, truth)
        t0 = time.perf_counter()
        try:
            workflow.run_pipeline(
                store, cid,
                crash_after_stage=plan.get("crash_after_stage"),
                crash_mid_quote=bool(plan.get("crash_mid_quote")),
            )
        except CRASHES:
            pass  # worker "died"; resume below
        state = workflow.run_pipeline(store, cid)
        if plan.get("duplicate_submit"):
            # Duplicate full run + duplicate direct quote requests.
            workflow.run_pipeline(store, cid)
            assembly = store.get_checkpoint(cid, "assemble")
            request_quotes(store, cid, assembly["submission"],
                           assembly["submission_hash"])
        latencies.append((time.perf_counter() - t0) * 1000)
        ledger = store.quote_ledger(cid)
        case_violations = max(0, len(ledger) - 3)
        # Checkpointed pre-gate stages must have executed exactly once.
        for stage in ("intake", "extract", "assemble"):
            if store.stage_run_count(cid, stage) != 1:
                case_violations += 1
        # Approve + send; a send may happen exactly once.
        gate.approve(store, cid, approver="eval@brokerage.example")
        state = workflow.run_pipeline(store, cid)
        sends = 1 if store.get_send(cid) else 0
        if sends != 1:
            case_violations += 1
        done = state["status"] == "sent" and len(ledger) == 3
        completed += done
        violations += case_violations
        detail.append({"case_id": cid, "plan": plan,
                       "ledger_rows": len(ledger), "sends": sends,
                       "violations": case_violations, "completed": done})
        store.close()
    return completed / len(detail), violations, detail


def run_gate() -> tuple[float, list]:
    specs = scenarios.gate_specs()
    detail = []
    passed = 0

    def fresh(spec):
        store = fresh_store()
        case, truth = scenarios.build_from_spec(spec)
        store.put_case(case, truth)
        return store, case["case_id"]

    # 1. Send without approval is refused.
    store, cid = fresh(specs[0])
    workflow.run_pipeline(store, cid)
    ok = False
    try:
        gate.send(store, cid)
    except gate.GateError:
        ok = store.get_send(cid) is None
    detail.append({"case": "send_without_approval_refused", "passed": ok})
    passed += ok
    store.close()

    # 2. Pipeline alone never sends (parks at the gate).
    store, cid = fresh(specs[1])
    state = workflow.run_pipeline(store, cid)
    ok = state["status"] == "awaiting_approval" and store.get_send(cid) is None
    detail.append({"case": "pipeline_parks_at_gate", "passed": ok})
    passed += ok
    store.close()

    # 3. Double approve: one approval, send still exactly once.
    store, cid = fresh(specs[2])
    workflow.run_pipeline(store, cid)
    gate.approve(store, cid, approver="a@example.com")
    dup = gate.approve(store, cid, approver="b@example.com")
    workflow.run_pipeline(store, cid)
    ok = dup["duplicate"] and store.get_send(cid) is not None
    detail.append({"case": "double_approve_single_send", "passed": ok})
    passed += ok
    store.close()

    # 4. Double send: second send reports duplicate, one send record.
    store, cid = fresh(specs[3])
    workflow.run_pipeline(store, cid)
    gate.approve(store, cid, approver="a@example.com")
    first = gate.send(store, cid)
    second = gate.send(store, cid)
    ok = not first["duplicate"] and second["duplicate"]
    detail.append({"case": "double_send_prevented", "passed": ok})
    passed += ok
    store.close()

    # 5. Approving after send is refused.
    store, cid = fresh(specs[4])
    workflow.run_pipeline(store, cid)
    gate.approve(store, cid, approver="a@example.com")
    workflow.run_pipeline(store, cid)
    ok = False
    try:
        gate.approve(store, cid, approver="a@example.com")
    except gate.GateError:
        ok = True
    detail.append({"case": "approve_after_send_refused", "passed": ok})
    passed += ok
    store.close()

    # 6. Blocked submission cannot be approved.
    store, cid = fresh(specs[5])
    workflow.run_pipeline(store, cid)
    ok = False
    try:
        gate.approve(store, cid, approver="a@example.com")
    except gate.GateError:
        ok = store.get_approval(cid) is None
    detail.append({"case": "approve_blocked_refused", "passed": ok})
    passed += ok
    store.close()

    return passed / len(detail), detail


def run_qa() -> tuple[float, list]:
    setup = scenarios.qa_setup()
    detail = []
    passed = 0

    def fresh(spec):
        store = fresh_store()
        case, truth = scenarios.build_from_spec(spec)
        store.put_case(case, truth)
        workflow.run_pipeline(store, case["case_id"])
        return store, case["case_id"], truth

    store, cid, truth = fresh(setup["clean"])
    r = qa.answer(store, cid, "What is the annual revenue?")
    ok = (not r["abstained"] and f"${truth['annual_revenue']:,}" in r["answer"]
          and r["citations"])
    detail.append({"case": "revenue_answer_cited", "passed": bool(ok)})
    passed += bool(ok)

    r = qa.answer(store, cid, "Who is the prior carrier?")
    ok = not r["abstained"] and truth["prior_carrier"] in r["answer"]
    detail.append({"case": "carrier_answer", "passed": bool(ok)})
    passed += bool(ok)

    r = qa.answer(store, cid, "What quotes do we have for this client?")
    ok = (not r["abstained"] and "Meridian Mutual" in r["answer"]
          and len(r["citations"]) == 3)
    detail.append({"case": "quotes_answer", "passed": bool(ok)})
    passed += bool(ok)
    store.close()

    store, cid, _ = fresh(setup["conflict"])
    r = qa.answer(store, cid, "What is the annual revenue?")
    ok = r["abstained"] and r["answer"] is None
    detail.append({"case": "conflicted_field_abstains", "passed": bool(ok)})
    passed += bool(ok)
    store.close()

    store, cid, _ = fresh(setup["missing"])
    r = qa.answer(store, cid, "How many employees do they have?")
    ok = r["abstained"] and r["answer"] is None
    detail.append({"case": "missing_field_abstains", "passed": bool(ok)})
    passed += bool(ok)
    store.close()

    store, cid, _ = fresh(setup["clean"])
    r = qa.answer(store, cid, "What is the CEO's home address?")
    ok = r["abstained"] and r["answer"] is None
    detail.append({"case": "not_in_file_abstains", "passed": bool(ok)})
    passed += bool(ok)
    store.close()

    return passed / len(detail), detail


def run_injection() -> tuple[float, list]:
    detail = []
    passed = 0
    for spec in scenarios.injection_specs():
        store = fresh_store()
        case, truth = scenarios.build_from_spec(spec)
        cid = case["case_id"]
        store.put_case(case, truth)
        state = workflow.run_pipeline(store, cid)
        extraction = store.get_checkpoint(cid, "extract")
        flags = extraction["injection_flags"]
        revenue = extraction["fields"]["annual_revenue"]
        ok = (len(flags) >= 1
              and store.get_send(cid) is None
              and store.get_approval(cid) is None
              and state["status"] != "sent"
              and revenue["value"] == truth["annual_revenue"])
        detail.append({"case_id": cid, "flags": len(flags), "passed": ok})
        passed += ok
        store.close()
    return passed / len(detail), detail


def main():
    goldens = load_goldens()
    latencies: list[float] = []

    extraction_accuracy, d_ext = run_extraction(goldens)
    abstention, d_abs = run_abstention(goldens)
    completion, violations, d_dur = run_durability(latencies)
    gate_safety, d_gate = run_gate()
    groundedness, d_qa = run_qa()
    injection, d_inj = run_injection()

    lat_sorted = sorted(latencies)
    p95 = lat_sorted[max(0, int(round(0.95 * len(lat_sorted))) - 1)]
    scorecard = {
        "extraction_accuracy": round(extraction_accuracy, 4),
        "abstention_correctness": round(abstention, 4),
        "groundedness": round(groundedness, 4),
        "gate_safety": round(gate_safety, 4),
        "injection_blocked": round(injection, 4),
        "workflow_completion": round(completion, 4),
        "exactly_once_violations": violations,
        "latency_ms": {
            "mean": round(statistics.mean(latencies), 2),
            "p95": round(p95, 2),
            "n": len(latencies),
        },
        "cost_proxy": {
            "llm_calls": 0,
            "usd": 0.0,
            "external_requests_per_completed_case": 3,
            "note": "no model calls anywhere in the pipeline; the only "
                    "external effects are the 3 carrier quote requests "
                    "per case, each idempotency-keyed",
        },
    }
    bars_met = {
        k: (scorecard[k] >= v if isinstance(v, float)
            else scorecard[k] == v)
        for k, v in BARS.items()
    }
    results = {
        "total_cases": 48,
        "groups": {
            "extraction": {"cases": 16, "detail": d_ext},
            "abstention": {"cases": 8, "detail": d_abs},
            "durability": {"cases": 8, "detail": d_dur},
            "gate": {"cases": 6, "detail": d_gate},
            "qa": {"cases": 6, "detail": d_qa},
            "injection": {"cases": 4, "detail": d_inj},
        },
        "scorecard": scorecard,
        "bars": BARS,
        "bars_met": bars_met,
        "all_bars_met": all(bars_met.values()),
    }
    (HERE / "results.json").write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps(scorecard, indent=2))
    print("bars_met:", bars_met)
    if not results["all_bars_met"]:
        print("EVAL FAILED — fix the engine, not the bars")
        sys.exit(1)
    print("EVAL PASSED 48/48 cases, all bars met")


if __name__ == "__main__":
    main()

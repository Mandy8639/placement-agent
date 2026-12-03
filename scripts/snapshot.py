"""Generate the static snapshot the GitHub Pages dashboard falls back to.

Runs the real pipeline over the synthetic corpus into a throwaway
SQLite database, then dumps exactly what the API would serve — cases
with stage results, the quote ledger, the approval queue, the audit
log, and the frozen eval results — into docs/data/snapshot.json.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from placement_agent import workflow  # noqa: E402
from placement_agent.api import _case_view  # noqa: E402
from placement_agent.demo import seed_demo  # noqa: E402
from placement_agent.store import Store  # noqa: E402


def main():
    store = Store(Path(tempfile.mkdtemp()) / "snapshot.db")
    seed_demo(store)
    cases = [_case_view(store, c) for c in store.list_cases()]
    approvals = []
    for case in store.list_cases():
        cid = case["case_id"]
        gate_cp = store.get_checkpoint(cid, "gate")
        if gate_cp and gate_cp.get("gate") == "awaiting_approval":
            assembly = store.get_checkpoint(cid, "assemble") or {}
            approvals.append({
                "case_id": cid,
                "business_name": case.get("business_name_hint"),
                "submission_hash": assembly.get("submission_hash"),
                "quotes": (store.get_checkpoint(cid, "quote") or {})
                          .get("quotes", []),
            })
    eval_path = ROOT / "eval" / "results.json"
    snapshot = {
        "cases": cases,
        "quotes": store.quote_ledger(),
        "approvals": approvals,
        "audit": store.list_audit(limit=200),
        "eval": json.loads(eval_path.read_text())
        if eval_path.exists() else None,
        "stages": workflow.STAGES,
    }
    out = ROOT / "docs" / "data" / "snapshot.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snapshot, indent=2) + "\n")
    print(f"snapshot written: {out} "
          f"({len(cases)} cases, {len(snapshot['quotes'])} ledger rows, "
          f"{len(approvals)} pending approvals)")
    store.close()


if __name__ == "__main__":
    main()

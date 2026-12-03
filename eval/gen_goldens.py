"""Generate goldens.json for the extraction + abstention eval groups.

The goldens are the ground truth the runner grades against. The file
carries a SHA-256 over its canonical scenario payload; run_eval.py
recomputes it and refuses to run if the file has been edited, so a
score can never be improved by quietly editing the answer key.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import scenarios

HERE = Path(__file__).resolve().parent


def canonical(payload) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def main():
    payload = {
        "extraction": [
            {"case_id": s["case_id"], "gold": s["truth"]}
            for s in scenarios.extraction_specs()
        ],
        "abstention": [
            {"case_id": s["case_id"], "gold": s["truth"],
             "affected_fields": scenarios.affected_fields(s)}
            for s in scenarios.abstention_specs()
        ],
    }
    digest = hashlib.sha256(canonical(payload).encode()).hexdigest()
    doc = {"sha256": digest, "groups": payload}
    (HERE / "goldens.json").write_text(json.dumps(doc, indent=2) + "\n")
    print(f"goldens.json written, sha256={digest}")


if __name__ == "__main__":
    main()

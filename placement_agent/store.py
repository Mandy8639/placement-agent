"""SQLite-backed store for the placement pipeline.

One database holds everything the pipeline needs to be durable and
auditable: cases, per-stage checkpoints, the quote-request ledger
(the exactly-once record), approvals, sends and the audit log.

Storage is SQLite by design (single-file, zero-config, local demo).
The schema is kept relational and Postgres-shaped, but this code
makes no Postgres claim.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,          -- full case record (emails, documents)
    truth   TEXT,                   -- ground truth (corpus/eval only)
    status  TEXT NOT NULL DEFAULT 'new',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoints (
    case_id TEXT NOT NULL,
    stage   TEXT NOT NULL,
    result  TEXT NOT NULL,          -- JSON result of the stage
    committed_at REAL NOT NULL,
    PRIMARY KEY (case_id, stage)
);
CREATE TABLE IF NOT EXISTS stage_runs (
    case_id TEXT NOT NULL,
    stage   TEXT NOT NULL,
    run_no  INTEGER NOT NULL,
    PRIMARY KEY (case_id, stage, run_no)
);
-- The quote ledger is the exactly-once boundary: one row == one real
-- request sent to a carrier gateway. The idempotency key is the PK,
-- so a duplicate submission or a crash-retry can never create a
-- second row for the same (case, carrier, submission).
CREATE TABLE IF NOT EXISTS quote_requests (
    idempotency_key TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    carrier TEXT NOT NULL,
    submission_hash TEXT NOT NULL,
    quote TEXT NOT NULL,            -- JSON quote returned by the gateway
    requested_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    case_id TEXT PRIMARY KEY,
    approver TEXT NOT NULL,
    approved_at REAL NOT NULL
);
-- One row per case, enforced by the PK: a send can execute once.
CREATE TABLE IF NOT EXISTS sends (
    case_id TEXT PRIMARY KEY,
    sent_at REAL NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT,
    event TEXT NOT NULL,
    detail TEXT NOT NULL,
    at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def close(self):
        with self._lock:
            self._conn.close()

    # -- cases ---------------------------------------------------------
    def put_case(self, case: dict, truth: dict | None = None):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO cases(case_id, payload, truth, status, created_at)"
                " VALUES (?,?,?,?,?)",
                (case["case_id"], json.dumps(case),
                 json.dumps(truth) if truth is not None else None,
                 case.get("status", "new"), time.time()),
            )
            self._conn.commit()

    def get_case(self, case_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM cases WHERE case_id=?", (case_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_cases(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM cases ORDER BY case_id").fetchall()
        return [json.loads(r["payload"]) for r in rows]

    def set_status(self, case_id: str, status: str):
        case = self.get_case(case_id)
        if case is None:
            return
        case["status"] = status
        with self._lock:
            self._conn.execute(
                "UPDATE cases SET payload=?, status=? WHERE case_id=?",
                (json.dumps(case), status, case_id),
            )
            self._conn.commit()

    # -- checkpoints ---------------------------------------------------
    def save_checkpoint(self, case_id: str, stage: str, result: dict):
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO checkpoints(case_id, stage, result, committed_at)"
                " VALUES (?,?,?,?)",
                (case_id, stage, json.dumps(result), time.time()),
            )
            self._conn.commit()

    def get_checkpoint(self, case_id: str, stage: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT result FROM checkpoints WHERE case_id=? AND stage=?",
                (case_id, stage),
            ).fetchone()
        return json.loads(row["result"]) if row else None

    def checkpoints(self, case_id: str) -> dict[str, dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT stage, result FROM checkpoints WHERE case_id=?",
                (case_id,),
            ).fetchall()
        return {r["stage"]: json.loads(r["result"]) for r in rows}

    def record_stage_run(self, case_id: str, stage: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(run_no),0) AS n FROM stage_runs"
                " WHERE case_id=? AND stage=?", (case_id, stage),
            ).fetchone()
            run_no = row["n"] + 1
            self._conn.execute(
                "INSERT INTO stage_runs(case_id, stage, run_no) VALUES (?,?,?)",
                (case_id, stage, run_no),
            )
            self._conn.commit()
        return run_no

    def stage_run_count(self, case_id: str, stage: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM stage_runs WHERE case_id=? AND stage=?",
                (case_id, stage),
            ).fetchone()
        return row["n"]

    # -- quote ledger --------------------------------------------------
    def insert_quote_request(self, key: str, case_id: str, carrier: str,
                             submission_hash: str, quote: dict) -> bool:
        """Returns True only when this call created the row, i.e. when a
        real external request was made. False means the idempotency key
        already existed and no new request went out."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO quote_requests"
                "(idempotency_key, case_id, carrier, submission_hash, quote, requested_at)"
                " VALUES (?,?,?,?,?,?)",
                (key, case_id, carrier, submission_hash,
                 json.dumps(quote), time.time()),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def get_quote(self, key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT quote FROM quote_requests WHERE idempotency_key=?",
                (key,),
            ).fetchone()
        return json.loads(row["quote"]) if row else None

    def quote_ledger(self, case_id: str | None = None) -> list[dict]:
        q = "SELECT * FROM quote_requests"
        args: tuple = ()
        if case_id:
            q += " WHERE case_id=?"
            args = (case_id,)
        q += " ORDER BY requested_at, carrier"
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [
            {
                "idempotency_key": r["idempotency_key"],
                "case_id": r["case_id"],
                "carrier": r["carrier"],
                "submission_hash": r["submission_hash"],
                "quote": json.loads(r["quote"]),
                "requested_at": r["requested_at"],
            }
            for r in rows
        ]

    # -- approvals & sends ----------------------------------------------
    def add_approval(self, case_id: str, approver: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO approvals(case_id, approver, approved_at)"
                " VALUES (?,?,?)", (case_id, approver, time.time()),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def get_approval(self, case_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE case_id=?", (case_id,)
            ).fetchone()
        if not row:
            return None
        return {"case_id": row["case_id"], "approver": row["approver"],
                "approved_at": row["approved_at"]}

    def record_send(self, case_id: str, detail: dict) -> bool:
        """True only for the first send. The PK makes a second send
        physically impossible to record."""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO sends(case_id, sent_at, detail)"
                " VALUES (?,?,?)",
                (case_id, time.time(), json.dumps(detail)),
            )
            self._conn.commit()
            return cur.rowcount == 1

    def get_send(self, case_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sends WHERE case_id=?", (case_id,)
            ).fetchone()
        if not row:
            return None
        return {"case_id": row["case_id"], "sent_at": row["sent_at"],
                "detail": json.loads(row["detail"])}

    # -- audit -----------------------------------------------------------
    def audit(self, case_id: str | None, event: str, detail: dict):
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit(case_id, event, detail, at) VALUES (?,?,?,?)",
                (case_id, event, json.dumps(detail), time.time()),
            )
            self._conn.commit()

    def list_audit(self, case_id: str | None = None,
                   limit: int = 500) -> list[dict]:
        q = "SELECT * FROM audit"
        args: tuple = ()
        if case_id:
            q += " WHERE case_id=?"
            args = (case_id,)
        q += " ORDER BY id LIMIT ?"
        args = args + (limit,)
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [
            {"id": r["id"], "case_id": r["case_id"], "event": r["event"],
             "detail": json.loads(r["detail"]), "at": r["at"]}
            for r in rows
        ]

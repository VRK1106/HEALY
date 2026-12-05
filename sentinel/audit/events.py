"""Append-only, hash-chained audit log. Tamper-evident, not signed."""
import hashlib
import json
import time

EVENT_TYPES = ("ANOMALY_DETECTED", "CLASSIFIED", "RCA_PRODUCED", "PLAN_PROPOSED", "RISK_ASSESSED",
               "APPROVAL_REQUESTED", "APPROVED", "DENIED", "TIMED_OUT", "ACTION_STARTED", "ACTION_FINISHED",
               "VERIFY_PASS", "VERIFY_FAIL", "VERIFY_WORSE", "UNDO", "QUARANTINED", "ESCALATED", "RESOLVED",
               "REOPENED", "RELEASED", "CLOSED_NOISE", "SUGGESTED", "CIRCUIT_OPEN", "COLD_START",
               "MODE_CHANGED", "POSTMORTEM")
GENESIS = "0" * 64
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ts REAL NOT NULL, incident_id TEXT NOT NULL,
  type TEXT NOT NULL, actor TEXT NOT NULL, payload_json TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'append-only'); END;
"""


def canonical(row: dict) -> str:
    return json.dumps([row["id"], round(row["ts"], 6), row["incident_id"], row["type"], row["actor"],
                       row["payload_json"]], separators=(",", ":"), ensure_ascii=False)


def row_hash(prev: str, row: dict) -> str:
    return hashlib.sha256((prev + canonical(row)).encode()).hexdigest()


def verify_rows(rows: list[dict]) -> tuple[bool, str]:
    prev, expected = GENESIS, 1
    for row in rows:
        if row["id"] != expected:
            return False, f"gap before event {row['id']}"
        if row["prev_hash"] != prev or row["hash"] != row_hash(prev, row):
            return False, f"event {row['id']} does not match its hash"
        prev, expected = row["hash"], expected + 1
    return True, f"{len(rows)} events verified"


def make_row(last: dict | None, incident_id: str, kind: str, actor: str, payload: dict) -> dict:
    if kind not in EVENT_TYPES:
        raise ValueError(f"unknown event type {kind}")
    row = {"id": (last["id"] + 1) if last else 1, "ts": round(time.time(), 6), "incident_id": incident_id,
           "type": kind, "actor": actor, "payload_json": json.dumps(payload, sort_keys=True, default=str),
           "prev_hash": last["hash"] if last else GENESIS}
    row["hash"] = row_hash(row["prev_hash"], row)
    return row

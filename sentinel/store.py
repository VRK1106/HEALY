"""The core's local SQLite store. The cloud control plane keeps a mirror of it."""
import json
import os
import sqlite3
import threading
import time

from .audit import events

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, updated REAL, data TEXT);
CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, incident_id TEXT, status TEXT, created REAL,
  expires REAL, data TEXT, decided_by TEXT, channel TEXT, decided_at REAL, notified INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS action_stats (symptom TEXT, action TEXT, s INTEGER, f INTEGER,
  PRIMARY KEY (symptom, action));
CREATE TABLE IF NOT EXISTS kb_docs (id TEXT PRIMARY KEY, kind TEXT, title TEXT, text TEXT, source TEXT, vector TEXT);
CREATE TABLE IF NOT EXISTS evals (id INTEGER PRIMARY KEY, ts REAL, kind TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS usage (id INTEGER PRIMARY KEY, incident_id TEXT, role TEXT, model TEXT,
  tokens_in INTEGER, tokens_out INTEGER, credits REAL, ts REAL);
"""


class Store:
    def __init__(self, path: str = ":memory:"):
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript(SCHEMA + events.SCHEMA)

    def query(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def run(self, sql: str, args=()) -> int:
        with self.lock:
            return self.db.execute(sql, args).rowcount

    # audit log
    def append(self, incident_id: str, kind: str, actor: str = "sentinel", payload: dict | None = None) -> dict:
        with self.lock:
            last = self.query("SELECT * FROM events ORDER BY id DESC LIMIT 1")
            row = events.make_row(last[0] if last else None, incident_id, kind, actor, payload or {})
            self.db.execute("INSERT INTO events VALUES (:id,:ts,:incident_id,:type,:actor,:payload_json,"
                            ":prev_hash,:hash)", row)
            return row

    def events(self, incident_id: str | None = None, after: int = 0, limit: int = 100000) -> list[dict]:
        if incident_id:
            return self.query("SELECT * FROM events WHERE incident_id=? AND id>? ORDER BY id LIMIT ?",
                              (incident_id, after, limit))
        return self.query("SELECT * FROM events WHERE id>? ORDER BY id LIMIT ?", (after, limit))

    def verify_chain(self) -> tuple[bool, str]:
        return events.verify_rows(self.events())

    # incidents
    def save_incident(self, record: dict) -> None:
        record["updated"] = time.time()
        self.run("INSERT OR REPLACE INTO incidents VALUES (?,?,?)",
                 (record["id"], record["updated"], json.dumps(record, default=str)))

    def incident(self, incident_id: str) -> dict | None:
        rows = self.query("SELECT data FROM incidents WHERE id=?", (incident_id,))
        return json.loads(rows[0]["data"]) if rows else None

    def incidents(self, since: float = 0) -> list[dict]:
        return [json.loads(r["data"]) for r in
                self.query("SELECT data FROM incidents WHERE updated>? ORDER BY updated DESC", (since,))]

    # approvals: the first answer wins
    def create_approval(self, approval_id: str, incident_id: str, ttl: float, data: dict) -> bool:
        now = time.time()
        return self.run("INSERT OR IGNORE INTO approvals (id,incident_id,status,created,expires,data) "
                        "VALUES (?,?,'pending',?,?,?)",
                        (approval_id, incident_id, now, now + ttl, json.dumps(data, default=str))) == 1

    def claim_notification(self, approval_id: str) -> bool:
        return self.run("UPDATE approvals SET notified=1 WHERE id=? AND notified=0", (approval_id,)) == 1

    def decide(self, approval_id: str, status: str, by: str, channel: str) -> bool:
        return self.run("UPDATE approvals SET status=?, decided_by=?, channel=?, decided_at=? "
                        "WHERE id=? AND status='pending' AND (expires>=? OR ?='timed_out')",
                        (status, by, channel, time.time(), approval_id, time.time(), status)) == 1

    def approval(self, approval_id: str) -> dict | None:
        rows = self.query("SELECT * FROM approvals WHERE id=?", (approval_id,))
        return {**rows[0], "data": json.loads(rows[0]["data"])} if rows else None

    def approvals(self, status: str | None = None) -> list[dict]:
        sql = "SELECT * FROM approvals" + (" WHERE status=?" if status else "") + " ORDER BY created DESC LIMIT 100"
        return [{**r, "data": json.loads(r["data"])} for r in self.query(sql, (status,) if status else ())]

    def expired(self) -> list[dict]:
        return self.query("SELECT id, incident_id FROM approvals WHERE status='pending' AND expires<?",
                          (time.time(),))

    # learning from outcomes
    def record_outcome(self, symptom: str, action: str, success: bool) -> None:
        self.run("INSERT INTO action_stats VALUES (?,?,?,?) ON CONFLICT(symptom,action) DO UPDATE SET "
                 "s=s+excluded.s, f=f+excluded.f", (symptom, action, int(success), int(not success)))

    def action_stats(self, symptom: str | None = None) -> list[dict]:
        if symptom:
            return self.query("SELECT * FROM action_stats WHERE symptom=?", (symptom,))
        return self.query("SELECT * FROM action_stats ORDER BY symptom, action")

    def add_eval(self, kind: str, data: dict) -> None:
        self.run("INSERT INTO evals (ts,kind,data) VALUES (?,?,?)", (time.time(), kind, json.dumps(data, default=str)))

    def evals(self, limit: int = 500) -> list[dict]:
        return [{**r, "data": json.loads(r["data"])} for r in
                self.query("SELECT * FROM evals ORDER BY id DESC LIMIT ?", (limit,))]

    def add_usage(self, incident_id, role, model, tokens_in, tokens_out, credits) -> None:
        self.run("INSERT INTO usage (incident_id,role,model,tokens_in,tokens_out,credits,ts) VALUES (?,?,?,?,?,?,?)",
                 (incident_id, role, model, tokens_in, tokens_out, credits, time.time()))

    def usage(self, incident_id: str | None = None) -> list[dict]:
        if incident_id:
            return self.query("SELECT * FROM usage WHERE incident_id=?", (incident_id,))
        return self.query("SELECT * FROM usage ORDER BY id DESC LIMIT 500")

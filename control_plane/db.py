"""One small wrapper for Supabase Postgres (pooled URL) or a local SQLite file."""
import os
import sqlite3
import threading
from pathlib import Path

SCHEMA = (Path(__file__).parent / "schema.sql").read_text(encoding="utf-8")


class Database:
    def __init__(self, url: str = "", path: str = ":memory:"):
        self.url, self.lock = url, threading.RLock()
        if url:
            import psycopg
            self.driver = psycopg
            self.conn = None
        else:
            if path != ":memory:":
                os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        sql = "\n".join(line for line in SCHEMA.splitlines() if not line.startswith("--"))
        for statement in filter(str.strip, sql.split(";")):
            self.run(statement)

    def _execute(self, sql: str, args):
        if not self.url:
            cursor = self.conn.execute(sql, args)
        else:
            if self.conn is None or self.conn.closed:
                # prepare_threshold=None keeps transaction-mode poolers (Supabase) happy
                self.conn = self.driver.connect(self.url, autocommit=True, prepare_threshold=None, connect_timeout=10)
            cursor = self.conn.execute(sql.replace("?", "%s"), args or None)
        names = [c[0] for c in cursor.description] if cursor.description else []
        rows = [dict(zip(names, row)) for row in cursor.fetchall()] if names else []
        return rows, cursor.rowcount

    def _call(self, sql, args):
        with self.lock:
            try:
                return self._execute(sql, args)
            except Exception as exc:
                if self.url and type(exc).__name__ in ("OperationalError", "InterfaceError"):
                    self.conn = None                       # pooler dropped us: reconnect once
                    return self._execute(sql, args)
                raise

    def query(self, sql: str, args=()) -> list[dict]:
        return self._call(sql, args)[0]

    def run(self, sql: str, args=()) -> int:
        return self._call(sql, args)[1]

    def put(self, key: str, value: str) -> None:
        self.run("INSERT INTO state VALUES (?,?) ON CONFLICT (key) DO UPDATE SET value=excluded.value", (key, value))

    def get(self, key: str, default: str = "") -> str:
        rows = self.query("SELECT value FROM state WHERE key=?", (key,))
        return rows[0]["value"] if rows else default

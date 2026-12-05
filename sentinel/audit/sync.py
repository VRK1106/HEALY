"""Outbound-only link to the cloud control plane: push events in order, pull commands."""
import logging
import time

import httpx

log = logging.getLogger("sync")
BATCH = 200


class Sync:
    def __init__(self, engine, url: str, token: str, transport=None):
        self.engine = engine
        self.http = httpx.Client(base_url=url.rstrip("/"), timeout=10, transport=transport,
                                 headers={"Authorization": f"Bearer {token}"})
        self.cursor = -1              # unknown until the server says what it already holds
        self.pushed_at = 0.0
        self.slow_at = 0.0
        self.online = False

    def chain_id(self) -> str:
        first = self.engine.store.query("SELECT hash FROM events WHERE id=1")
        return first[0]["hash"][:16] if first else ""

    def push(self) -> None:
        store, chain, started = self.engine.store, self.chain_id(), time.time()
        if self.cursor < 0:
            self.cursor = self.http.get("/api/agent/cursor", params={"chain": chain}).raise_for_status().json()["last"]
        # events queued while the cloud was away are sent oldest first, a batch at a time
        pending = store.events(after=self.cursor, limit=BATCH) if chain else []
        backlog = len(store.query("SELECT 1 FROM events WHERE id>?", (self.cursor + len(pending),)))
        with self.engine.lock:
            snapshot = self.engine.snapshot()
        body = {"chain": chain, "events": pending, "incidents": store.incidents(since=self.pushed_at - 1),
                "approvals": store.approvals(), "snapshot": snapshot, "backlog": backlog}
        if time.time() - self.slow_at > 30:
            body["knowledge"] = {
                "action_stats": store.action_stats(),
                "docs": store.query("SELECT id,kind,title,text,source FROM kb_docs ORDER BY kind,id LIMIT 200"),
                "usage": store.usage()}
        reply = self.http.post("/api/agent/sync", json=_slim(body)).raise_for_status().json()
        self.cursor = reply["last"]
        self.pushed_at = started
        if "knowledge" in body:
            self.slow_at = time.time()

    def pull(self) -> None:
        for command in self.http.get("/api/commands").raise_for_status().json()["commands"]:
            try:
                ok = self.engine.command(command)
            except Exception as exc:
                log.exception("command failed")
                ok, command["error"] = False, type(exc).__name__
            self.http.post(f"/api/commands/{command['id']}/ack",
                           json={"ok": ok, "error": command.get("error", "")}).raise_for_status()

    def once(self) -> None:
        try:
            self.push()
            self.pull()
            if not self.online:
                log.info("control plane connected")
            self.online = True
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            if self.online:
                log.warning("control plane unreachable: %s", type(exc).__name__)
            self.online, self.cursor = False, -1


def _slim(body: dict) -> dict:
    """Raw baseline samples stay local; the report already carries what charts need."""
    body["incidents"] = [{k: v for k, v in r.items() if k not in ("baseline", "pack")} for r in body["incidents"]]
    return body

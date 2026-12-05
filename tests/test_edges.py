"""Boundaries: load balancer, model router, Telegram, Render, sync and control plane."""
import json

import httpx
import pytest
from common.lb import Balancer, NoReplicas
from conftest import S1, S5, open_incident, pending
from fastapi.testclient import TestClient
from pydantic import BaseModel

from control_plane.app import create_app
from control_plane.db import Database
from sentinel.actions.render_actions import RenderClient
from sentinel.audit.sync import Sync
from sentinel.config import Settings
from sentinel.llm.router import Router
from sentinel.notify.telegram_bot import Telegram


def test_balancer_prefers_fast_replica_and_skips_a_refusing_one():
    def serve(request):
        if request.url.host == "10.0.0.3":
            raise httpx.ConnectError("not listening", request=request)
        return httpx.Response(200, text=request.url.host)

    lb = Balancer("inventory", resolver=lambda: ["10.0.0.2", "10.0.0.3"])
    lb.client = httpx.Client(transport=httpx.MockTransport(serve))
    assert {lb.request("GET", "/").text for _ in range(40)} == {"10.0.0.2"}
    gone = Balancer("inventory", resolver=lambda: [])
    with pytest.raises(NoReplicas):
        gone.request("GET", "/")


def test_balancer_moves_traffic_off_the_slow_replica():
    lb = Balancer("x", resolver=lambda: ["10.0.0.2", "10.0.0.3"])
    lb.replicas()
    lb.stats = {"10.0.0.2": [0.9, 0], "10.0.0.3": [0.02, 0]}
    picks = [lb.pick() for _ in range(1000)]
    assert picks.count("10.0.0.2") < 50


class Answer(BaseModel):
    n: int


class Scripted:
    def __init__(self, *replies):
        self.replies = list(replies)

    def chat(self, *args, **kwargs):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, 10, 5

    def models(self):
        return {"qwen3.5:4b"}


def router_with(**providers):
    settings = Settings()
    settings.llm_mode = "rules"
    used = []
    router = Router(settings, usage=lambda *row: used.append(row))
    router.providers.update(providers)
    return router, used


def test_router_repairs_once_then_falls_back_to_the_next_model():
    router, used = router_with(groq=Scripted("nonsense", '{"n": 3}'))
    found, model = router.structured("planner", "s", "u", Answer)
    assert found.n == 3 and model and router.stats["repaired"] == 1 and len(used) == 2
    router, _ = router_with(groq=Scripted(TimeoutError()), openrouter=Scripted('<think>x</think>{"n": 4}'))
    assert router.structured("planner", "s", "u", Answer)[0].n == 4
    router, _ = router_with(groq=Scripted("x", "y"))
    assert router.structured("planner", "s", "u", Answer) == (None, "")


def test_injected_action_from_a_model_is_rejected_and_logged(engine):
    from sentinel.agents import planner
    planner._cache.clear()
    plan = json.dumps({"steps": [{"action": "failover_db", "target": "postgres"}]})
    triage = json.dumps({"symptom_class": "resource_exhaustion_cpu"})
    engine.llm.providers = {"groq": Scripted(TimeoutError(), plan), "ollama": Scripted(triage, "x", "x")}
    iid = open_incident(engine, S1)
    rejects = [e for e in engine.store.events(iid) if e["type"] == "RISK_ASSESSED" and "REJECT" in e["payload_json"]]
    assert rejects and ("failover_db", "postgres") not in engine.applied
    assert engine.applied == [("scale_out", "inventory")]
    planner._cache.clear()


def test_telegram_allowlist_and_first_answer():
    calls, decided = [], []

    def serve(request):
        calls.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content)))
        return httpx.Response(200, json={"result": []})

    bot = Telegram("123:abc", "42", transport=httpx.MockTransport(serve))
    bot.send("card", "inc.0.1")
    assert calls[0][1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "a:inc.0.1"
    resolve = lambda *a: (decided.append(a), True)[1]
    bot.handle({"id": "q", "data": "a:inc.0.1", "from": {"id": 7}}, resolve)
    assert not decided and calls[-1][1]["text"] == "Not authorised"
    bot.handle({"id": "q", "data": "d:inc.0.1", "from": {"id": 42, "username": "me"},
                "message": {"chat": {"id": 42}, "message_id": 1, "text": "card"}}, resolve)
    assert decided == [("inc.0.1", False, "me", "telegram")]
    assert calls[-1][0] == "editMessageText" and "Denied by @me" in calls[-1][1]["text"]


def test_render_client_uses_the_documented_endpoints():
    seen = []

    def serve(request):
        seen.append((request.method, request.url.path, request.content))
        return httpx.Response(200, json=[{"deploy": {"id": "dep-2", "status": "live"}},
                                         {"deploy": {"id": "dep-1", "status": "deactivated"}}])

    settings = Settings()
    settings.render_api_key, settings.render_canary_id = "k", "srv-1"
    client = RenderClient(settings, transport=httpx.MockTransport(serve))
    client.restart()
    assert client.previous_good() == ("dep-2", "dep-1")
    client.rollback("dep-1")
    assert seen[0][:2] == ("POST", "/v1/services/srv-1/restart")
    assert seen[-1][:2] == ("POST", "/v1/services/srv-1/rollback") and b'"deployId":"dep-1"' in seen[-1][2].replace(b" ", b"")


def test_control_plane_is_read_only_without_the_token_and_syncs_with_it(engine):
    sent = []
    app = create_app(Database(), token="secret", notifier=type("N", (), {"send": lambda self, t: sent.append(t)})())
    web = TestClient(app)
    assert web.post("/api/commands", json={"kind": "reset"}).status_code == 401
    assert web.post("/api/agent/sync", json={}).status_code == 401
    assert web.post("/ui/command", data={"kind": "reset"}).status_code == 401
    assert web.post("/login", data={"token": "wrong"}).status_code == 401
    assert TestClient(create_app(Database(), token="")).post(
        "/api/commands", json={"kind": "reset"}, headers={"Authorization": "Bearer "}).status_code == 401

    engine.verifier.results = ["PASS"]
    iid = open_incident(engine, S5)
    link = Sync(engine, "http://testserver", "secret")
    link.http = TestClient(app, headers={"Authorization": "Bearer secret"})
    link.once()
    assert link.online and web.get("/api/health").json()["online"]
    assert web.get("/api/verify-chain").json()["ok"]
    assert len(web.get("/api/events").json()["events"]) == len(engine.store.events())

    item = pending(engine)
    web.post("/login", data={"token": "secret"})
    web.post("/ui/command", data={"kind": "approve", "approval_id": item["id"]})
    link.once()
    engine.drain()
    link.once()
    assert engine.record(iid)["status"] == "RESOLVED"
    assert web.get(f"/api/incidents/{iid}").json()["incident"]["status"] == "RESOLVED"
    for path in ("/", "/incidents", f"/incidents/{iid}", "/audit?check=true", "/approvals", "/knowledge",
                 "/insights", "/evaluation", f"/incidents/{iid}/postmortem.md", "/api/export/preferences"):
        reply = web.get(path)
        assert reply.status_code == 200, path
    assert "Chain intact" in web.get("/audit?check=true").text
    assert iid in web.get("/incidents").text

    watchdog = app.state.watchdog
    app.state.db.put("heartbeat", "1")
    assert watchdog.check() == "alert" and watchdog.check() == "" and "silent" in sent[0]

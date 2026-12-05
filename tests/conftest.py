import time

import pytest

from sentinel.actions.base import ActionResult
from sentinel.collect.docker_stats import DockerHost, Replica
from sentinel.config import Settings
from sentinel.engine import Engine
from sentinel.kb.seed import seed
from sentinel.llm.router import Router
from sentinel.models import Anomaly, Evidence
from sentinel.store import Store


class FakeHost:
    quarantine_network = "quarantine_net"

    def __init__(self):
        self.items = [Replica(f"id-{s}", f"{s}-1", s, "10.0.0.1", "running", "healthy", 0, f"sentinel-{s}:good",
                              "t0", False, False) for s in ("gateway", "orders", "inventory", "postgres", "redis")]
        self.items.append(Replica("id-core", "core-1", "sentinel-core", "10.0.0.9", "running", "healthy", 0,
                                  "sentinel-core:latest", "t0", True, False))

    def replicas(self):
        return self.items

    def of(self, service):
        return [r for r in self.items if r.service == service and not r.control]

    def inventory(self, replicas=None):
        return DockerHost.inventory(self, replicas)


class FakeNotifier:
    enabled = True

    def __init__(self):
        self.sent = []

    def send(self, text, approval_id=""):
        self.sent.append((text, approval_id))


class FakeVerifier:
    def __init__(self):
        self.results = []

    def baseline(self, target, onset):
        return [(40.0, False)] * 40

    def pre_action(self, target, now):
        return [(900.0, False)] * 40

    def run(self, target, baseline, pre, fired):
        verdict = self.results.pop(0) if self.results else "PASS"
        return {"result": verdict, "reasons": [] if verdict == "PASS" else ["still slow"], "p_value": 0.001,
                "effect_size": 5.0, "baseline": {}, "post": {}}


@pytest.fixture
def engine():
    settings = Settings()
    settings.data_dir, settings.llm_mode, settings.backoff_s, settings.canary_url = ":memory:", "rules", 0, ""
    settings.project_dir, settings.run_mode = ".", "Autonomous"
    store = Store()
    eng = Engine(settings, store, FakeHost(), Router(settings, store.add_usage), FakeNotifier(), sleep=lambda s: None)
    seed(store, eng.llm)
    eng.verifier = FakeVerifier()
    eng.applied = []

    def stub(name, action):
        action.plan = lambda target, params: f"dry run {name} {target}"
        action.apply = lambda target, params: (eng.applied.append((name, target)),
                                               ActionResult(True, undo={"k": 1}))[1]
        action.undo = lambda target, token: eng.applied.append(("undo " + name, target))

    for name, action in eng.registry.actions.items():
        stub(name, action)
    eng.inventory = eng.host.inventory()
    return eng


def anomaly(service, signal, z=20.0, value=1.0, onset=None, detail=""):
    now = time.time()
    item = Evidence(f"m_{service}_{signal}", "log" if signal.startswith("log_") else "metric", service,
                    f"{service} {signal} observed {value}", value)
    return Anomaly(service, signal, value, z, onset or now - 15, item.id, detail or signal, now), item


S1 = [("gateway", "latency_p95_ms", 12, 800), ("orders", "latency_p95_ms", 15, 780),
      ("inventory", "cpu_pct", 18, 99), ("inventory", "latency_p95_ms", 25, 760)]
S5 = [("gateway", "latency_p95_ms", 30, 2100), ("orders", "latency_p95_ms", 32, 2090), ("inventory", "latency_p95_ms", 40, 2050),
      ("inventory", "error_rate", 35, 0.3), ("gateway", "error_rate", 20, 0.3)]


def open_incident(engine, shape):
    engine.ingest([anomaly(s, sig, z, v) for s, sig, z, v in shape], time.time())
    incident = next(i for i in engine.correlator.incidents.values() if i.phase == "active")
    engine.drain()
    return incident.id


def kinds(engine, iid):
    return [e["type"] for e in engine.store.events(iid)]


def pending(engine):
    found = engine.store.approvals("pending")
    return found[0] if found else None

"""Regressions for faults found only by running against the real stack."""
from docker.errors import NotFound

from sentinel.actions.quarantine import Quarantine
from sentinel.agents import triage
from sentinel.agents.schemas import Triage
from sentinel.verify.mannwhitney import judge


def test_quarantine_creates_the_isolation_network_when_compose_did_not():
    made = []

    class Networks:
        def get(self, name):
            raise NotFound("missing")

        def create(self, name, **kwargs):
            made.append((name, kwargs))
            return "network"

    env = type("E", (), {})()
    env.host = type("H", (), {"quarantine_network": "q", "client": type("C", (), {"networks": Networks()})()})()
    assert Quarantine(env)._isolation_network() == "network"
    assert made == [("q", {"internal": True})]


def test_jitter_on_a_fast_service_is_not_a_failed_fix():
    baseline = [(60.0 + i % 10, False) for i in range(100)]
    jitter = [(60.0 + i % 10 + (25 if i % 12 == 0 else 0), False) for i in range(100)]
    slow_tail = [(60.0 + i % 10 + (200 if i % 12 == 0 else 0), False) for i in range(100)]
    assert judge(baseline, [], jitter)["result"] == "PASS"
    assert judge(baseline, [], slow_tail)["result"] == "FAIL"


def test_model_cannot_name_a_cause_the_evidence_lacks():
    facts = {"alerts": [{"service": "inventory", "signal": "error_rate", "detail": ""}], "severity": "critical",
             "templates": [{"sample": "ERROR inventory reservation failed: stock ledger rejected write"}]}

    class Router:
        def structured(self, *args, **kwargs):
            return Triage(symptom_class="db_connection_exhaustion"), "small"

    assert triage.run(Router(), facts, {}, "i")["symptom_class"] == "bad_config"

import time

from conftest import S1, S5, anomaly, kinds, open_incident, pending

from sentinel.actions.base import ActionResult


def approve_all(engine, limit=8):
    for _ in range(limit):
        item = pending(engine)
        if not item:
            return
        engine.resolve_approval(item["id"], True, "tester", "dashboard")
        engine.drain()


def test_s1_scale_out_runs_alone_and_resolves(engine):
    iid = open_incident(engine, S1)
    record = engine.record(iid)
    assert record["root"] == "inventory" and record["symptom"] == "resource_exhaustion_cpu"
    assert engine.applied == [("scale_out", "inventory")] and record["status"] == "RESOLVED"
    assert record["grounding"]["score"] == 1.0 and not pending(engine)
    seen = kinds(engine, iid)
    for kind in ("ANOMALY_DETECTED", "CLASSIFIED", "RCA_PRODUCED", "PLAN_PROPOSED", "RISK_ASSESSED",
                 "ACTION_STARTED", "ACTION_FINISHED", "VERIFY_PASS", "RESOLVED", "POSTMORTEM"):
        assert kind in seen
    assert engine.store.verify_chain()[0]


def test_s5_three_failures_end_in_quarantine_and_a_warning(engine):
    engine.verifier.results = ["FAIL", "FAIL", "FAIL"]
    iid = open_incident(engine, S5)
    approve_all(engine)
    record = engine.record(iid)
    assert record["symptom"] == "bad_config"
    assert [a for a, _ in engine.applied] == ["restart_container", "scale_out", "raise_resource_limits", "quarantine"]
    assert record["status"] == "QUARANTINED" and "inventory" in engine.correlator.muted
    assert kinds(engine, iid).count("VERIFY_FAIL") == 3
    assert any("WARNING" in text and "p=" in text for text, _ in engine.notifier.sent)


def test_denied_rungs_are_skipped_and_never_lead_to_quarantine(engine):
    engine.verifier.results = ["FAIL", "FAIL"]
    iid = open_incident(engine, S5)
    for answer in (False, True, True):
        engine.resolve_approval(pending(engine)["id"], answer, "tester", "telegram")
        engine.drain()
    assert engine.record(iid)["status"] == "ESCALATED"
    assert "quarantine" not in [a for a, _ in engine.applied]
    assert "DENIED" in kinds(engine, iid) and engine.budget.used() == 2


def test_first_answer_wins_and_a_repeat_does_nothing(engine):
    engine.verifier.results = ["PASS"]
    open_incident(engine, S5)
    item = pending(engine)
    assert engine.resolve_approval(item["id"], True, "a", "telegram")
    assert not engine.resolve_approval(item["id"], False, "b", "dashboard")
    engine.drain()
    assert len(engine.applied) == 1
    assert sum(1 for _, a in engine.notifier.sent if a == item["id"]) == 1       # sent once despite the resume


def test_unanswered_approval_times_out_as_deny(engine):
    engine.settings.approval_ttl_s = -1
    iid = open_incident(engine, S5)
    for _ in range(5):
        engine._timeouts()
        engine.drain()
    assert engine.applied == [] and engine.record(iid)["status"] == "ESCALATED"
    assert "TIMED_OUT" in kinds(engine, iid)


def test_worse_result_is_undone_before_it_counts(engine):
    engine.verifier.results = ["WORSE", "PASS"]
    iid = open_incident(engine, S1)
    assert [a for a, _ in engine.applied] == ["scale_out", "undo scale_out", "restart_container"]
    assert "UNDO" in kinds(engine, iid)


def test_reflap_reopens_at_the_next_rung(engine):
    iid = open_incident(engine, S1)
    later = time.time() + 120
    engine.correlator.cooldown.clear()
    engine.ingest([anomaly(s, sig, z, v) for s, sig, z, v in S1], later)
    engine.drain()
    assert [a for a, _ in engine.applied] == ["scale_out", "restart_container"]
    assert engine.record(iid)["reopened"] == 1 and "REOPENED" in kinds(engine, iid)


def test_failed_apply_counts_as_a_failed_attempt(engine):
    engine.registry.get("scale_out").apply = lambda t, p: ActionResult(False, error="compose broke")
    iid = open_incident(engine, S1)
    log = engine.record(iid)["attempts_log"]
    assert [a["result"] for a in log] == ["FAIL", "PASS"]


def test_readonly_mode_only_suggests(engine):
    engine.mode = "ReadOnly"
    iid = open_incident(engine, S1)
    assert engine.applied == [] and "SUGGESTED" in kinds(engine, iid)


def test_release_undoes_quarantine_bookkeeping(engine):
    engine.mute("inventory")
    engine.registry.get("quarantine").release = lambda s: ["inventory-1"]
    assert engine.command({"kind": "release", "data": {"component": "inventory"}, "by": "t"})
    assert "inventory" not in engine.correlator.muted


def test_pending_approval_survives_a_restart(engine, tmp_path):
    from sentinel.engine import Engine
    from sentinel.store import Store
    settings = engine.settings
    settings.data_dir = str(tmp_path)
    store = Store(str(tmp_path / "s.db"))
    first = Engine(settings, store, engine.host, engine.llm, engine.notifier, sleep=lambda s: None)
    for name in ("registry", "verifier", "inventory"):
        setattr(first, name, getattr(engine, name))
    open_incident(first, S5)
    second = Engine(settings, Store(str(tmp_path / "s.db")), engine.host, engine.llm, engine.notifier,
                    sleep=lambda s: None)
    for name in ("registry", "verifier", "inventory"):
        setattr(second, name, getattr(engine, name))
    second.recover()
    item = second.store.approvals("pending")[0]
    second.resolve_approval(item["id"], True, "t", "dashboard")
    second.drain()
    assert engine.applied == [("restart_container", "inventory")]

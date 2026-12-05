"""What the dashboard tells the operator must match the record."""
from control_plane import words


def test_log_summaries_are_spelled_out():
    assert words.plain("RISKY score 5 for scale_out on inventory") == "Needs a person, risk 5: add a replica of inventory"
    assert words.plain("resource_exhaustion_cpu (warning)") == "CPU overload (warning)"


def test_checklist_follows_the_measurements():
    report = {"post": {"error_rate": 0.3, "p95": 900.0}, "baseline": {"p95": 80.0}, "p_value": 1e-9,
              "effect_size": 10.0, "reasons": ["signal inventory.cpu_pct=99 is still over its floor"]}
    assert [c["ok"] for c in words.checklist(report)] == [False, False, False, False, True]
    assert words.checklist({"post": {}, "baseline": {}}) == []


def test_waiting_decision_outranks_everything_but_a_silent_agent():
    held = [{"phase": "held", "status": "ESCALATED", "services": ["orders"]}]
    assert words.banner({"online": True, "snapshot": {}}, held, [{}])["tone"] == "warning"
    assert words.banner({"online": False}, held, [{}])["title"] == "The agent is not reporting"


def test_approval_step_is_marked_not_needed_when_nobody_was_asked():
    record = {"status": "RESOLVED", "attempts_log": [{}], "plan_history": [{}]}
    assert words.steps(record, [])[4]["kind"] == "skipped"
    assert words.steps(record, [{}])[4]["kind"] == "done"
